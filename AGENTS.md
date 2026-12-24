# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, Copilot, etc.) working in this repository.

## Project overview

**mc-server-builder**: a tool for building and setting up Minecraft servers.

> TODO: Describe what the tool does in one or two sentences, for example: generates server
> configs, downloads server jars (Vanilla/Paper/Fabric/Forge), manages mods and plugins,
> or runs and monitors servers.

## Repository layout

| Path      | Purpose |
|-----------|---------|
| `client/` | Client-side code (TODO: UI? CLI? Minecraft client-side mod?) |
| `server/` | Server-side code (TODO: backend service? server-side plugin or mod?) |
| `src/`    | Shared or core source (TODO: confirm what goes here vs. `client/` and `server/`) |
| `src/requirements.txt` | Python dependencies |
| `src/config.yaml` | Minecraft, loader and tool versions; EULA acceptance; `server.properties` values |
| `src/create_server.py` | Builds a NeoForge server in `server/mc` from `config.yaml` |
| `src/create_auth_server.py` | Builds the Drasl auth server into `server/mc-auth-server` from `config.yaml` |
| `server/mc/` | Generated server (git-ignored) |
| `server/build/drasl/` | Drasl source clone used for the build (git-ignored) |
| `server/mc-auth-server/` | Built Drasl auth server and its `config.toml` (git-ignored) |

Keep code in the folder that matches its role. Put logic that both `client/` and `server/` use in `src/`; don't copy it into each.

## Tech stack

- Language: Python 3.15 (standard GIL build, not the free-threaded `cp315t` build)
- Environment: conda env `mc` at `D:\develop\py-envs\mc`
- Dependencies: pip, listed in `src/requirements.txt`. Add every new package there with a version spec.
- Versions: Minecraft, loader and other tool versions are set in `src/config.yaml`.
  It is the single source of truth. Read versions from it; never hardcode them in code or scripts.
  When you change a version, change it there.

conda is not on PATH. Use it via `C:\tshen\tools\programming\anaconda3\Scripts\conda.exe`,
or call the env's interpreter directly: `D:\develop\py-envs\mc\python.exe`.

## Commands

> TODO: Fill in the remaining commands once they exist.

```powershell
# activate the env (PowerShell)
& C:\tshen\tools\programming\anaconda3\shell\condabin\conda-hook.ps1
conda activate D:\develop\py-envs\mc

# install dependencies
D:\develop\py-envs\mc\python.exe -m pip install -r src/requirements.txt

# build
# run tests
# lint / format
# create or update the server in server/mc (safe to re-run)
D:\develop\py-envs\mc\python.exe src/create_server.py

# build the Drasl auth server into server/mc-auth-server (needs git, go, npm, node, gcc on PATH)
D:\develop\py-envs\mc\python.exe src/create_auth_server.py

# run locally
```

## Development environment

- Primary OS is Windows. Use cross-platform path handling (no hardcoded `\` or `/`
  separators), and make scripts work in both PowerShell and POSIX shells where practical.
- Don't commit generated server files: world data, `logs/`, downloaded jars, `eula.txt`
  acceptance, or the build output.

## Conventions for agents

- Read the existing code in the folder you're changing before adding new code, and follow its style.
- Keep changes small and focused. Don't reformat or restructure code you weren't asked to touch.
- Add or update tests when you change behavior, and run them before calling the work done.
- Never accept the Minecraft EULA on the user's behalf. Accept it only through `minecraft.eula: true` in
  `src/config.yaml`, which the user sets; never change that value yourself.
- Use the real `server.properties` key names (e.g. `server-port`, not `server.port`); check them against
  the target Minecraft version, since keys get removed or renamed between versions.
- Never commit secrets: RCON passwords, API tokens, `server.properties` values that hold credentials, or `.env` files.
- When you download jars or other artifacts, use official sources and check their checksums when the source publishes them.
- If a requirement is unclear, ask. Don't guess.

## Notes

> TODO: Add architecture decisions, known gotchas, and links to relevant docs here as the project grows.
