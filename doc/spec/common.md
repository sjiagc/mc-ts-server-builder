# Common specification

This specification covers what every script in `src/` shares:
- the runtime;
- the `installation.py` module;
- the conventions every script follows;
- the two configuration files;
- which script owns which file.

Each script's own specification is in this folder, and assumes everything here.

## 1. Runtime

| Item | Requirement |
|---|---|
| Interpreter | CPython 3.15, standard GIL build, in the conda env `mc` (`D:\develop\py-envs\mc\python.exe`) |
| Python packages | `pyyaml>=6.0`, the only third-party package. It is listed with a version spec in `src/requirements.txt`; every new package goes there too |
| OS | Windows (primary). Paths are built with `pathlib`, never with hardcoded `\` or `/`. Generated scripts are Windows PowerShell 5.1 (`powershell.exe`, not `pwsh`) |
| Network | HTTPS downloads use Python's `urllib.request`. It works behind the corporate TLS inspection on the target machine; Git Bash `curl` does not |

## 2. `src/installation.py`

This module holds the repository layout. Every script imports its paths from here.

### 2.1 Constants

| Name | Value |
|---|---|
| `SRC_DIR` | the folder of `installation.py`, resolved (`Path(__file__).resolve().parent`) |
| `ROOT_DIR` | `SRC_DIR.parent`: the repository root |
| `CONFIG_PATH` | `SRC_DIR / "config.yaml"` |
| `BUILD_DIR` | `ROOT_DIR / "build"` |
| `SERVERS_DIR` | `ROOT_DIR / "server"` |
| `DEFAULTS` | `{"client": "client", "server": "server/mc", "authServer": "server/auth-server"}` |

### 2.2 `installation_dirs(config: dict) -> dict[str, Path]`

It returns the three install folders, keyed `client`, `server` and `authServer`, as absolute
paths:

1. **Read:** it reads `config["installation"]`. A missing or `null` section counts as `{}`.
2. **Default:** for each key in `DEFAULTS`, it takes the configured value, or the default if
   that value is missing or empty.
3. **Expand:** it expands `~` (`os.path.expanduser`) and environment variables
   (`os.path.expandvars`).
4. **Resolve:** it keeps an absolute path as it is, and resolves a relative one against
   `ROOT_DIR` (`(ROOT_DIR / path).resolve()`).

### 2.3 `windows_relative(target: Path, base: Path) -> str`

It returns `target` relative to `base`, with backslashes (`os.path.relpath`, then `/`→`\`), for
writing into generated PowerShell scripts. If there is no relative path (the two are on
different drives, where `relpath` raises `ValueError`), it returns `str(target.resolve())`.
Scripts join the result to their own folder, so the installation folders can be moved together
without regenerating the scripts.

## 3. Conventions for every script

### 3.1 Structure

- **Module docstring:** lists the script's numbered steps, the folders it uses (written as
  `<server>`, `<authServer>` and `<client>` for the `installation` folders), its re-run behaviour,
  and a `Usage:` line.
- **Imports:** `from __future__ import annotations`, then the standard library, then `yaml`, then
  `installation`.
- **`class BuildError(Exception)`:** a problem the user must fix. `main()` catches it and logs
  `ERROR: <message>` without a traceback. Any other exception is a bug and is allowed to show a
  traceback.
- **`def log(message)`:** prints `[<script name without .py>] <message>`, with
  `flush=True`.
- **`def main() -> int`:** returns 0 on success and 1 on a `BuildError`. The script ends with
  `if __name__ == "__main__": sys.exit(main())`.
- **Arguments:** no script takes any. All input comes from the configuration files.

### 3.2 Running external commands

Scripts that run tools use a helper with this contract:

```
run(command: list[str], cwd: Path, what: str, env: dict | None = None) -> str
```

1. **Log:** it logs `<what>: <command joined by spaces>`.
2. **Run:** it uses `subprocess.run`, with `stdin=DEVNULL`, stdout and stderr merged into one
   pipe, `text=True`, `encoding="utf-8"` and `errors="replace"`.
3. **Echo:** it prints the captured output, adding a newline if the output has none at the end.
4. **Fail:** on a non-zero exit code, it raises `BuildError("<what> failed (exit code <n>)")`.
5. **Return:** otherwise it returns the output.

A tool's location is found with `shutil.which`. If it isn't on PATH:
`BuildError("<name> was not found on PATH")`.

### 3.3 Paths and the working directory

- **Python scripts never depend on the current directory.** Relative paths, including those in
  `config.yaml`, resolve against `ROOT_DIR`. Every subprocess gets an explicit `cwd`.
- **Generated PowerShell scripts resolve relative paths against their own folder,**
  `$PSScriptRoot`, including paths read from `server/server-config.yaml`. Paths that a
  generating script writes into them are relative to the generated script's folder, made with
  `windows_relative`, and turned back into full paths at run time with
  `[System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '<relative>'))`.
- **Exception:** Drasl's own `DataDirectory` and `StateDirectory` are relative to the folder
  Drasl is started in, `<authServer>/drasl`. Drasl reads them, not these scripts.

### 3.4 Re-running

Every script is safe to run again:
- It skips work that is done (a download that is already there and verifies, an install that is
  present).
- It updates generated files.
- It never deletes user data: the world, Drasl's `state/`, an existing `server-config.yaml`
  section, or jars it didn't install.

A generated file starts with `# Generated by src/<script>.py. Changes here are overwritten.`

