# Muse

Follow [AGENTS.md](AGENTS.md): it has the commands, the rules that must not be broken, and where new code goes. [ARCHITECTURE.md](ARCHITECTURE.md) explains the design and the reasons behind it.

- On Windows, use `.venv/Scripts/python.exe`, not `python`.
- The server must be restarted after Python changes. Interface changes only need `npm --prefix frontend run build`.
- Do not start research jobs, sync, or open the real library to test something. Use temporary `MUSE_HOME` and `MUSE_LIBRARY` folders.
- To use the library for design work, read [SKILL.md](SKILL.md) and use the `muse` MCP tools.
