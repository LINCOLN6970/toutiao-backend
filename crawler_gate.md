# Crawler Gate Criteria

This project should not immediately move to full web crawling.

## Start crawling only when one of these is true

1. Existing API coverage is not sufficient for required categories/languages.
2. API cost is consistently too high for expected traffic.
3. Required source data is unavailable from the current API provider.

## Preferred rollout path

1. Start with RSS/public feeds first.
2. Reuse current `upsert_external_news` pipeline for dedupe and storage.
3. Track source type as `api` or `crawler` for governance.

## Guardrails

- Respect robots.txt and site terms.
- Keep per-domain rate limits.
- Keep legal/attribution requirements documented before enabling.
