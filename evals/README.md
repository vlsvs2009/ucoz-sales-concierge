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

## First findings (offline, before any LLM call)

The retrieval-only run already showed three misses: in 3 of 20 cases, the page with the answer never reached the model.

1. **English questions get no context.** BM25 matches words, and "How much is computer diagnostics?" shares none with a Russian site. The model is told the site has nothing on it, although the price is in the price list.
2. **Russian morphology.** The stemmer turns "покрасить" into "покрас" and "покраску" into "покраск". As a result, the page saying "we don't do body paint" is missed.
3. **Vocabulary gap.** The site says "электромобили" and never "Tesla", and lexical search can't connect the two.

Smaller notes:
- Chunk overlap is cut by characters, so chunks start mid-word.
- On an 8-page site, the relative score threshold lets 5–7 pages into every prompt. Retrieval barely filters, and every turn pays for that context in tokens.

These misses are marked `xfail(strict=True)` in `test_retrieval.py`. Once a fix lands, the tests flip to XPASS and the list has to be updated.

The next step is a baseline LLM run. Then fix the top failure (likely candidates: hybrid or semantic retrieval, or translating the query into the site's language before search), re-run, and compare.
