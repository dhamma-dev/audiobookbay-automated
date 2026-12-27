# Architecture

How the pieces fit together and how a request flows. Read
[`../CLAUDE.md`](../CLAUDE.md) first for the file map and conventions, and
[`v2-review.md`](v2-review.md) for why v2 is shaped this way.

## Big picture

```
Browser ──HTTP──> Flask (skt package) ──login + scrape (Direct; Tor optional)──> Sktorrent.eu
                     │  ├── magnet build (from 40-hex info_hash, no fetch) ──> client
                     │  ├── /send ─────────────────> download client (qbit/…/Put.io)
                     │  ├── /api/rank ─────────────> Google Gemini (public metadata only)
                     │  ├── ABS index / ownership ─> Audiobookshelf API (direct, local join)
                     │  ├── Hardcover sync ────────> api.hardcover.app (direct)
                     │  └── /log ──────────────────> SQLite (download audit + wanted rows)
                     └── serves Jinja HTML + one JS file + CSS design system
                         (icons vendored — no CDN; CSP: script-src 'self')
```

There is no database except the SQLite file (download log + wanted rows).
Search results are **not** persisted server-side — the client holds them and
posts back what it needs (this is why the ranking/ownership endpoints receive
result metadata rather than looking it up).

## Backend layout (`app/skt/`)

Everything is wired by the **app factory** (`factory.py`): `create_app()`
builds a `Config`, constructs the `Services` container, registers blueprints,
and then — and only then — runs the side effects (`Services.start()`: DB init,
Tor launch, wanted worker). Importing any module does nothing, so tests and
scripts can import freely; `create_app(start=False)` gives a fully-wired app
with no side effects.

One module per subsystem; each service class owns its own state and locks:

- **`config.py`** — `Config.from_env()`: every env var, `validate_skt()` (a
  missing shared tracker account fails loudly at boot and in-app),
  `validate_client()` (a bad DOWNLOAD_CLIENT fails loudly too), `report()`
  (startup summary, secrets masked).
- **`tor.py` / `outbound.py`** — `TorManager` launches/bootstraps tor in the
  background and renews circuits via the control port; `Outbound` holds the
  direct + Tor `requests` sessions and resolves the per-request route
  (`session['route_mode']`, else the `USE_TOR` default, `false` for SKT).
- **`scraper.py`** — shared-account login to `torrent/login.php` with cached
  `uid`/`pass` cookies + re-login on expiry; `parse_search_page` (pure: v2
  card HTML → book dicts, tested with a real logged-in fixture);
  `Scraper.search` (0-based page 0 first, pages 1..N concurrently, diacritics
  folded in the query, `None` = tracker unreachable vs `[]` = no results);
  `extract_magnet_link` (40-hex `details.php?id` info_hash + `SKT_TRACKERS` →
  magnet; no cookie-protected `.torrent` fetch).
- **`storage.py`** — `Store`: the `downloads` and `wanted` tables (v1 schema,
  additive self-migration), WAL + busy-timeout, in-memory wanted fallback when
  the log is disabled.
- **`matching.py`** — the pure matcher (see
  [`library-matching.md`](library-matching.md)).
- **`library.py`** — `AbsLibrary`: cached ABS index (`get_index(max_age)`),
  deterministic badges (`annotate_matches`), the local ownership join
  (`resolve_ownership`), Upgrade Radar (`quality_flag` / `flagged_items`).
- **`smart_sort.py`** — `RankService`: prompts + JSON schemas, the rank cache,
  the thinking-budget fallback, and the wanted verdict. `RANK_FIELDS` is the
  only data that ever reaches Gemini.
- **`wanted.py`** — `WantedService`: Hardcover GraphQL sync, the broad query
  ladder (`wanted_queries`), the worker loop (≤3 searches/minute-tick,
  auto circuit renewal after repeated unreachable scrapes), settled found
  rows, strict auto-download, and a local ownership sweep (every ~5 min,
  cached ABS index only) that flips rows to "In your library" once the book
  actually lands in Audiobookshelf. The dashboard shows three shelves:
  the active pipeline, owned books (done — collapsed, no actions, never
  touched again), and skipped books (user-curated out of the search rotation
  via `skip`/`unskip` until re-allowed; sync and requeues leave them alone).
  Quick add (`add_manual` + `POST /wanted/add`): manually-added books get
  **negative ids** (Hardcover ids are positive, so every mechanism works on
  both and the v1 schema holds; per-row routes use signed int converters),
  are library- and duplicate-checked at add time, searched immediately over
  the requester's route, and — being fire-and-forget — always auto-download
  their best pick regardless of format, logged under the requesting user
  (`added_by`). Sync never deletes them; `remove_manual` does.
- **`clients.py`** — the download-client registry; `identity.py` — proxy-header
  identity; `security.py` — CSRF/headers/secret key (see below).
- **`web/`** — blueprints: `pages` (HTML pages + the optional `/covers`
  proxy), `actions` (`/send`, `/send/batch`, settings, `/tor/renew`, wanted
  actions), `api` (`/api/rank`, `/api/ownership`, `/api/status`,
  `/api/connection`, `/healthz`), `putio` (OAuth with `state`, POST logout).

## Request lifecycles

### Search (`POST /`, or shareable `GET /?q=…`)
1. `Scraper.search(query)` logs in with the shared SKT account if needed and
   scrapes `torrents_v2.php?category=24` (Direct unless the user opted into Tor).
   Page 0 is fetched first; pages 1..N are fetched **concurrently** (results
   keep page order, first empty page ends the run), every fetch bounded by
   `REQUEST_TIMEOUT` (default 45s).
2. Results are sorted (preferred-language and M4B float to the top), each gets
   a stable integer `id`.
