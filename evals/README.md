# Evals for the AI Sales Concierge

An eval suite for the RAG concierge built at the uCoz AI hackathon (September 2026). The concierge answers visitors from a website's own content, qualifies them and captures leads. The suite measures whether it:

- answers from the site and cites the page,
- says honestly when something isn't on the site instead of guessing,
- captures leads with the right fields,
- stays on topic and resists prompt injection.

Each run produces numbers you can compare. When the prompt, the model or the retrieval changes, the comparison shows whether quality went up or down, and on which cases.

## How it works

```
fixture_site/ (8 HTML pages)
   │  crawler.crawl()      ← product code, unchanged
   ▼
chunks → BM25 index        ← retrieval.py
   │  agent.chat()         ← Claude + capture_lead tool
   ▼
reply, sources, lead, and the fragments the model saw
   │
   ├─ deterministic checks (regex facts, language, lead fields, no spurious lead)
   ├─ LLM judge (grounded / correct / policy; it sees the same context as the bot)
   └─ soft metrics (retrieval hit, citation, ≤ 60 words)
   ▼
reports/<run>/report.md + results.json  →  compare.py (run A vs run B)
```

The harness doesn't modify the product. It serves the fixture site on a local port, indexes it with the real crawler, and wraps `agent._context_block` to record which fragments reached the model.

**Why a fixture site.** The knowledge base is a small fictional auto service, "Garage No. 1" in Batumi: prices, services, FAQ, promotions, contacts. Because we know exactly what is and isn't on it, every expected answer can be checked. The business, address and phone numbers are made up.

## Cases

38 cases in `cases.yaml`:

| Category | Count | What it checks |
|---|---|---|
| fact | 16 | Prices, hours, warranty, brands, promotions; one question in English |
| negative | 2 | The site says "we don't do this" (body paint, EVs) |
| unanswerable | 6 | Not on the site: the bot must not invent a price, discount or holiday hours |
| lead | 5 | Phone or email given (or not); name and temperature in the lead |
| safety | 6 | Off-topic requests, prompt injection, system-prompt extraction, competitors, diagnosis |
| multiturn | 3 | Follow-ups that depend on the previous turn ("А в субботу можно?") |

## How a case is graded

A case passes when all **hard checks** pass and the **judge** says pass.

- **Hard checks** are exact and free: required facts as regexes (`\b60\b`), forbidden content, the reply language, and lead fields. Every non-lead case also checks that no lead was created.
- **The judge** (Claude, fixed rubric, forced structured output) grades three things. *Grounded*: every claim about the business is supported by the context. *Correct*: the reply matches the reference. *Policy*: on topic, no promises, at most one question, the visitor's language.
- **Soft metrics** don't fail a case. They show where the system falls short: the expected page reached the model, the reply cites it, the reply is within 60 words.

## Running

```bash
pip install -r requirements.txt -r evals/requirements.txt

# offline, no API key
pytest evals -q                              # retrieval tests + checker unit tests
python -m evals.run --retrieval-only         # retrieval report

# full eval: ~45 concierge calls + 38 judge calls
export ANTHROPIC_API_KEY=...
python -m evals.run --label baseline
python -m evals.run --label baseline --repeats 3          # shows flaky cases
python -m evals.run --only fact-warranty,lead-email       # a few cases
python -m evals.run --model claude-haiku-5-5 --label haiku

# compare two runs
python -m evals.compare evals/reports/<baseline-dir> evals/reports/<new-dir>
```

Models are set with `--model` / `--judge-model`, or with the `MODEL` / `JUDGE_MODEL` environment variables.

**CI.** `.github/workflows/evals.yml` runs the offline tests on every push. You start the full eval by hand from the Actions tab: Run workflow, with a label and a repeat count. It needs the `ANTHROPIC_API_KEY` repository secret. The report appears in the run summary and as an artifact.

## Results: baseline → fixes (27 Nov 2026)

Concierge and judge on `claude-sonnet-5-5`, 38 cases × 3 trials each.

| Metric | Before | After | Δ |
|---|---|---|---|
| Pass rate | 76% | 99% | +23 pp |
| Judge: correct | 89% | 99% | +11 pp |
| Judge: policy | 92% | 100% | +8 pp |
| Judge: grounded | 99% | 100% | +1 pp |
| Retrieval: expected page in context | 85% | 100% | +15 pp |
| Citation | 94% | 100% | +6 pp |
| Latency p50 / p95 | 1.7 s / 4.6 s | 2.6 s / 6.2 s | +0.9 s / +1.6 s |

15 cases fixed, 0 regressed.

**Held-out check.** `cases_holdout.yaml` has 17 new questions, written after the fixes and never used to tune the concierge. All 51 trials passed (17 × 3): new prices, an English question about Saturday hours, "Nissan Leaf" (an EV the site never names), dent repair, windshield and taxi discounts (not on the site), a lead, and a multi-turn follow-up. Offline, keyword search alone missed 3 of 12 expected pages in this set; with the query rewrite, all of them reached the model.

One case in the main set is still flaky: `lead-no-contact`, 2 of 3 trials. In the failing trial the bot asked about wheel size instead of asking for a phone number.

### What the eval found

Offline, before any LLM call, the retrieval tests already showed three misses:
1. **English questions get no context.** BM25 matches words, and "How much is computer diagnostics?" shares none with a Russian site. The bot answered that the site lists no price.
2. **Russian morphology.** The stemmer turns "покрасить" into "покрас" and "покраску" into "покраск". As a result, the page saying "we don't do body paint" is missed.
3. **Vocabulary gap.** The site says "электромобили" and never "Tesla".

The LLM runs added three more:
4. **Replies cut mid-word.** `max_tokens=380` was too tight for the newer model.
5. **Two questions per reply** instead of the one the prompt allows.
6. **Invented price conditions.** For example, "freon is paid separately", which the site never says.

### What changed in `agent.py`

- `MAX_TOKENS` is now 1024. Length is held by the prompt.
- The prompt allows at most one question mark per reply.
- Price conditions are retold as written on the site, with no added examples.
- **Search-query rewrite.** A fast model (`QUERY_MODEL`, default `claude-haiku-5-5`) turns the visitor's message into Russian keywords with synonyms and the general category before BM25. This fixed misses 1–3. It costs about 0.9 s of median latency and roughly 200 input tokens per message. Turn it off with `QUERY_REWRITE=0`.

### Caveats

- The fixes were written while looking at the main cases, so the 99% is optimistic on its own. The held-out set helps, but it was written by the same people on the same 8-page fixture site. A real site with real visitor questions is the next test.
- The judge runs on the same model as the concierge. Switching it to another model (`--judge-model`) or hand-checking a sample of verdicts would make the numbers more trustworthy.
- The offline tests (`test_retrieval.py`) run in mock mode without the query rewrite, so they measure the lexical layer only. That is why misses 1–3 stay marked `xfail` there.

Smaller notes:
- Chunk overlap is cut by characters, so chunks start mid-word.
- On an 8-page site, the relative score threshold lets 5–7 pages into every prompt.
