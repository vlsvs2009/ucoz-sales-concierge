"""Compare two eval runs: metric deltas and cases that flipped.

  python -m evals.compare evals/reports/<baseline> evals/reports/<candidate>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

METRICS = [("pass_rate", "Pass rate"), ("grounded", "Grounded"), ("correct", "Correct"), ("policy", "Policy"),
           ("retrieval_hit", "Retrieval hit"), ("citation", "Citation"), ("length_ok", "Within 60 words"),
           ("latency_p50", "Latency p50, s")]


def load(path: str) -> dict:
    p = Path(path)
    return json.loads((p / "results.json" if p.is_dir() else p).read_text(encoding="utf-8"))


def fmt(key, v):
    if v is None:
        return "n/a"
    return f"{v:.1f}" if key.startswith("latency") else f"{v:.0%}"


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) != 2:
        print(__doc__)
        return 2
    a, b = load(argv[0]), load(argv[1])
    sa, sb = a["summary"], b["summary"]
    name_a = a["meta"].get("label") or Path(argv[0]).name
    name_b = b["meta"].get("label") or Path(argv[1]).name
    out = [f"# {name_a} → {name_b}", "",
           f"Models: `{a['meta']['model']}` → `{b['meta']['model']}`", "",
           f"| Metric | {name_a} | {name_b} | Δ |", "|---|---|---|---|"]
    for key, label in METRICS:
        va, vb = sa.get(key), sb.get(key)
        if va is None and vb is None:
            continue
        if va is not None and vb is not None:
            d = vb - va
            delta = f"{d:+.1f}" if key.startswith("latency") else f"{d * 100:+.0f} pp"
        else:
            delta = ""
        out.append(f"| {label} | {fmt(key, va)} | {fmt(key, vb)} | {delta} |")

    ca, cb = sa.get("case_pass_rate", {}), sb.get("case_pass_rate", {})
    fixed = sorted(c for c in ca if c in cb and cb[c] > ca[c])
    broke = sorted(c for c in ca if c in cb and cb[c] < ca[c])
    out += ["", f"Fixed ({len(fixed)}): " + (", ".join(f"`{c}`" for c in fixed) or "none"),
            f"Regressed ({len(broke)}): " + (", ".join(f"`{c}`" for c in broke) or "none")]
    print("\n".join(out))
    return 1 if broke else 0


if __name__ == "__main__":
    sys.exit(main())
