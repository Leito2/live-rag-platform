# ADR-0003: Invalidate the semantic cache after indexing, not at publish time

- **Status:** accepted
- **Date:** 2026-11-06

## Context
The `llm-gateway` semantic cache stores each answer with `X-Cache-Tags` = the cited `doc_id`s, and
`POST /admin/cache/invalidate` drops every answer with those tags. PLAN §14.1 had the outbox relay call it.
The relay runs ~4 s before Spark updates the indexes, so this race was possible:

1. 10:00:00, the relay invalidates the tag `art_0123`.
2. 10:00:01, a question misses the cache, retrieval reads the **old** index, and the old answer is cached
   again under `art_0123`.
3. 10:00:04, Spark updates the index, but the cache keeps serving the old fee until its TTL expires.

That breaks the project's core promise: freshness.

## Decision
Spark invalidates **after** it writes both indexes for a micro-batch: the indexing use case in
`ragcore.application` calls a `CacheInvalidator` port with the batch's `doc_id`s. The adapter calls the
gateway. The cache stays **off in the MVP** and is turned on in M6 together with this invalidation.

## Consequences
- The order is always "index first, cache second", so a question asked after invalidation reads the new index.
- If the invalidation call fails, the batch is retried (idempotent writes), so it is not lost.
- The freshness probe also measures the time until the cache stops serving the old value.
