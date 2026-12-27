# create_servers.py

Functional specification for `src/create_servers.py` and the two PowerShell scripts it generates,
`start-servers.ps1` and `stop-servers.ps1`. Shared conventions are in
[common.md](common.md); this document is complete on its own for this script.

`start-servers.ps1`, `stop-servers.ps1`, `server-config.yaml` and `lastIp` are in the *servers
folder*: the parent folder of `installation.authServer` (`servers_dir(dirs)`), so they sit next to
the auth server folder. With the default `installation.authServer` (`server/auth-server`) that is
`server/`. Below, `<servers>` stands for that folder.

## 1. Purpose

`create_servers.py` is the top-level build script. In one run it:

1. Runs the other build scripts in a fixed order (Minecraft server, Drasl auth server, nginx web
   server, mods), stopping at the first failure. It does not build the client launcher:
   `create_mc_client.py` runs on its own, after this script.
2. Writes the `subnet`, `webServer`, `mcServer` and `authServer` sections of
   `<servers>/server-config.yaml`, keeping an existing `subnet`, `mcServer.path` and
   `authServer.path` value and copying every other section (such as `certs`) unchanged.
   `mcServer.path` is the Minecraft server's folder and `authServer.path` the auth server's, which
   both generated scripts read at run time.
3. Generates `<servers>/start-servers.ps1`, which finds this machine's IP in the subnet, points the
   Minecraft server, Drasl and nginx at it, starts the auth server and then runs the Minecraft
   server (found through `mcServer.path`; the auth server through `authServer.path`) in the foreground.
4. Generates `<servers>/stop-servers.ps1`, which stops the Minecraft server (over RCON, so it saves)
   and then the auth server.
5. Generates `<servers>/create-shortcuts.ps1`, which creates the Windows shortcuts
   `start-servers.lnk` and `stop-servers.lnk` next to itself, to run those two scripts. It does not
   run it.

It does not start or stop anything itself.

## 2. Invocation

```powershell
D:\develop\py-envs\mc\python.exe src/create_servers.py
```

- No command-line arguments, no options. Any arguments are ignored.
- Can be run from any working directory: all paths are derived from the script's own location.
- Run as a script (`if __name__ == "__main__": sys.exit(main())`). The script's folder (`src/`) is
  on `sys.path` because Python puts the running script's folder there, which is how it imports
  `installation` and `create_web_server`.
- Exit code: `0` on success, `1` on a handled error (`BuildError`). An unhandled exception (see
  §9) exits with Python's default traceback exit code `1`.

## 3. Dependencies

Python runtime: Python 3.15 (standard GIL build), conda env `mc` at `D:\develop\py-envs\mc`.

