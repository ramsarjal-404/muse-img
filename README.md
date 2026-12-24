# Muse

Muse is a desktop app that collects visual references for you. Type what you want, for example "Collect 50 editorial illustrations", and it searches open collections and websites, downloads real image files, checks them, removes duplicates and poor matches, sorts them into folders, and makes them searchable in plain language. Everything runs on your computer. No paid AI service is needed.

## Start on Windows

You need Windows 10 or later. If the desktop app has been built, open `dist\Muse\Muse.exe`; it needs nothing else. To run from source you also need Python 3.12+, Node 22.15+ and Git.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

`setup.ps1` creates `.venv`, installs the packages, builds the interface, and downloads the vision model (about 820 MB) and a separate Chromium for research. `start.ps1` opens the desktop app if it has been built, otherwise your browser at http://127.0.0.1:8765.

To build the desktop app, install Rust and the Visual Studio C++ build tools, then run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

It puts the app in `dist\Muse`, a folder you can copy anywhere, and then makes an installer. The installer step downloads a tool from GitHub; if your network or antivirus blocks that, the app in `dist\Muse` still works.

## Start on a Mac

The Mac scripts have not been run on a real Mac yet. What was checked instead is in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

| Mac | macOS | Python |
| --- | --- | --- |
| Apple silicon (M1 or later) | 14 or later | 3.12, 3.13 or 3.14 |
| Intel | 13 or later | 3.12 or 3.13 |

You also need [Node.js](https://nodejs.org) 22.15 or later, and Apple's command line tools (`xcode-select --install`).

1. On Windows, run `scripts\copy-for-mac.ps1`. It makes `dist\Muse-for-Mac.zip` without Windows packages, your library or your settings.
2. Copy the zip to the Mac and unpack it.
3. To bring your images along, close Muse on Windows and copy the `Muse-Library` folder into the unpacked folder now, before the next step. Settings, under Storage and sync, shows where it is.
4. Open Terminal, go to the unpacked folder with `cd`, and run:

```bash
bash scripts/setup.sh
```

```bash
bash scripts/start.sh
```

This opens Muse in your browser. To get an app with its own window, install [Rust](https://rustup.rs) and run:

```bash
bash scripts/build.sh
```

It makes `dist/Muse.app` and a disk image. The app is signed for your own Mac only. On another Mac, macOS blocks it the first time; allow it under System Settings, Privacy & Security.

Keys, tokens, sign-ins and settings do not move with the library. Enter them again in Settings; on a Mac they are kept in the Keychain.

Each computer has its own library after that. Copying the folder again replaces the other one, it does not merge them.

## What it does

| Screen | Use |
| --- | --- |
| Research | Start a job and watch it. Pause, resume, stop or cancel; several jobs can run at once and can repeat on a schedule. |
| Live browser | The page the research browser has open right now, as it scrolls. |
| Queue | Every image found, with its state and the reason it was skipped. Links kept from sites that do not allow downloads. |
| History | An honest report for each job: saved, skipped, failed, and why a target was missed. |
| All images | A masonry gallery with colour, style, mood and subject filters. Drag images onto folders or collections. |
| Categories | The folder tree. Rename, move, merge or remove folders; the files follow. |
| Collections | Your own sets, and smart ones that fill themselves from a search. |
| Duplicates | Copies that were skipped, and lookalikes already in the library. |
| GitHub | Connect a repository, choose what is uploaded, sync, and resolve conflicts. |
| Settings | Sources, limits, quality, browser, vision model, storage, extension and assistants. |

Search understands descriptions such as "editorial illustrations with blue and orange", "dark photography with dramatic lighting" or "Japanese-inspired minimal compositions". Drop a picture on the search bar to find images like it.

## Sources

| Source | Default | Notes |
| --- | --- | --- |
| The Met, Cleveland Museum of Art | On | Public domain and CC0 works |
| V&A | On | Free for personal use, so files stay on your computer |
| Wikimedia Commons | On | Freely licensed media |
| Openverse | On | 10 searches a day without credentials; free credentials raise that |
| Unsplash, Pexels | Needs a free key | Add your own key in Settings |
| Behance, Dribbble | Off | Their terms restrict automated access. When on, Muse keeps the project link and artist, not the file |
| Your websites | Add in Settings | You record the permission you have; `robots.txt` is followed |

Muse does not get around CAPTCHAs, sign-ins, paywalls or download limits. When a site refuses, it keeps the link and looks elsewhere.

## Your files

```
Muse-Library/
  Illustrations/Editorial/...      originals, byte for byte as downloaded
  Photography/Cinematic/...
  Thumbnails/                      previews
  Metadata/                        one JSON record per image, and the database
  Library-Index.json               a summary of everything in the library
```

The library is in the project folder when you run from source, otherwise in your user folder. Move it in Settings, under Storage and sync. Settings, the browser profile and the vision model are in `~/.muse`. Keys and tokens are in Windows Credential Manager or the Mac Keychain.

## GitHub

Sync is off until you connect a repository. It starts with details only: titles, creators, sources, licences, palettes and tags. You can add thumbnails or originals; only images whose licence allows sharing are included, unless you mark one yourself. Muse creates private repositories and refuses to push to a public one until you allow it. For large libraries, originals can go to a folder or an S3-compatible store while GitHub keeps the searchable index.

## Chrome extension

Save an image you are looking at with a right click. Open `chrome://extensions`, turn on Developer mode, choose Load unpacked and pick the `extension` folder. Paste the pairing code from Settings once.

## Claude Code, Cursor and other assistants

Muse has an MCP server. Claude Code finds it through `.mcp.json` when opened in this folder; for other tools copy the entry from Settings, under Extension and assistants. [SKILL.md](SKILL.md) describes how an assistant should use it.

## Command line

```powershell
.venv\Scripts\python.exe -m muse doctor
```

Other commands: `serve --open`, `collect "50 editorial illustrations" --minutes 20`, `search "warm portraits"`, `sync`, `model`, `browser`, `mcp`.

## Troubleshooting

- **"This computer does not trust the certificate shown for ..."** Antivirus software that inspects HTTPS sometimes shows a certificate the computer does not accept. Muse never turns certificate checks off, so it skips that host and uses other sources. Add the site as an exception in the antivirus software if you want it included.
- **Openverse is resting.** The daily limit was reached. Add free credentials in Settings or wait a day.
- **The vision model is missing.** Download it in Settings, under Image understanding. An interrupted download continues where it stopped.
- **The installer cannot be built.** Allow `release-assets.githubusercontent.com`, then run `scripts\build.ps1` again.
- **The Mac app shows an empty window.** Close it and run `bash scripts/start.sh --browser`. Muse works the same in the browser.
- **The app does not start.** Read `~/.muse/desktop.log`, or run `doctor` as above.

More: [ARCHITECTURE.md](ARCHITECTURE.md), [AGENTS.md](AGENTS.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).
