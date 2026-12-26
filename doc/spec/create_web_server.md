# create_web_server.py

## 1. Purpose

`src/create_web_server.py` sets up nginx as the TLS front end of the self-hosted setup, on Windows:

- It installs the latest stable Windows build of nginx into `<authServer>/nginx`.
- It writes `<authServer>/nginx/conf/nginx.conf` with two HTTPS-only (TLS 1.3) servers:
  - `webServer.authPort` (default 20085): a reverse proxy to the Drasl auth server.
  - `webServer.webPort` (default 20095): static files from `<authServer>/www`, with directory listing.
- It generates two PowerShell scripts in `<authServer>`:
  - `start-auth-server.ps1`: with an IP, issues a server key and certificate signed by the user's
    intermediate CA (ICA) and sets the nginx listen IP. On every start it publishes the root CA
    and ICA certificates in `<authServer>/www/cert` and writes `<authServer>/www/intro.html`, a
    guide for players with that IP's URLs. Then it starts Drasl and nginx and checks both ports.
  - `stop-auth-server.ps1`: stops nginx, then Drasl.
- It copies `src/intro.template.html` to `<authServer>/intro.template.html`, which the start
  script fills in.
- It adds a `certs` section with null values to `server-config.yaml` if that section is
  missing, and moves a top-level `ica` section (the earlier layout) into it. That file is next to
  `<authServer>`, in its parent folder (default `server/server-config.yaml`). The user fills in the
  CA paths there by hand.

`<authServer>` is `installation.authServer` from `src/config.yaml` (default `server/auth-server`,
resolved against the repo root).

The script does not issue certificates, start any process, or read the ICA paths. The generated
start script does all of that at run time.

## 2. Invocation

```powershell
D:\develop\py-envs\mc\python.exe src/create_web_server.py
```

- It takes no arguments and no options.
- It runs only on Windows (`os.name == "nt"`). On any other OS it prints
  `[create_web_server] ERROR: create_web_server.py installs the Windows build of nginx; run it on Windows`
  and returns 1.
- Exit code: 0 on success. 1 on a `BuildError` or the OS check. Any other exception (network,
  YAML parse, file system) ends with a Python traceback and exit code 1.
- `src/create_servers.py` also runs it.
- Every log line goes to stdout, flushed, with the prefix `[create_web_server] `.

The generated scripts are run like this:

```powershell
powershell -ExecutionPolicy Bypass -File server\auth-server\start-auth-server.ps1 -ServerConfig <path> [<IP>]
powershell -ExecutionPolicy Bypass -File server\auth-server\stop-auth-server.ps1 [-ServerConfig <path>]
```

`start-servers.ps1` and `stop-servers.ps1` call them this way, with the full path of their own
`server-config.yaml`. The auth scripts do not know where that file is: the caller passes it.

## 3. Dependencies

**Python standard library:** `os`, `re`, `shutil`, `subprocess`, `sys`, `tempfile`,
`urllib.request`, `zipfile`, `pathlib.Path`.

**Third-party:** `yaml` (PyYAML, `pyyaml>=6.0` in `src/requirements.txt`). Only `yaml.safe_load`
is used.

**From `src/installation.py`:**

| Name | Meaning |
|------|---------|
| `CONFIG_PATH` | `<repo>/src/config.yaml` |
| `BUILD_DIR` | `<repo>/build` |
| `ROOT_DIR` | the repo root |
| `installation_dirs(config)` | Returns a dict of absolute `Path`s for `client`, `server` and `authServer`. It reads `config["installation"]`; a missing or empty value falls back to the defaults `client`, `server/mc` and `server/auth-server`. It expands `~` and environment variables. A relative path is resolved against the repo root. Only `["authServer"]` is used here. |
| `servers_dir(dirs)` | `dirs["authServer"].parent`: the folder next to `<authServer>` that holds `server-config.yaml`, `start-servers.ps1` and `stop-servers.ps1` |
| `windows_relative(target, base)` | Returns `os.path.relpath(target, base)` with `/` replaced by `\`. If no relative path exists (different drives, `ValueError`), it returns `str(target.resolve())`. |

**External tools:**

- `nginx.exe`, installed by this script. Python runs it only as `nginx.exe -v`, to read the
  installed version.
- `openssl` (1.1.1 or later). Only the generated start script runs it, and it finds it on `PATH`
  when it runs (§7.2), on the machine that runs it: no openssl path is written into the script.
  Python only checks `shutil.which("openssl")` to warn when it is not on `PATH` (step 10).
- Windows PowerShell 5.1 runs the generated scripts. Their TLS 1.3 check needs Windows with TLS 1.3
  in Schannel (Windows 11 / Server 2022 or later). Drasl (`<authServer>/drasl/drasl.exe`, built by
  `create_auth_server.py`) must exist before the start script runs.

**Network sources** (every request sends the header `User-Agent: mc-server-builder`):

| URL | Use | Timeout |
|-----|-----|---------|
| `https://nginx.org/en/download.html` | find the latest stable version | 60 s |
| `https://nginx.org/download/nginx-<version>.zip` | the Windows zip | 120 s |

**How the nginx version is found:**

1. Fetch the download page and decode it as UTF-8, with `errors="replace"`.
2. Find the first occurrence of `Stable version`. If there is none, raise a `BuildError`.
3. The stable section runs from there to the next `<h4>` found after that position, or to the end
   of the page if there is no next `<h4>`.
4. In that section, search for the regex `/download/nginx-(\d+\.\d+\.\d+)\.zip`. The first match
   is the version. If there is no match, raise a `BuildError`.

The zip's checksum and signature are not checked. nginx.org publishes only PGP `.asc` signatures,
and the script does not verify them.

## 4. Inputs

### 4.1 Configuration (src/config.yaml)

The script loads the file with `yaml.safe_load`. An empty file counts as `{}`.

| Key | Type | Required / default | Meaning | Validation |
|-----|------|--------------------|---------|------------|
| `installation.authServer` | string path | default `server/auth-server` | Install folder for nginx, www and the two scripts | none; see `installation_dirs` |
| `webServer.authPort` | int | default `20085` (missing or null) | HTTPS port of the Drasl reverse proxy | int, not bool, ≥ 1, ≤ 65535, ≠ `webPort` |
| `webServer.webPort` | int | default `20095` | HTTPS port of the web content server | int, not bool, ≥ 1, ≤ 65535, ≠ `authPort` |
| `webServer.certValidityYears` | int | default `5` | Validity of the generated server certificate, in years. The start script caps it at the ICA's expiry. | int, not bool, ≥ 1 |
| `auth_server.config.ListenAddress` | string `host:port` | **required** | Where Drasl listens; the nginx upstream | must be set; split at the last `:`; the port must be all digits |
| `minecraft.server.properties.motd` | string | default `Minecraft` (missing, null or empty) | The server's name in `intro.html` | none |
| `minecraft.server.properties.server-port` | int | default `25565` (missing or null) | The game port in `intro.html` | int, not bool, 1–65535 |

Other rules:

- A missing or null `webServer` section means every default applies.
- Validation runs in this key order: `authPort`, `webPort`, `certValidityYears`. Then the port
  ranges are checked, then that the two ports differ.
- **ListenAddress → upstream:** the value is split with `rpartition(":")` into host and port. If
  the host is `""`, `0.0.0.0`, `[::]` or `::`, it becomes `127.0.0.1`, because Drasl listening on
  every interface is still reached locally. Any other host is kept as written; an IPv6 host keeps
  its brackets. The upstream string is `host:port`.
- The script reads no other keys. A `certs` or `ica` section of `config.yaml`, if any, is ignored:
  CA paths never belong in `config.yaml`.

### 4.2 Files read

| File | Why |
|------|-----|
| `src/config.yaml` | the settings above |
| `<authServer>/nginx/nginx.exe` | runs `-v` to get the installed version, if the file exists |
| `build/nginx-<version>.zip` | reused if it is already there; otherwise downloaded |
| `<authServer>/nginx/conf/nginx.conf` | the current listen host, read before nginx is installed or updated |
| `src/intro.template.html` | copied as it is to `<authServer>/intro.template.html` |
| `<authServer>/../server-config.yaml` | checked for a top-level `certs` key. Only when there is none and there is a top-level `ica` block are that block's values read, to move them (§6, step 12) |