| Dependency | Used for |
|---|---|
| `ipaddress` (stdlib) | Validating and normalising `subnet` |
| `subprocess`, `sys` (stdlib) | Running the step scripts with the same interpreter |
| `pathlib.Path` (stdlib) | Paths |
| `yaml` (PyYAML, listed in `src/requirements.txt`) | `yaml.safe_load` of the existing `<servers>/server-config.yaml` |
| `installation` (`src/installation.py`) | `ROOT_DIR` (repo root, parent of `src/`), `SRC_DIR` (`src/`), `installation_dirs(config)` (absolute `server` and `authServer` install folders, defaults `server/mc` and `server/auth-server`, relative values resolved against the repo root, `~` and environment variables expanded), `servers_dir(dirs)` (`dirs["authServer"].parent`: the servers folder), `windows_relative(target, base)` (`os.path.relpath` with `/` replaced by `\`; if there is no relative path, e.g. different drives, the absolute resolved path) |
| `create_web_server` (`src/create_web_server.py`) | `load_config()` (reads `src/config.yaml` as UTF-8 with `yaml.safe_load`, `{}` if empty), `web_server_settings(config)` (the `webServer` section with defaults and validation, see §4.1), `split_server_config(text)` (splits `server-config.yaml` into blocks, see §6 step 2), `SERVER_CONFIG_HEADER` (the header comment, see §6 step 2). Importing the module has no side effects. |
| Step scripts in `src/` | `create_mc_server.py`, `create_auth_server.py`, `create_web_server.py`, `setup_mods.py` (run as child processes, §6 step 1) |

Generated scripts need, at run time: Windows PowerShell 5.1 (`powershell.exe`), the `NetTCPIP`
module (`Get-NetIPAddress`), CIM (`Get-CimInstance Win32_Process`), `cmd.exe` (`$env:ComSpec`),
and the files produced by the step scripts (listed in §7.1 and §7.2).

## 4. Inputs

### 4.1 Configuration (src/config.yaml)

Only these keys are read by `create_servers.py` itself (the step scripts read the rest of the file
on their own).

| Key | Type | Required / default | Meaning | Validation |
|---|---|---|---|---|
| `installation.server` | string (path) | optional, default `server/mc` | Minecraft server folder; the value written as `mcServer.path` into a `server-config.yaml` that has none (it is not written into the scripts) | None beyond `installation_dirs` (a falsy value means the default) |
| `installation.authServer` | string (path) | optional, default `server/auth-server` | Auth server folder (`drasl/`, `nginx/`, `start-auth-server.ps1`, `stop-auth-server.ps1`); its parent folder is the servers folder, and `./<its folder name>` is written as `authServer.path` into a `server-config.yaml` that has none (it is not written into the scripts) | As above |
| `webServer.authPort` | int | optional, default `20085` | HTTPS port of the nginx reverse proxy to Drasl; copied into `server-config.yaml` | Must be an `int` (not `bool`), `>= 1`, `<= 65535`, and differ from `webPort` |
| `webServer.webPort` | int | optional, default `20095` | Not used here, but validated by `web_server_settings` | `int` (not `bool`), `>= 1`, `<= 65535`, differs from `authPort` |
| `webServer.certValidityYears` | int | optional, default `5` | Not used here, but validated by `web_server_settings` | `int` (not `bool`), `>= 1` |

A missing or `null` `webServer` section or key takes the default. No `certs` or `ica` section is
ever read from `config.yaml` (CA paths must never be there).

### 4.2 Files read

| File | When | How |
|---|---|---|
| `src/config.yaml` | Before step 1 (`configure(load_config())`, for `installation`), step 2 (`load_config()` again, for `webServer`) | UTF-8, `yaml.safe_load` |
| `<servers>/server-config.yaml` | Step 2, if it exists | `read_text(encoding="utf-8")`; parsed with `yaml.safe_load` only to get `subnet`, `mcServer.path` and `authServer.path`; also split into blocks as text |
| `<servers>/start-server.ps1` | Step 3 | Only checked for existence (old name, deleted if present) |

### 4.3 Environment

- `sys.executable`: the interpreter that runs `create_servers.py` is used for every step script.
- `~` and environment variables in `installation` paths are expanded by `installation_dirs`.
- No other environment variables are read. The step scripts have their own requirements (for
  example `create_auth_server.py` needs git, go, npm, node and gcc on `PATH`; `create_web_server.py`
  must run on Windows).

## 5. Outputs

| File | Written by | Encoding / line endings |
|---|---|---|
| Everything the four step scripts produce | the step scripts | — |
| `<servers>/server-config.yaml` | step 2 | UTF-8 without BOM; `Path.write_text` in text mode, so `\n` becomes the OS line separator (CRLF on Windows) |
| `<servers>/start-servers.ps1` | step 3 | UTF-8 **with** BOM (`utf-8-sig`), CRLF (`newline="\r\n"`) |
| `<servers>/stop-servers.ps1` | step 4 | UTF-8 with BOM, CRLF |
| `<servers>/start-server.ps1` | step 3 | Deleted if it exists (the script's former name) |
| `<servers>/create-shortcuts.ps1` | step 5 | UTF-8 with BOM, CRLF |

Console output: every line from this script is prefixed `[create_servers] ` and flushed
immediately. The step scripts' stdout/stderr go straight to the console (not captured).

Files the generated scripts write at run time are listed in §7.

## 6. Behaviour

Constants:

```text
STEPS            = create_mc_server.py, create_auth_server.py, create_web_server.py,
                   setup_mods.py   (this order)
DEFAULT_SUBNET   = 192.168.1.0/24
```

Paths: module globals, initialised to `Path()` and set by `configure(config)` from
`dirs = installation_dirs(config)`:

```text
MC_DIR           = dirs["server"]          (the default for mcServer.path)
AUTH_DIR         = dirs["authServer"]
SERVER_DIR       = servers_dir(dirs)       (AUTH_DIR's parent, the servers folder; default <root>/server)
SERVER_CONFIG    = SERVER_DIR/server-config.yaml
START_SCRIPT     = SERVER_DIR/start-servers.ps1
OLD_START_SCRIPT = SERVER_DIR/start-server.ps1
STOP_SCRIPT      = SERVER_DIR/stop-servers.ps1
SHORTCUTS_SCRIPT = SERVER_DIR/create-shortcuts.ps1
```

`main()` runs, inside one `try`, `configure(load_config())` first, then steps 1–4 in order; a
`BuildError` from any of them logs `ERROR: <message>` and returns `1`. On success it logs the
final lines (step 5) and returns `0`. Because `configure` runs before step 1, the paths come from
`installation` as it is when the run starts.

**Step 1 — run the build scripts.** For each name in `STEPS`, in order:

1. Log `=== <name>`.
2. Run `[sys.executable, str(SRC_DIR / name)]` with `cwd=ROOT_DIR` (the repo root), inheriting
   stdin/stdout/stderr and the environment, with no timeout.
3. If the return code is not 0, raise `BuildError("<name> failed (exit code <code>)")`. Later steps
   and steps 2–4 do not run, so `server-config.yaml` and the `.ps1` files keep their previous
   contents.

A missing step script makes Python exit with code 2, which is reported the same way.

**Step 2 — write `<servers>/server-config.yaml`.** Log `=== create_servers.py` first (from `main`).

1. Read the file as UTF-8 if it exists, else use `""`. `existing` = `yaml.safe_load(text)`
   (`None` → `{}`) if the text is not blank, else `{}`.
2. Subnet: `str(existing.get("subnet") or DEFAULT_SUBNET)`; a missing, `null`, empty or otherwise
   falsy value becomes the default. An existing value is therefore kept across re-runs.

   Server paths, each with `_kept_path(existing, section, default)`: if `existing.get(section)`
   is a mapping, `kept` = its `.get("path")`, else `None`; the result is `str(kept)` and
   ` (kept)` if `kept` is truthy, otherwise `default` and `""`. So a missing section, a section
   that is not a mapping, and a missing, `null` or empty `path` all take the default, and an
   existing value is kept across re-runs as it is (not checked, not normalised), even if the
   `installation` folder has changed since.
   - `mc_path`: section `mcServer`, default `windows_relative(MC_DIR, SERVER_DIR)` (relative to
     the servers folder, backslash separators; absolute if on another drive; `mc` with the
     defaults).
   - `auth_path`: section `authServer`, default `./<AUTH_DIR.name>` (`./auth-server` with the
     defaults). The servers folder is always `AUTH_DIR`'s parent, so this is the auth server.

   `_quote(path)` = `'` + `path` with every `'` doubled + `'`: a YAML single-quoted scalar, in
   which backslashes stay as they are.
3. Validate with `ipaddress.ip_network(subnet, strict=False)`. On `ValueError` raise
   `BuildError("subnet '<subnet>' in <SERVER_CONFIG> is not a subnet like 192.168.1.0/24")` (the
   subnet is shown with Python `repr`, i.e. in quotes). `strict=False` normalises host bits, so
   `192.168.1.17/24` is written as `192.168.1.0/24`; a bare address becomes a `/32` (or `/128`) network.
   IPv4 and IPv6 are both accepted.
4. `auth_port = web_server_settings(load_config())["authPort"]` (validated as in §4.1).
5. Split the existing text with `split_server_config(text)`:
   - Iterate lines keeping their line endings. A line that matches (anchored at its start)
     `([^\s#:'"][^:]*):` begins a new block whose key is group 1 stripped. That is: an unindented
     line that does not start with `#`, `:`, `'` or `"`, followed by a colon.
   - Every other line (indented lines, comments, blank lines) belongs to the current block. Lines
     before the first key line form a block with key `None` (the header comments).
   - Blocks are returned in file order, each with its exact original text.
6. `others` = concatenation, in original order, of every block whose key is not `None`, `subnet`,
   `webServer`, `mcServer` or `authServer`. So the old header is dropped (replaced), the old `subnet`,
   `webServer`, `mcServer` and `authServer` blocks
   (including any comments or blank lines that follow them up to the next top-level key) are
   dropped, and every other section, such as `certs`, is copied byte-for-byte, including comments
   and quoting. Duplicated top-level keys are all copied or all dropped by the same rule.
7. Write the file as `SERVER_CONFIG_HEADER + subnet line + webServer lines + mcServer lines + authServer lines + others`:

   ```text
   # Settings for start-servers.ps1 and stop-servers.ps1 (in this folder) and
   # <authServer>/start-auth-server.ps1. create_servers.py writes subnet, mcServer.path and
   # authServer.path (keeping existing values) and webServer; create_web_server.py adds the
   # certs section with null values if it is missing. Set the certs paths here: no script
   # overwrites them, and they are not in src/config.yaml.
   subnet: <network>              # this machine's IP is looked up in this subnet
   webServer:
     authPort: <authPort>             # authlib-injector uses https://<IP>:<authPort>/authlib-injector
   mcServer:
     path: <_quote(mc_path)>  # the Minecraft server's folder; relative paths are relative to this folder
   authServer:
     path: <_quote(auth_path)>  # the auth server's folder; relative paths are relative to this folder
   <others>
   ```

   Exact spacing: `subnet: {network}` is followed by 14 spaces before `#`; `  authPort: {port}`
   (two-space indent) is followed by 13 spaces before `#`; each `  path: {quoted}` (two-space
   indent) is followed by 2 spaces before `#`. `<network>` is `str()` of the `ip_network` object
   (e.g. `192.168.1.0/24`). With the defaults the path lines are `  path: 'mc'  # ...` and `  path: './auth-server'  # ...`. The format is
   deliberately simple (`key: value` nested by indentation, unquoted except `path`, which is single-quoted so
   any path reads back unchanged) because the PowerShell scripts parse it without a YAML library
   (§7). The servers folder is expected to exist (with the defaults `server/`, which is in the
   repo; `create_web_server.py` creates `<authServer>` inside it).
8. Log `Wrote subnet (<network>), webServer.authPort (<port>), mcServer.path (<mc_path>) and authServer.path (<auth_path>) to <SERVER_CONFIG>`,
   where each path is followed by ` (kept)` when it was an existing value, e.g.
   `..., mcServer.path (mc (kept)) and authServer.path (./auth-server (kept)) to ...`.

**Step 3 — write `<servers>/start-servers.ps1`.**

1. Fill the template (`_fill`), one placeholder: every `@@SERVER_CONFIG_FUNCTIONS@@` →
   `SERVER_CONFIG_FUNCTIONS` with leading and trailing newlines stripped: the PowerShell functions
   `Read-ServerConfig` and `Get-ConfigDir` (§7), shared by both templates.

   No folder is written into either script: both read `mcServer.path` and `authServer.path` from
   `server-config.yaml` at run time, so they can be changed there without re-running this script.
2. Write the filled template (§7.1) as UTF-8 with BOM and CRLF line endings. The BOM is required:
   Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
3. Log `Wrote <START_SCRIPT>`.
4. If `<servers>/start-server.ps1` exists, delete it and log
   `Removed <OLD_START_SCRIPT> (renamed to start-servers.ps1)`.

**Step 4 — write `<servers>/stop-servers.ps1`.** Fill the stop template with `_fill` (same
placeholders), write it as UTF-8 with BOM and CRLF, log `Wrote <STOP_SCRIPT>`.

**Step 5 — write `<servers>/create-shortcuts.ps1`.** Write `SHORTCUTS_SCRIPT_TEMPLATE` (§7.3) as
it is (it has no placeholders) as UTF-8 with BOM and CRLF, and log `Wrote <SHORTCUTS_SCRIPT>`.
The script is not run.

**Step 6 — finish.** Log:

```text
Done. Start everything with: powershell -ExecutionPolicy Bypass -File <absolute START_SCRIPT>
      Stop everything with:  powershell -ExecutionPolicy Bypass -File <absolute STOP_SCRIPT>
      Create their shortcuts with: powershell -ExecutionPolicy Bypass -File <absolute SHORTCUTS_SCRIPT>
      Build the client launcher with: <sys.executable> <absolute src/create_mc_client.py>
```

## 7. Generated files

Both scripts start with the line `# Generated by src/create_servers.py. Changes here are overwritten.`,
then a comment-based help block (`<# .SYNOPSIS ... .DESCRIPTION ... .EXAMPLE ... #>`) describing the
steps below, then `[CmdletBinding()] param()` (no parameters), `Set-StrictMode -Version Latest` and
`$ErrorActionPreference = 'Stop'`. `$ServerDir = $PSScriptRoot` (the servers folder),
`$ServerConfig = Join-Path $ServerDir 'server-config.yaml'`.

No server folder is written in: each script sets `$McDir` and `$AuthDir` after reading
`server-config.yaml`, with `Get-ConfigDir <config> 'mcServer.path'` and
`Get-ConfigDir <config> 'authServer.path'`, and only then defines the paths inside them.

Each defines `Write-Step($Message)` → `Write-Host "[start-servers] $Message"` (or
`[stop-servers] `) and `Stop-WithError($Message)` → `Write-Host "[<prefix>] ERROR: $Message"` in red,
then `exit 1`. Files they write are UTF-8 **without** BOM via
`[System.IO.File]::WriteAllText(path, text, (New-Object System.Text.UTF8Encoding $false))`.

After those, both contain the shared functions (`SERVER_CONFIG_FUNCTIONS`, inserted at
`@@SERVER_CONFIG_FUNCTIONS@@`):

**`Read-ServerConfig([string]$Path)`** reads `server-config.yaml` into a hashtable with keys like
`subnet`, `webServer.authPort`, `mcServer.path`, `authServer.path`, `certs.ica.key`:

- Read lines with `Get-Content -LiteralPath`. Skip lines matching `^\s*(#|$)` (comments, blank).
- Every other line must match `^(\s*)([^:\s#]+)\s*:\s*(.*)$` (indent, key, rest), else
  `Stop-WithError "Cannot read this line of <path>: <line>"`.
- Value from rest: if it matches `^'((?:[^']|'')*)'` → the content with `''` turned into `'`;
  else if `^"([^"]*)"` → the content as is (no escape processing); else the rest with
  `(^|\s+)#.*$` removed (a `#` at the start or after whitespace starts a comment), trimmed, and
  `null` or `~` (PowerShell `-in`, case-insensitive) becomes `''`. Text after a closing quote is
  ignored (so the comment after `path: '...'` is dropped, and backslashes in it are kept).
- Nesting follows indentation (the count of leading whitespace characters). A list of open
  sections, each with its indent and key, is kept. Before a line is handled, every open section
  indented as deeply as the line or more is closed. The line's name is the open sections' keys
  and its own key, joined with `.`.
- A plain value that is empty (after the comment is removed) opens a section `<key>` and stores
  nothing. Any other value is stored as `values[<name>]`, so a quoted `''` or a plain `null` is
  stored as `''`.

**`Get-ConfigDir($Config, [string]$Key)`** returns a folder from the config (`mcServer.path` or
`authServer.path`) as a full path:

- `$path` = `$Config[$Key]` if the key exists, else `''`.
- If `$path` is empty: `Stop-WithError "<Key> is not set in <ServerConfig>"`.
- If it is not rooted (`[System.IO.Path]::IsPathRooted`), join it to `$ServerDir`: a relative
  path is relative to the scripts' folder, not the current directory.
- Return `[System.IO.Path]::GetFullPath($path)`. Whether the folder exists is not checked here.

### 7.1 start-servers.ps1

Help synopsis: "Starts the auth server (Drasl behind nginx), then the Minecraft server, on this
machine's IP." The help also states: Java must trust the CA that signed the auth server's
certificate (root CA or the ICA, e.g. imported into the JDK's `cacerts`) and the script sets up no
trust; the auth server is started first because `run.bat` runs in the foreground and
authlib-injector fetches `https://<IP>:<authPort>/authlib-injector` when the server starts; and
`-javaagent` goes into `user_jvm_args.txt` because `run.bat` passes its own arguments to Minecraft,
not to Java. Example: `powershell -ExecutionPolicy Bypass -File server\start-servers.ps1`.
Its description says it reads `subnet`, `webServer.authPort`, `mcServer.path` (the Minecraft
server's folder) and `authServer.path` (the auth server's folder) from `server-config.yaml`, next
to the script, and names the Minecraft files as
`<mcServer.path>\server.properties`, `<mcServer.path>\user_jvm_args.txt` and
`<mcServer.path>\run.bat`.

Paths (`$AuthDir` and `$McDir` are set in step 2; the paths under them are defined only then):

| Variable | Value |
|---|---|
| `$ServerConfig` | `$ServerDir\server-config.yaml` |
| `$LastIpFile` | `$ServerDir\lastIp` |
| `$AuthDir` | `Get-ConfigDir $config 'authServer.path'` |
| `$StartAuthScript` | `$AuthDir\start-auth-server.ps1` |
| `$McDir` | `Get-ConfigDir $config 'mcServer.path'` |
| `$ServerProperties` | `$McDir\server.properties` |
| `$UserJvmArgs` | `$McDir\user_jvm_args.txt` |
| `$RunBat` | `$McDir\run.bat` |
| `$AuthlibInjector` | `$McDir\authlib-injector.jar` (downloaded by `create_mc_server.py`) |
| `$DraslConfig` | `$AuthDir\drasl\config.toml` |
| `$DraslExe` | `$AuthDir\drasl\drasl.exe` |

The template also defines a helper `Invoke-Native($What, $Exe, [string[]]$Arguments)` that runs a
native command with `$ErrorActionPreference = 'Continue'` (restored in `finally`), merges stderr
into stdout (`2>&1 | ForEach-Object { "$_" }`), calls `Stop-WithError "$What failed:`n<output lines>"`
if `$LASTEXITCODE -ne 0`, and returns the output. It is currently not called.

Steps, in order:

1. **Check `server-config.yaml`.** If `$ServerConfig` does not exist:
   `Stop-WithError "<ServerConfig> does not exist; run src/create_servers.py"`.

2. **Read `server-config.yaml` and find the servers.**
   - `$config = Read-ServerConfig $ServerConfig` (§7).
   - For `subnet` and `webServer.authPort` (this order): if the key is missing or its value is
     empty, `Stop-WithError "<key> is not set in <ServerConfig>"`.
   - `$AuthDir = Get-ConfigDir $config 'authServer.path'` (`authServer.path is not set in <ServerConfig>`
     if it is missing or empty; a relative path is resolved against `$ServerDir`). Define
     `$StartAuthScript`, `$DraslConfig` and `$DraslExe` under it. For each of `$StartAuthScript`,
     `$DraslConfig` (this order), if `Test-Path -LiteralPath` fails:
     `Stop-WithError "<path> does not exist; check authServer.path in <ServerConfig>, or run src/create_servers.py"`.
     Log `Auth server: <AuthDir> (authServer.path)`.
   - `$McDir = Get-ConfigDir $config 'mcServer.path'` (`mcServer.path is not set in <ServerConfig>` if it is missing
     or empty; a relative path is resolved against `$ServerDir`).
   - Define `$ServerProperties`, `$UserJvmArgs`, `$RunBat` and `$AuthlibInjector` under `$McDir`
     (table above). For each of `$ServerProperties`, `$RunBat`, `$AuthlibInjector` (this order), if
     `Test-Path -LiteralPath` fails:
     `Stop-WithError "<path> does not exist; check mcServer.path in <ServerConfig>, or run src/create_servers.py"`.
   - Log `Minecraft server: <McDir> (mcServer.path)`.
   - `$subnet = values['subnet']`, `$authPort = [int]values['webServer.authPort']` (a non-numeric
     value fails the cast with a terminating PowerShell error).

3. **Find this machine's IP in the subnet** (`Get-SubnetIp`):
   - Split the subnet on `/`. It must have exactly 2 parts, the first must parse with
     `[System.Net.IPAddress]::TryParse`, the second must match `^\d+$`; otherwise
     `Stop-WithError "subnet '<subnet>' in <ServerConfig> is not a subnet like 192.168.1.0/24"`.
   - If the prefix is longer than the address bits (32 or 128):
     `Stop-WithError "subnet '<subnet>' has a prefix longer than the address"`.
   - Family: `IPv6` if the network address is `InterNetworkV6`, else `IPv4`.
   - Enumerate `Get-NetIPAddress -AddressFamily <family> -ErrorAction SilentlyContinue` (all
     adapters, including virtual and loopback ones; no adapter filter). Skip entries whose
     `AddressState` is not `Preferred` (so tentative, deprecated, duplicate addresses are ignored).
     Remove an IPv6 zone suffix (`%.*$`), parse the address (skip if it does not parse).
   - The address is in the subnet if its first `prefix` bits equal the network's (bitwise compare
     byte by byte with mask `0x80 -shr (bit % 8)`). Host bits of the network address are ignored.
   - Collect `ToString()` of matching addresses, de-duplicate with `Select-Object -Unique`, keep
     the `Get-NetIPAddress` order, and return the result as an array (`return ,@(...)`, so 0 or 1
     items stay an array).
   - No match: `Stop-WithError "This machine has no IP address in <subnet> (subnet in <ServerConfig>)"`.
   - Use the first match. If there are several, log
     `This machine has several IPs in <subnet>: <ip1>, <ip2>, ...; using <ip1>`.

4. **Compare with lastIp.** `$lastIp` = contents of `$LastIpFile` (`Get-Content -Raw`, trimmed),
   or `''` if the file does not exist. `$ipChanged = $ip -ne $lastIp` (case-insensitive string
   compare). Log `IP in <subnet>: <ip> (was <lastIp>)`, `IP in <subnet>: <ip> (no lastIp yet)`, or
   `IP in <subnet>: <ip> (unchanged)`. (An existing but empty `lastIp` file yields `$null` from
   `Get-Content -Raw`, and `.Trim()` on it fails with a terminating error; the file is never
   written empty by the script.)

5. **Set `server-ip`** — only if `$ipChanged` (`Set-Property $ServerProperties 'server-ip' $ip`):
   - Read all lines with `Get-Content -LiteralPath` (Windows PowerShell 5.1 default decoding: BOM
     if present, else the ANSI code page).
   - Every line matching `^\s*server-ip\s*=` (key regex-escaped) is replaced by `server-ip=<ip>`.
     Commented lines (`#server-ip=...`) do not match. All other lines are kept unchanged, in order.
   - If no line matched, append `server-ip=<ip>`.
   - Write the lines joined with LF plus a trailing LF, UTF-8 without BOM.
   - Log `Set server-ip=<ip> in <ServerProperties>`.

6. **Set Drasl's address** — every run, whether or not the IP changed (because
   `create_auth_server.py` writes the `config.yaml` values back into `config.toml`):
   - `$urlHost` = `[<ip>]` if the IP contains `:` (IPv6), else `<ip>`;
     `$baseUrl = "https://<urlHost>:<authPort>"`.
   - `Set-DraslAddress $baseUrl $ip`: read `config.toml` raw. Split it at the first line that
     starts with optional spaces/tabs and `[` (regex `(?m)^[ \t]*\[`, the first TOML table): `head`
     is the text before it (top-level keys), `tail` the rest (or the whole text is `head` if there
     is no table). For `BaseURL` then `Domain`, the wanted line is `<Key> = "<value>"`. Find the
     first match of `(?m)^[ \t]*<Key>[ \t]*=.*$` in `head`. If found and its trimmed text differs
     from the wanted line, replace the matched text with the wanted line (changed). If not found,
     prepend the wanted line plus LF to `head` (changed). Keys inside tables are never touched.
     If anything changed, write `head + tail` as UTF-8 without BOM. Return whether it changed.
     Values are written without TOML escaping (IP addresses need none).
   - If changed: log ``Set BaseURL = "<baseUrl>" and Domain = "<ip>" in <DraslConfig>``, then for
     every process from `Get-Process -Name drasl -ErrorAction SilentlyContinue` whose `.Path` equals
     `$DraslExe` (so other Drasl installs are left alone): log
     `Stopping Drasl (PID <id>) so it restarts with the new address`, `Stop-Process -Id <id> -Force`,
     and wait up to 10 s (`WaitForExit(10000)`). `start-auth-server.ps1` (next step) starts it again.
   - If not changed: log `Drasl's BaseURL is already <baseUrl>`.

7. **Start the auth server.** Arguments `-NoProfile -ExecutionPolicy Bypass -File <StartAuthScript>
   -ServerConfig <ServerConfig>` (the full path of this script's `server-config.yaml`: the auth
   scripts do not know where it is), plus `<ip>` as the last argument only if `$ipChanged`. Log
   `Starting the auth server: start-auth-server.ps1 <ip>` or
   `Starting the auth server: start-auth-server.ps1 (no IP: keep certificate and listen IP)`.
   Run `& powershell.exe @authArgs` (a child Windows PowerShell). With an IP, that script issues a
   new TLS certificate from the ICA and sets nginx's listen IP; without one it keeps both. It starts
   Drasl and nginx and checks both ports. If `$LASTEXITCODE -ne 0`:
   `Stop-WithError "start-auth-server.ps1 failed (exit code <code>)"` (lastIp is then not updated,
   so the next run retries with the IP).

8. **Save lastIp** — only if `$ipChanged` and step 7 succeeded: write `"<ip>`n"` (IP plus LF) to
   `$LastIpFile`, UTF-8 without BOM; log `Saved <ip> in <LastIpFile>`.

9. **Set the authlib-injector JVM option** — every run (`Set-JvmArgs "<baseUrl>/authlib-injector"`):
   - Block (lines joined with LF):

     ```text
     # BEGIN mc-server-builder: written by server\start-servers.ps1
     -javaagent:authlib-injector.jar=https://<urlHost>:<authPort>/authlib-injector
     # END mc-server-builder
     ```

   - Read `user_jvm_args.txt` raw if it exists, else `''` (`$null` → `''`).
   - Pattern: `(?s)` + escaped `# BEGIN mc-server-builder` + `.*?` + escaped `# END mc-server-builder`
     (matches any begin line that starts with that prefix, up to the nearest end marker). If it
     matches, replace every match with the block (`$` in the block doubled to `$$` so it is not a
     substitution). Otherwise append: `text.TrimEnd() + "`n`n" + block + "`n"`.
   - Everything outside the block (NeoForge's own comments and options) is kept. Write UTF-8
     without BOM. The jar path is relative because Java runs with `$McDir` as its working directory.
   - Log `Set -javaagent:authlib-injector.jar=<url> in <UserJvmArgs>`.

10. **Run the Minecraft server.** Log
    `Starting the Minecraft server with <RunBat> (stop it with the 'stop' command)`.
    `Push-Location $McDir`, then `& $env:ComSpec /d /c .\run.bat`, record `$LASTEXITCODE`, and
    `Pop-Location` in `finally`. Reasons:
    - `cmd /c` because `run.bat` is a batch file; `/d` skips cmd AutoRun commands from the registry.
    - `.\run.bat` (not `run.bat`) because cmd does not run programs from the current folder by
      bare name when `NoDefaultCurrentDirectoryInExePath` is set.
    - The working directory must be `$McDir`: `run.bat` uses relative paths
      (`@user_jvm_args.txt`, `@libraries/net/neoforged/...`, the world, `server.properties`), and
      PowerShell starts native programs in its current file-system location.
    - It runs in the foreground in this window until the server stops (type `stop`, or run
      `stop-servers.ps1`).
    Then log `The Minecraft server exited (code <code>)` and `exit <code>`.

Exit codes: `1` from any `Stop-WithError` or uncaught terminating error (when run with `-File`);
otherwise the exit code of `run.bat`.

### 7.2 stop-servers.ps1

Help synopsis: "Stops what start-servers.ps1 started, in reverse order: the Minecraft server, then
the auth server." The help describes the two steps below (naming the files as
`<mcServer.path>\run.bat` and `<mcServer.path>\server.properties`, with mcServer.path read from
`server-config.yaml`, next to the script, and running `stop-auth-server.ps1` in authServer.path) and states "Nothing running is not an error." Example:
`powershell -ExecutionPolicy Bypass -File server\stop-servers.ps1`.

Paths and constants: `$ServerConfig = $ServerDir\server-config.yaml`,
`$StopAuthScript = $AuthDir\stop-auth-server.ps1`, `$StopTimeoutSeconds = 60`;
`$McDir` and `$ServerProperties = $McDir\server.properties` are set in the settings step below.

**Reading a process's working directory** (`[McServerBuilderProcessDir]::Get(pid)`, a C# class
compiled with `Add-Type` when the script runs, before the functions that use it). `Win32_Process`
has no working directory, and the server's command line holds only relative paths, so it is read
from the process's PEB. It returns `null` whenever any step fails:
1. Only in a 64-bit PowerShell (`IntPtr.Size == 8`).
2. `OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ = 0x0410, false, pid)`. Then reject a
   WOW64 (32-bit) process (`IsWow64Process`). The handle is closed in `finally`.