### 3.5 Downloads

- **Sources:** only official sources: piston-meta.mojang.com, maven.neoforged.net, nginx.org,
  the Modrinth API and CDN, authlib-injector.yushi.moe, and the configured git repositories.
- **Checksums:** when the source publishes one (authlib-injector's SHA-256, Modrinth's
  SHA-512), the file is checked against it. A file that doesn't match is deleted, and the script
  stops with an error.
- **Partial files:** a download is written to `<name>.part` and renamed when it is complete.
- **User-Agent:** HTTP requests to Modrinth send `User-Agent: mc-server-builder`.

### 3.6 Security rules

- **The ICA:** its key, its DPAPI password file and its certificate paths are only in
  `server/server-config.yaml`. That file is git-ignored and written by the user. They are never
  in `config.yaml`, never written into a generated script, and never logged.
- **Secrets in general:** no script commits or prints private keys or passwords.
  `server.properties` values that are credentials, such as `rcon.password`, are written only into
  `server.properties`.
- **The EULA:** it is accepted only when `minecraft.eula` is `true`. Only the user sets that
  value.

## 4. `src/config.yaml` schema

This is the single source of truth for versions, ports, folders and mods. It is read with
`yaml.safe_load`; an empty file counts as `{}`. Version-like values may be written unquoted;
scripts convert them with `str()`, because YAML reads `26.3` as a number.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `installation.client` | path | `client` | client launcher folder |
| `installation.server` | path | `server/mc` | Minecraft server folder |
| `installation.authServer` | path | `server/auth-server` | Drasl, nginx, `www`, the auth-server scripts |
| `minecraft.version` | string | required | Minecraft version; must be a release in Mojang's version manifest |
| `minecraft.eula` | bool | `false` | `true` means the user accepts the Minecraft EULA |
| `minecraft.server.properties` | map | `{}` | `server.properties` key → value. Real key names (e.g. `server-port`); booleans are written `true`/`false` |
| `loader.type` | string | required | only `neoforge` is supported |
| `loader.version` | string or null | `null` | NeoForge version; `null` = latest stable for `minecraft.version` |
| `auth_server.repository` | URL | required | Drasl git repository |
| `auth_server.version` | string or null | `null` | release tag; `null` = highest `vX.Y.Z` tag |
| `auth_server.config` | map | `{}` | top-level keys written into Drasl's `config.toml` |
| `client.repository` | URL | required | client launcher (HMCL fork) git repository |
| `client.branch` | string | required | branch to build |
| `webServer.authPort` | int | `20085` | nginx TLS port in front of Drasl |
| `webServer.webPort` | int | `20095` | nginx TLS port serving `<authServer>/www` |
| `webServer.certValidityYears` | int | `5` | server certificate validity, capped at the ICA's expiry |
| `mods` | list | `[]` | mods; the entry schema is in [setup_mods.md](setup_mods.md) |

