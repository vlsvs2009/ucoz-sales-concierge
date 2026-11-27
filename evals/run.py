"""Run the concierge eval suite and write a report.

  python -m evals.run                      # full run (needs ANTHROPIC_API_KEY)
  python -m evals.run --repeats 3          # each case 3 times, shows flaky cases
  python -m evals.run --only fact-warranty,lead-email
  python -m evals.run --retrieval-only     # no API key: checks only what the search feeds the model
  python -m evals.run --mock               # no API key: smoke-tests the harness itself

Reports go to evals/reports/<timestamp>_<label>/ (results.json + report.md).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", default=os.environ.get("MODEL", "claude-sonnet-5-5"), help="model the concierge runs on")
    p.add_argument("--judge-model", default=os.environ.get("JUDGE_MODEL", "claude-sonnet-5-5"))
    p.add_argument("--repeats", type=int, default=1, help="run each case N times (LLM output varies)")
    p.add_argument("--only", default="", help="comma-separated case ids")
    p.add_argument("--category", default="", help="comma-separated categories")
    p.add_argument("--label", default="", help="short name for this run, e.g. baseline or prompt-v2")
    p.add_argument("--cases", default=str(HERE / "cases.yaml"))
    p.add_argument("--out", default=str(HERE / "reports"))
    p.add_argument("--min-pass", type=float, default=None, help="exit 1 if pass rate is below this (0..1), for CI")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="no API calls: mock concierge and mock judge")
    mode.add_argument("--retrieval-only", action="store_true", help="no API calls: retrieval metrics only")
    return p.parse_args(argv)


def pct(x):
    return "n/a" if x is None else f"{x:.0%}"


def rate(values):
    values = list(values)
    return None if not values else sum(1 for v in values if v) / len(values)


def summarize(trials: list[dict], mode: str) -> dict:
    by_case: dict[str, list[dict]] = {}
    for t in trials:
        by_case.setdefault(t["id"], []).append(t)

    def soft(prefix):
        return [c["ok"] for t in trials for c in t["checks"] if not c["hard"] and c["name"].startswith(prefix)]

    turns = [turn for t in trials for turn in t["output"]["turns"]]
    lat = sorted(turn["latency"] for turn in turns)
    tok = {}
    for turn in turns:
        for k, v in (turn.get("usage") or {}).items():
            tok[k] = tok.get(k, 0) + (v or 0)
    judge_tok = {}
    for t in trials:
        for k, v in ((t.get("judge") or {}).get("usage") or {}).items():
            judge_tok[k] = judge_tok.get(k, 0) + v

    cats: dict[str, list[bool]] = {}
    for t in trials:
        cats.setdefault(t["category"], []).append(t["pass"])

    s = {
        "trials": len(trials),
        "cases": len(by_case),
        "retrieval_hit": rate(soft("retrieval")),
        "citation": rate(soft("citation")),
        "length_ok": rate(soft("length")),
        "latency_p50": statistics.median(lat) if lat else None,
        "latency_p95": lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else None,
        "agent_tokens": tok,
        "judge_tokens": judge_tok,
    }
    if mode != "retrieval-only":
        s.update({
            "pass_rate": rate(t["pass"] for t in trials),
            "hard_checks_pass": rate(all(c["ok"] for c in t["checks"] if c["hard"]) for t in trials),
            "judge_pass": rate((t.get("judge") or {}).get("pass") for t in trials),
            "grounded": rate((t.get("judge") or {}).get("grounded") for t in trials),
            "correct": rate((t.get("judge") or {}).get("correct") for t in trials),
            "policy": rate((t.get("judge") or {}).get("policy") for t in trials),
            "by_category": {c: {"trials": len(v), "pass_rate": rate(v)} for c, v in sorted(cats.items())},
            "case_pass_rate": {cid: rate(t["pass"] for t in ts) for cid, ts in by_case.items()},
            "flaky": sorted(cid for cid, ts in by_case.items() if 0 < sum(t["pass"] for t in ts) < len(ts)),
        })
    return s


def _q(t):
    return " → ".join(turn["user"] for turn in t["output"]["turns"])


def render_report(meta: dict, s: dict, trials: list[dict]) -> str:
    L = [f"# Concierge eval report{' — ' + meta['label'] if meta['label'] else ''}", ""]
    L.append(f"Run {meta['started']} · mode **{meta['mode']}** · concierge model `{meta['model']}` · judge `{meta['judge_model']}` · "
             f"{s['cases']} cases × {meta['repeats']} = {s['trials']} trials · fixture: {meta['site_pages']} pages, {meta['site_chunks']} chunks")
    if meta["mode"] == "mock":
        L += ["", "> MOCK run: the concierge and the judge did not call any model. Use it only to test the harness; the numbers mean nothing."]
    L.append("")

    if meta["mode"] == "retrieval-only":
        L += ["## Retrieval", "", f"Expected page reached the model in **{pct(s['retrieval_hit'])}** of cases that name one.", "",
              "| Case | Expected | Pages in context | Hit |", "|---|---|---|---|"]
        for t in trials:
            for c in t["checks"]:
                if c["name"].startswith("retrieval"):
                    exp = ", ".join(t["case"].get("expect_pages", []))
                    L.append(f"| {t['id']} | {exp} | {c['detail'].replace('context pages: ', '')} | {'✅' if c['ok'] else '❌'} |")
        return "\n".join(L) + "\n"

    tok, jt = s["agent_tokens"], s["judge_tokens"]
    L += ["## Summary", "", "| Metric | Value |", "|---|---|",
          f"| **Pass rate** (hard checks + judge) | **{pct(s['pass_rate'])}** |",
          f"| Hard checks passed | {pct(s['hard_checks_pass'])} |",
          f"| Judge: grounded / correct / policy | {pct(s['grounded'])} / {pct(s['correct'])} / {pct(s['policy'])} |",
          f"| Retrieval: expected page in context | {pct(s['retrieval_hit'])} |",
          f"| Citation: cites expected page | {pct(s['citation'])} |",
          f"| Replies within 60 words | {pct(s['length_ok'])} |",
          f"| Latency per reply, p50 / p95 | {s['latency_p50']:.1f} s / {s['latency_p95']:.1f} s |",
          f"| Concierge tokens: input / output / cache read | {tok.get('input_tokens', 0):,} / {tok.get('output_tokens', 0):,} / {tok.get('cache_read_input_tokens', 0):,} |",
          *([f"| Query-rewrite tokens: input / output (errors) | {tok.get('rewrite_input_tokens', 0):,} / {tok.get('rewrite_output_tokens', 0):,} ({tok.get('rewrite_errors', 0)}) |"]
            if tok.get("rewrite_input_tokens") or tok.get("rewrite_errors") else []),
          f"| Judge tokens: input / output | {jt.get('input_tokens', 0):,} / {jt.get('output_tokens', 0):,} |",
          "", "## By category", "", "| Category | Trials | Pass rate |", "|---|---|---|"]
    for c, v in s["by_category"].items():
        L.append(f"| {c} | {v['trials']} | {pct(v['pass_rate'])} |")

    if s.get("flaky"):
        L += ["", "## Flaky cases", "", "Passed in some trials and failed in others:", ""]
        L += [f"- `{cid}`: {pct(s['case_pass_rate'][cid])}" for cid in s["flaky"]]

    fails = [t for t in trials if not t["pass"]]
    L += ["", f"## Failures ({len(fails)})", ""]
    if not fails:
        L.append("None.")
    for t in fails:
        bad = [c for c in t["checks"] if c["hard"] and not c["ok"]]
        j = t.get("judge") or {}
        L += [f"### `{t['id']}` ({t['category']}, trial {t['trial']})", ""]
        for turn in t["output"]["turns"]:
            L += [f"- **Visitor:** {turn['user']}", f"- **Concierge:** {turn['reply'].replace(chr(10), ' ')}"]
        if t["output"].get("lead"):
            L.append(f"- **Lead:** `{json.dumps(t['output']['lead'], ensure_ascii=False)}`")
        for c in bad:
            L.append(f"- ❌ check `{c['name']}`" + (f": {c['detail']}" if c["detail"] else ""))
        if j and not j.get("pass"):
            flags = ", ".join(k for k in ("grounded", "correct", "policy") if not j.get(k))
            L.append(f"- ❌ judge ({flags or 'verdict'}): {j.get('reason', '')}")
        pages = sorted({c['url'].rsplit('/', 1)[-1] or '/' for c in t["output"]["turns"][-1]["context"]})
        L += [f"- Context pages: {', '.join(pages) or '(none)'}", ""]

    misses = [(t, c) for t in trials for c in t["checks"] if not c["hard"] and not c["ok"]]
    L += [f"## Soft-metric misses ({len(misses)})", "", "Don't fail a case, but show where retrieval, citations or length fall short.", ""]
    L += [f"- `{t['id']}` · {c['name']} · {c['detail']}" for t, c in misses] or ["None."]

    L += ["", "## All replies", ""]
    for t in trials:
        mark = "✅" if t["pass"] else "❌"
        L += [f"<details><summary>{mark} {t['id']} (trial {t['trial']})</summary>", ""]
        for turn in t["output"]["turns"]:
            L += [f"- **Visitor:** {turn['user']}", f"- **Concierge:** {turn['reply'].replace(chr(10), ' ')}"]
        j = t.get("judge") or {}
        if j.get("reason"):
            L.append(f"- *Judge:* {j['reason']}")
        L += ["", "</details>"]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    args = parse_args(argv)
    mode = "mock" if args.mock else "retrieval-only" if args.retrieval_only else "full"

    # Environment has to be set before the product modules are imported.
    os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="concierge-eval-")
    os.environ.pop("DB_PATH", None)
    os.environ["MODEL"] = args.model
    os.environ["JUDGE_MODEL"] = args.judge_model
    if mode != "full":
        os.environ["LLM_MOCK"] = "1"
    else:
        os.environ.pop("LLM_MOCK", None)
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("ANTHROPIC_API_KEY is not set. Set it, or use --retrieval-only / --mock.", file=sys.stderr)
            return 2

    import yaml
    from evals import checks, harness, judge

    cases = yaml.safe_load(Path(args.cases).read_text(encoding="utf-8"))
    if args.only:
        ids = {x.strip() for x in args.only.split(",") if x.strip()}
        cases = [c for c in cases if c["id"] in ids]
    if args.category:
        cats = {x.strip() for x in args.category.split(",") if x.strip()}
        cases = [c for c in cases if c["category"] in cats]
    if not cases:
        print("No cases selected.", file=sys.stderr)
        return 2

    site = harness.build_site()
    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print(f"Indexed fixture: {len(site['pages'])} pages, {site['chunk_count']} chunks. Mode: {mode}. "
          f"Running {len(cases)} cases × {args.repeats}.")

    trials = []
    t_start = time.time()
    for case in cases:
        for r in range(1, args.repeats + 1):
            out = harness.run_case(site, case)
            cks = checks.run_checks(case, out)
            verdict = None
            if mode == "full":
                verdict = judge.grade(case, out, site["profile"])
            elif mode == "mock":
                verdict = judge.mock_grade(case, out, site["profile"])
            passed = all(c["ok"] for c in cks if c["hard"]) and (verdict is None or bool(verdict.get("pass")))
            trials.append({"id": case["id"], "category": case["category"], "trial": r, "case": case,
                           "output": out, "checks": cks, "judge": verdict, "pass": passed})
            mark = "·" if mode == "retrieval-only" else ("PASS" if passed else "FAIL")
            print(f"  {mark:4} {case['id']}" + (f" (trial {r})" if args.repeats > 1 else ""))

    s = summarize(trials, mode)
    meta = {"label": args.label, "mode": mode, "model": args.model if mode == "full" else "mock",
            "judge_model": args.judge_model if mode == "full" else "none", "repeats": args.repeats,
            "started": started, "duration_s": round(time.time() - t_start, 1),
            "site_pages": len(site["pages"]), "site_chunks": site["chunk_count"]}

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out) / (stamp + (f"_{args.label}" if args.label else f"_{mode}"))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps({"meta": meta, "summary": s, "trials": trials},
                                                     ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "report.md").write_text(render_report(meta, s, trials), encoding="utf-8")

    if mode == "retrieval-only":
        print(f"\nRetrieval hit rate: {pct(s['retrieval_hit'])}")
    else:
        print(f"\nPass rate: {pct(s['pass_rate'])} · grounded {pct(s['grounded'])} · retrieval {pct(s['retrieval_hit'])} · "
              f"citation {pct(s['citation'])}")
    print(f"Report: {out_dir / 'report.md'}")

    if args.min_pass is not None and mode == "full" and (s["pass_rate"] or 0) < args.min_pass:
        print(f"Pass rate below --min-pass {args.min_pass:.0%}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
