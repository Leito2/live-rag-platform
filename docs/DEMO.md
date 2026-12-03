# Demo: an edit shows up in the answer

What it shows, in about a minute: ask a question, edit the three articles that state the figure through the Admin
API (as a CMS would), and ask again. The answer changes, and the script prints how long the new text took to be
searchable. Afterwards it puts the original articles back.

`make freshness-story` runs it (`scripts/freshness_story.py`). Its logic is unit-tested with fakes and an in-memory
Qdrant (`tests/test_freshness_story.py`). **Run live on 2026-12-03** (ingest stack in Docker, gateway and API on
the host, Groq `gpt-oss-20b`): searchable 2.6 s after the edit, answer USD 5,000 before and USD 7,500 after, first token
0.93 s / 0.88 s. The result is `docs/img/freshness-story.gif`.

What the first live runs taught, and what changed in the script:
- The overview article also states the limit. With it left at USD 5,000 the sources contradicted each other, so the
  script now edits all three English articles that state the figure.
- A failed answer (an `error` event, e.g. a spent free-tier quota) used to look like an empty answer. It is now
  printed as `[error: <code>]`.
- Free-tier per-minute quotas are small: four questions in under a minute failed. Leave a minute between runs.

## What has to be running

The full stack on the 8 GB budget, with a real model behind the gateway. A mock model does not answer from the
sources, so the answer would not change.

```bash
make up PROFILE=full-lite      # Postgres, Qdrant, Redpanda, Admin API, relay, Spark, gateway, query API
make kb-seed                   # the 340 articles, through the Admin API (first time only)
```

Ports the script expects (the compose defaults): Admin API 8000, query API 8001, Qdrant 6333; use `--admin`,
`--api`, `--qdrant` if you moved them. The gateway needs a provider key in its own `.env` (the free tier of Groq,
alias `fast`); Ollama with `qwen3:1.7b` also works but is slower and, with the stack up, tight on 8 GB.
Free-tier quotas end: do not run the story right after a long evaluation.

## Recording

1. Open a terminal, make the window large, and use a font of 16 pt or more so the GIF is readable.
2. Start the recorder (Windows: Win+G, or ScreenToGif) on the terminal window only.
3. Run `make freshness-story`.
4. Stop at the final JSON; trim the GIF to the run and keep it under 5 MB (10 fps, 900 px wide is enough).
5. Save it as `docs/img/freshness-story.gif` and link it from the README next to "Measuring freshness".

## What a good run looks like

- Step 1: the answer states USD 5,000, with its sources and the data date.
- Step 2: "edit committed -> searchable in" about 2 s (the measured p50 is 1.8 s; the first run after a cold
  start can take far longer, so run the story twice and record the second).
- Step 3: the same question now states USD 7,500.
- The last JSON has `"after_states_new": true` and `"after_states_old": false`; the exit code is 1 otherwise.

If the answer still shows the old figure, the answer cache may be serving it (the gateway invalidates by source
tags, ADR-0003); check the cache before blaming the index.
