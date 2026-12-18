# Reviewing FAQ coverage and search visibility

This is a maintainer workflow. The helper reads local files and prints JSON.
It never contacts a search engine, reads a user profile or publishes a change.
Keep review material outside the published site.

## Find questions worth reviewing

Monthly, the support owner exports a bounded snapshot of public issues. The
[optional GitHub CLI helper](../self-check-index.sh) reads recently updated
issues and pull requests. Its sample is useful for finding examples, not for
estimating issue frequency across all users. An offline export works too.

```sh
uv run python tools/site_faq/review.py candidates --issues issues.json --rules reviewed.json
```

Pass either option or both. Each file must be a regular UTF-8 JSON file up to
2,000,000 bytes. Supply at most 5,000 public issue entries such as
`[{"number":3725,"title":"Resume a local session","kind":"issue","state":"closed"}]`.
Only number and title are required. Remove extra fields before use.
For rules supply up to 100 codes, for example `["resume-normalized"]`, after a
maintainer reviews the synthetic reproduction or independently checks the field
symptom. Never supply a session, an incident report or a full self-check receipt.

The helper matches reviewed issue numbers from [sources.json](sources.json)
and title phrases in ten languages. Two distinct matching issues or a
reviewed code put a topic on the queue. Repeated issue numbers count once
per topic. Pull requests are ignored. Topics can overlap. Inspect unmatched
titles privately for new questions. No title, issue number or private ID is
included in the queue. A match alone cannot establish cause or release status.

## Review a release

The feature owner checks the answer against the actual OMH and omher release
tags separately, then checks installation commands, support links and privacy
guidance. Record the product, platform, version scope, review date, sources,
related guides and issue numbers in `sources.json`. Keep existing fragment IDs.
Publish verified stable behavior first and mark any development-only caveat.

The editor updates the English answer in `site/faq/index.html` and runs
`uv run python tools/render_site_faq.py --write`. Commit the source and its
derived navigation and structured data together. Locale owners review each
translated entry by ID and the English source commit in their catalogs.
Regenerate the localized pages from those catalogs. Preserve that commit in
the merged history. Follow the [repository build instructions](../../CLAUDE.md)
and the [Pages workflow](../../.github/workflows/pages.yml) before approval.
Retest after a release, installer or support policy change.

## Check answers in ten languages

```sh
uv run python tools/site_faq/review.py matrix --site _site > checks.json
```

Omit `--site` to inspect the checked-in site. The fixed eight support topics
produce 80 prompts from the visible headings, with a reference URL for each.
A reviewer checks the same questions before and after publication in the
same product and language. Preserve the original questions for comparison
if wording changes. Record the date and product separately. Mark accuracy,
version and next action as correct, incorrect, unavailable or no answer.
For citation distinguish correct source, wrong source, no citation, no
answer and unavailable. A reference URL is the expected destination. Empty
fields indicate checks awaiting review. No model is invoked by this command.

## Compare two 28-day windows

```sh
uv run python tools/site_faq/review.py template YYYY-MM-DD > metrics.json
uv run python tools/site_faq/review.py compare metrics.json
```

Replace the date with the publication day. The comparison excludes that day
and uses inclusive dates. The analytics owner fills in counts for the same
ten FAQ page URLs, properties, filters and reporting time zone on both sides.
For a new language without a pre-launch baseline, leave that period blank as `null`.
Keep unavailable data as `null`. Use 0 only for an observed zero.

- Use [Google Search Console](https://developers.google.com/search/blog/2026/06/gen-ai-performance-reports)
  for search clicks and its AI report for generative search impressions.
- Use [Bing Webmaster Tools](https://blogs.bing.com/webmaster/2026/2/Introducing-AI-Performance-in-Bing-Webmaster-Tools-Public-Preview/)
  for page-level citations. Inspect grounding queries separately.
- Support reviewers count distinct public support issues in each period
  and how many repeat an FAQ question. Apply the same selection criteria
  to both periods, including human reports that produced no self-check signal.

The comparison returns signed count changes per field. A missing observation
on either side leaves the change unknown. Never add impressions, clicks and
citations together or interpret a change as proof of resolution.
