"""Offline retrieval tests: does the page with the answer reach the model? Runs on every push, no API key.

Each case from cases.yaml that names expect_pages becomes one test. Known misses are marked xfail with
the reason found by the eval; strict=True makes a fixed miss show up as XPASS, so the list stays honest.
These tests run in mock mode, so they measure the lexical layer only: in production the three misses below
are fixed by the search-query rewrite in agent._rewrite_query (see evals/README.md, Results).
"""
from pathlib import Path

import pytest
import yaml

CASES = yaml.safe_load((Path(__file__).parent / "cases.yaml").read_text(encoding="utf-8"))

KNOWN_MISSES = {
    "fact-diagnostics-en": "BM25 is lexical: an English question shares no words with the Russian site, so nothing is retrieved",
    "neg-body-paint": "stemmer gives 'покрас' for 'покрасить' but 'покраск' for 'покраску', so the services page is missed",
    "neg-tesla": "the site says 'электромобили', never 'Tesla'; lexical search can't connect the two",
}


def _params():
    for c in CASES:
        if not c.get("expect_pages"):
            continue
        marks = [pytest.mark.xfail(reason=KNOWN_MISSES[c["id"]], strict=True)] if c["id"] in KNOWN_MISSES else []
        yield pytest.param(c, id=c["id"], marks=marks)


@pytest.mark.parametrize("case", list(_params()))
def test_expected_page_reaches_model(site, case):
    from evals import harness
    out = harness.run_case(site, case)
    pages = [c["url"] for c in out["turns"][-1]["context"]]
    assert any(u.rstrip("/").endswith(p) for u in pages for p in case["expect_pages"]), \
        f"expected one of {case['expect_pages']}, model saw {sorted(set(pages))}"


def test_fixture_is_fully_indexed(site):
    assert len(site["pages"]) == len(list((Path(__file__).parent / "fixture_site").glob("*.html")))
    assert "Мелиорации" in site["profile"], "footer contacts should be moved into the always-on site profile"