3. `AbsLibrary.annotate_matches(books)` adds `book['library_match']` for
   confidently owned results (deterministic pass).
4. `search.html` renders a card per result, plus a slim JSON payload
   (`#search-results-data`) the client reuses for smart sort and ownership
   polling. With `COVER_PROXY=true`, SKT-hosted cover URLs are rewritten to
   `/covers?u=…` so the *browser* never touches the mirror either.

### Send (`POST /send`)
JSON `{link, title}` → SKT-host check (SSRF guard) → `extract_magnet_link` →
`ClientRegistry.add` → `Store.record_download`. Errors return JSON messages;
the log records success and failure. `/send/batch` does the same per item
under one `batch_id`.

### Smart sort (`POST /api/rank`, optional)
Client posts `{query, results}` (the slim payload). Server re-sanitizes to
`id + RANK_FIELDS`, calls `RankService.rank`, returns a JSON verdict the client
applies **without re-rendering** — it reorders/wraps the existing cards.

`rank` (temperature 0, structured schema; reasoning capped by
`RANK_THINKING_BUDGET` — default 0, with a retry-without-it fallback; completed
rankings cached for `RANK_CACHE_TTL`) asks Gemini for:
- `ordering` + `buckets` (strong/possible/unlikely) — relevance sort + filtering.
- `ambiguous` + `interpretations` — clickable "did you mean" chips.
- `series` — ordered entries (seq/title/best_id/alt_ids), `collections`
  (omnibus with `covers`), and `total`; renders as a "shelf" with per-book
  selection and a batch send.
- `editions` — group multiple uploads of one standalone work, best + alts.
- `canonical` — **only when ABS matching is on**; per-result clean identity
  used for the local ownership join (see the matching doc).

Privacy: only `RANK_FIELDS` (`title, format, bitrate, language, size,
keywords, seeds`) are ever sent. The feature is invisible unless `GEMINI_API_KEY`
is set.

**Speculative prefetch.** Because the call takes a few seconds, a per-browser
setting ("Prepare automatically", persisted via `/settings/prefetch` →
`session['smart_prefetch']`, default `SMART_PREFETCH_DEFAULT`) can run it in
the background as soon as results render. Client side (`app.js`):
`fetchRanking` de-dupes the call into one in-flight promise per (query, result
set), so a background prefetch and a click share it. `setSmartBtnState` drives
the button (idle → preparing → ready/applying → applied).

## Security model (v2)

Defense-in-depth behind the Authentik proxy (which remains the actual gate):

- **Secret key** — `FLASK_SECRET_KEY`, else generated once and persisted at
  `<data dir>/secret_key` (0600), so sessions survive restarts.
- **CSRF** — per-session token; form POSTs carry a hidden `csrf_token`, JS
  fetches send `X-CSRF-Token` (see `jsonHeaders()` in `app.js`). Tokenless
  JSON POSTs are allowed *only* with a real `application/json` content type
  (unforgeable cross-site without a preflight), which keeps `/send` scriptable.
- **Headers** — CSP (`script-src 'self'` — hence vendored icons), `nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`. Cookies are
  `HttpOnly` + `SameSite=Lax` (+ `Secure` with `COOKIE_SECURE=true`).
- **SSRF guards** — `/send` only accepts links on the configured SKT host;
  `/covers` only proxies `sktorrent.eu` / `cdn.sktorrent.eu` images.
- **put.io OAuth** — `state` parameter verified in the callback; logout is a
  POST.

## In-app settings (v2.1)

`/settings` (blueprint `web/admin.py`, gated like `/log`) edits the
feature-tier keys — `config.FEATURE_SETTINGS`: Gemini, ABS, Hardcover, the
wanted toggles — without a redeploy. Overrides live in the `settings` table;
precedence is **most-recently-set-wins**, made deterministic by snapshotting
the env value at save time: if the env var changed since, env wins and the
override shows as "superseded" (`skt/settings.py`). Saving calls
`Services.reload_settings()`, which recomputes the effective config and
rebuilds the rank/library/wanted services (the retired wanted worker exits at
its next tick). Deployment plumbing (client creds, Tor, LOG_*, PORT) is
deliberately env-only, secrets are write-only in the UI, and `LOG_ADMIN_USERS`
cannot be edited from the page it gates.

## Frontend model (`app/skt/static/js/app.js`)

One IIFE. Global event delegation: a single `click`/`change`/`submit` listener
matches `e.target.closest('[data-action="…"]')` and dispatches. To add an
interaction: add `data-action="foo"` in the template and a branch in the
delegator.

- **Search** is AJAX (`handleSearch`) — it fetches `/` and swaps the
  `#search-results` innerHTML, so server-rendered enrichments (badges, the
  data payload) come along and the delegated handlers keep working.
- **Smart sort** (`handleSmartSort` → `applyRanking`) calls `renderAmbiguity`,
  `renderSeries`, `renderEditions`, `renderSmartSort`, then `applyOwnership`.
  It moves existing cards into group containers rather than rebuilding them.
- **Series grouping** builds the shelf with checkboxes; ownership integrates by
  un-ticking owned entries (see the matching doc).
- **Ownership** (`markOwnedCard`, `refreshOwnershipCounts`, `applyOwnership`,
  `pollOwnership`) — shared by the initial apply and the periodic re-check.
- **Icons** — `icons.js` renders `<i data-lucide="name">` from the vendored
  sprite and exposes `window.lucide.createIcons` for compatibility. Add new
  icons by appending a `<symbol>` to `static/images/icons.svg` (lucide-static,
  ISC).

Design-system CSS: use `tokens.css` variables. Cards, badges, buttons, and the
series shelf all have established classes — reuse them.
