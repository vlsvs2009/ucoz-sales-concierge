"""Runs the real concierge pipeline (crawler -> chunks -> BM25 -> agent.chat) on the fixture site.

Nothing in the product code is changed. The harness only:
  * serves evals/fixture_site on a local port and indexes it with crawler.crawl();
  * wraps agent._context_block to record which site fragments the model saw on each turn.

Environment must be prepared (DATA_DIR, LLM_MOCK) before this module is imported,
because db.py and agent.py read it at import time. run.py does that.
"""
from __future__ import annotations

import asyncio
import functools
import http.server
import os
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixture_site"
CANONICAL = "https://garage1-batumi.test"  # stable URL shown in prompts and sources
SITE_NAME = "Автосервис «Гараж №1»"

if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import agent  # noqa: E402
import crawler  # noqa: E402
import db  # noqa: E402
import retrieval  # noqa: E402


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass


def _serve_fixture() -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = functools.partial(_QuietHandler, directory=str(FIXTURE))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def build_site() -> dict:
    """Crawl the fixture with the product crawler and store it like main._index_site does."""
    srv, local = _serve_fixture()
    try:
        pages = asyncio.run(crawler.crawl(local + "/"))
    finally:
        srv.shutdown()
    if not pages:
        raise RuntimeError("crawler returned no pages for the fixture site")
    for p in pages:
        p["url"] = p["url"].replace(local, CANONICAL)
    site = db.create_site(CANONICAL + "/", name=SITE_NAME)
    chunks = [crawler.chunk_text(p["title"], p["url"], p["text"]) for p in pages]
    db.replace_pages(site["id"], pages, chunks)
    db.update_site(site["id"], status="ready")
    retrieval.invalidate(site["id"])
    site = db.get_site(site["id"])
    site["profile"] = retrieval.site_profile(site["id"])
    site["pages"] = [p["url"] for p in pages]
    site["chunk_count"] = sum(len(c) for c in chunks)
    return site


# ---- spy on what the model sees -------------------------------------------------
_seen: list[dict] = []
_orig_context_block = agent._context_block


def _context_spy(chunks):
    _seen.clear()
    _seen.extend({"url": c["url"], "title": c["title"], "text": c["text"], "score": round(c["score"], 2)} for c in chunks)
    return _orig_context_block(chunks)


agent._context_block = _context_spy


def _chat_with_retry(site_id: str, conv_id: str | None, text: str, attempts: int = 4) -> dict:
    delay = 5.0
    for i in range(attempts):
        try:
            return agent.chat(site_id, conv_id, text)
        except Exception as e:  # API overload / rate limit: back off and retry
            name = type(e).__name__
            retryable = any(k in name for k in ("RateLimit", "Overloaded", "InternalServer", "APIConnection", "APITimeout"))
            if not retryable or i == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


def run_case(site: dict, case: dict) -> dict:
    """Plays all turns of a case in one conversation. Returns a transcript with the context of each turn."""
    turns = case["turns"] if "turns" in case else [case["question"]]
    conv_id = None
    transcript, lead = [], None
    for text in turns:
        t0 = time.time()
        res = _chat_with_retry(site["id"], conv_id, text)
        conv_id = res["conversation_id"]
        msgs = db.get_conversation(conv_id)["messages"]
        usage = (msgs[-1] or {}).get("usage") or {}
        transcript.append({
            "user": text,
            "reply": res["reply"],
            "sources": [s["url"] for s in res.get("sources", [])],
            "context": list(_seen),
            "latency": round(time.time() - t0, 2),
            "usage": usage,
        })
        if res.get("lead"):
            lead = {k: res["lead"].get(k) for k in ("name", "phone", "email", "need", "summary", "temperature")}
    return {"turns": transcript, "lead": lead}
