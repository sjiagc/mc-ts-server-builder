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
| `client/` | `installation.client`: the client launcher `.jar`, `.exe` and `.sh`, copied by `create_mc_client.py` (git-ignored) |
| `server/` | Server-side code (TODO: backend service? server-side plugin or mod?) |
| `src/`    | Shared or core source (TODO: confirm what goes here vs. `client/` and `server/`) |
| `doc/user-manual.md` | For the person running the server: one-time setup (EULA, ICA and DPAPI file, Java trust, firewall), building, starting and stopping, accounts, mods, updating, what to tell players, troubleshooting. Update it when a command or setting changes |
| `doc/spec/` | Functional specification of the scripts in `src/`, detailed enough to write them from: `00-overview.md` (purpose, architecture, design decisions), `common.md` (shared conventions, config schemas, who writes which file), and one chapter per script. Update a script's chapter in the same commit as the script |
| `pyproject.toml` | Python version and dependencies, managed with uv |
| `uv.lock` | Exact dependency versions, written by uv; never edit it by hand |
| `.python-version` | The Python version uv uses for `.venv` |
| `src/config.yaml` | Install folders (`installation`), Minecraft and loader versions, EULA acceptance, `server.properties` values, Drasl auth server settings, the modpack (`minecraft.modpack.name` and its `mods`), the client launcher repository and branch (`minecraft.client`), nginx ports and cert validity (`webServer`); never the ICA paths |
| `src/create_servers.py` | Runs `create_mc_server.py`, `create_auth_server.py`, `create_web_server.py` and `setup_mods.py`, then writes `subnet`, `webServer`, `mcServer` and `authServer` into `server-config.yaml` and writes `start-servers.ps1`, `stop-servers.ps1` and `create-shortcuts.ps1`, all next to `<authServer>` (in its parent folder, `server/` by default); ignores the `certs` section |
| `src/installation.py` | Shared paths: `build/`, `server/`, and the `installation` folders from `config.yaml` |
| `src/build_state.py` | Shared by the source builds (`create_auth_server.py`, `create_mc_client.py`, `setup_mods.py`): records what a build tree was built from in a `.build.json` state file next to it, and skips the build when the ref's remote commit (`git ls-remote`) and the other inputs are unchanged and the outputs are still there. Delete the state file to force a rebuild |
| `src/create_mc_server.py` | Builds a NeoForge server in `installation.server` (`server/mc`) from `config.yaml`, with the NeoForge installer kept in `build` (downloaded only if missing or its SHA-256 doesn't match), and downloads authlib-injector into it |
| `src/create_auth_server.py` | Builds the Drasl auth server in `build/drasl` and installs it into `<authServer>/drasl` from `config.yaml` |
| `src/create_web_server.py` | Sets up nginx in `<authServer>/nginx` over TLS on the `webServer` ports: `authPort` (20085) proxies to Drasl, `webPort` (20095) serves `<authServer>/www`; generates `<authServer>/start-auth-server.ps1` and `stop-auth-server.ps1`, and copies `src/intro.template.html` to `<authServer>/intro.template.html` |
| `src/intro.template.html` | Template of `<authServer>/www/intro.html`, the players' guide (certificates, launcher, account, auth server, modpack); `start-auth-server.ps1` fills in its `{{...}}` values on every start |
| `src/setup_mods.py` | Downloads the `minecraft.modpack.mods` from Modrinth (latest release for the Minecraft version) into `build/mods`; builds the mods with `src` in `build/mods-src/<id>`, after their `deps` (Gradle `build` and `publish`, with `mvn_repo=<build/mvn-repo>` in `local.properties`); copies server mods into `<server>/mods`, builds the client modpack, named `minecraft.modpack.name`, in `<authServer>/www/modpack/<version>` (without `admin` mods) and the admin modpack, every client mod, in `<authServer>/www/modpack/<version>-admin`; copies each source mod's `bot` folder (its mc-ts-bot plugin) to `<authServer>/www/bot/<id>`, with the names and recipes it reads from the mod's resources, and `files.json`, with which mc-ts-bot downloads it |
| `src/mod_docs.py` | Used by `setup_mods.py`: writes `<authServer>/www/doc/mods.html`, a section for each mod (Modrinth mods link to Modrinth), and `www/doc/mods/<id>.html` for each source mod, made from its `doc/user-manual/user-manual.md` or else its `README.md` |
| `src/create_mc_client.py` | Clones `minecraft.client.repository` (an HMCL fork) at `minecraft.client.branch` into `build/mc-ts-client`, builds the release `.jar`, `.exe` and `.sh` (version from the latest `vX.Y.Z` tag in the branch's history, e.g. 3.17.3) with Gradle (`makeExecutables`; needs a JDK, the release build uses Java 25), copies them into `<client>` and `<authServer>/www/client`. Not run by `create_servers.py`: run it after `create_servers.py`, which it requires (it stops if `<authServer>/www` or `server/start-servers.ps1` is missing) |
| `build/` | Downloads and build trees: `drasl/`, `mc-ts-client/` and `mods-src/<id>/` (source clones), the nginx zip and NeoForge installers, `mods/` (downloaded mods, reused while their SHA-512 matches the resolved version), `mvn-repo/` (local Maven repository the mods built from source publish to), and the build state files `drasl.build.json`, `mc-ts-client.build.json` and `mods-src/<id>.build.json` (git-ignored) |
| `server/mc/` | Generated Minecraft server, `installation.server` (git-ignored) |
| `server/auth-server/` | `installation.authServer`: `drasl/` (Drasl and its `config.toml`, `state/` holds its database), `nginx/` (with `conf/nginx.conf` and `certs/`), `www/` (web content on port 20095; `modpack/`, `cert/`, `doc/` and `intro.html` are generated), `intro.template.html`, and the two auth scripts (git-ignored) |
| `<authServer>/start-auth-server.ps1` | Generated by `create_web_server.py`, with the `webServer` settings from `config.yaml` written in; reads the CA paths from the `server-config.yaml` given with `-ServerConfig` (`start-servers.ps1` passes its own; the script has no path to it written in), never `config.yaml`. With an IP: issues the TLS cert from the ICA and sets the listen IP and `server_name`; without one: keeps them. On every start: publishes `certs.rca.cert` and `certs.ica.cert` (the certificates only) as `<authServer>/www/cert/root-ca.crt` and `ica.crt`, and writes `<authServer>/www/intro.html` with this IP's URLs. Starts Drasl and nginx, checks both ports (git-ignored) |
| `<authServer>/stop-auth-server.ps1` | Generated by `create_web_server.py`: stops nginx, then Drasl (reverse of the start order) (git-ignored) |
| `server/start-servers.ps1` | Generated by `create_servers.py` next to `<authServer>` (in its parent folder; `server/` by default): finds the Minecraft server and the auth server through `mcServer.path` and `authServer.path` in `server-config.yaml`, finds this machine's IP in the subnet, and if it changed since `lastIp` sets `server-ip`, Drasl's `BaseURL`/`Domain` and calls `start-auth-server.ps1` with it and `-ServerConfig <its server-config.yaml>`; sets authlib-injector in `user_jvm_args.txt` and runs the Minecraft server's `run.bat`. Java must already trust the ICA (e.g. imported into the JDK's `cacerts`) (git-ignored) |
| `server/stop-servers.ps1` | Generated by `create_servers.py` next to `start-servers.ps1`: stops the Minecraft server found through `mcServer.path` (RCON `stop`, so it saves; forced after 60s or without RCON), then runs `stop-auth-server.ps1 -ServerConfig <its server-config.yaml>` in `authServer.path` (git-ignored) |
| `server/server-config.yaml` | Next to `<authServer>` (in its parent folder; `server/` by default). `subnet`, `webServer.authPort`, `mcServer.path` and `authServer.path` (written by `create_servers.py`, keeping an existing `subnet`, `mcServer.path` and `authServer.path`; `mcServer.path` defaults to `installation.server`, relative to this folder, and `authServer.path` to `./auth-server`, the name of `installation.authServer`) and the `certs` section: `rca.cert` (the root CA certificate) and `ica.key`, `ica.keyPasswordDpapiFile` and `ica.cert` (added as nulls by `create_web_server.py` if missing, or moved there from an old top-level `ica` section; set them by hand, no script overwrites them) for `start-servers.ps1`, `stop-servers.ps1` and `start-auth-server.ps1` (git-ignored) |
| `server/create-shortcuts.ps1` | Generated by `create_servers.py` next to the two scripts (not run by it): creates the Windows shortcuts `start-servers.lnk` and `stop-servers.lnk` next to itself, which run the scripts with `powershell.exe -ExecutionPolicy Bypass -File` through `cmd /s /c "... || pause"`, so the window stays open if one fails. The shortcuts hold absolute paths: run it again after moving the folder (git-ignored, like the shortcuts) |
| `server/lastIp` | Next to `start-servers.ps1`: the IP of the last successful `start-servers.ps1` run (git-ignored) |

Keep code in the folder that matches its role. Put logic that both `client/` and `server/` use in `src/`; don't copy it into each.

## Tech stack

- Language: Python 3.15 (standard GIL build, not the free-threaded `cp315t` build)
- Environment: uv, in `.venv` at the repo root (git-ignored)
- Dependencies: listed in `pyproject.toml`, with exact versions in `uv.lock`. Add every new package with
  `uv add "<package>>=<version>"`, and commit both files.
- Versions: Minecraft, loader and Drasl versions, and the client launcher branch, are set in `src/config.yaml`.
  It is the single source of truth. Read versions from it; never hardcode them in code or scripts.
  When you change a version, change it there.

Run scripts with `uv run <script>` from the repo root: it creates or updates `.venv` first if needed.
From another folder, use `uv run --project <repo> <repo>/src/<script>`.

## Commands

> TODO: Fill in the remaining commands once they exist.

```powershell
# create or update .venv: Python and the dependencies (`uv run` also does this)
uv sync

# build
# run tests
# lint / format
# build everything: Minecraft server, Drasl, nginx, start-servers.ps1 (safe to re-run)
uv run src/create_servers.py

# start the auth server and then the Minecraft server, on this machine's IP in the subnet
powershell -ExecutionPolicy Bypass -File server\start-servers.ps1

# stop the Minecraft server, then the auth server
powershell -ExecutionPolicy Bypass -File server\stop-servers.ps1

# create the start-servers.lnk and stop-servers.lnk shortcuts in server/ (again after moving the folder)
powershell -ExecutionPolicy Bypass -File server\create-shortcuts.ps1

# create or update only the Minecraft server in server/mc (safe to re-run)
uv run src/create_mc_server.py

# build the Drasl auth server into server/auth-server/drasl (needs git, go, npm, node, gcc on PATH)
uv run src/create_auth_server.py

# set up nginx in server/auth-server/nginx and generate the auth scripts in server/auth-server
# (re-run after changing the webServer section of config.yaml; set the certs paths in server/server-config.yaml)
uv run src/create_web_server.py

# issue the TLS cert, start Drasl + nginx on the given IP, and check ports 20085 and 20095
# (start-servers.ps1 runs this with its own server-config.yaml; the auth scripts don't know where it is)
powershell -ExecutionPolicy Bypass -File server\auth-server\start-auth-server.ps1 -ServerConfig server\server-config.yaml <IP>

# stop nginx, then Drasl
powershell -ExecutionPolicy Bypass -File server\auth-server\stop-auth-server.ps1

# download (or build from source) the configured mods; install server mods and build the client modpack (safe to re-run)
uv run src/setup_mods.py

# build the client launcher; copy its .jar, .exe and .sh into client/ and server/auth-server/www/client (safe to re-run)
uv run src/create_mc_client.py

# run locally
```

## Development environment

- Primary OS is Windows. Use cross-platform path handling (no hardcoded `\` or `/`
  separators), and make scripts work in both PowerShell and POSIX shells where practical.
- Every script must work when called from any folder; never depend on the current directory.
  Scripts in `src/` resolve relative paths (including those in `config.yaml`) against the repo root.
  Scripts in `server/` resolve relative paths against their own folder (`$PSScriptRoot`), including
  the `certs` paths in `server-config.yaml`, which `<authServer>/start-auth-server.ps1` reads, and
  `mcServer.path` and `authServer.path`, which `start-servers.ps1` and `stop-servers.ps1` read.
  Drasl's own `DataDirectory`/`StateDirectory` are the exception: Drasl reads them relative to its folder.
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
- Never commit private keys or passwords: the ICA key and its DPAPI-encrypted password file stay
  outside the repo (only the git-ignored server/server-config.yaml holds their paths), and server keys
  stay in git-ignored folders. Never put the ICA paths in config.yaml or hardcode them in a script.
- Never commit secrets: RCON passwords, API tokens, `server.properties` values that hold credentials, or `.env` files.
- When you download jars or other artifacts, use official sources and check their checksums when the source publishes them.
- If a requirement is unclear, ask. Don't guess.

## Notes

> TODO: Add architecture decisions, known gotchas, and links to relevant docs here as the project grows.