## 5. `server/server-config.yaml` schema

This file holds settings for this machine. It is git-ignored, and both the user and scripts
write it.

```yaml
# <header comment lines>
subnet: 192.168.1.0/24        # comment
webServer:
  authPort: 20085             # comment
ica:                          # comment
  key: <path or null>
  keyPasswordDpapiFile: <path or null>
  cert: <path or null>
```

### 5.1 Format rules

The PowerShell readers parse a restricted subset of YAML, and the Python writers must keep the
file within it:

- **Shape:** two levels at most. A top-level `key: value`, or `key:` followed by indented
  `key: value` lines.
- **Comments:** lines that are blank or start with `#` are skipped. After a plain value, `#`
  starts a comment.
- **Values:** plain, single-quoted (`''` stands for a `'`), or double-quoted (no escapes). A
  plain `null` or `~` means not set.
- **Paths:** relative paths resolve against the folder of the script that reads them.

### 5.2 Ownership

The file is split into blocks. A block starts at an unindented `key:` line, and the lines before
the first block are the header. Each writer replaces only its own blocks, and copies every other
block, comments and quoting included, exactly as it is.

| Block | Written by | Rule |
|---|---|---|
| header | `create_servers.py` | rewritten |
| `subnet` | `create_servers.py` | an existing value is kept; otherwise `192.168.1.0/24` |
| `webServer` | `create_servers.py` | `authPort` from `config.yaml` |
| `ica` | `create_web_server.py` (if missing), then the user | added with `null` values only if there is no `ica` block; never changed after that |

## 6. Who writes what

| Path | Written by | Notes |
|---|---|---|
| `build/drasl/` | `create_auth_server.py` | git clone |
| `build/nginx-<v>.zip` | `create_web_server.py` | download |
| `build/mods/` | `setup_mods.py` | downloaded Modrinth jars |
| `build/mods-src/<id>/` | `setup_mods.py` | git clones of source mods |
| `build/mvn-repo/` | the source mods' `gradlew publish` | local Maven repository |
| `build/mc-ts-client/` | `create_mc_client.py` | git clone |
| `<server>/` | `create_mc_server.py` | NeoForge server, `server.properties`, `eula.txt`, `authlib-injector.jar` |
| `<server>/server.properties` (`server-ip`) | `start-servers.ps1` | at run time |
| `<server>/user_jvm_args.txt` (marker block) | `start-servers.ps1` | at run time |
| `<server>/mods/` | `setup_mods.py` | only the jars in its manifest |
| `<authServer>/drasl/` | `create_auth_server.py` | `config.toml` keys; `state/` belongs to Drasl |
| `<authServer>/drasl/config.toml` (`BaseURL`, `Domain`) | `start-servers.ps1` | at run time |
| `<authServer>/nginx/` | `create_web_server.py` | `conf/nginx.conf` |
| `<authServer>/nginx/certs/` | `start-auth-server.ps1` | at run time |
| `<authServer>/nginx/conf/nginx.conf` (listen IP) | `start-auth-server.ps1` | at run time |
| `<authServer>/www/modpack/` | `setup_mods.py` | rebuilt every run |
| `<authServer>/www/client/` | `create_mc_client.py` | only the files in its list |
| `<authServer>/start-auth-server.ps1`, `stop-auth-server.ps1` | `create_web_server.py` | generated |
| `<client>/` | `create_mc_client.py` | only the files in its list |
| `server/start-servers.ps1`, `stop-servers.ps1` | `create_servers.py` | generated |
| `server/server-config.yaml` | see §5.2 | |
| `server/lastIp` | `start-servers.ps1` | at run time |

Everything in this table is git-ignored except `src/`. The `.gitignore` covers `build/`,
`server/mc/`, `server/auth-server/`, `server/lastIp`, `server/server-config.yaml`, the two
`server/*-servers.ps1` scripts, `*.jar`, `client/*.exe`, `client/*.sh` and
`client/.mc-server-builder-client.json`.