3. `NtQueryInformationProcess(handle, 0 /* ProcessBasicInformation */, ...)` must return 0. The
   structure is six pointer-size fields: ExitStatus, PebBaseAddress, AffinityMask, BasePriority,
   UniqueProcessId, InheritedFromUniqueProcessId.
4. With `ReadProcessMemory` (each read must return the full size): 8 bytes at
   `PebBaseAddress + 0x20` (`ProcessParameters`); 16 bytes at `ProcessParameters + 0x38`
   (`CurrentDirectory.DosPath`, a `UNICODE_STRING`: `UInt16` length in bytes at 0, buffer pointer
   at 8); then `length` bytes at the buffer, decoded as UTF-16LE. The result usually ends in `\`.

**Finding the Minecraft server process** (`Get-MinecraftServerProcess`):
`Get-CimInstance Win32_Process -Filter "Name='java.exe'"`, keeping processes whose `CommandLine` is
non-empty and contains both `@user_jvm_args.txt` and `libraries/net/neoforged/neoforge/` (the java
that NeoForge's `run.bat` starts), and whose working directory is `$McDir`: the directory from
`[McServerBuilderProcessDir]::Get`, with trailing `\` trimmed, compared with `-eq`
(case-insensitive) to `$McDir` with trailing `\` trimmed. If the directory cannot be read (`null`),
log `Cannot read the working directory of NeoForge server PID <pid>; leaving it alone` and skip
the process. Returned as an array (`return ,@(...)`). A NeoForge server running from another
folder is never stopped.

**Reading `server.properties`** (`Read-Properties`): empty hashtable if the file is missing;
otherwise every line matching `^\s*([^#!=\s][^=]*?)\s*=\s*(.*)$` sets `values[key] = value.Trim()`
(comments `#`/`!` skipped; `:` separators and escapes are not supported).

**Settings** (after the functions are defined, before step 1):

1. If `$ServerConfig` does not exist (`Test-Path -LiteralPath`):
   `Stop-WithError "<ServerConfig> does not exist; run src/create_servers.py"`. Nothing is stopped.
2. `$config = Read-ServerConfig $ServerConfig` (§7), `$McDir = Get-ConfigDir $config 'mcServer.path'`,
   then `$AuthDir = Get-ConfigDir $config 'authServer.path'` and
   `$StopAuthScript = $AuthDir\stop-auth-server.ps1`: exits 1 with `<key> is not set in <ServerConfig>`
   if either is missing or empty, again before anything is stopped. Only these two keys are
   required; `subnet` and the other keys are not checked.
3. `$ServerProperties = Join-Path $McDir 'server.properties'`. If it does not exist:
   `Stop-WithError "<ServerProperties> does not exist; check mcServer.path in <ServerConfig>, or run src/create_servers.py"`.
   Nothing is stopped: without it there is no RCON to stop the server cleanly, and `mcServer.path`
   is likely wrong.

**Step 1 — stop the Minecraft server** (`Stop-MinecraftServer`):

1. Find the processes. None: log `The Minecraft server is not running` and go to step 2.
   Otherwise log `Stopping the Minecraft server (PID <pid1>, <pid2>...)`.
2. If `enable-rcon` equals `true` (case-insensitive) and `rcon.port` and `rcon.password` are both
   non-empty:
   - Host: `server-ip`; if it is empty, `0.0.0.0` or `::`, use `127.0.0.1` (RCON listens on
     `server-ip` when set, otherwise on every address).
   - Send `stop` over RCON (`Send-RconCommand host [int]port password 'stop'`):
     - `[System.Net.IPAddress]::Parse(host)` (a host name, not an IP, throws), a `TcpClient` for
       that address family, `ConnectAsync(address, port).Wait(5000)`; on timeout throw
       `connection to <host>:<port> timed out`. Stream read and write timeouts 10000 ms.
     - Packet format (little-endian, via `BinaryWriter`): int32 length = `4 + 4 + len(body) + 2`,
       int32 request id, int32 type, body as ASCII bytes, then two `0` bytes.
     - Reading a reply (`BinaryReader`): int32 length, int32 id, int32 type (ignored), then
       `length - 8` bytes; body = ASCII decoded with trailing NULs trimmed.
     - Login: send id `1`, type `3`, body = password; read one reply. If its id is `-1`, throw
       `RCON login failed: rcon.password does not match`.
     - Command: send id `2`, type `2`, body `stop`; read one reply; return its body.
     - Close the client in `finally`.
   - On success log `Sent stop over RCON (<host>:<port>): <reply>`, then wait for all found
     processes to exit (`Wait-ForExit $servers 60`: one shared deadline 60 s from now, poll each
     process by `Get-Process -Id` every 500 ms). Exited in time → stopped. Not in time → log
     `The Minecraft server did not exit within 60 seconds`.
   - Any exception (connect refused, timeout, login failure, parse error) is caught and logged as
     `RCON stop failed: <exception message>`.
   - If RCON is not configured, log
     `RCON is not enabled in <ServerProperties> (enable-rcon, rcon.port, rcon.password)`.
3. If not stopped: print in yellow
   `[stop-servers] Stopping the Minecraft server forcefully: changes since its last autosave are lost`,
   `Stop-Process -Id <pid> -Force -ErrorAction SilentlyContinue` each process found in 1.1 (not a
   new query), then `Wait-ForExit` them for 15 s; if some still run,
   `Stop-WithError 'The Minecraft server is still running'`.
4. Log `Stopped the Minecraft server`.

**Step 2 — stop the auth server.** If `$StopAuthScript` does not exist:
`Stop-WithError "<StopAuthScript> does not exist; run src/create_web_server.py"`. Log
`Stopping the auth server: stop-auth-server.ps1`, run
`& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $StopAuthScript -ServerConfig $ServerConfig`
(it stops nginx, then Drasl; it takes the path as the start script does, but does not read it), and if `$LASTEXITCODE -ne 0`:
`Stop-WithError "stop-auth-server.ps1 failed (exit code <code>)"`. Finally log
`Stopped the Minecraft server and the auth server`. Exit code `0` on success.

### 7.3 create-shortcuts.ps1

Help synopsis: "Creates the Windows shortcuts start-servers.lnk and stop-servers.lnk next to this
script." The help says how the shortcuts run the scripts (below), that existing shortcuts are
overwritten, and that shortcuts hold absolute paths, so the script must be run again after the
folder moves. Example: `powershell -ExecutionPolicy Bypass -File server\create-shortcuts.ps1`.

`[CmdletBinding()] param()` (no parameters), `Set-StrictMode -Version Latest`,
`$ErrorActionPreference = 'Stop'`, `$ServerDir = $PSScriptRoot`. Nothing is written in by
`create_servers.py`: every path comes from `$PSScriptRoot` and `$env:SystemRoot` when it runs.

For each `<name>` in `start-servers`, `stop-servers` (this order):

1. `<script>` = `$ServerDir\<name>.ps1`. If it does not exist, print
   `[create-shortcuts] ERROR: <script> does not exist; run src/create_servers.py` in red and
   exit 1 (a shortcut already written for an earlier name is kept).
2. Create (or overwrite) `$ServerDir\<name>.lnk` with `WScript.Shell.CreateShortcut`:
   - `TargetPath`: `$env:SystemRoot\System32\cmd.exe`
   - `Arguments`: `/s /c ""<powershell>" -NoProfile -ExecutionPolicy Bypass -File "<script>" || pause"`,
     where `<powershell>` is `$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe`.
     `/s` makes cmd strip only the outer quotes. `|| pause` keeps the window open when the script
     exits non-zero, so its error can be read; on success the window closes.
   - `WorkingDirectory`: `$ServerDir`
   - `IconLocation`: `<powershell>,0`
   - `Description`: `Run <name>.ps1`
3. Print `[create-shortcuts] Wrote <link>`.

## 8. Re-run behaviour

- Safe to re-run. Each run re-runs all four step scripts (each is itself safe to re-run) and
  regenerates the three `.ps1` files from scratch, overwriting manual edits. Shortcuts are not
  touched.
- `create-shortcuts.ps1` can be run any number of times; each run overwrites both shortcuts. The
  shortcuts hold absolute paths (to `powershell.exe` and to the scripts): after moving the
  servers folder, run `create-shortcuts.ps1` there again. It needs no Python.
- `server-config.yaml`: an existing `subnet` is kept (normalised to its network address); an
  existing non-empty `mcServer.path` is kept as it is (re-written single-quoted), so changing
  `installation.server` later does not move it: edit `mcServer.path` (or remove it, to get the new
  default) as well; `webServer` is rewritten from `config.yaml`; the header is replaced; every
  other section (`certs`) is kept byte-for-byte. Comments a user adds inside or after the
  `subnet`/`webServer`/`mcServer`/`authServer` blocks, or in the header, are lost.
- An existing non-empty `authServer.path` is kept the same way.
- Changing `mcServer.path` or `authServer.path` by hand takes effect at the next `start-servers.ps1` or
  `stop-servers.ps1` run; no regeneration is needed.
- Changing `installation.authServer` moves the servers folder too: the next run writes
  `server-config.yaml` and both scripts into the new parent folder (a new `server-config.yaml`
  there gets the default `subnet`, `mcServer.path` and `authServer.path`) and leaves the files in the old folder alone.
- `<servers>/start-server.ps1` (old name) is deleted if present.
- `<servers>/lastIp` is never touched by `create_servers.py`. Delete it to make `start-servers.ps1`
  treat the IP as changed (rewrite `server-ip`, reissue the certificate, reset the listen IP). If
  `server.properties` is regenerated without `server-ip` while `lastIp` still matches,
  `start-servers.ps1` does not restore it until the IP changes or `lastIp` is deleted.
- `start-servers.ps1` re-run: `user_jvm_args.txt` keeps exactly one marker block (replaced in place);
  Drasl's `BaseURL`/`Domain` are only rewritten, and Drasl only restarted, when they differ.
- `stop-servers.ps1` with nothing running: logs that the Minecraft server is not running, runs
  `stop-auth-server.ps1`, exits 0.

## 9. Error handling

`create_servers.py` (each message is logged as `[create_servers] ERROR: <message>`, exit 1):

| Condition | Behaviour / message |
|---|---|
| A step script exits non-zero | `<name> failed (exit code <code>)`; nothing after it runs |
| `subnet` in `server-config.yaml` is not a network | `subnet '<value>' in <path> is not a subnet like 192.168.1.0/24` |
| Invalid `webServer` value | `web_server_settings` raises `create_web_server.BuildError` (`webServer.<key> must be a positive whole number, not <value>`, `webServer.<key> <n> is not a valid port`, `webServer.authPort and webServer.webPort must differ`). This is a different class from `create_servers.BuildError`, so it is **not** caught: Python prints a traceback and exits 1. In practice `create_web_server.py` (step 1) already failed on the same value. |
| `server-config.yaml` is invalid YAML, or not a mapping | Unhandled `yaml.YAMLError` / `AttributeError`: traceback, exit 1 |
| `src/config.yaml` missing or unreadable | Unhandled exception from `configure(load_config())`, before step 1 runs: traceback, exit 1 |
| Write fails (permissions, missing servers folder) | Unhandled `OSError`: traceback, exit 1 |

`start-servers.ps1` (shown as `[start-servers] ERROR: <message>` in red, exit 1):

| Condition | Message |
|---|---|
| `server-config.yaml` missing | `<path> does not exist; run src/create_servers.py` |
| Unparseable `server-config.yaml` line | `Cannot read this line of <path>: <line>` |
| `subnet` or `webServer.authPort` missing/empty | `<key> is not set in <ServerConfig>` |
| `authServer.path` missing/empty | `authServer.path is not set in <ServerConfig>` |
| `start-auth-server.ps1` or Drasl's `config.toml` missing under `authServer.path` | `<path> does not exist; check authServer.path in <ServerConfig>, or run src/create_servers.py` |
| `mcServer.path` missing/empty | `mcServer.path is not set in <ServerConfig>` |
| `server.properties`, `run.bat` or `authlib-injector.jar` missing under `mcServer.path` | `<path> does not exist; check mcServer.path in <ServerConfig>, or run src/create_servers.py` |
| Malformed subnet | `subnet '<subnet>' in <ServerConfig> is not a subnet like 192.168.1.0/24` |
| Prefix too long | `subnet '<subnet>' has a prefix longer than the address` |
| No local IP in the subnet | `This machine has no IP address in <subnet> (subnet in <ServerConfig>)` |
| `start-auth-server.ps1` fails | `start-auth-server.ps1 failed (exit code <code>)` |
| Non-numeric authPort, empty lastIp file, I/O errors | Uncaught terminating PowerShell error (`$ErrorActionPreference = 'Stop'`), exit 1 |
| Minecraft server exits | Not an error here: `The Minecraft server exited (code <code>)`, exit with that code |

`stop-servers.ps1` (shown as `[stop-servers] ERROR: <message>` in red, exit 1, unless noted):

| Condition | Behaviour / message |
|---|---|
| `server-config.yaml` missing | `<ServerConfig> does not exist; run src/create_servers.py` (nothing stopped) |
| Unparseable `server-config.yaml` line | `Cannot read this line of <path>: <line>` (nothing stopped) |
| `mcServer.path` or `authServer.path` missing/empty | `<key> is not set in <ServerConfig>` (nothing stopped) |
| `<mcServer.path>\server.properties` missing | `<path> does not exist; check mcServer.path in <ServerConfig>, or run src/create_servers.py` (nothing stopped) |
| A NeoForge server's working directory can't be read | `Cannot read the working directory of NeoForge server PID <pid>; leaving it alone` (not an error; that process is skipped) |
| Minecraft server not running | `The Minecraft server is not running` (not an error; continues) |
| RCON not configured | `RCON is not enabled in <path> (enable-rcon, rcon.port, rcon.password)`, then forced stop |
| RCON connect timeout (5 s) | `RCON stop failed: connection to <host>:<port> timed out`, then forced stop |
| Wrong RCON password | `RCON stop failed: RCON login failed: rcon.password does not match`, then forced stop |
| Other RCON exception | `RCON stop failed: <message>`, then forced stop |
| No exit within 60 s after `stop` | `The Minecraft server did not exit within 60 seconds`, then forced stop |
| Forced stop (warning, yellow) | `[stop-servers] Stopping the Minecraft server forcefully: changes since its last autosave are lost` |
| Still running 15 s after forced stop | `The Minecraft server is still running` |
| `stop-auth-server.ps1` missing under `authServer.path` | `<path> does not exist; check authServer.path in <ServerConfig>, or run src/create_web_server.py` |
| `stop-auth-server.ps1` fails | `stop-auth-server.ps1 failed (exit code <code>)` |

## 10. Constraints and invariants

- The `certs` section of `server-config.yaml` is never read or interpreted by `create_servers.py`
  and is copied unchanged; CA paths are never written by this script, never put in
  `src/config.yaml`, and never hardcoded in the templates. Only `start-auth-server.ps1` reads them.
- `create_servers.py` does not read `certs` or `ica` from `config.yaml` either, and never accepts the EULA
  (that is `create_mc_server.py`, from `minecraft.eula`).
- No versions are hardcoded; the step scripts read them from `src/config.yaml`.
- Java must already trust the CA that signed the auth server's certificate (root CA or ICA, e.g.
  imported into the JDK's `cacerts`). The scripts set up no trust store.
- Start order is auth server, then Minecraft server; stop order is the reverse.
- The auth server is started before `run.bat` because `run.bat` blocks and authlib-injector
  contacts the auth server at Minecraft start-up.
- `lastIp` is written only after `start-auth-server.ps1` succeeded, so a failed start is retried
  with the IP next time.
- Generated `.ps1` files: UTF-8 with BOM (PowerShell 5.1 would otherwise read them as ANSI) and
  CRLF. Files the scripts write (`server.properties`, `config.toml`, `user_jvm_args.txt`,
  `lastIp`): UTF-8 without BOM via `[System.IO.File]::WriteAllText` (PowerShell 5.1's
  `Set-Content`/`Out-File` would write ANSI or a BOM, which Java and Drasl do not expect).
- The server folders are never written into a script: they are `mcServer.path` and
  `authServer.path`, read at run time, and a relative value is resolved from `$PSScriptRoot`.
- `start-servers.ps1`, `stop-servers.ps1`, `create-shortcuts.ps1` and the shortcuts it makes, `server-config.yaml` and `lastIp` always share one
  folder, the parent of `installation.authServer`.
- PowerShell pitfalls the templates avoid deliberately:
  - Arrays returned with the unary comma (`return ,@(...)`) so 0 or 1 results keep `.Count` under
    `Set-StrictMode -Version Latest`.
  - Native stderr not redirected under `$ErrorActionPreference = 'Stop'` (the unused `Invoke-Native`
    helper switches to `Continue` while merging it).
  - Child scripts run with `powershell.exe -NoProfile -ExecutionPolicy Bypass -File` and checked
    via `$LASTEXITCODE`, so their `exit 1` does not end the caller and profiles do not interfere.
  - `cmd /d /c .\run.bat`: AutoRun skipped, explicit `.\` for `NoDefaultCurrentDirectoryInExePath`.
  - Regex replacement text with `$` escaped as `$$`; `-LiteralPath` for every path; `${subnet}:`
    and `$($urlHost):` so a following colon is not parsed as a scope/drive qualifier.
  - No PowerShell 7-only syntax (`&&`, `?:`, `??`).
- The `server-config.yaml` format stays simple `key: value` lines, nested by indentation, so it
  can be parsed without a YAML library.

## 11. Acceptance checks

1. With a valid `config.yaml`, `python src/create_servers.py` runs the four step scripts in the
   order `create_mc_server.py`, `create_auth_server.py`, `create_web_server.py`, `setup_mods.py`,
   each with cwd = repo root and the same interpreter, then exits 0. It does not run
   `create_mc_client.py`.
2. Making one step fail (e.g. invalid config for it) stops the run there with
   `[create_servers] ERROR: <name> failed (exit code N)`, exit 1, and leaves `server-config.yaml`
   and both `.ps1` files untouched.
3. With no `server-config.yaml`, the written file starts with the five header lines, then
   `subnet: 192.168.1.0/24 ...`, `webServer:`, `  authPort: 20085 ...`, `mcServer:`,
   `  path: 'mc'  # ...`, `authServer:`, `  path: './auth-server'  # ...` (with default config),
   and the log line ends `mcServer.path (mc) and authServer.path (./auth-server) to <SERVER_CONFIG>`. (`create_web_server.py` will normally have added `certs`
   first, which then follows.)
4. With `subnet: 10.0.0.5/8` and a `certs` section with comments and quoted values, a re-run writes
   `subnet: 10.0.0.0/8` and the `certs` block byte-identical, after `webServer`.
5. `subnet: nonsense` → `ERROR: subnet 'nonsense' in ...server-config.yaml is not a subnet like 192.168.1.0/24`, exit 1.
6. Changing `webServer.authPort` in `config.yaml` and re-running updates `authPort` in
   `server-config.yaml`.
7. Neither generated script contains `@@` or a server folder path, both contain
   `function Read-ServerConfig` and `function Get-ConfigDir`, and both files start with the UTF-8
   BOM `EF BB BF` and use CRLF.
8. A pre-existing `<servers>/start-server.ps1` is deleted.
8a. `<servers>/create-shortcuts.ps1` is written (UTF-8 with BOM, CRLF) and no shortcut is created.
    Run from any folder, it writes `<servers>/start-servers.lnk` and `stop-servers.lnk` with the
    target, arguments and start folder of §7.3, and a second run overwrites both. Running a
    shortcut's command line with a script that exits 0 closes without a prompt; with one that
    exits 1 it shows `Press any key to continue . . .`. With `start-servers.ps1` missing it prints
    the error of §7.3 and exits 1.
9. With `mcServer:` / `  path: D:\games\mc` (unquoted) in an existing `server-config.yaml`, a re-run
   writes `  path: 'D:\games\mc'  # ...`, logs `mcServer.path (D:\games\mc (kept))`, and ignores
   `installation.server`. A path containing `'` is written with `''`.
10. With `installation.authServer: srv/auth`, `server-config.yaml`, `start-servers.ps1` and
    `stop-servers.ps1` are written into `<root>/srv`, and a new `server-config.yaml` there gets
    `authServer.path` = `./auth` and `mcServer.path` = `windows_relative(installation.server, <root>/srv)`
    (e.g. `..\server\mc` with the default `installation.server`).
11. `start-servers.ps1` on a machine with an address in the subnet, first run (no `lastIp`): sets
   `server-ip=<ip>` in `server.properties` (other lines unchanged, LF endings), sets
   `BaseURL = "https://<ip>:<authPort>"` and `Domain = "<ip>"` above the first table in
   `config.toml`, runs `start-auth-server.ps1 <ip>`, writes `lastIp`, writes exactly one marker
   block with `-javaagent:authlib-injector.jar=https://<ip>:<authPort>/authlib-injector` in
   `user_jvm_args.txt`, and runs `run.bat` from `server\mc`, after logging
   `Auth server: <full path of server\auth-server> (authServer.path)` and
   `Minecraft server: <full path of server\mc> (mcServer.path)`.
12. Second run with the same IP: `server.properties` unchanged, log `(unchanged)`,
    `Drasl's BaseURL is already ...`, `start-auth-server.ps1` called without an argument, still one
    marker block.
13. With no address in the subnet: `ERROR: This machine has no IP address in <subnet> ...`, exit 1,
    nothing modified.
14. `stop-servers.ps1` with the server running and RCON enabled: logs the RCON reply, the server
    saves and exits within 60 s, no forced stop, then `stop-auth-server.ps1` runs; exit 0.
15. `stop-servers.ps1` with a wrong `rcon.password`: logs
    `RCON stop failed: RCON login failed: rcon.password does not match`, warns, force-stops, then
    stops the auth server.
16. `stop-servers.ps1` with nothing running: `The Minecraft server is not running`, then the auth
    server stop; exit 0.
17. With `mcServer.path` (or `authServer.path`) removed, or set to `''`, `null` or `~`, in
    `server-config.yaml`, both `start-servers.ps1` and `stop-servers.ps1` print
    `ERROR: mcServer.path is not set in <full path of server-config.yaml>` (or `authServer.path`)
    and exit 1, before changing, starting or stopping anything.
17a. With `authServer.path` pointing at a folder without `start-auth-server.ps1`,
    `start-servers.ps1` prints `ERROR: <folder>\start-auth-server.ps1 does not exist; check authServer.path in <ServerConfig>, or run src/create_servers.py`
    and exits 1; `stop-servers.ps1` stops the Minecraft server, then prints
    `ERROR: <folder>\stop-auth-server.ps1 does not exist; check authServer.path in <ServerConfig>, or run src/create_web_server.py`
    and exits 1.
18. With a relative `mcServer.path` (e.g. `'mc'` or `'..\other\mc'`), both scripts resolve it
    against their own folder, not the current directory: running them from another working
    directory uses `<servers>\mc` (or `<servers>\..\other\mc`, normalised), as shown in
    `Minecraft server: <path> (mcServer.path)`. An absolute value is used as it is.
19. With `mcServer.path` pointing at an empty or missing folder, `start-servers.ps1` prints
    `ERROR: <folder>\server.properties does not exist; check mcServer.path in <ServerConfig>, or run src/create_servers.py`
    (the first missing of `server.properties`, `run.bat`, `authlib-injector.jar`) and exits 1
    before finding the IP.
20. `stop-servers.ps1` with no `server-config.yaml` next to it:
    `ERROR: <ServerConfig> does not exist; run src/create_servers.py`, exit 1, nothing stopped.
21. `stop-servers.ps1` with `mcServer.path` pointing at a folder without `server.properties`:
    `ERROR: <folder>\server.properties does not exist; check mcServer.path in <ServerConfig>, or run src/create_servers.py`,
    exit 1, and a running NeoForge server is left running.
22. Two NeoForge servers running, started the way `run.bat` starts them (`java @user_jvm_args.txt
    @libraries/net/neoforged/neoforge/...`) from two folders, with RCON off: `stop-servers.ps1`
    stops only the one whose working directory is `mcServer.path`; the other keeps running. With
    `mcServer.path` pointing at a third folder that has a `server.properties`, it logs
    `The Minecraft server is not running` and stops neither.
