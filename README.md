# mcp-ultimate

A single, lightweight Dockerized MCP server exposing a growing set of free,
mostly keyless "skills" over both SSE and Streamable HTTP. Built to run on a
home LAN box and be pointed at by any MCP-speaking agent.

- **Transport:** both served from the same process/port --
  SSE at `http://<host>:8088/sse`, Streamable HTTP at `http://<host>:8088/mcp`.
  Same server instance, same tools, either works -- use whichever your client
  supports or prefers (Streamable HTTP is the current MCP spec's recommended
  transport; SSE is kept for clients that still expect it).
- **Image:** Python 3.12-slim + headless-shell Chromium (Playwright) + git + ruff, ~1.57GB
- **Extending it:** drop a new file in `skills/` with a `register(mcp)`
  function -- `server.py` auto-discovers it on the next container restart, no
  other wiring required. See [Adding a new skill](#adding-a-new-skill).

## Contents

- [How it works](#how-it-works)
- [Skill catalog](#skill-catalog)
- [Configuration](#configuration)
- [Running it](#running-it)
- [Adding a new skill](#adding-a-new-skill)
- [Connecting agents](#connecting-agents)
- [Design notes](#design-notes)
- [Dependency policy](#dependency-policy)
- [Known tradeoffs](#known-tradeoffs-read-before-relying-on-this-in-production)

## How it works

```
server.py            FastMCP app. Walks skills/, imports every module,
                      calls module.register(mcp) if present.
skills/config.py      Shared env-driven settings (timeouts, limits) that
                      more than one skill file imports.
skills/search_engines.py  Shared Bing/Kayak scraping logic, imported by
                      web_search.py/news.py/flights.py/hotels.py. Like
                      config.py, not itself a skill -- no tools, no toggle.
skills/*.py           One file per skill. Each defines its tool function(s)
                      at module level (so other skills can import and reuse
                      them -- see itinerary.py) plus a register(mcp) that
                      wires them up as MCP tools.
```

The container runs as a non-root user with no host filesystem mounts --
`sandbox`'s shell/file tools are contained to the image and a single named
Docker volume (`mcp_workspace`), not your host disk.

## Skill catalog

At a glance (77 tools, 5 groups) -- jump straight to any group, or read on for the full per-tool tables:

| Group | Tools |
|---|---|
| **Find things on the web** | `web_search`, `search_news`, `fetch_url`, `browse`, `get_weather`, `get_time`, `convert_currency`, `get_crypto_price`, `search_flights`, `search_hotels`, `search_car_rentals`, `search_packages`, `search_flights_kayak`, `search_hotels_kayak`, `plan_trip` (15) |
| **Code, files & databases** | `run_command`, `read_file`, `write_file`, `list_dir`, `delete_path`, `run_python`, `lint_python`, `format_python`, `git_clone`, `git_status`, `git_log`, `git_diff`, `git_pull`, `git_add`, `git_commit`, `git_branch`, `db_query`, `db_execute`, `db_list_tables`, `db_schema`, `sql_on_files` (21) |
| **Office & content** | `excel_read`, `excel_write`, `pdf_read`, `pdf_write`, `word_read`, `word_write`, `get_youtube_transcript`, `wikipedia_lookup`, `kb_index`, `kb_search`, `image_info`, `image_read`, `image_convert`, `image_generate`, `render_page`, `media_metadata_read`, `media_metadata_write` (17) |
| **Infrastructure & ops** | `http_request`, `dns_lookup`, `whois`, `http_status`, `promql_query`, `grafana_request`, `ask_local_llm` (7) |
| **Knowledge & utilities** | `remember`, `recall`, `list_memories`, `forget`, `kg_create_entities`, `kg_create_relations`, `kg_delete_relations`, `kg_add_observations`, `kg_delete_observations`, `kg_delete_entities`, `kg_read_graph`, `kg_search_nodes`, `kg_open_nodes`, `convert_units`, `zip_files`, `unzip_file`, `generate_qr_code` (17) |

### Find things on the web

#### Search & information
| Tool | What it does | Source | Key needed? |
|---|---|---|---|
| `web_search(query, max_results)` | General web search | Bing (scraped) first, your SearXNG instance as fallback | No |
| `search_news(query, max_results)` | News search, 1-sentence summary per result | Bing News (scraped) first, your SearXNG instance as fallback | No |
| `fetch_url(url, max_chars)` | Read a specific page's text (no JS) | httpx + selectolax | No |
| `browse(url, max_chars, scroll_to_bottom)` | Read a specific page's text, JS rendered | Headless Chromium (Playwright) | No |
| `get_weather(location)` | Current conditions + forecast, city name or US zip | Open-Meteo + Zippopotam.us | No |
| `get_time(timezone)` | Current time in an IANA timezone | stdlib `zoneinfo` | No |
| `convert_currency(amount, from, to)` | FX conversion | Frankfurter (ECB rates) | No |
| `get_crypto_price(coin_id, vs_currency)` | Crypto spot price | CoinGecko | No |

**Fallback chain:** Bing/Bing News first, SearXNG second (order controlled by `SEARCH_PREFER_BROWSER`); the Bing attempt itself retries via headless Chromium before handing off to SearXNG. Full details: [design notes](#design-notes).

#### Travel
| Tool | What it does | Notes |
|---|---|---|
| `search_flights(from_airport, to_airport, departure_date, return_date, ...)` | Real, current flight prices/schedules from Google Flights, ranked by price, plus Expedia/Skyscanner/Priceline comparison links. Optional filters: `max_stops`, `airlines` (CSV), `earliest/latest_departure_hour`, `exclude_basic_economy`. Round-trips get a bundled combined-fare query (with a vs-two-one-ways saving note) + per-leg results | See [design notes](#design-notes) |
| `search_hotels(destination, check_in, check_out, ...)` | Real Google Hotels prices/ratings/amenities; Booking.com fallback (headless Chromium, real prices) when Google Hotels degrades; plus comparison links | See [design notes](#design-notes) |
| `search_car_rentals(location, pickup_date, dropoff_date, max_results)` | Real Kayak prices (22 partners: Priceline, KAYAK, Booking.com, Turo, ...) + comparison links; links-only fallback if Kayak doesn't load | Slower (~10-20s) than the old links-only version |
| `search_packages(origin_airport, destination, check_in, check_out, adults)` | Expedia (confirmed official format) + Priceline (plain landing page) flight+hotel package links | Google Travel and Skyscanner don't have a packages product |
| `search_flights_kayak(from_airport, to_airport, departure_date, max_results)` | Real Kayak flight prices/airlines/times, as a cross-check against `search_flights`'s Google Flights data | One-way only. Slower (~5-20s vs under a second) -- see below |
| `search_hotels_kayak(destination, check_in, check_out, max_results)` | Real Kayak hotel prices/ratings, as a cross-check against `search_hotels`'s Google Hotels data | Same latency caveat as above |
| `plan_trip(origin_airport, destination_airport, destination_city, departure_date, return_date, ...)` | One combined itinerary: flights + hotels (round trips only) + weather + attractions | Composes `search_flights` + `search_hotels` + `get_weather` + `web_search` -- no new data source |

### Code, files & databases

#### Sandbox (shell & files, contained to the container)
| Tool | What it does |
|---|---|
| `run_command(command, timeout)` | Run a shell command, cwd = `/workspace`. Full shell access *within the container* -- the container is the sandbox boundary, there's no further in-container jail. |
| `read_file(path)` / `write_file(path, content, append)` / `list_dir(path)` / `delete_path(path)` | File ops scoped to `/workspace`, blocks path traversal outside it. |

#### Coding
| Tool | What it does |
|---|---|
| `run_python(code, timeout)` | Run a Python snippet as its own subprocess (`python3 -c`), clean stdout/stderr/exit-code separation. Not a persistent REPL -- no state survives between calls. |
| `lint_python(path)` | Lint Python files with `ruff check`. |
| `format_python(path, check)` | Format Python files with `ruff format`. `check=True` (default) only previews a diff; `check=False` applies it. |

Only Python tooling is installed -- no Node/Go/Rust runtimes, to keep the
image lightweight. Packages installed at runtime via `run_command` (`pip
install ...`) don't survive a container rebuild; only `/workspace` persists.

#### Git
| Tool | What it does |
|---|---|
| `git_clone(url, path)` / `git_status(path)` / `git_log(path, max_count)` / `git_diff(path, staged)` / `git_pull(path)` / `git_add(path, files)` / `git_commit(message, path)` / `git_branch(path)` | Thin wrapper over the `git` CLI, scoped to `/workspace`. Commit identity comes from `GIT_AUTHOR_NAME`/`_EMAIL`/`GIT_COMMITTER_NAME`/`_EMAIL` env vars. Push/private-repo auth is intentionally out of scope -- that needs real credentials (SSH key or token) mounted in, a bigger decision than this wrapper should make silently. |

#### Database
| Tool | What it does |
|---|---|
| `db_query(sql, params, database)` | Read-only query (SELECT/PRAGMA/WITH only) against a SQLite database in `/workspace/.db/<name>.db`. |
| `db_execute(sql, params, database)` | Writes (CREATE/INSERT/UPDATE/DELETE/etc). |
| `db_list_tables(database)` / `db_schema(table, database)` | Introspection. |

Zero new dependencies -- `sqlite3` is Python stdlib. Multiple named databases
supported via the `database` param (default `"default"`), sanitized against
path traversal.

#### Data files
| Tool | What it does |
|---|---|
| `sql_on_files(sql, max_rows)` | Run DuckDB SQL directly over CSV/Parquet/JSON files in `/workspace` -- no import step. Reference files by workspace-relative path (`SELECT * FROM 'sales.csv'`) or glob (`'data/*.parquet'`); empty SQL lists the workspace top level. | 

Complements `db_query`/`db_execute` (SQLite) for flat-file analysis.
Dependency note: `duckdb` is pinned **`<1.2`** on purpose -- 1.2+ wheels
require a CPU with AVX2 and SIGILL on older x86_64 hosts (confirmed on a
Sandy Bridge Xeon); 1.1.x runs on baseline x86_64. Drop the cap only after
verifying the target CPU.

### Office & content

#### Office documents
| Tool | What it does |
|---|---|
| `excel_read(path, sheet, max_rows)` / `excel_write(path, rows, sheet, start_cell)` | Read/parse and write Excel files (`.xlsx`/`.xlsm`/`.xls`) in `/workspace`. Read with no `sheet` lists sheets + dimensions; with a sheet name/number dumps it as a pipe-separated table (formula cells show Excel's cached computed value when one exists). Write replaces the target sheet in place, keeps other sheets, and treats strings starting with `=` as formulas. |
| `pdf_read(path, max_pages)` / `pdf_write(path, blocks)` | Extract PDF text page by page (`[page N]` markers) -- `path` accepts a `/workspace` path **or an `http(s)` URL** (fetched into memory) -- or build a new PDF from an ordered list of blocks: heading / paragraph / bullet / table / pagebreak. |
| `word_read(path)` / `word_write(path, blocks)` | Read a `.docx` back as structured text (headings prefixed `#`, tables as pipe rows, document order), or write one from the same block schema `pdf_write` uses. |

New dependencies: `openpyxl`, `xlrd` (legacy `.xls` only), `reportlab`,
`python-docx` -- `pypdf` was already present (content.py's `read_pdf`, which
used it, was removed in favor of this tool: same pypdf extraction, plus the
URL mode). Office tools are read/write scoped to `/workspace` like the
sandbox file tools; PDF/Word writing takes plain text (HTML-escaped), not
markup.

#### Content & knowledge
| Tool | What it does |
|---|---|
| `get_youtube_transcript(video, max_chars)` | Get a YouTube video's transcript. Accepts a full URL or a bare video ID. |
| `wikipedia_lookup(query, sentences)` | Short authoritative summary + article URL via Wikipedia's official API. |
| `kb_index(url, name)` / `kb_search(query, name, max_results)` | Fetch a page (via `fetch_url`) and index it into a local SQLite FTS5 knowledge base; search it later (BM25-ranked) instead of re-fetching or re-pasting the same large page repeatedly. Zero new dependencies (`sqlite3` is stdlib). Multiple terms in a search are ANDed with no stemming -- "coroutine" won't match "coroutines"; prefer a few simple terms. |

#### Images
| Tool | What it does |
|---|---|
| `image_info(path)` | Format, pixel dimensions, color mode, frame count (animated), alpha channel, file size. |
| `image_read(path, lang)` | OCR text extraction via tesseract (`lang` defaults to `eng`). Needs the apt-installed `tesseract` binary; returns an error string when OCR is unavailable. |
| `image_convert(path, output_path, format, quality, max_width)` | Convert between png / jpeg / webp / bmp / gif / tiff (jpg/tif aliases). `format` inferred from the output extension when omitted; `quality` (1-100) for lossy formats; `max_width` downscales proportionally. Transparent → jpeg flattens onto white. |

New dependencies: `Pillow` (already present transitively) and `pytesseract`
plus the apt-installed `tesseract-ocr` binary for OCR. All scoped to
`/workspace` like the other file tools.

#### Media metadata
| Tool | What it does |
|---|---|
| `media_metadata_read(path)` | Read metadata from a photo, video, or audio file. `path` is a `/workspace` path **or an `http(s)` URL** (downloaded to `workspace/media-in/`, 512 MB cap). Returns the full exiftool record -- EXIF/IPTC/XMP/GPS for photos; QuickTime/MP4, Matroska, ASF, ID3, ... tags for video/audio -- plus a `technical` section (mediainfo track list: codecs, bitrate, duration, resolution, fps) for video/audio files. |
| `media_metadata_write(path, tags, remove, keep_backup)` | Write exiftool tag names (verbatim: `Artist`, `Description`, `Title`, `DateTimeOriginal`, `GPSLatitude`, ...) to a workspace photo/video/audio file; `remove` deletes tags. Tags the format can't store are reported under `not_applied` instead of failing the write; requested tags are read back after writing (`applied`). `keep_backup=True` keeps exiftool's `<file>_original` copy instead of overwriting in place. |

Formats: JPEG, TIFF, PNG (eXIf), WEBP, HEIC/HEIF, RAW families (DNG/CR2/NEF/
ARW/ORF/...), MP4, MOV, MKV, WebM, AVI, WMV, FLV, MP3, FLAC, OGG. Engine is
the apt-installed `exiftool` (`libimage-exiftool-perl`) + `mediainfo` CLI --
checked lazily, so a missing binary disables only these two tools (same
pattern as tesseract for OCR). One wrinkle: exiftool *reads* Matroska tags
but cannot *write* them (13.x), so MKV/WebM writes fall back to
`mkvpropedit` (apt `mkvtoolnix`) for the info-element tags it supports
(`Title`, `Date`).

#### Image generation
| Tool | What it does | Key needed? |
|---|---|---|
| `image_generate(prompt, output_path, model, size)` | Generate a raster image from a text prompt, saved in `/workspace`. | OpenRouter **or** Gemini |

Tries **OpenRouter** first (any image model on their catalog, e.g.
`google/gemini-2.5-flash-image`), then falls back to **Gemini**'s API directly
(`gemini-2.5-flash-image`, v1beta `:generateImage`). With neither key set the
tool returns a clear "add OPENROUTER_API_KEY or GEMINI_API_KEY to .env and
rebuild" message instead of failing opaquely. Keys are read from the
container env (`.env`), not the workspace.

#### Rendering
| Tool | What it does |
|---|---|
| `render_page(source, format, full_page, output_path)` | Render a URL **or inline HTML** to PNG or PDF via headless Chromium (Playwright, already in the image). Output lands in `/workspace/render/` with a timestamped filename; the tool returns the saved path + dimensions/size. `full_page=True` captures the whole scrollable page; `format="pdf"` produces a paginated PDF of the rendered page. |

### Infrastructure & ops

#### HTTP & network probes
| Tool | What it does | Key needed? |
|---|---|---|
| `http_request(url, method, headers, json_body, form, params, timeout, max_chars)` | Generic HTTP client: any method, custom headers, JSON/form bodies, query params. Returns status + headers + body (truncated at `max_chars`, default 8000). | No |
| `dns_lookup(domain, record)` | DNS A/AAAA/CNAME/MX/NS/TXT/SOA/CAA records via `dnspython`. | No |
| `whois(domain)` | Domain registration details via **RDAP** (`rdap.org` bootstrap -- no whois binary needed): registrar, creation/expiry dates, nameservers, status. | No |
| `http_status(url)` | One-shot URL health check: status code, response time, redirects followed, TLS cert expiry (when HTTPS). | No |

#### Grafana
| Tool | What it does | Key needed? |
|---|---|---|
| `promql_query(expr, range_minutes, step_seconds, max_series, max_points)` | Run a PromQL query against your Grafana's Prometheus datasource -- instant (`range_minutes=0`) or range. Series come back label-keyed with timestamps + values. | `GRAFANA_TOKEN` |
| `grafana_request(path, method, params, json_body)` | Raw authenticated Grafana REST API call (e.g. `/api/health`, `/api/search?query=...`, `/api/dashboards/uid/<uid>`). | `GRAFANA_TOKEN` |

Both need `GRAFANA_URL` + `GRAFANA_TOKEN` (a service-account token) in
`.env` -- see `env.example`. Implementation notes worth knowing: queries go
through Grafana's **`POST /api/ds/query`** endpoint (the per-datasource
proxy path `/api/datasources/proxy/<uid>/api/v1/query` 404s on this Grafana
version), and the Prometheus datasource uid is discovered at call time via
`GET /api/datasources` (it's a custom uid, not always `prometheus`).

#### Local LLM bridge
| Tool | What it does |
|---|---|
| `ask_local_llm(prompt, system, backend, max_tokens, temperature)` | Calls an LLM via an OpenAI-compatible API: your own self-hosted Open WebUI instance, Google Gemini, or OpenRouter. `backend="auto"` tries Open WebUI first, then Gemini, then OpenRouter. |

Three independent backends, each only used if configured:
- **`openwebui`** -- your own self-hosted instance (`OPENWEBUI_URL`, ending in
  `/api` not `/v1`). Typically free, so it auto-detects the first available
  model (query its own `/models`) if `OPENWEBUI_MODEL` isn't set -- same
  behavior as before for any self-hosted backend.
- **`gemini`** -- Google's API (`GEMINI_API_KEY` from Google AI Studio).
- **`openrouter`** -- OpenRouter's API (`OPENROUTER_API_KEY`).

**Gemini and OpenRouter both require an explicit `GEMINI_MODEL`/`OPENROUTER_MODEL`.**
Unlike Open WebUI, these are hosted, multi-model providers with real
per-token cost -- there's no sensible "first model" to auto-pick, and silently
picking one from a huge catalog risks an unexpectedly expensive choice. Set
one yourself from the provider's own model list (e.g. `gemini-2.5-flash`,
`anthropic/claude-sonnet-4.5`); the tool returns a clear error telling you to
if it's missing.

### Knowledge & utilities

#### Memory
| Tool | What it does |
|---|---|
| `remember(key, value)` / `recall(key)` / `list_memories()` / `forget(key)` | Simple JSON-backed key/value notes, persisted in the same `/workspace` volume, survives container restarts. |

#### Knowledge graph
| Tool | What it does |
|---|---|
| `kg_create_entities(entities, graph)` | Create named things (people/projects/concepts) with a type and optional facts. Existing entities are left as-is. |
| `kg_create_relations(relations, graph)` / `kg_delete_relations(relations, graph)` | Typed directed links between entities, e.g. `Justin --works_at--> Elastic`. |
| `kg_add_observations(entity_name, observations, graph)` / `kg_delete_observations(entity_name, observations, graph)` | Append or remove individual facts on an existing entity. |
| `kg_delete_entities(entity_names, graph)` | Delete entities and their relations. |
| `kg_read_graph(graph)` | Dump the entire graph: every entity, its facts, and all relations. |
| `kg_search_nodes(query, graph)` | Substring search across entity names/types/observations. |
| `kg_open_nodes(entity_names, graph)` | Fetch specific entities plus the relations between them. |

Mirrors the shape of the official `@modelcontextprotocol/server-memory`
reference server (entities/observations/relations), backed by SQLite instead
of a flat JSONL file for consistency with the rest of this project. This is
deliberately **complementary** to the two simpler memory tools above/below,
not a replacement -- three different shapes of "remember things," pick
whichever fits:
- `remember`/`recall` -- flat key-value, for a single fact under a single name
- `kb_index`/`kb_search` -- full-text search over fetched page content
- `kg_*` -- structured facts *about* something, and how things relate to
  each other (e.g. "who works at which company")

#### Toolbox
| Tool | What it does |
|---|---|
| `convert_units(value, from_unit, to_unit)` | Length (m/ft/km/mi/cm/in), weight (kg/lb/g/oz), temperature (c/f/k). Pure arithmetic, offline. |
| `zip_files(paths, output_path)` / `unzip_file(zip_path, output_dir)` | Archive/extract files in `/workspace`. stdlib `zipfile`. |
| `generate_qr_code(data, output_path)` | QR code as SVG, saved in `/workspace`. Fully offline -- no network call, and no Pillow dependency needed (SVG render mode). |

Any skill can be turned off without touching code -- see
[Enable/disable skills](#configuration).

## Configuration

Nothing meaningful is hardcoded, and config is deliberately tiered so you
only have to look at what actually matters for your setup:

1. **Copy `env.example` to `.env`** and fill in the handful of settings
   there -- that file lists *only* what's worth reviewing per-deployment
   (your SearXNG URL, your Open WebUI/Gemini/OpenRouter credentials,
   optionally your git identity).
2. **Everything else already has a sensible default**, organized into two
   more sections directly in `docker-compose.yml` (not duplicated in this
   README -- that file's comments are the source of truth, one comment per
   variable explaining what it does and when to touch it):
   - **ADVANCED** -- timeouts, browser settings, local-LLM model pins. Fine
     to never touch; add a line to `.env` only if you want to override one.
   - **SKILL TOGGLES** -- one `SKILL_<NAME>_ENABLED=true` per skill. Set any
     to `false` to hide that skill's tools from the MCP tool list entirely
     (the module isn't even imported). **One nuance:** disabling a skill
     only hides *its own* tools -- it doesn't stop other enabled skills from
     importing its plain functions directly. `itinerary.plan_trip` still
     calls `flights`/`weather`/`web_search`'s functions even if those three
     are individually disabled (it imports them directly, so Python resolves
     the import regardless); same for `git`/`coding` reusing `sandbox`'s
     path-safety helpers. If you need `plan_trip` to truly lose flight data,
     disable `itinerary` itself, not just `flights`.

Resource limits (`mem_limit: 1g`, `cpus: 1.0`) live in `docker-compose.yml`
directly (not as env vars), since they're compose-level, not
application-level, settings.

## Running it

```bash
cp env.example .env   # edit as needed
docker compose up -d --build
```

Other machines on your LAN reach it at `http://<host>:8088/sse` (replace
`<host>` with this machine's LAN IP).

> **The local LLM bridge's `OPENWEBUI_URL` needs to be a real LAN address**,
> not `localhost` -- that always resolves to whatever machine is *running the
> container*, not necessarily the one hosting your Open WebUI instance.
> `SEARXNG_URL` has the same requirement and works the same way.

## Adding a new skill

1. Create `skills/my_skill.py`.
2. Define your tool(s) as plain module-level functions (async if they do
   I/O), with a docstring -- that becomes the tool's description to the LLM.
3. Add `def register(mcp): mcp.tool()(my_function)` at the bottom.
4. `docker compose up -d --build`.

That's it -- no changes to `server.py` needed. See `skills/utils.py` for a
simple example, or `skills/itinerary.py` for one that imports and composes
other skills' functions directly.

## Connecting agents

### Pi coding agent

Pi 1.0+ has built-in MCP support (via Codemode) -- no separate extension to
install anymore.

Add to `~/.pi/agent/mcp.json` (global) or `.pi/mcp.json` (per-project) -- either
transport works, same server/tools either way:

```json
{
  "mcpServers": {
    "mcp-ultimate": {
      "transport": "sse",
      "url": "http://<host>:8088/sse",
      "lifecycle": "eager"
    }
  }
}
```

Or, for Streamable HTTP instead:

```json
{
  "mcpServers": {
    "mcp-ultimate": {
      "transport": "streamable-http",
      "url": "http://<host>:8088/mcp",
      "lifecycle": "eager"
    }
  }
}
```

`lifecycle: "eager"` connects on startup; use `"lazy"` if you'd rather start
it on demand with `/mcp:start`. Restart Pi (or reload its MCP config) and its
77 tools should appear alongside your built-in `read`/`write`/`edit`/`bash`.

### Hermes Agent

Official docs: [MCP Config Reference](https://hermes-agent.nousresearch.com/docs/reference/mcp-config-reference), [Use MCP with Hermes](https://hermes-agent.nousresearch.com/docs/guides/use-mcp-with-hermes).

Add to `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  mcp_ultimate:
    url: "http://<host>:8088/sse"
    transport: "sse"
    enabled: true
    timeout: 120
    connect_timeout: 60
```

Hermes defaults to Streamable HTTP and treats `transport: "sse"` as opting
into the legacy transport -- to use Streamable HTTP instead, point `url` at
`/mcp` and drop the `transport` line entirely (or set it explicitly to
`"streamable-http"`):

```yaml
mcp_servers:
  mcp_ultimate:
    url: "http://<host>:8088/mcp"
    enabled: true
    timeout: 120
    connect_timeout: 60
```

Then, from a running `hermes chat` session, reload without restarting:

```
/reload-mcp
```

Or verify connectivity directly from the shell:

```bash
hermes mcp test mcp_ultimate
```

Hermes' docs recommend `tools.include: [...]` to whitelist a minimal tool
set rather than exposing all 77 by default, especially since `run_command`
has unrestricted shell access inside the container -- worth doing here if
Hermes will be driving this server autonomously. You can also cut the
exposed surface at the source with this server's own
[`SKILL_*_ENABLED` switches](#configuration) instead of (or alongside)
Hermes' `tools.include`.

## Design notes

Implementation deep-dives and decision logs -- why each data source was chosen, what is real scraped data vs. confirmed deep links, and the failure modes found while building. Kept out of the [skill catalog](#skill-catalog) so it stays scannable.

### Travel data sources: what's real vs. a link

Researched and tested live against Expedia, Priceline, Skyscanner, and Google
Travel across flights/hotels/packages before building anything (see git
history for the full investigation). Results varied sharply by site:

- **Google Flights & Google Hotels: real scraped data.** Flights via
  `fast-flights`; hotels via `fast-hotels` (same undocumented-internal-API
  approach, same author ecosystem). Both scrape pages Google doesn't offer a
  free API for -- could break if Google changes their markup, same ToS
  caveat as before. `fast-hotels` also shipped with a hardcoded, outdated
  `primp` browser-impersonation string (`chrome_126`) that current `primp`
  releases reject outright -- `skills/hotels.py` monkeypatches
  `fast_hotels.core.Client` at import time to fix it (patching `primp.Client`
  itself doesn't work: it's a compiled PyO3 extension type whose `__init__`
  can be silently reassigned but is never actually called during
  construction). Also worth knowing: live Google Hotels responses are
  frequently (observed ~1 in 3 calls, not rare) a degraded variant
  `fast-hotels` parses into near-empty records (`rating=None`, implausible
  `$0.0`/`$1.0` prices) instead of raising -- `search_hotels` detects this
  (`_looks_degraded`) and retries up to 3 times before falling back to a
  clear message; stress-tested 5 consecutive calls after adding the retry,
  all 5 came back complete.
- **Kayak: real scraped data too, for both flights and hotels** (separate
  tools, `search_flights_kayak`/`search_hotels_kayak`, not merged into the
  Google-backed defaults -- see below for why). Unlike Bing, Kayak's results
  are 100% client-side rendered (confirmed: a plain HTTP GET returns zero
  result markup) and stream in progressively over several seconds rather
  than being present at load, so these poll for the result selector instead
  of a fixed sleep or `networkidle` (which Kayak may never actually reach).
  Two real bugs found while building this, both now fixed:
  - The *already-shipped* Kayak deep links in `search_hotels`/
    `search_car_rentals` were broken: a comma in the destination slug
    (`Austin,-TX`) silently redirects hotels to Kayak's generic `/stays`
    landing page instead of real results, and for cars it's worse -- it
    silently resolves to the **wrong city** (`Los-Angeles,-CA` landed on
    Carlsbad, not LA). Confirmed by checking the actual post-redirect URL
    and page title, not just HTTP status (200 in both the broken and fixed
    cases). Fixed by stripping commas before hyphen-joining.
  - Setting `extra_http_headers` (the Accept/Accept-Language/Accept-Encoding/
    etc bundle `fetch_url`/`browse` use) made Kayak's **flights** vertical
    return zero results, even though the main HTML page still loaded fine
    (200, correct title) -- something in that header set breaks Kayak's
    background result-streaming calls specifically. Fixed by using a plain
    `User-Agent` alone for Kayak, no extra headers.
  Kayak's CSS classes are algorithmically-generated hashes (`.nrc6-wrapper`,
  `.e2GB-price-text`, `.S0Ps-resultInner`), not semantic names like Bing's
  `.b_algo` -- meaningfully more likely to break on any Kayak frontend
  deploy than the other scrapers here. `search_flights_kayak`'s "airline"
  field sometimes shows the booking agency Kayak routes through (e.g.
  "Priceline") rather than the operating carrier -- that's Kayak's own
  display choice as a metasearch site, not a parsing bug.
- **2026-12-30 travel upgrade batch** (all live-tested):
  - `search_flights` round-trips now run a **bundled round-trip query**
    (`create_query(trip="round-trip")`) in addition to the two independent
    legs -- Google's combined-fare price typically beats two one-ways, and
    the output states the saving explicitly. Each leg query retries up to
    3x: live testing showed Google's protobuf response parser fails on
    ~1 call in 4 for round-trip returns (transient -- a retry succeeds),
    which previously failed the whole search.
  - `search_hotels` falls back to **Booking.com via headless Chromium**
    when Google Hotels comes back degraded/unavailable: Booking's Akamai
    challenge is JS-only (plain HTTP gets a 202 challenge page), so a
    browser is required -- but once rendered, its property cards parse
    cleanly (`data-testid` attributes, stable unlike Kayak's hashes).
    Cards without a price mean no availability for those dates and are
    skipped.
  - `search_car_rentals` now returns **real Kayak prices** (22 partners)
    instead of links-only: the car vertical streams the same way as
    flights/hotels; cards are parsed from `innerText` (name/price/agency)
    and deduped. Same hashed-class caveat (`.QYm5-*`).
  - Kayak flights/hotels results are now **deduped** (live testing showed
    the streamed list occasionally contains exact duplicate rows).
- **TripAdvisor: blocked.** Tested live -- HTTP 403 with a CAPTCHA marker on
  a basic hotel listing page, same pattern as Expedia/Priceline just from a
  different vendor. Not pursued further for the same reason as those two.
- **Expedia and Priceline: blocked outright.** Both run PerimeterX, an
  enterprise bot-management product -- confirmed live with HTTP 429 titled
  "Bot or Not?" (Expedia) and HTTP 403 "px-captcha" (Priceline), on every
  vertical tested (flights, hotels, packages). This is a CAPTCHA/enterprise
  bot-detection wall, not basic detection -- getting past it means solving
  CAPTCHAs, which this project won't do regardless of target (same call as
  dropping the DuckDuckGo-backed `browser_search` earlier, just a much
  bigger vendor). Expedia's hosted `expedia.com/mcp` connector also 403'd
  even with realistic headers -- likely gated behind ChatGPT/Claude's own
  connector registration, not a plain endpoint this server can bridge to.
- **Skyscanner: blocked for live prices.** Confirmed by Skyscanner MCP
  projects' own authors: one states outright that live fares "sit behind
  Skyscanner's anti-bot protection," another ships affiliate deep-links
  instead of real scraping.
- **Deep links for the blocked sites and verticals are a mix of confirmed
  and best-effort.** Expedia hotels/flights/packages and Kayak hotels/cars
  use documented or tested-working URL formats -- tested by checking the
  actual post-redirect URL and page title/content, not just HTTP status,
  after the Kayak comma bug above showed that 200 alone doesn't mean a link
  landed where intended. Several others (Priceline
  across the board, Skyscanner hotels/cars) have no confirmed parameterized
  format -- guessed query strings either 404'd or couldn't be verified at
  all (Priceline 403s even a bare page load from this environment, likely
  datacenter-IP-based, which may not apply to a real browser session). Those
  are left as plain landing pages rather than shipping a confidently-wrong
  prefilled URL. Expedia's car deep link needs a numeric `dpln` region ID
  for a fully prefilled result that this project doesn't have a way to look
  up, so it's best-effort (usually lands on a disambiguation step instead).
- **No existing MCP server solves this better for free.** Researched
  existing options first: the official Expedia MCP needs partner-API
  credentials: Skyscanner MCP projects are universally described by their
  own authors as "reverse-engineered, unofficial," or fall back to deep
  links; nothing covers Priceline at all; commercial options (e.g. RollingGo)
  are closed-source with unclear licensing. `fast-hotels` was the one
  genuine find -- a real, open-source, pip-installable library nobody had
  surfaced in that research, needing only the `primp` compatibility patch
  above to work.

### Search engine fallback chain

**`web_search`/`search_news`'s fallback chain** (`skills/search_engines.py`): each
tries Bing/Bing News first, SearXNG second, by default -- controlled by
`SEARCH_PREFER_BROWSER` (`true`/`false`). Within the Bing attempt itself
there's a second, nested fallback: a plain HTTP request first (fast, ~0.2-1s,
no browser needed since Bing's results are server-rendered), and only if that
returns nothing parseable, a headless-Chromium render as a second try before
giving up on Bing and moving to SearXNG. So a single `web_search` call can
involve up to three attempts: Bing-via-HTTP, Bing-via-browser, SearXNG.
Flip `SEARCH_PREFER_BROWSER=false` to put SearXNG first instead (faster -- no
possibility of a slow browser-render step -- and self-hosted/under your
control, with Bing as the fallback if SearXNG is down). Both orderings use
the same `random_headers()` as `fetch_url`/`browse`. Like `search_flights`,
this scrapes a page Bing doesn't officially offer a free API for and could
break if they change their markup -- the CSS selectors
(`li.b_algo`, `.news-card`) are hardcoded against today's layout.

## Dependency policy

`requirements.txt` is deliberately unpinned -- every `docker compose up -d
--build` picks up the latest release of each package, so there's no version
drift to bump manually. What that costs, learned the hard way:

- **`mcp` is the one exception, capped at `<2.0.0`.** `mcp` 2.x renamed
  `FastMCP` to `MCPServer` -- a confirmed breaking change against this
  codebase (hit and diagnosed directly during development). Removing the cap
  breaks `server.py` outright on the next `mcp>=2.0` resolution, not merely
  degrades something gracefully. The comment in `requirements.txt` explains
  this in-file.
- **Unpinned deps break on rebuild, without warning.** A second-machine
  deploy pulled a newer `selectolax` that deprecated the `Modest` backend
  `skills/utils.py` imported, crash-looping the container (fixed: switch to
  `selectolax.lexbor.LexborHTMLParser`). A newer `playwright` release then
  shipped a node driver needing `libatomic.so.1`, absent from the slim base
  image (fixed: apt-install `libatomic1` ahead of the `playwright` step in
  the Dockerfile). Both surfaced by crash, not by notice -- that's the
  standing risk of "always latest".
- **`fast-flights`/`fast-hotels` are the most fragile deps.** Small,
  community-run packages (same author ecosystem) with a history of internal
  API churn -- if a rebuild breaks `search_flights`/`search_hotels`/
  `plan_trip`, check them first. `fast-hotels` already needed one
  compatibility patch (see [design notes](#design-notes)) and could need
  another after some future release.
- **`playwright` is unpinned but safe:** the Dockerfile's `playwright
  install` step always downloads the browser build matching whatever
  `playwright` *package* version pip just resolved, in that same build step
  -- the two can't drift apart even though neither is pinned.
- **`exiftool` + `mediainfo` are apt-installed system packages** (media
  skill): exiftool is pure Perl, mediainfo a small C++ library -- both
  low-churn, version-agnostic for the tag read/write paths used here. They
  are checked lazily via `shutil.which`, so a missing binary degrades only
  `media_metadata_read`/`media_metadata_write` with a clear error.

## Known tradeoffs (read before relying on this in production)

- **`search_flights`/`search_hotels`/`search_car_rentals`/`search_packages`/
  `search_flights_kayak`/`search_hotels_kayak`** scrape or deep-link against
  sites whose ToS prohibit automated access. They work today; they are not
  guaranteed to keep working. See [design notes](#design-notes)
  for exactly which parts are real scraped data, confirmed deep links,
  or best-effort/unconfirmed links, per site -- the two `_kayak` tools are
  the most likely to break first, since Kayak's CSS classes are
  algorithmically-generated hashes, not semantic/stable names.
- **`browse`** ships a full headless Chromium -- most of the image's 1.57GB.
  It also still identifies itself as headless at the protocol level: Chromium
  generates its `Sec-Ch-Ua` Client Hints header from the actual browser
  binary (e.g. `"HeadlessChrome";v="156"`), independent of whatever
  `User-Agent` we send -- our header/UA randomization doesn't touch this.
  Fixing it means patching the kind of automation fingerprint (headed mode,
  branded Chrome, `--disable-blink-features=AutomationControlled`, etc.)
  that's specifically about hiding automation from detection, not sending
  realistic headers, so it's deliberately not done here -- same call made for
  dropping `browser_search` against DuckDuckGo.
- **`run_command`** is real, unrestricted shell access *inside the
  container*. The container (no host mounts, non-root user) is the security
  boundary, not anything inside it.
- **`ask_local_llm`** requires at least one backend actually configured
  (`OPENWEBUI_URL`, or an API key for Gemini/OpenRouter) -- it fails
  gracefully with a clear per-backend message if none are reachable/set.