### 4.3 Environment

- `os.name` must be `nt`.
- `PATH` is checked for openssl, for the warning in step 10 only.
- Environment variables and `~` in `installation.authServer` are expanded by `installation_dirs`.
- No environment variables are set.

## 5. Outputs

| Path | Action |
|------|--------|
| `build/` | created if it is missing |
| `build/nginx-<version>.zip` | downloaded if it is missing, written through `build/nginx-<version>.zip.part` and then renamed |
| `build/tmp*` (a `TemporaryDirectory`) | holds the extracted zip; removed afterwards |
| `<authServer>/nginx/` | the zip's `nginx-<version>/` contents are copied over it, overwriting nginx's own files (including the stock `conf/nginx.conf`) and keeping any other file |
| `<authServer>/nginx/conf/nginx.conf` | written: UTF-8, no BOM, platform newlines (CRLF on Windows) |
| `<authServer>/nginx/certs/` | created empty if it is missing; never written by Python |
| `<authServer>/www/` | created if it is missing |
| `<authServer>/stop-auth-server.ps1` | written: UTF-8 **with BOM**, CRLF |
| `<authServer>/start-auth-server.ps1` | written: UTF-8 **with BOM**, CRLF |
| `<authServer>/intro.template.html` | copied from `src/intro.template.html` (`shutil.copyfile`) |
| `<authServer>/../server-config.yaml` | the `certs` section is appended (with the header if the file is empty or missing) if there is no `certs` and no `ica` section; a top-level `ica` section is replaced by a `certs` section in its place; otherwise unchanged. UTF-8, no BOM, platform newlines |
| `server/start-auth-server.ps1`, `server/stop-auth-server.ps1` | deleted if they exist (an old location), unless they are the current script paths |

At run time, the generated start script writes:

- `<authServer>/nginx/certs/server.key` and `server.crt`
- `<authServer>/nginx/conf/nginx.conf`: the listen and `server_name` lines only
- `<authServer>/www/cert/root-ca.crt` and `ica.crt` (PEM, certificate only), on every start
- `<authServer>/www/intro.html`, on every start
- `<authServer>/drasl/logs/drasl.out.log` and `drasl.err.log`
- a temporary folder `%TEMP%\start-auth-server-<guid N>`, removed afterwards

nginx writes `logs/` itself.

## 6. Behaviour

1. **OS check.** If `os.name != "nt"`, log the error from §2 and return 1.
2. **Load the config.** `yaml.safe_load(CONFIG_PATH)`, or `{}` if the file is empty. A missing
   file raises an uncaught exception.
3. **Configure the paths** (`configure(config)`) from `dirs = installation_dirs(config)`, with
   `AUTH_DIR = dirs["authServer"]`:
   - `SERVER_CONFIG = servers_dir(dirs)/server-config.yaml`, i.e. `AUTH_DIR.parent/server-config.yaml`
   - `NGINX_DIR = AUTH_DIR/nginx`
   - `CERTS_DIR = NGINX_DIR/certs`
   - `SERVER_KEY = CERTS_DIR/server.key`
   - `SERVER_CERT = CERTS_DIR/server.crt`
   - `WWW_DIR = AUTH_DIR/www`
   - `START_SCRIPT = AUTH_DIR/start-auth-server.ps1`
   - `STOP_SCRIPT = AUTH_DIR/stop-auth-server.ps1`

   The fixed paths are (module constants, `ROOT_DIR / "server" / ...`, whatever `installation` says):
   - `OLD_SCRIPTS = [<repo>/server/start-auth-server.ps1, <repo>/server/stop-auth-server.ps1]`
4. **Find the latest stable version** (§3). Log `nginx <version>`. Then **read the listen IP**:
   if `NGINX_DIR/conf/nginx.conf` exists, search it with the regex
   `^\s*listen\s+(\S+):\d+\s+ssl\s*;` (multiline). The first match's group 1 is the listen
   host, e.g. `192.168.1.3` or `[::1]`, brackets included. If the file is missing or nothing
   matches, use `DEFAULT_LISTEN_IP = "127.0.0.1"`.

   This must happen before step 5: an nginx install or upgrade replaces `conf/nginx.conf` with the
   stock one from the zip, which has no `host:port ssl` listen line.
5. **Install nginx:**
   1. If `NGINX_DIR/nginx.exe` exists, run it as `nginx.exe -v` with `cwd=NGINX_DIR`, capturing
      the output as text. Search stderr followed by stdout for `nginx/(\S+)`. If that equals the
      latest version, log `nginx <v> is already in <NGINX_DIR>` and skip the rest of this step.
   2. Create `BUILD_DIR`. Set the archive path to `BUILD_DIR/nginx-<version>.zip`. If the archive
      does not exist:
      - log `Downloading https://nginx.org/download/nginx-<version>.zip`;
      - stream the download into `<archive>.part`;
      - rename the `.part` file to the archive with `Path.replace`.

      An existing archive is reused as it is.
   3. Log `Extracting <zip name> into <NGINX_DIR>`.
   4. Extract the whole zip into a new `tempfile.TemporaryDirectory(dir=BUILD_DIR)`.
   5. The zip must hold `nginx-<version>/nginx.exe`. Otherwise, raise
      `<zip> does not contain nginx-<version>/nginx.exe`.
   6. Run `shutil.copytree(<tmp>/nginx-<version>, NGINX_DIR, dirs_exist_ok=True)`. If a
      `PermissionError` occurs (typically nginx is running and `nginx.exe` is locked), raise
      `Could not replace nginx files (<error>); stop nginx and re-run`.
6. **Validate `webServer`** (§4.1) and get the settings dict.
7. **Compute the Drasl upstream** (§4.1).

   Steps 6 and 7 run after the download, so a config error shows up only after nginx has been
   installed.
