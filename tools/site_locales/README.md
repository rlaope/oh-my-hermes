# Static locale input contract

`tools/render_site_locales.py` uses only the Python standard library. All
nine translation catalogs are required. Their 36 main partials and the existing
dictionaries generate 42 translated pages alongside 39 English URLs. Missing input is a
deployment error, not an English-body fallback.

The FAQ covers all ten README languages. The `de`, `es`, `fr`, `it`, `pt-br`
and `ru` catalogs own only `/faq/`, with translated page controls in `chrome`.
Each has a FAQ main partial and its own search excerpts. The Portuguese URL
uses `/pt-br/faq/` and its language tag is `pt-BR`. Other pages only advertise
their actual translations. An English destination stays at its English URL.
The language registry lives in `tools/site_faq/languages.py`. When adding a
language also update the explicit query resolver in `site/locale-runtime.js`.

Each of `ko`, `ja`, `zh` owns one `catalog.json` and ten
`pages/**/main.html` partials. The twelve canonical English paths are `PATHS` in
the renderer. Home and Start Guide bake the existing data-only dictionaries,
overrides, small patches and explicitly extracted runtime display strings.
The other ten pages reuse the English shell and replace exactly one main.

The blog index and the first memory article use authored English HTML in
`site/blog/` and full translated main partials in these three catalogs.
Keep the headings, diagram values, anchor targets and measurement sources
aligned. The same build localizes Blog and BlogPosting metadata, the
language picker, breadcrumbs and links. Review and commit the English
source before updating the catalogs' source commit and hashes. Preserve
that commit when merging so the Pages build can authenticate the blobs.

## Safety and maintenance boundaries

- `source_commit` is a full SHA; `source_files` authenticates SHA-256 of pinned
  git blobs, separately from current English semantic drift. Closed generated
  count/star/version/model values and exact renderer-owned SEO/picker regions
  do not impose a generated-byte freshness gate on unrelated catalog updates.
  Arbitrary prose changes, modified own regions and unsupported syntax fail.
  Guide models are NOT masked out of the current input: only the trusted pinned
  reference's category-list entries and two fallback model spans are refreshed
  from canonical recommendation data and display labels, using a closed approved
  `li` / rank / model-name / optional-effort shape and provider-logo mapping.
  Neither `render_site_guide.render_region()` nor `_model()` supplies comparison
  HTML. Changing producer markup alongside English input does not authorize a
  new child, nested label/effort node, plaintext claim or model attribute.
  Prose, category containers and other contracts stay pinned. Such changes,
  unshipped values and altered asset URLs fail with a `LocaleError` / semantic
  source drift, not a parser error or an approved producer update. A separate
  build uses the same narrow rebinding against the validated root page; it
  never rewrites the input being checked. Canonical order/value/effort/display-
  label/list-length updates and existing provider assets need no source repin.
  A new structural shape or provider-asset mapping requires explicit review.
- Dictionaries contain quoted keys with en/ko/ja/zh string values. No JS
  evaluation occurs. Overrides must reference existing keys and are supplied
  before app/guide runtime initialization.
- Selectors allow tag, #id, .class, [attr="value"], descendants and children;
  exactly one small display node must match. Source expectations, child IDs,
  data contracts and typewriter text are validated before applying edits.
  Attribute-only patches may change nonempty alt/title/aria-label/placeholder
  values without copying SVG or film children. URLs, IDs, classes, ARIA IDREFs
  and event/script attributes remain forbidden. The guide fallback patch is
  attribute-only in every catalog: its two display sentences come from the
  existing `guide.route.no` / `guide.route.runs` dictionaries, while the model
  names, order, logos and efforts remain producer-owned. If generated values
  change an attribute-only target's text, the original `expect.text` must still
  match the authenticated pinned node AND the entire current page must match
  its narrowly producer-rebound reference. Expectations are neither emptied
  nor replaced by the current input; content patches receive no such exception.
- `{skill_count}` stays dynamic in both expectations and runtime targets. The
  numeric English mascot key is canonicalized to this placeholder. Runtime
  extraction is limited to explicit mascot/scalar labels, graph/lane titles
  and palette display fragments. Models, commands, category and API state
  tokens are not translation keys; state labels use a separate closed lookup.
- JSON Pointers address the complete original document-order JSON-LD block
  array before FAQ/Breadcrumb removal. Only existing description/slogan display
  strings outside relationships and FAQ/Breadcrumb nodes may be changed.
- FAQ arrays generate both visible content and FAQPage JSON-LD. A partial has
  one `<!-- locale:faq -->` marker iff the source has FAQ. `/faq/` keeps its
  original section.faq-page__item IDs and h2 form; desktop/docs keep h3 form.
- Input symlinks, traversal, unsafe markup/URLs, missing translations,
  ambiguous/overlapping patches and removed command/code contracts fail.

## Build order and fixture APIs

Refresh the English skill/use-case/guide/model/GEO producers first. Pages then
copies site/, stamps stars, runs locale `--build`, GEO `--build`, and locale
`--verify-build`, in that order. Root and locale llms files remain scoped;
translated full text is never duplicated into the English root full file.

```
uv run python tools/render_site_locales.py --check
uv run python tools/render_site_locales.py --build _site
uv run python tools/render_site_geo.py --build _site
uv run python tools/render_site_locales.py --verify-build _site
PYTHONPATH=tests uv run python -m unittest test_site_locales
```

`--root <repository>` and `--build <site-copy>` allow isolated fixture roots.
`render_all(root, site)` returns a validated in-memory map without writes;
`write_outputs(site, map)` preflights all targets before writing. `--check`
validates contracts, not committed generated bytes.

Fixture passes do not prove browser behavior, publication, indexing or ranking.
Browser checks cover every locale page at 1440 and 390 pixels, JavaScript-disabled
bodies, URL/query language navigation, console/network health and the original
home film at 1/3/6 seconds. The original home removes film elements at widths
at or below 600px and under reduced motion; verify those as poster branches,
not as playback. Width-only checks are not native mobile user-agent tests.

Run the related regression and lint gates after refreshing the English producers:

```
PYTHONPATH=tests uv run python -m unittest test_site_locales test_site_geo test_site_seo test_site_guide test_site_core_features test_site_desktop_pages test_site_faq test_router_content test_stamp_site_counts test_site_category_hubs test_site_model_chains test_site_skills_guide test_distribution_surfaces test_release_changelog test_release_preparation test_ulw_inventory test_ulw_count_gates test_release_smoke test_auto_release
uv run --group lint ruff check tools/render_site_locales.py tools/render_site_geo.py tests/test_site_locales.py tests/test_site_geo.py
```

`--write` updates committed source-site outputs; final GEO runs against a copy.
Missing input, arbitrary semantic drift and unsupported patches remain errors.
Do not add a whole-catalog generated-HTML byte-equality CI gate.
