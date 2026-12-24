# Architecture

One Python process does the work. It serves an HTTP API and the interface on 127.0.0.1:8765. The desktop window, the Chrome extension and the MCP server are clients of that API.

```
Tauri window ─┐                     ┌─ agent      plan, search, download, judge, store, report
Chrome        ├─ HTTP 127.0.0.1 ──► │  sources    one adapter per site
MCP server ───┘   api/              ├─ browser    Playwright, own profile
                                    ├─ acquire    download, validate, find duplicates
                                    ├─ ai         SigLIP on ONNX, optional Ollama
                                    ├─ library    files, categories, SQLite
                                    ├─ search     words, colours, vectors
                                    └─ github     export, scan, git, object store
```

## The path of an image

1. `agent/planner.py` turns a sentence into a target, categories, prompts and searches. No language model is involved.
2. `agent/runner.py` runs one feeder per source and several download workers. Every result is a row in `candidates`, so the queue survives a crash.
3. `acquire/downloader.py` streams to the hidden `.incoming` folder, resumes partial files, retries with back-off, and refuses anything that looks like a web page. Images found by the browser are requested through the same browser session.
4. `acquire/validate.py` decodes the whole file and checks format, size, shape, compression and blankness.
5. `acquire/dedupe.py` compares SHA-256, then perceptual hashes (pHash and dHash must agree), then embeddings.
6. `ai/analyzer.py` scores relevance to the request, picks a category, and derives style, technique, mood and more from SigLIP. Palette, contrast, texture and complexity are measured, not guessed.
7. `library/store.py` moves the original into its folder and writes the record, the embedding and the queue state in one transaction. A job's count therefore always equals its files.
8. `agent/report.py` builds the report from the database only.

States: `queued → downloading → validating → analysing → stored`, or `duplicate`, `rejected`, `restricted`, `failed`, `surplus`.

## Decisions

**One process, SQLite.** A single asyncio process with SQLite in WAL mode is enough for one person and needs no services. A lock file stops two processes from opening the same library. The database lives inside the library, so a library folder can be moved as a whole.

**SigLIP on ONNX Runtime, on the processor.** `siglip-base-patch16-224` needs about 0.45 seconds per image on a 2012 quad-core without a graphics card. The same vectors serve classification, relevance, duplicates and search. A larger vision-language model would take minutes per image on such a machine, so written descriptions through Ollama are optional and run after research.

**No Browser Use.** Browser Use drives a page through a large language model on every step. That means a paid API or a local model far beyond the hardware above, and it feeds page text to a model that can act, which invites prompt injection. The Playwright agent covers the needed steps (open, scroll, wait for lazy images, read the page, follow projects, page forward) with fixed code that treats pages as data. When a site's layout changes it falls back to "links that wrap a large image".

**Categories.** Fixed top levels with known subcategories come from `ai/vocabulary.py`. After a job, Muse compares each image with a list of further styles and with phrases that recur in the sources' own tags. When enough images clearly fit one of those better than their current folder, that folder is created. Each image has one file and one home folder; other fitting categories are links in the database.

**Sources rest instead of failing.** A host that is rate limited is left alone until the time it names, remembered across restarts. A host that cannot be reached is retried after 20, 60, 150 and 300 seconds while other sources continue.

**Sites without search are read once per job.** Searchable sites skip projects already opened by an earlier search in the same job.

## Safety

- **Network.** `netguard.py` allows only public http(s) addresses, checked on every redirect. A site on a private address works only if the user allowed that exact host. `robots.txt` applies to everything the browser opens.
- **Refusals.** 401, 402, 403, 429, 451 and bot checks end the attempt. The link is kept with the reason.
- **Page content is data.** Text is cleaned and shown as plain text. It is never evaluated, used as a path, or placed in a prompt that can act. SVGs with scripts are refused, and originals are served with a sandbox policy.
- **The local API.** Requests need a local Host header. Requests from other websites are refused. The extension can only add images, with a pairing code.
- **Credentials.** Stored by the operating system through `keyring`, never in files or logs. Browser cookies stay in the browser profile.
- **Sync.** `github/export.py` writes a separate working copy with allowed fields only. `github/scan.py` checks it for secrets and for images without permission before every push. Public repositories are refused by default.

## Data

| Place | Contents |
| --- | --- |
| `<library>/<Category>/<Subcategory>/` | Originals |
| `<library>/Metadata/muse.db` | Assets, tags, colours, embeddings, jobs, queue, log |
| `<library>/Metadata/*.json` | One record per image |
| `<library>/Library-Index.json` | A summary of the whole library |
| `~/.muse/config.json` | Settings, no secrets |
| `~/.muse/browser-profile`, `browsers`, `models`, `sync` | Browser profile, Chromium, vision model, sync working copies |

## Desktop

`desktop/src-tauri` is a small Rust program. It shows a start page, runs the packaged backend with its own process id, and opens the interface once `/api/ping` answers. The backend closes itself when that process ends, which marks running jobs as interrupted so they continue at the next start. If the backend stops unexpectedly the window starts it again, at most three times in five minutes. The page has no access to Tauri commands, and links to other sites open in the user's browser.

On a Mac, `tauri.macos.conf.json` and `Info.plist` change the settings that differ. `scripts/build.sh` copies the backend into the app itself, because it contains links that Tauri would turn into full copies, and then signs the app for that Mac.

Muse keeps its own Chromium in `~/.muse/browsers`. Without it, Muse uses Edge or Chrome with a separate profile.