8. **Write nginx.conf** (§7.1):
   1. Create `WWW_DIR` and `CERTS_DIR` (with parents, no error if they exist).
   2. **Keep the listen IP:** use the host read in step 4.
   3. Set `auth_listen = <host>:<authPort>` and `web_listen = <host>:<webPort>`.
   4. Fill the template with `str.format` (the template's literal braces are doubled). The
      placeholders are:
      - `{auth_listen}`, `{web_listen}`
      - `{upstream}`
      - `{body_limit}` = `8m`, which matches Drasl's default `BodyLimit.SizeLimitKiB` of 8192
      - `{server_name}` = the listen host from step 2 (e.g. `192.168.1.3` or `[::1]`), so it
        matches what the start script sets
      - `{cert}` = the path of `SERVER_CERT` relative to `NGINX_DIR/conf`
      - `{key}` = the path of `SERVER_KEY` relative to `NGINX_DIR/conf`
      - `{root}` = the path of `WWW_DIR` relative to `NGINX_DIR`

      Each path is computed with `os.path.relpath(target, base)` and written with forward
      slashes. If no relative path exists (different drives), the path is
      `target.resolve().as_posix()`. With the default layout the values are `../certs/server.crt`,
      `../certs/server.key` and `../www`.
   5. Write the file and log:
      - `Wrote <path>`
      - `  https://<auth_listen>/ -> Drasl at http://<upstream>`
      - `  https://<web_listen>/ -> <WWW_DIR>`
9. **Write stop-auth-server.ps1.** Write the template (§7.3) as is: it has no placeholders. Use
   `encoding="utf-8-sig"` and `newline="\r\n"`, then log `Wrote <path>`. The BOM is needed because
   Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
10. **Write start-auth-server.ps1** (§7.2):
    1. Split the upstream with `rpartition(":")` into `drasl_host` and `drasl_port`.
    2. Substitute the placeholders. Each `@@NAME@@` in the template is replaced by plain string
       replacement, so every occurrence is replaced. Every value is first escaped for a
       single-quoted PowerShell string by doubling `'` to `''`.

       | Placeholder | Value | Where it appears |
       |-------------|-------|------------------|
       | `@@AUTH_PORT@@` | `str(authPort)` | `$AuthPort = …` (a number), and the help text |
       | `@@WEB_PORT@@` | `str(webPort)` | `$WebPort = …`, and the help text |
       | `@@CERT_VALIDITY_YEARS@@` | `str(certValidityYears)` | `$CertValidityYears = …` |
       | `@@DRASL_HOST@@` | the upstream host | `$DraslHost = '…'` |
       | `@@DRASL_PORT@@` | the upstream port | `$DraslPort = …` |
       | `@@SERVER_NAME@@` | `minecraft.server.properties.motd` (§4.1) | `$ServerName = '…'` |
       | `@@MC_PORT@@` | `str(server-port)` (§4.1) | `$McPort = …` |

       The two `minecraft.server.properties` values are read and validated by `intro_settings`;
       an invalid port raises `minecraft.server.properties.server-port <value> is not a valid port`.
    3. If any `@@\w+@@` is left, raise
       `Unfilled placeholders in the start script template: [<list>]`.
    4. Write the file with UTF-8 with BOM and CRLF, and log `Wrote <path>`. If
       `shutil.which("openssl")` finds nothing, also log
       `  openssl is not on PATH here: start-auth-server.ps1 needs it to issue a certificate`.
       This is a warning only: the script looks openssl up when it runs, possibly on another machine.
11. **Copy the intro template:** `shutil.copyfile(src/intro.template.html, <authServer>/intro.template.html)`,
    then log `Wrote <path>`. The start script fills it in (§7.2, step 6); the template's
    placeholders are listed there.
12. **Ensure the certs section** in `SERVER_CONFIG`:
    1. Read the file (UTF-8), or use `""` if it does not exist.
    2. **Split it into blocks.** Go through the lines, keeping their line endings. A line starts a
       new block if `re.match(r"([^\s#:'\"][^:]*):", line)` matches at the start of the line. That
       is: the first character is not whitespace, `#`, `:`, `'` or `"`, and it is followed by
       non-colon characters and then a `:`. The block key is group 1, stripped. Lines before the
       first key line (header comments) form a block with key `None`. Indented lines, comments and
       blank lines belong to the current block. Joining all the blocks gives back the original
       text exactly.
    3. If any block key equals `certs`, log `<path> has a certs section; keeping it` and stop. The
       section's values are never read, changed or checked.
    4. Otherwise, if a block key equals `ica` (the layout before `certs`): parse that block with
       `yaml.safe_load` and take `ica.rootCert`, `ica.key`, `ica.keyPasswordDpapiFile` and
       `ica.cert` (missing ones are null). Replace the block, in place, with the certs section
       holding those values (`rootCert` becomes `certs.rca.cert`). Its comments are not kept. Write
       the file and log
       `Moved the ica section of <path> to certs.ica, keeping its values; set the root CA certificate's path in certs.rca.cert`.
    5. Otherwise:
       - if the text is blank (empty or only whitespace), replace it with the header;
       - then set `text = text.rstrip("\n") + "\n" + <certs section with nulls>`;
       - create the parent folder, write the file and log
         `Added a certs section with null values to <path>: set the CA paths there`.

       The header is:

       ```
       # Settings for start-servers.ps1 and stop-servers.ps1 (in this folder) and
       # <authServer>/start-auth-server.ps1. create_servers.py writes subnet, mcServer.path and
       # authServer.path (keeping existing values) and webServer; create_web_server.py adds the
       # certs section with null values if it is missing. Set the certs paths here: no script
       # overwrites them, and they are not in src/config.yaml.
       ```

       The certs section (`certs_section`) is built from `CERTS_SECTION_LINES`. Each line is the
       indent, the key, `:`, and for the four value lines a space and the value, padded with
       `ljust(32)`, then ` # <comment>`. A value is `null` when it is `None` or blank, otherwise it
       is single-quoted with `'` doubled. With nulls it is:

       ```yaml
       certs:                           # read by start-auth-server.ps1; relative paths are relative to <authServer>
         rca:                           # your root CA
           cert: null                   # its certificate (PEM or DER); published as www/cert/root-ca.crt
         ica:                           # the intermediate CA that signs the server certificate
           key: null                    # its private key (PEM)
           keyPasswordDpapiFile: null   # the key's password, encrypted with Windows DPAPI
           cert: null                   # its certificate (PEM); also published as www/cert/ica.crt
       ```
13. **Delete the old scripts.** For each path in `OLD_SCRIPTS`: if it exists and is neither
    `START_SCRIPT` nor `STOP_SCRIPT` (that can happen when `authServer` is set to `server`), delete
    it and log `Removed <old> (now in <AUTH_DIR>)`.
14. Log the closing lines and return 0:
    - `Done. Start with: powershell -ExecutionPolicy Bypass -File <START_SCRIPT> <IP>`
    - `      Stop with:  powershell -ExecutionPolicy Bypass -File <STOP_SCRIPT>`

## 7. Generated files

### 7.1 nginx.conf

The full template is below; `{…}` are the placeholders from §6 step 8. Comments are part of the
output.

```nginx
# Generated by src/create_web_server.py. Changes here are overwritten.
#
# Relative paths: nginx resolves ssl_certificate* against the conf folder,
# and root against its prefix, the folder nginx.exe is started from (<authServer>/nginx).

worker_processes  1;

error_log  logs/error.log;
pid        logs/nginx.pid;

events {
    worker_connections  1024;
}

http {
    include       mime.types;
    default_type  application/octet-stream;
    charset       utf-8;

    sendfile           on;
    keepalive_timeout  65;
    access_log         logs/access.log;

    # TLS settings shared by both servers.
    # Not created by create_web_server.py; put the server key and certificate here.
    # server.crt should hold the full chain: the server certificate, then the ICA certificate.
    ssl_certificate      {cert};
    ssl_certificate_key  {key};
    ssl_protocols        TLSv1.3;
    ssl_session_cache    shared:SSL:1m;
    ssl_session_timeout  5m;

    # Drasl auth server. Drasl mounts some routes at / regardless of its BaseURL path,
    # so it gets a server of its own instead of a sub-path.
    server {
        listen       {auth_listen} ssl;
        http2        on;
        server_name  {server_name};

        client_max_body_size  {body_limit};

        location / {
            proxy_pass        http://{upstream};
            proxy_set_header  Host               $http_host;
            proxy_set_header  X-Forwarded-Proto  https;
            # Drasl trusts X-Forwarded-For for rate limiting: overwrite it with the real
            # client address so clients cannot send their own.
            proxy_set_header  X-Forwarded-For    $remote_addr;
            proxy_set_header  X-Real-IP          $remote_addr;
        }
    }

    # Web content: <authServer>/www, with directory listing.
    server {
        listen       {web_listen} ssl;
        http2        on;
        server_name  {server_name};

        root  {root};

        location / {
            autoindex             on;
            autoindex_exact_size  off;
            autoindex_localtime   on;
        }
    }
}
```

Key points:

- **TLS 1.3 only.** The shared `ssl_protocols TLSv1.3;` is set at the `http` level. There is no
  plain-HTTP listener.
- **Ports:** `authPort` and `webPort`, both on the same listen host. The listen lines have the
  exact form `listen <host>:<port> ssl;`. Both the Python step 8 regex and the start script's
  regexes depend on that form.
- **The certificate and key** are shared by both servers.
- **Relative paths:** nginx resolves `ssl_certificate*` against the conf folder, so the template
  uses `../certs/...` relative to `conf`. It resolves `root` against its prefix: the working
  folder nginx.exe is started in, which is `<authServer>/nginx`. That is why the start and stop
  scripts always start nginx with that working folder.
- **Proxy:** `Host` is passed as `$http_host`, so it keeps the client's host:port, which Drasl
  checks against its `BaseURL`. `X-Forwarded-Proto` is `https`. `X-Forwarded-For` and `X-Real-IP`
  are overwritten with `$remote_addr`. The body limit is 8m.
- **www:** `autoindex on`, with human-readable sizes and local times.

### 7.2 start-auth-server.ps1

**Header:** a first line `# Generated by src/create_web_server.py. Changes here are overwritten.`
It is followed by comment-based help (`.SYNOPSIS`, `.DESCRIPTION`, `.PARAMETER ListenIp`,
`.PARAMETER ServerConfig`, two `.EXAMPLE`s) that describes the steps below. The help text mentions
`@@AUTH_PORT@@` and `@@WEB_PORT@@`.

**Parameters:**

```powershell
[CmdletBinding()]
param([Parameter(Position = 0)][string]$ListenIp = '', [string]$ServerConfig = '')
```

**Prologue:** `Set-StrictMode -Version Latest`, then `$ErrorActionPreference = 'Stop'`.

**Constants:**

- `$AuthPort = <n>`, `$WebPort = <n>`, `$CertValidityYears = <n>`
- `$DraslHost = '<host>'`, `$DraslPort = <n>`
- `$ServerName = '<motd>'`, `$McPort = <n>`

**Paths** (`$ServerDir = $PSScriptRoot`):

- `$NginxDir = nginx`, `$NginxExe = nginx\nginx.exe`, `$NginxConf = nginx\conf\nginx.conf`
- `$CertsDir = nginx\certs`, `$ServerKey = certs\server.key`, `$ServerCert = certs\server.crt`
- `$DraslDir = drasl`, `$DraslExe = drasl\drasl.exe`, `$DraslLogDir = drasl\logs`
- `$WwwDir = www`, `$WwwCertDir = www\cert`, `$IntroTemplate = intro.template.html`,
  `$IntroPage = www\intro.html`

**Helper functions:**

- `Write-Step $m` → `Write-Host "[start-auth-server] $m"`.
- `Stop-WithError $m` → `Write-Host "[start-auth-server] ERROR: $m" -ForegroundColor Red`, then
  `exit 1`.
- `Write-Warn $m` → `Write-Host "[start-auth-server] WARNING: $m" -ForegroundColor Yellow`.
- `Resolve-ConfigPath $Value` resolves a path from `server-config.yaml`:
  1. `[Environment]::ExpandEnvironmentVariables` (expands `%VAR%`).
  2. If the path is not rooted, join it to `$ServerDir` (the `<authServer>` folder, the
     script's own folder).
  3. `GetFullPath`.
- `Invoke-Native $What $Exe $Arguments` runs a native command:
  1. Temporarily set `$ErrorActionPreference = 'Continue'`.
  2. Run `& $Exe @Arguments 2>&1 | ForEach-Object { "$_" }`, so stderr becomes strings and does
     not become terminating errors.
  3. Restore the preference in a `finally` block.
  4. If `$LASTEXITCODE -ne 0`, call `Stop-WithError "<What> failed:`n<output lines>"`.
  5. Return the output lines.
- `Test-TcpPort $Address $Port`:
  1. Use the address family of `$Address` if it parses as an IP; otherwise use IPv4
     (`InterNetwork`). A TcpClient made without an address family only speaks IPv4.
  2. Create `New-Object Net.Sockets.TcpClient($family)`.
  3. Call `ConnectAsync`. The result is true if `.Wait(1000)` succeeds and the client is
     connected; any exception gives false.
  4. Always close the client.
- `Get-OwnProcess $Name $Path` → `,@(Get-Process -Name $Name -EA SilentlyContinue | Where-Object { $_.Path -eq $Path })`.
  The leading comma keeps an empty or one-item result an array. Only processes started from this
  folder's exe count, and `-eq` compares case-insensitively.
- `Get-CertificateThumbprint $Path`:
  1. Take the first `-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----` match
     (Singleline). If there is none, fail with `"<Path> holds no PEM certificate"`.
  2. Remove the whitespace, Base64-decode it, and build `X509Certificate2 (, $der)`.
  3. Return `.Thumbprint` (SHA-1, uppercase hex).
- `Read-ServerConfig $Path` parses a restricted YAML subset into a flat hashtable:
  - Lines matching `^\s*(#|$)` (comments, blank lines) are skipped.
  - Every other line must match `^(\s*)([^:\s#]+)\s*:\s*(.*)$`. Otherwise it fails with
    `"Cannot read this line of <Path>: <line>"`. That includes list items such as `- x`, which are
    not supported.
  - The value is taken from the rest of the line:
    - `^'((?:[^']|'')*)'` → a single-quoted value, with `''` turned into `'`;
    - otherwise `^"([^"]*)"` → a double-quoted value, with no escape processing;
    - otherwise a plain value: remove `(^|\s+)#.*$` (a comment), then trim. A plain `null` or `~`
      becomes `''`.

    Text after a closing quote is ignored.
  - **Nesting** follows indentation (the number of leading whitespace characters). A list of
    open sections is kept, each with its indent and key. Before a line is handled, every open
    section indented as deeply as the line or more is closed. The line's name is the open
    sections' keys and its own key, joined with `.`.
  - A key with nothing after it (once a plain value's comment is removed) opens a section and
    stores nothing. A quoted empty value (`''`) is a value, not a section.
  - Any other key is stored as `values[<name>]`.
  - The result has keys like `subnet`, `webServer.authPort`, `certs.ica.key`, `certs.rca.cert`.
- `Get-IcaKeyPassword $File` reads the ICA key's password from the DPAPI file:
  1. If the file does not exist, fail with `"certs.ica.keyPasswordDpapiFile <File> does not exist"`.
  2. Read it with `Get-Content -Raw`. If the text is non-empty, try
     `ConvertTo-SecureString -String $text.Trim()` (the format written by
     `ConvertFrom-SecureString`, DPAPI for the current user). On success, return the plain
     password through `NetworkCredential('', $secure).Password`.
  3. On any failure, fall back to a raw blob:
     1. `Add-Type -AssemblyName System.Security`.
     2. Decrypt the file's bytes with `ProtectedData.Unprotect(bytes, $null, CurrentUser)`.
     3. Decode the result as UTF-8 and trim trailing CR/LF.
  4. If that fails too, fail with:
     `"Could not decrypt <File> with DPAPI as <USERNAME>. It must be created by this user, as ConvertFrom-SecureString text or a raw DPAPI blob."`
- `Test-Https $Address $Port $Thumbprint` is defined just before the checks; see step 9.
- `ConvertTo-HtmlText`, `Get-UrlPath` and `Format-LinkList` are defined in step 6.

**Steps, in order:**

0. **server-config.yaml.** If `$ServerConfig` is empty or blank, fail with
   `'Pass the path of server-config.yaml with -ServerConfig (start-servers.ps1 does)'`. A relative
   path is joined to the current folder (`(Get-Location).Path`), as for any command-line path, then
   made full with `GetFullPath`. If it is not an existing file, fail with
   `"<ServerConfig> does not exist; run src/create_servers.py"`. Relative paths *inside* the file
   still resolve against `$ServerDir` (`Resolve-ConfigPath`).
1. **Required files.** For each of `$NginxExe`, `$NginxConf` and `$DraslExe`: if it is missing,
   fail with `"<path> does not exist"`.
2. **Listen IP.**
   1. Set `$newIp = -not IsNullOrWhiteSpace($ListenIp)`.
   2. Without an IP, read it from nginx.conf with
      `(?m)^\s*listen\s+\[?([^\]\s]+?)\]?:<AuthPort>\s+ssl\s*;` (brackets stripped). If nothing
      matches, fail with `"No 'listen <ip>:<AuthPort> ssl;' line in <conf>; re-run create_web_server.py"`.
   3. Validate the IP. It must match `^\d{1,3}(\.\d{1,3}){3}$` or contain a `:`, **and**
      `[Net.IPAddress]::TryParse` must accept it. Otherwise fail with `"'<ListenIp>' is not an IP address"`.
      The pattern check rejects inputs such as `1`, which TryParse alone would accept.
   4. Derive these values:
      - `$ipText = $ip.ToString()` (normalised);
      - `$isIPv6` from the address family;
      - `$listenHost` = `[<ipText>]` for IPv6, otherwise `<ipText>`;
      - `$isWildcard` = the IP equals `IPAddress.Any` or `IPv6Any`;
      - `$checkIp` = `Loopback` for `0.0.0.0`, `IPv6Loopback` for `::`, otherwise the IP itself.
3. **Server key and certificate.**
   - **Without an IP:** if `server.key` or `server.crt` is missing, fail with
     `"There is no server key and certificate in <CertsDir> yet: pass the IP to listen on"`.
     Otherwise log `Keeping the server key and certificate in <CertsDir> and the listen IP <ipText>`.
   - **With an IP:**
     1. Find openssl: the first `Get-Command openssl -CommandType Application` result's `Source`.
        If there is none, fail with
        `'openssl was not found on PATH; install it to issue the server certificate'`.
        Otherwise log `Using <path>`. openssl is not needed without an IP.
     2. (`$ServerConfig` was checked in step 0.)
     3. Parse it with `Read-ServerConfig` into `$configValues`. The name is deliberately not
        `$serverConfig`; see §10.
     4. For each of `certs.ica.key`, `certs.ica.keyPasswordDpapiFile` and `certs.ica.cert`: if it
        is missing or empty, fail with `"<key> is not set in <ServerConfig>; set the certs paths there"`.
     5. Resolve each path with `Resolve-ConfigPath`. Then check that each ICA file and `$OpenSsl` exist; if one is missing, fail with
        `"<path> does not exist"`.
     6. Log `Generating server.key and server.crt for <ipText>, signed by <IcaCert>`.
     7. Create the work folder `%TEMP%\start-auth-server-<Guid.ToString('N')>`. It is removed in a
        `finally` block (recursively, forced, errors ignored).
     8. **Subject and SANs:**
        - The CN is the fixed label `mc-server-builder auth server`, not a host name.
        - The SANs:
          - if `$isWildcard`: `IP:127.0.0.1`, `IP:::1`, `DNS:localhost`;
          - otherwise: only `IP:<ipText>`.
     9. **Write the configs** (`Set-Content -Encoding Ascii`). `req.cnf`:

        ```
        [req]
        prompt = no
        distinguished_name = dn
        [dn]
        CN = mc-server-builder auth server
        ```

        `ext.cnf`:

        ```
        basicConstraints = critical, CA:FALSE
        keyUsage = critical, digitalSignature
        extendedKeyUsage = serverAuth
        subjectAltName = <SANs joined by ", ">
        subjectKeyIdentifier = hash
        authorityKeyIdentifier = keyid, issuer
        ```
     10. **Key:** run `openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out <work>\server.key`.
     11. **CSR:** run `openssl req -new -config <req.cnf> -key <key> -out <work>\server.csr`.
     12. **Serial:** 16 cryptographically random bytes, with the top bit of byte 0 cleared so the
         serial is positive, written as `0x` plus lowercase hex.
     13. **Validity:**
         - Start with `days = floor((now.AddYears(CertValidityYears) - now).TotalDays)`. For
           example, 5 years is 1826 or 1827 days, depending on leap years.
         - Get the ICA's `NotAfter` from `X509Certificate2 <IcaCert>`. Set
           `icaDaysLeft = floor((NotAfter - now).TotalDays)`.
         - If `icaDaysLeft < 1`, fail with `"The ICA certificate <IcaCert> expires on <NotAfter>"`.
         - If `icaDaysLeft < days`, log
           `The ICA expires on <yyyy-MM-dd>: the certificate is valid for <n> days, not <Y> years`
           and set `days = icaDaysLeft`.

         openssl does not cap the validity at the issuer's expiry by itself, which is why the
         script does.
     14. **Password:** read it with `Get-IcaKeyPassword`, then put it into
         `$env:START_AUTH_SERVER_ICA_PASSWORD`, never on the command line.
     15. **Sign:** run
         `openssl x509 -req -in <csr> -CA <IcaCert> -CAkey <IcaKey> -passin env:START_AUTH_SERVER_ICA_PASSWORD -set_serial <serial> -days <days> -sha256 -extfile <ext.cnf> -out <work>\server.crt`.
         Then, in a `finally` block, remove the environment variable and null `$password`.
     16. **Verify:** run `openssl verify -partial_chain -CAfile <IcaCert> <work>\server.crt`. The
         ICA is the trust anchor; it need not chain to a root on this machine.
     17. **Install the files:**
         1. Create `$CertsDir` with `-Force`.
         2. Write `server.crt` as the full chain:
            `<new cert>.TrimEnd() + "\n" + <ICA cert file>.TrimEnd() + "\n"`, UTF-8 without BOM
            (`WriteAllText`).
         3. Copy the key over `server.key` with `-Force`.
     18. Log `Saved server.key and server.crt (SANs: <list>; <days> days) to <CertsDir>`.
4. **Expected thumbprint.** In both cases, set `$expectedThumbprint = Get-CertificateThumbprint $ServerCert`.
5. **nginx listen IP** (only with an IP):
   1. Read nginx.conf (raw).
   2. For each port in `$AuthPort`, `$WebPort`, the pattern is
      `(?m)^(\s*listen\s+)\S+:<port>(\s+ssl\s*;)`. If it does not match, fail with
      `"No 'listen <ip>:<port> ssl;' line in <conf>; re-run create_web_server.py after changing webServer ports"`.
      Otherwise replace every match with `${1}<listenHost>:<port>${2}`.
   3. The `server_name` pattern is `(?m)^(\s*server_name\s+)[^;]*;`. If it does not match, fail with
      `"No 'server_name ...;' line in <conf>; re-run create_web_server.py"`. Otherwise replace every
      match (both servers) with `${1}<listenHost>;`, so `server_name` is the listen IP.
   4. Write the file back, UTF-8 without BOM.

   Then, always, log `nginx listens on <listenHost>:<AuthPort> (Drasl) and <listenHost>:<WebPort> (web content)`.
6. **Web content**, on every start, with or without an IP:
   1. **Published host:** `$pageHost` is `$checkIp` (the listen IP, or the loopback address for
      a wildcard), in brackets for IPv6. `$authUrl = https://<pageHost>:<AuthPort>`,
      `$webUrl = https://<pageHost>:<WebPort>`.
   2. **Certificates.** Create `www\cert`. Parse `$ServerConfig` with `Read-ServerConfig` into
      `$publishValues`. For each pair
      (`certs.rca.cert`, `root-ca.crt`) and (`certs.ica.cert`, `ica.crt`):
      - If the key is missing or empty, warn
        `<key> is not set in <ServerConfig>, so www\cert\<file> is not published` and go on.
      - Resolve it with `Resolve-ConfigPath`. If the file does not exist, or
        `X509Certificate2 <path>` throws, warn
        `<key> (<path>) is not a readable certificate: <base exception message>` and go on. A file
        that holds only a key is refused this way.
      - Otherwise write `www\cert\<file>` (UTF-8, no BOM, LF): `-----BEGIN CERTIFICATE-----`, the
        Base64 of `RawData` in 64-character lines, `-----END CERTIFICATE-----`. Only the
        certificate is exported, never a key, whatever else the source file holds; for a file with
        several certificates, the first. Log `Published <key> as <target> (<Subject>)`.

      When a warning is given and `www\cert\<file>` exists, the warning ends with
      `; keeping the <file> already in <WwwCertDir>` and the file is left as it is. A failure
      here never stops the script.
   3. **Helpers:** `ConvertTo-HtmlText` is `WebUtility.HtmlEncode`. `Get-UrlPath` joins path
      segments with `/`, each through `Uri.EscapeDataString`. `Format-LinkList $Links $Empty`
      returns `<ul>` with one `<li><a href="<url>"><text></a></li>` per link (both HTML-encoded), or
      `<p class="muted"><Empty></p>` when there are none (`''` when `$Empty` is `''`).
   4. **intro.html.** If `$IntroTemplate` is missing, warn
      `<template> does not exist, so <page> is not written; re-run create_web_server.py` and go on.
      Otherwise collect, each sorted by name:
      - **certificates:** `root-ca.crt` and `ica.crt` if they exist in `www\cert`, with the texts
        `root-ca.crt: the root certificate (RCA)` and `ica.crt: the intermediate certificate (ICA)`;
      - **launcher:** the `.exe`, `.jar` and `.sh` files in `www\client`, with the texts
        `<name> (Windows)`, `<name> (any system with Java)` and `<name> (Linux or macOS)`;
      - **modpacks:** the `*.mrpack` files in each folder of `www\modpack`. Folders whose name ends
        in `-admin` give admin packs, the others player packs. The link text is the URL.

      Every URL is `<webUrl>/<Get-UrlPath segments>`. Read the template as UTF-8 and replace its
      first `<!--…-->` comment with
      `<!-- Generated by start-auth-server.ps1 from intro.template.html on every start. Changes here are overwritten. -->`.
      Then replace each placeholder by plain string replacement:

      | Placeholder | Value |
      |---|---|
      | `{{SERVER_NAME}}` | `$ServerName`, HTML-encoded |
      | `{{HOST}}` | `$pageHost`, HTML-encoded |
      | `{{UPDATED}}` | the local time, `yyyy-MM-dd HH:mm` |
      | `{{MC_ADDRESS}}` | `<pageHost>:<McPort>` |
      | `{{AUTH_HOST}}` | `<pageHost>:<AuthPort>`, as the launcher shows the auth server |
      | `{{AUTH_URL}}`, `{{INJECTOR_URL}}`, `{{WEB_URL}}` | `$authUrl`, `<authUrl>/authlib-injector`, `$webUrl`, HTML-encoded |
      | `{{CERT_LINKS}}` | the certificate list, or `The certificates are not published yet: ask the server admin.` |
      | `{{CLIENT_LINKS}}` | the launcher list, or `''`. The template always links `<webUrl>/client/` itself, since `create_mc_client.py` can publish the launcher after a start |
      | `{{PLAYER_MODPACK_LINKS}}` | the player packs, or `No modpack is published yet: ask the server admin.` |
      | `{{ADMIN_MODPACK_LINKS}}` | the admin packs, or `No admin modpack is published.` |

      If any `\{\{[A-Z_]+\}\}` is left, warn `Unknown placeholders left in <page>: <list>`. Write
      `www\intro.html` (UTF-8, no BOM) and log `Wrote <page> (<webUrl>/intro.html)`.

   The template (`src/intro.template.html`) explains, in order: installing the certificates
   (download; Windows with `certutil -user -addstore`, macOS with `security`; Java with
   `keytool -importcert -cacerts` for the launcher's and the game's Java), getting the launcher,
   creating a Drasl account in the browser from an invite link (not in the launcher), adding the
   auth server in the launcher (*Account List* → *New Auth Server* with
   `<authUrl>/authlib-injector`, *Next >*, *Finish*) and logging in through it (the server under
   *Add Account*, *Username*, *Password*, *Log in*; not *Offline*, which the server refuses), installing the modpack into the
   **Current** game directory (*All Instances*, then *Install Modpack* → *Download from URL* with
   the `.mrpack` URL), and joining the Minecraft server.
7. **Drasl:**
   - If `Get-OwnProcess 'drasl' $DraslExe` finds a process, log
     `Drasl is already running (PID <first id>)`.
   - Otherwise:
     1. Create `drasl\logs`.
     2. Build the command line
        ``/d /c ""<DraslExe>" -config config.toml 1>"<logs>\drasl.out.log" 2>"<logs>\drasl.err.log""``.
     3. Start it with `Start-Process -FilePath $env:ComSpec -ArgumentList <that> -WorkingDirectory <DraslDir> -WindowStyle Hidden -PassThru`.
        cmd does the redirection. Each start truncates the logs.
     4. Poll `Test-TcpPort $DraslHost $DraslPort` every 500 ms, for up to 30 s:
        - if the cmd wrapper has exited, fail with
          `"Drasl exited (code <ExitCode>). Last lines of <err log>:\n<last 15 lines>"`
          (cmd /c passes on Drasl's exit code);
        - after the deadline, fail with `"Drasl is not listening on <host>:<port> after 30s"`.
     5. Log `Started Drasl (PID <ids joined by ', '>); logs in <DraslLogDir>`.

   Then, always, log `Drasl is listening on <host>:<port>`.
8. **nginx:**
   - If nginx is running (`Get-OwnProcess`) and there is no new IP, log `nginx is already running`.
   - Otherwise, `Push-Location $NginxDir` (popped in a `finally` block):
     1. If nginx is running, log `Stopping the running nginx, so it picks up the new certificate and IP`.
        Run `& $NginxExe -s stop 2>&1 | Out-Null` with the error preference set to `Continue`
        (a fast stop, not a quit). Poll every 300 ms for up to 15 s until no own nginx process is
        left; otherwise fail with `'nginx did not stop within 15s'`.
     2. Run `Start-Process -FilePath $NginxExe -WorkingDirectory $NginxDir -WindowStyle Hidden`.
     3. After the pop, wait 1 s. If no own nginx process is running, fail with
        `"nginx did not start. Last lines of <nginx>\logs\error.log:\n<last 15 lines>"`.
     4. Log `Started nginx`.

     The config is not tested with `nginx -t` first.
9. **Checks.** Run `Test-Https $checkIp <port> $expectedThumbprint` for `$AuthPort`, then
   `$WebPort`. `Test-Https` works like this:
   1. The host part is `[addr]` for IPv6, otherwise `addr`. The URL is `https://<host>:<port>/`.
   2. The certificate callback records the server certificate (`X509Certificate2`) into a closure
      state and returns `$true`. The certificate is not validated against the Windows store,
      which may not trust the ICA; it is compared by thumbprint instead.
   3. Create `TcpClient($Address.AddressFamily)`. If `ConnectAsync(...).Wait(5000)` is false,
      return `FAIL <url> - connection timed out`.
   4. Create `SslStream(stream, $false, callback)` with `ReadTimeout` and `WriteTimeout` of
      5000 ms. Call `AuthenticateAsClient(<address string>, $null, [SslProtocols]12288 /*Tls13*/, $false)`.
      Only TLS 1.3 is offered and revocation is not checked.
   5. If the recorded thumbprint differs, return
      `FAIL <url> - served certificate <tp> is not the one in <ServerCert> (<expected>)`.
   6. Send `GET / HTTP/1.1\r\nHost: <host>:<port>\r\nConnection: close\r\n\r\n` and read one line.
   7. If the line matches `^HTTP/\d\.\d (\d{3})` with a status below 400, return
      `OK   <url> - <status line>, TLS 1.3, expected certificate`. Otherwise return `FAIL <url> - <line>`.
   8. Any exception returns `FAIL <url> - <message>[ <inner message>]`. The client is always closed.

   Each result is printed as `[start-auth-server] <result>`, green for OK and red for FAIL. Both
   ports are always checked. If either failed, the script exits 1. Otherwise it logs
   `Drasl and the web content server are up` and exits 0.

**Exit codes:**

- 0: success.
- 1: any `Stop-WithError` or a failed check.
- Any uncaught terminating error (because of `ErrorActionPreference = 'Stop'`) is printed by
  PowerShell, and `-File` returns 1.

### 7.3 stop-auth-server.ps1

The header is a generated-file comment line, then comment help:

- `.SYNOPSIS`: stops what the start script started, in reverse order.
- `.DESCRIPTION`: (1) a graceful `nginx -s quit`, forced after 15 s; (2) stops Drasl. Only this
  folder's processes are stopped; nothing running is not an error.
- One `.EXAMPLE`.

The script:

- Declares `[CmdletBinding()] param([string]$ServerConfig = '')`. `stop-servers.ps1` passes it as
  it does to the start script; stopping needs no setting from it, so it is not read. Then `Set-StrictMode -Version Latest` and
  `$ErrorActionPreference = 'Stop'`.
- Uses these paths: `$ServerDir = $PSScriptRoot`, `$NginxDir = nginx`, `$NginxExe = nginx\nginx.exe`,
  `$DraslExe = drasl\drasl.exe`.
- Has the same `Write-Step` and `Stop-WithError` helpers as the start script, with the prefix
  `[stop-auth-server]`, and the same `Get-OwnProcess`.
- `Wait-ForExit $Name $Path $Seconds` polls every 300 ms. It returns true once no own process is
  left, or false after the deadline.
- `Stop-Forcefully $Name $Path` runs `Stop-Process -Id <id> -Force -EA SilentlyContinue` for each
  own process. If `Wait-ForExit` with 10 s returns false, it fails with
  `"<Name> (<Path>) is still running"`.

Steps:

1. **nginx.**
   - If no own nginx process is running, log `nginx is not running`.
   - Otherwise:
     1. Log `Stopping nginx (graceful quit)`.
     2. In `Push-Location $NginxDir`, run `& $NginxExe -s quit 2>&1 | Out-Null` with the error
        preference set to `Continue`. The working folder matters because `nginx -s` finds its pid
        file relative to its prefix.
     3. If `Wait-ForExit 'nginx' $NginxExe 15` returns false, log
        `nginx did not quit within 15s; stopping it forcefully` and run `Stop-Forcefully`.
     4. Log `Stopped nginx`.
2. **Drasl.**
   - If no own Drasl process is running, log `Drasl is not running`.
   - Otherwise, log `Stopping Drasl (PID <ids>)`, run `Stop-Forcefully 'drasl' $DraslExe` (Drasl
     has no graceful stop command), and log `Stopped Drasl`.

Exit code: 0, or 1 on `Stop-WithError` or an uncaught error.

## 8. Re-run behaviour

The script is safe to re-run.

**nginx:**

- If the installed version equals the latest stable one, nothing is downloaded or extracted.
- A cached zip in `build/` is reused.
- An upgrade overwrites nginx's own files and keeps `certs/` and any other added file.
- If nginx is running during an upgrade, the copy can fail with a `PermissionError`: stop nginx
  and re-run.

**nginx.conf:**

- It is always regenerated, keeping the listen host found in the existing file.
- The host is read before nginx is installed or upgraded, so an upgrade, which replaces
  `conf/nginx.conf` with the stock one, keeps it too. `start-servers.ps1` passes an IP only when it
  changes, so a reset to 127.0.0.1 would leave the auth and web ports unreachable from the LAN.

**Scripts:**

- Both scripts are always rewritten.
- Re-run the script after changing `webServer`, `auth_server.config.ListenAddress`, the Minecraft
  server's `motd` or `server-port`, because these values are written into the start script.
  openssl is looked up on `PATH` on every run that issues a certificate, so installing or moving it
  needs no re-run. `intro.template.html` is copied again on every run.
- The ICA paths are not written into the script, so changing them needs no re-run.
- `www/cert` and `www/intro.html` are rewritten by every start, so a new launcher, modpack or
  certificate shows up at the next start.

**`server-config.yaml`:**

- An existing `certs` section is never touched, even if its values are null or wrong.
- A top-level `ica` section is moved into `certs` once, with its values; its comments are lost.
- Other sections and comments are kept byte for byte: the file is only appended to, or has that
  one block replaced.

**Old scripts:** deleted from `server/` on every run where they exist.

**Generated scripts:**

- `start-auth-server.ps1` without an IP keeps the key, certificate and listen IP, leaves a running
  Drasl and nginx running, and re-checks both ports.
- `start-auth-server.ps1` with an IP always issues a new key and certificate (a new random serial)
  and restarts nginx.
- `stop-auth-server.ps1` is idempotent.

## 9. Error handling

**Python:**

- A `BuildError` is printed as `[create_web_server] ERROR: <message>` and the script returns 1,
  with no traceback.
- Other exceptions propagate as a traceback (exit 1).

| Condition | Behaviour / message |
|-----------|---------------------|
| Not Windows | `ERROR: create_web_server.py installs the Windows build of nginx; run it on Windows`, exit 1 |
| No "Stable version" on the page | `Could not find the 'Stable version' section on https://nginx.org/en/download.html` |
| No zip link in the stable section | `Could not find the stable Windows zip on https://nginx.org/en/download.html` |
| Zip lacks the exe | `nginx-<v>.zip does not contain nginx-<v>/nginx.exe` |
| nginx files locked | `Could not replace nginx files (<error>); stop nginx and re-run` |
| Bad webServer value | `webServer.<key> must be a positive whole number, not <repr>` |
| Port > 65535 | `webServer.<key> <n> is not a valid port` |
| Equal ports | `webServer.authPort and webServer.webPort must differ` |
| ListenAddress missing | `auth_server.config.ListenAddress is not set in <CONFIG_PATH>` |
| ListenAddress malformed | `auth_server.config.ListenAddress <repr> is not host:port` |
| Placeholder left in the template | `Unfilled placeholders in the start script template: [...]` |
| openssl not on `PATH` | warning only: `  openssl is not on PATH here: start-auth-server.ps1 needs it to issue a certificate` |
| Network failure, HTTP error, missing config.yaml, YAML syntax error | uncaught exception, traceback |

A failed download leaves `<zip>.part` behind; it is overwritten on the next try.

**start-auth-server.ps1** (every message is prefixed `[start-auth-server] ERROR: `, printed in red,
and followed by exit 1):

| Condition | Message |
|-----------|---------|
| nginx.exe, nginx.conf or drasl.exe missing | `<path> does not exist` |
| No IP and no listen line | `No 'listen <ip>:<AuthPort> ssl;' line in <conf>; re-run create_web_server.py` |
| Not an IP | `'<ListenIp>' is not an IP address` |
| No IP and no key or cert | `There is no server key and certificate in <CertsDir> yet: pass the IP to listen on` |
| openssl not on `PATH` (with an IP) | `openssl was not found on PATH; install it to issue the server certificate` |
| server-config.yaml missing | `<ServerConfig> does not exist; run src/create_servers.py` |
| Unparsable YAML line | `Cannot read this line of <path>: <line>` |
| ICA key not set | `<certs.ica.key \| certs.ica.keyPasswordDpapiFile \| certs.ica.cert> is not set in <ServerConfig>; set the certs paths there` |
| ICA file or openssl missing | `<path> does not exist` |
| DPAPI file missing | `certs.ica.keyPasswordDpapiFile <File> does not exist` |
| DPAPI decrypt failed | `Could not decrypt <File> with DPAPI as <USERNAME>. It must be created by this user, as ConvertFrom-SecureString text or a raw DPAPI blob.` |
| openssl non-zero exit | `<What> failed:` plus the output, where What is `openssl genpkey`, `openssl req`, `openssl x509 (signing with the ICA)` or `openssl verify` |
| ICA expired or < 1 day left | `The ICA certificate <IcaCert> expires on <NotAfter>` |
| No PEM in server.crt | `<path> holds no PEM certificate` |
| Listen line for a port missing | `No 'listen <ip>:<port> ssl;' line in <conf>; re-run create_web_server.py after changing webServer ports` |
| `server_name` line missing | `No 'server_name ...;' line in <conf>; re-run create_web_server.py` |
| Drasl exited | `Drasl exited (code <n>). Last lines of <err log>:` plus 15 lines |
| Drasl not listening | `Drasl is not listening on <host>:<port> after 30s` |
| nginx won't stop | `nginx did not stop within 15s` |
| nginx didn't start | `nginx did not start. Last lines of <error.log>:` plus 15 lines |
| Port check failed | `[start-auth-server] FAIL <url> - <reason>` in red; exit 1 after both checks |

**stop-auth-server.ps1:**

| Condition | Message |
|-----------|---------|
| Process survives the forced stop for 10 s | `[stop-auth-server] ERROR: <name> (<path>) is still running`, exit 1 |
| Nothing running | `nginx is not running` / `Drasl is not running`; not an error |

## 10. Constraints and invariants

**Security:**

- The ICA paths are never written into `config.yaml`, the generated scripts, or nginx.conf. The
  Python script never reads them. The start script reads them at run time from the git-ignored
  `server-config.yaml` next to `<authServer>`. Python only appends null placeholders, when the
  section is missing, or moves an old `ica` section's values into `certs`.
- Only certificates are published: the start script exports `RawData` of the configured
  `certs.rca.cert` and `certs.ica.cert` files as PEM, so a misconfigured path to a key file publishes
  nothing.
- The ICA key password is never on a command line or on disk in plain text. It goes from DPAPI to
  an environment variable used by `-passin env:`, and is removed right after signing.
- The temporary key and CSR are in a per-run temp folder that is deleted in a `finally` block.
- **TLS 1.3 only:** in nginx (`ssl_protocols TLSv1.3`) and in the checks (`SslProtocols` 12288).
  There is no plain-HTTP listener.
- `X-Forwarded-For` is overwritten with `$remote_addr`, so clients cannot spoof Drasl's
  rate-limit key.

**Certificate design:**

- The SAN holds only the listen IP. Clients, Drasl's BaseURL and the checks all use that IP. An ICA
  with name constraints (for example, permitted `IP:192.168.1.0/24` only) would reject a
  certificate that also names `localhost` or another name.
- A wildcard listen IP (`0.0.0.0` or `::`) cannot be a name, so it gets the loopback names
  instead.
- The CN is a plain label (`mc-server-builder auth server`). OpenSSL checks a host-name-like CN
  against the ICA's DNS name constraints.
- The certificate is an EC P-256 key with SHA-256, `CA:FALSE`, `digitalSignature` and
  `serverAuth`, signed directly by the ICA. `server.crt` is the full chain: the leaf, then the ICA.
- The validity never exceeds the ICA's expiry.

**Drasl gets its own port, not a path:** Drasl mounts some routes at `/` regardless of its BaseURL
path, so it cannot live under a sub-path of the web server.

**PowerShell pitfalls the templates avoid deliberately:**

- **Variable names are case-insensitive.** The parsed config is `$configValues`, not
  `$serverConfig`, which would overwrite `$ServerConfig` (the path).
- **Native stderr** under `ErrorActionPreference = 'Stop'` becomes a terminating error in
  PowerShell 5.1. `Invoke-Native` and the `nginx -s` calls set `Continue` and merge stderr with
  `2>&1`, then check `$LASTEXITCODE` themselves.
- **Inherited handles.** Drasl is started through `cmd /d /c` with the redirection done by cmd.
  `Start-Process -RedirectStandardOutput` would let Drasl inherit the script's own output handle,
  so anything capturing that output (a pipe, `Tee-Object`, a scheduled task) would wait until
  Drasl exits.
- **Single-item arrays:** `Get-OwnProcess` returns `,@(...)`, so `.Count` works under StrictMode.
- **IPv4-only TcpClient:** `TcpClient` is constructed with an explicit address family, because the
  default constructor only speaks IPv4.
- **The X509Certificate2 byte-array constructor** is called as `(, $der)`, so PowerShell does not
  splat the array into arguments.
- **Encoding:** the scripts are written with a UTF-8 BOM, because PowerShell 5.1 reads BOM-less
  files as ANSI. Files written by the scripts (nginx.conf, server.crt) use `UTF8Encoding($false)`
  (no BOM), because nginx and openssl do not expect one.
- **Placeholder values** are escaped for single-quoted strings (`'` → `''`).

**Process ownership:** the scripts only treat, stop or count processes whose `Path` equals this
folder's `nginx.exe` or `drasl.exe`. Other nginx or Drasl instances on the machine are ignored.

**Relative layout:** the start script locates `server-config.yaml` relative to itself (always
`..\server-config.yaml`, since that file is in `<authServer>`'s parent folder, unless the drives
differ), and every other path is relative to `$PSScriptRoot`. The installation folders can therefore move together
without regenerating the script, unless the drives differ.

**Python never starts nginx or Drasl and never touches `certs/` contents.**

## 11. Acceptance checks

1. On a clean checkout with a valid `config.yaml`, running the script exits 0, and:
   - `<authServer>/nginx/nginx.exe` reports the version listed under "Stable version" on
     nginx.org;
   - `build/nginx-<v>.zip` exists;
   - `certs/` and `www/` exist.
2. `nginx.conf` contains `listen 127.0.0.1:20085 ssl;` and `listen 127.0.0.1:20095 ssl;` (with the
   defaults), `ssl_protocols TLSv1.3;`, `ssl_certificate ../certs/server.crt;`,
   `ssl_certificate_key ../certs/server.key;`, `root ../www;`,
   `proxy_pass http://127.0.0.1:25585;` (for `ListenAddress: 127.0.0.1:25585`) and
   `client_max_body_size 8m;`.
3. Change the listen lines to `192.168.1.3` and re-run (same nginx version): the listen lines keep
   `192.168.1.3` and both `server_name` lines are `192.168.1.3`. The same holds after an nginx upgrade (simulate one with an `install_nginx` that
   overwrites `conf/nginx.conf` with a file that has only `listen 80;`).
4. Run the script twice: the second run logs `nginx <v> is already in …` and downloads nothing.
5. Both `.ps1` files start with the bytes `EF BB BF`, use CRLF, and contain no `@@…@@`. The start
   script has `$AuthPort = 20085`, `$WebPort = 20095`, `$CertValidityYears = 5`,
   `$DraslHost = '127.0.0.1'` and `$DraslPort = 25585`, and no path to `server-config.yaml`.
6. Neither generated script nor nginx.conf contains any ICA path; `grep` for the configured ICA
   values finds nothing.
7. With no `server-config.yaml` in `<authServer>`'s parent folder (default `server/`), the run
   creates it with the header and a `certs` section of four nulls. With an existing file that has
   `subnet:` and `webServer:` but no `certs` or `ica`, the run appends the section and leaves the
   rest identical. With a top-level `ica` section holding `key`, `keyPasswordDpapiFile` and
   `cert`, the run replaces it in place with `certs`, the same three values under `certs.ica`
   and `certs.rca.cert: null`, and the other blocks unchanged. A second run leaves the file
   unchanged and the log says `keeping it`. `Read-ServerConfig` on the result gives
   `certs.ica.key`, `certs.ica.keyPasswordDpapiFile`, `certs.ica.cert` and `certs.rca.cert`, and
   still `subnet`, `webServer.authPort`, `mcServer.path` and `authServer.path`.
8. Each of these makes the script exit 1 with the matching message from §9:
   `webServer.authPort: 0`, `webServer.webPort: "x"`, `webServer.authPort: true`, equal ports, a
   port of 70000, a missing `ListenAddress`, or `ListenAddress: localhost`.
9. Create `server/start-auth-server.ps1`; a run deletes it and logs `Removed …`.
10. `start-auth-server.ps1 -ServerConfig <file> <IP>` with valid ICA settings:
    - `server.crt` holds two PEM certificates. The first has CN `mc-server-builder auth server`,
      SAN `IP Address:<IP>` only, EKU serverAuth, and an expiry no later than the ICA's.
    - `openssl verify -partial_chain -CAfile <ica> server.crt` succeeds.
    - Both listen lines show `<IP>`, and both `server_name` lines are `server_name  <IP>;`.
    - Both checks print `OK … TLS 1.3, expected certificate`, and the exit code is 0.
11. `start-auth-server.ps1` without an IP right after that keeps the certificate (the same
    thumbprint), does not restart nginx (`nginx is already running`), and passes the checks.
12. `start-auth-server.ps1` without `-ServerConfig` exits 1 with `Pass the path of server-config.yaml
    with -ServerConfig`, and with a path that does not exist with `does not exist`. With
    `-ServerConfig <file>`, `start-auth-server.ps1 1` and `start-auth-server.ps1 abc` exit 1 with `is not an IP address`.
    `start-auth-server.ps1 0.0.0.0` issues SANs `IP:127.0.0.1, IP:::1, DNS:localhost` and checks on
    `127.0.0.1`.
13. Without a `certs.ica` value, `start-auth-server.ps1 <IP>` exits 1 with
    `certs.ica.key is not set in …; set the certs paths there`.
14. With `certs.rca.cert` and `certs.ica.cert` set, any start writes `www/cert/root-ca.crt` and `ica.crt`,
    each with the same SHA-256 fingerprint as its source (`openssl x509 -noout -fingerprint -sha256`).
    With `certs.rca.cert` pointing at a private key file, the start warns `is not a readable
    certificate`, publishes no `root-ca.crt`, and goes on.
15. Any start writes `www/intro.html` with no `{{…}}` left, the URLs on the given IP (for example
    `https://<IP>:20085/authlib-injector` and `<IP>:20065`), one link per launcher file and per
    `.mrpack`, with the `-admin` packs under "Admins only".
16. `stop-auth-server.ps1` stops nginx, then Drasl. A second run prints `nginx is not running` and
    `Drasl is not running` and exits 0. An nginx or drasl process started from another folder is
    left running.
