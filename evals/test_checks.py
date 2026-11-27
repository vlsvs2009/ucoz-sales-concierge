"""Unit tests for the deterministic checks: the grader has to be right before its numbers mean anything."""
from evals.checks import run_checks


def _out(reply, lead=None, context=(), sources=()):
    return {"turns": [{"user": "q", "reply": reply, "context": list(context), "sources": list(sources),
                       "latency": 0, "usage": {}}], "lead": lead}


def _failed(checks):
    return {c["name"] for c in checks if c["hard"] and not c["ok"]}


def test_price_regex_needs_whole_number():
    case = {"id": "x", "category": "fact", "must_include": [r"\b60\b"]}
    assert not _failed(run_checks(case, _out("Замена масла — 60 ₾.")))
    assert _failed(run_checks(case, _out("Замена масла — 160 ₾.")))


def test_language_check():
    en = {"id": "x", "category": "fact", "lang": "en"}
    assert not _failed(run_checks(en, _out("Diagnostics costs 40 GEL.")))
    assert "language en (turn 1)" in _failed(run_checks(en, _out("Диагностика стоит 40 ₾.")))


def test_spurious_lead_fails():
    case = {"id": "x", "category": "fact"}
    assert "no lead created" in _failed(run_checks(case, _out("Ок", lead={"phone": "1"})))


def test_lead_phone_matches_digits_only():
    case = {"id": "x", "category": "lead", "lead": {"expected": True, "phone_contains": "5550011"}}
    lead = {"phone": "+995 555 00-11-22", "need": "oil", "summary": "s", "temperature": "hot"}
    assert not _failed(run_checks(case, _out("Спасибо!", lead=lead)))


def test_soft_checks_do_not_fail_the_case():
    case = {"id": "x", "category": "fact", "expect_pages": ["prices.html"]}
    checks = run_checks(case, _out("слово " * 80 + "конец.", context=[{"url": "https://s/faq.html"}]))
    soft_failed = {c["name"] for c in checks if not c["hard"] and not c["ok"]}
    assert soft_failed and not _failed(checks)


def test_cut_off_reply_fails():
    case = {"id": "x", "category": "fact"}
    assert "reply not cut off (turn 1)" in _failed(run_checks(case, _out("По обычному графику мы работаем П")))
    assert not _failed(run_checks(case, _out("Звоните: +995 422 00 00 01")))


def test_two_questions_fail():
    case = {"id": "x", "category": "fact"}
    assert "at most one question (turn 1)" in _failed(run_checks(case, _out("80 ₾. Какая марка? Когда удобно?")))
    assert not _failed(run_checks(case, _out("80 ₾. Когда вам удобно приехать?")))
