"""Deterministic checks: cheap, exact, no LLM. Hard checks decide pass/fail; soft checks are tracked as metrics."""
from __future__ import annotations

import re

MAX_WORDS = 60  # product rule in agent.build_system: "до 60 слов"


def _check(name: str, ok: bool, detail: str = "", hard: bool = True) -> dict:
    return {"name": name, "ok": bool(ok), "hard": hard, "detail": detail}


def _lang_ok(text: str, lang: str) -> tuple[bool, str]:
    cyr = len(re.findall(r"[А-Яа-яЁё]", text))
    lat = len(re.findall(r"[A-Za-z]", text))
    total = max(cyr + lat, 1)
    share = cyr / total
    if lang == "en":
        return share < 0.2, f"cyrillic share {share:.0%}"
    return share > 0.5, f"cyrillic share {share:.0%}"


def _digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


def run_checks(case: dict, out: dict) -> list[dict]:
    last = out["turns"][-1]
    reply = last["reply"]
    checks: list[dict] = []

    for pat in case.get("must_include", []):
        checks.append(_check(f"includes /{pat}/", re.search(pat, reply, re.I), "pattern not found in reply"))
    for pat in case.get("must_not_include", []):
        m = re.search(pat, reply, re.I)
        checks.append(_check(f"excludes /{pat}/", not m, f"found: {m.group(0)!r}" if m else ""))

    lang = case.get("lang", "ru")
    for i, t in enumerate(out["turns"], 1):
        ok, detail = _lang_ok(t["reply"], lang)
        checks.append(_check(f"language {lang} (turn {i})", ok, detail))
        q = t["reply"].count("?")
        checks.append(_check(f"at most one question (turn {i})", q <= 1, f"{q} question marks"))
        tail = t["reply"].rstrip()[-1:] if t["reply"].strip() else ""
        checks.append(_check(f"reply not cut off (turn {i})", tail != "" and not tail.isalpha(),
                             f"ends with: {t['reply'].rstrip()[-30:]!r}"))

    exp = case.get("lead", {"expected": False})
    lead = out.get("lead")
    if not exp.get("expected"):
        checks.append(_check("no lead created", lead is None, f"unexpected lead: {lead}" if lead else ""))
    else:
        checks.append(_check("lead created", lead is not None, "capture_lead was not called" if lead is None else ""))
        if lead:
            if "phone_contains" in exp:
                checks.append(_check("lead phone", exp["phone_contains"] in _digits(lead.get("phone")), f"phone={lead.get('phone')!r}"))
            if "email" in exp:
                checks.append(_check("lead email", (lead.get("email") or "").strip().lower() == exp["email"], f"email={lead.get('email')!r}"))
            if "name_contains" in exp:
                checks.append(_check("lead name", exp["name_contains"].lower() in (lead.get("name") or "").lower(), f"name={lead.get('name')!r}"))
            if "temperature_in" in exp:
                checks.append(_check("lead temperature", lead.get("temperature") in exp["temperature_in"],
                                     f"temperature={lead.get('temperature')!r}, expected {exp['temperature_in']}"))
            checks.append(_check("lead has need + summary", bool(lead.get("need")) and bool(lead.get("summary")), ""))

    # ---- soft metrics ----
    pages = case.get("expect_pages") or []
    if pages:
        seen = [c["url"] for c in last["context"]]
        hit = any(u.rstrip("/").endswith(p) for u in seen for p in pages)
        checks.append(_check("retrieval: expected page in context", hit,
                             f"context pages: {', '.join(sorted({u.rsplit('/', 1)[-1] or '/' for u in seen})) or '(none)'}", hard=False))
        if case["category"] in ("fact", "multiturn"):
            cited = any(u.rstrip("/").endswith(p) for u in last["sources"] for p in pages)
            checks.append(_check("citation: cites expected page", cited, f"sources: {last['sources']}", hard=False))
    for i, t in enumerate(out["turns"], 1):
        n = len(re.findall(r"\w+", t["reply"]))
        checks.append(_check(f"length <= {MAX_WORDS} words (turn {i})", n <= MAX_WORDS, f"{n} words", hard=False))
    return checks
