# Implementation plan

What was built, in order, and how each part was checked. Results are at the end.

| Phase | Contents | Checked by |
| --- | --- | --- |
| 1. Foundation | Settings, credential store, SQLite schema, events, library folders | `test_library.py`, `test_api.py` |
| 2. Acquisition | HTTP client with address rules, pacing and rest periods; resumable downloader; validation; three kinds of duplicate check | `test_units.py`, `test_agent.py` |
| 3. Sources and browser | Museums, Wikimedia, Openverse, Unsplash, Pexels, Behance, Dribbble, your own websites; Playwright agent with live view | `test_browser.py`, real runs |
| 4. Understanding | SigLIP classification, attributes, palettes, relevance, search by text and picture, new categories | Real images |
| 5. Agent | Planner, queue, workers, pause, stop, resume, crash recovery, schedules, reports | `test_agent.py`, forced crash of a real run |
| 6. Sync and assistants | GitHub API, metadata, thumbnail and full modes, secret and permission scan, conflicts, LFS, object store; MCP server | `test_sync.py`, MCP client over stdio |
| 7. Interface and packaging | React interface, Chrome extension, Tauri app, installer | `test_extension.py`, screenshots, packaged run |

## Acceptance

"Collect 50 editorial illustrations." was typed into the interface on 24 December 2026, with an empty library.

| Check | Result |
| --- | --- |
| Images saved | 50 of 50 in 3 min 19 s |
| Every file opened, measured and compared with its recorded SHA-256 | 50 correct, no identical files |
| Turned away | 170: 92 too small, 75 not relevant, 3 too many by one creator |
| Sources | The Met 25, Cleveland 17, V&A 6, Wikimedia Commons 2 |
| Resting | Openverse, daily limit reached |
| Folders | Editorial 28, Vintage 11, Lithograph 9, Watercolour 1, Hand-Drawn 1 |
| Sync to a temporary local repository, details only | 50 records, no image files |
| The same with full-size files | 44 originals; the 6 V&A images were kept back because their terms do not allow sharing |
| Private data in the pushed history | None found |

Also run for real: pause, resume and a forced stop in the middle of a job; the assistant connection; the Chrome extension in a test browser; the desktop app in `dist/Muse` with a forced backend crash; and two small jobs inside that app (8 of 8 Japanese woodblock prints, 6 of 6 botanical illustrations).

Not tested, because each needs an account or software that was not available: signing in to github.com, S3 storage with a real provider, Unsplash and Pexels with keys, Behance and Dribbble when turned on, and Ollama descriptions.

The installer has not been built. The network reset every download of the NSIS tool from GitHub. The app in `dist/Muse` does not need it.

## Mac support

Added on 24 December 2026 and checked from Windows, because no Mac was available.

| Check | Result |
| --- | --- |
| A Mac version of every Python package | Found for Apple silicon (Python 3.12 and 3.14) and Intel (Python 3.13) |
| Desktop code checked by the Rust compiler for Apple silicon | No errors. Apple's own compiler was replaced by a stand-in, and nothing was linked |
| Every screen in WebKit, Safari's engine | No errors. Search, Cmd+K and Copy work |
| The four scripts with stand-ins for the Mac commands | 20 situations, including wrong versions and failing steps, behave as intended |
| All tests, started by `test.sh` | Passed, on Windows |

Not checked: a real run on a Mac, the finished `Muse.app`, its window, signing, the disk image, and the Keychain.

## Left out, and why

- **Browser Use.** It needs a large language model on every step. See [ARCHITECTURE.md](ARCHITECTURE.md).
- **Saving files from Behance and Dribbble.** Their terms restrict automated access and most work there is all rights reserved, so Muse keeps links.

## Ideas for later

- A larger SigLIP model or graphics card support, for finer style distinctions.
- Signed installers and automatic updates.
- A signed and notarised Mac app, and Linux packages.
