"""Set up nginx under <authServer>: TLS in front of the Drasl auth server, and a web server for <authServer>/www.

<authServer> is installation.authServer in src/config.yaml (default server/auth-server).

Steps:
  1. Find the latest stable nginx version on nginx.org.
  2. Download the Windows zip into build/ and extract it into <authServer>/nginx.
  3. Write <authServer>/nginx/conf/nginx.conf with two TLS servers, on the ports in the webServer
     section of src/config.yaml:
       - webServer.authPort (default 20085): reverse proxy to Drasl, at the ListenAddress in
         auth_server.config.
       - webServer.webPort (default 20095): serves <authServer>/www with directory listing on.
     Both use the server key and certificate at the predefined paths
     <authServer>/nginx/certs/server.key and server.crt. The current listen IP is kept, and is
     also the server_name.
  4. Write <authServer>/start-auth-server.ps1, which takes an optional IP to listen on and:
       - with an IP: generates server.key and server.crt (full chain), signed by the ICA (with
         openssl), into <authServer>/nginx/certs, and sets that IP in the listen and server_name
         lines of nginx.conf;
         without one: keeps the key, certificate and listen IP it has;
       - publishes the root CA and ICA certificates (certs.rca.cert, certs.ica.cert) as
         <authServer>/www/cert/root-ca.crt and ica.crt, and fills <authServer>/intro.template.html
         (a copy of src/intro.template.html) into <authServer>/www/intro.html, a guide for
         players with this IP's URLs, on every start;
       - starts Drasl (<authServer>/drasl), and starts nginx (restarting it if given an IP);
       - checks that both ports answer over TLS 1.3 with that certificate.
     Deciding whether the IP changed is up to the caller (start-servers.ps1, next to <authServer>).
     The webServer settings, Drasl's ListenAddress and the openssl path are written into it; it
     does not read config.yaml. Re-run this script after changing them. The CA paths are read
     at run time from the certs section of the server-config.yaml given with -ServerConfig, which
     start-servers.ps1 passes.
  5. Write <authServer>/stop-auth-server.ps1, which stops what the start script started, in
     reverse order: nginx (graceful quit, forced after 15s), then Drasl.
  6. Copy src/intro.template.html to <authServer>/intro.template.html.
  7. Add a certs section with null values to server-config.yaml (next to <authServer>) if it has none;
     set the CA paths there: certs.rca.cert (the root CA certificate) and certs.ica.key,
     keyPasswordDpapiFile and cert. An existing certs section is kept as it is. A top-level ica
     section (the layout before certs) is moved to certs.ica, keeping its values.

<authServer>/nginx/conf/nginx.conf is generated: change the settings below (or NGINX_CONF) instead.

Start everything with:
  powershell -ExecutionPolicy Bypass -File server\\start-servers.ps1

Usage:
  D:\\develop\\py-envs\\mc\\python.exe src/create_web_server.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import yaml

from installation import BUILD_DIR, CONFIG_PATH, ROOT_DIR, SRC_DIR, installation_dirs, servers_dir, windows_relative

# The auth scripts' location before installation.authServer existed; removed when regenerating.
OLD_SCRIPTS = [ROOT_DIR / "server" / "start-auth-server.ps1", ROOT_DIR / "server" / "stop-auth-server.ps1"]

# Set from installation.authServer in config.yaml by configure().
AUTH_DIR = Path()
NGINX_DIR = Path()
CERTS_DIR = Path()
SERVER_KEY = Path()
SERVER_CERT = Path()
WWW_DIR = Path()
START_SCRIPT = Path()
STOP_SCRIPT = Path()
SERVER_CONFIG = Path()  # next to AUTH_DIR, in its parent folder
INTRO_TEMPLATE = Path()  # copy of INTRO_TEMPLATE_SOURCE that start-auth-server.ps1 fills into www/intro.html

INTRO_TEMPLATE_SOURCE = SRC_DIR / "intro.template.html"


def configure(config: dict) -> None:
    global AUTH_DIR, NGINX_DIR, CERTS_DIR, SERVER_KEY, SERVER_CERT, WWW_DIR, START_SCRIPT, STOP_SCRIPT, SERVER_CONFIG
    global INTRO_TEMPLATE
    dirs = installation_dirs(config)
    AUTH_DIR = dirs["authServer"]
    SERVER_CONFIG = servers_dir(dirs) / "server-config.yaml"
    NGINX_DIR = AUTH_DIR / "nginx"
    CERTS_DIR = NGINX_DIR / "certs"
    SERVER_KEY = CERTS_DIR / "server.key"
    SERVER_CERT = CERTS_DIR / "server.crt"
    WWW_DIR = AUTH_DIR / "www"
    START_SCRIPT = AUTH_DIR / "start-auth-server.ps1"
    STOP_SCRIPT = AUTH_DIR / "stop-auth-server.ps1"
    INTRO_TEMPLATE = AUTH_DIR / "intro.template.html"

# nginx settings. Both servers are TLS only; their ports are in the webServer section of config.yaml.
DEFAULT_LISTEN_IP = "127.0.0.1"  # for a new nginx.conf; start-auth-server.ps1 sets the IP it is given
DEFAULT_AUTH_PORT = 20085        # webServer.authPort: reverse proxy to Drasl
DEFAULT_WEB_PORT = 20095         # webServer.webPort: serves WWW_DIR
DEFAULT_CERT_VALIDITY_YEARS = 5  # webServer.certValidityYears
DEFAULT_MC_PORT = 25565          # Minecraft's own default server-port, for intro.html
DRASL_BODY_LIMIT = "8m"  # matches Drasl's default BodyLimit.SizeLimitKiB (8192)

NGINX_DOWNLOAD_PAGE = "https://nginx.org/en/download.html"
NGINX_DOWNLOAD = "https://nginx.org/download"
USER_AGENT = "mc-server-builder"


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[create_web_server] {message}", flush=True)


def _open(url: str, timeout: int = 60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)


# --- nginx -----------------------------------------------------------------------


def latest_nginx_version() -> str:
    with _open(NGINX_DOWNLOAD_PAGE) as response:
        page = response.read().decode("utf-8", errors="replace")
    start = page.find("Stable version")
    if start < 0:
        raise BuildError(f"Could not find the 'Stable version' section on {NGINX_DOWNLOAD_PAGE}")
    # The stable section comes right after its heading; the next heading ends it.
    end = page.find("<h4>", start + 1)
    match = re.search(r"/download/nginx-(\d+\.\d+\.\d+)\.zip", page[start : end if end > 0 else None])
    if not match:
        raise BuildError(f"Could not find the stable Windows zip on {NGINX_DOWNLOAD_PAGE}")
    return match.group(1)


def installed_nginx_version() -> str | None:
    exe = NGINX_DIR / "nginx.exe"
    if not exe.exists():
        return None
    result = subprocess.run([str(exe), "-v"], cwd=NGINX_DIR, capture_output=True, text=True)
    match = re.search(r"nginx/(\S+)", result.stderr + result.stdout)
    return match.group(1) if match else None


def install_nginx(version: str) -> None:
    if installed_nginx_version() == version:
        log(f"nginx {version} is already in {NGINX_DIR}")
        return

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    archive = BUILD_DIR / f"nginx-{version}.zip"
    if not archive.exists():
        url = f"{NGINX_DOWNLOAD}/{archive.name}"
        log(f"Downloading {url}")
        tmp = archive.with_name(archive.name + ".part")
        with _open(url, timeout=120) as response, open(tmp, "wb") as out:
            shutil.copyfileobj(response, out)
        tmp.replace(archive)

    log(f"Extracting {archive.name} into {NGINX_DIR}")
    with tempfile.TemporaryDirectory(dir=BUILD_DIR) as tmp_dir, zipfile.ZipFile(archive) as zf:
        zf.extractall(tmp_dir)
        top = Path(tmp_dir) / f"nginx-{version}"  # the zip has one top folder, nginx-<version>
        if not (top / "nginx.exe").exists():
            raise BuildError(f"{archive.name} does not contain nginx-{version}/nginx.exe")
        try:
            # Overwrites nginx's own files; certs/ and anything else added later are kept.
            shutil.copytree(top, NGINX_DIR, dirs_exist_ok=True)
        except PermissionError as error:
            raise BuildError(f"Could not replace nginx files ({error}); stop nginx and re-run") from error


# --- config ---------------------------------------------------------------------------


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def drasl_upstream(config: dict) -> str:
    """Return host:port where Drasl listens, from auth_server.config.ListenAddress in config.yaml."""
    address = ((config.get("auth_server") or {}).get("config") or {}).get("ListenAddress")
    if not address:
        raise BuildError(f"auth_server.config.ListenAddress is not set in {CONFIG_PATH}")
    host, sep, port = str(address).rpartition(":")
    if not sep or not port.isdigit():
        raise BuildError(f"auth_server.config.ListenAddress {address!r} is not host:port")
    # Drasl listening on all interfaces is still reached locally.
    if host in ("", "0.0.0.0", "[::]", "::"):
        host = "127.0.0.1"
    return f"{host}:{port}"


def web_server_settings(config: dict) -> dict:
    """The webServer section of config.yaml, with defaults for missing or null values."""
    section = config.get("webServer") or {}
    defaults = {
        "authPort": DEFAULT_AUTH_PORT,
        "webPort": DEFAULT_WEB_PORT,
        "certValidityYears": DEFAULT_CERT_VALIDITY_YEARS,
    }
    settings = {}
    for key, default in defaults.items():
        value = section.get(key)
        value = default if value is None else value
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise BuildError(f"webServer.{key} must be a positive whole number, not {value!r}")
        settings[key] = value
    for key in ("authPort", "webPort"):
        if settings[key] > 65535:
            raise BuildError(f"webServer.{key} {settings[key]} is not a valid port")
    if settings["authPort"] == settings["webPort"]:
        raise BuildError("webServer.authPort and webServer.webPort must differ")
    return settings


def intro_settings(config: dict) -> dict:
    """The server's name (its motd) and game port, for intro.html, from minecraft.server.properties."""
    properties = ((config.get("minecraft") or {}).get("server") or {}).get("properties") or {}
    port = properties.get("server-port")
    if port is None:
        port = DEFAULT_MC_PORT
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise BuildError(f"minecraft.server.properties.server-port {port!r} is not a valid port")
    return {"serverName": str(properties.get("motd") or "Minecraft"), "mcPort": port}


# --- nginx.conf ------------------------------------------------------------------------


def nginx_path(target: Path, base: Path) -> str:
    """target relative to base, with forward slashes; absolute if no relative path exists."""
    try:
        return Path(os.path.relpath(target, base)).as_posix()
    except ValueError:  # different drives on Windows
        return target.resolve().as_posix()


NGINX_CONF = """\
# Generated by src/create_web_server.py. Changes here are overwritten.
#
# Relative paths: nginx resolves ssl_certificate* against the conf folder,
# and root against its prefix, the folder nginx.exe is started from (<authServer>/nginx).

worker_processes  1;

error_log  logs/error.log;
pid        logs/nginx.pid;

events {{
    worker_connections  1024;
}}

http {{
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
    server {{
        listen       {auth_listen} ssl;
        http2        on;
        server_name  {server_name};

        client_max_body_size  {body_limit};

        location / {{
            proxy_pass        http://{upstream};
            proxy_set_header  Host               $http_host;
            proxy_set_header  X-Forwarded-Proto  https;
            # Drasl trusts X-Forwarded-For for rate limiting: overwrite it with the real
            # client address so clients cannot send their own.
            proxy_set_header  X-Forwarded-For    $remote_addr;
            proxy_set_header  X-Real-IP          $remote_addr;
        }}
    }}

    # Web content: <authServer>/www, with directory listing.
    server {{
        listen       {web_listen} ssl;
        http2        on;
        server_name  {server_name};

        root  {root};

        location / {{
            autoindex             on;
            autoindex_exact_size  off;
            autoindex_localtime   on;
        }}
    }}
}}
"""


def current_listen_host(conf: Path) -> str:
    """The host nginx.conf listens on now ("192.168.1.3" or "[::1]"), or DEFAULT_LISTEN_IP.

    start-auth-server.ps1 sets it, and start-servers.ps1 passes a new IP only when it changes
    (lastIp), so regenerating nginx.conf must keep it. Read it before install_nginx:
    an nginx install or upgrade replaces nginx.conf with the stock one from the zip.
    """
    if conf.exists():
        match = re.search(r"^\s*listen\s+(\S+):\d+\s+ssl\s*;", conf.read_text(encoding="utf-8"), re.M)
        if match:
            return match.group(1)
    return DEFAULT_LISTEN_IP


def write_nginx_conf(settings: dict, upstream: str, listen_host: str) -> None:
    WWW_DIR.mkdir(parents=True, exist_ok=True)
    CERTS_DIR.mkdir(parents=True, exist_ok=True)

    conf_dir = NGINX_DIR / "conf"
    auth_listen = f"{listen_host}:{settings['authPort']}"
    web_listen = f"{listen_host}:{settings['webPort']}"
    text = NGINX_CONF.format(
        auth_listen=auth_listen,
        web_listen=web_listen,
        upstream=upstream,
        body_limit=DRASL_BODY_LIMIT,
        server_name=listen_host,  # start-auth-server.ps1 keeps it the same as the listen IP
        cert=nginx_path(SERVER_CERT, conf_dir),
        key=nginx_path(SERVER_KEY, conf_dir),
        root=nginx_path(WWW_DIR, NGINX_DIR),
    )
    (conf_dir / "nginx.conf").write_text(text, encoding="utf-8")
    log(f"Wrote {conf_dir / 'nginx.conf'}")
    log(f"  https://{auth_listen}/ -> Drasl at http://{upstream}")
    log(f"  https://{web_listen}/ -> {WWW_DIR}")


# --- start-auth-server.ps1 ---------------------------------------------------------------


def find_openssl() -> str:
    # Prefer the openssl that comes with this Python environment (conda: Library/bin).
    bundled = Path(sys.prefix) / "Library" / "bin" / "openssl.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("openssl") or ""


def write_start_script(settings: dict, upstream: str, intro: dict) -> None:
    openssl = find_openssl()
    drasl_host, _, drasl_port = upstream.rpartition(":")
    values = {
        "OPENSSL": openssl,
        "AUTH_PORT": str(settings["authPort"]),
        "WEB_PORT": str(settings["webPort"]),
        "CERT_VALIDITY_YEARS": str(settings["certValidityYears"]),
        "DRASL_HOST": drasl_host,
        "DRASL_PORT": drasl_port,
        "SERVER_NAME": intro["serverName"],
        "MC_PORT": str(intro["mcPort"]),
    }
    text = START_SCRIPT_TEMPLATE
    for name, value in values.items():
        # Values go into single-quoted PowerShell strings (or are numbers): double any quote.
        text = text.replace(f"@@{name}@@", value.replace("'", "''"))
    leftover = re.findall(r"@@\w+@@", text)
    if leftover:
        raise BuildError(f"Unfilled placeholders in the start script template: {leftover}")

    # BOM: Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
    START_SCRIPT.write_text(text, encoding="utf-8-sig", newline="\r\n")
    log(f"Wrote {START_SCRIPT}")
    if not openssl:
        log("  openssl was not found: install it and re-run before using the script")


def write_intro_template() -> None:
    """Copy src/intro.template.html next to the start script, which fills it into www/intro.html."""
    shutil.copyfile(INTRO_TEMPLATE_SOURCE, INTRO_TEMPLATE)
    log(f"Wrote {INTRO_TEMPLATE}")


START_SCRIPT_TEMPLATE = r'''# Generated by src/create_web_server.py. Changes here are overwritten.
<#
.SYNOPSIS
Starts the Drasl auth server behind nginx, listening on the given IP.

.DESCRIPTION
The CA paths (certs.rca.cert, and certs.ica.key, keyPasswordDpapiFile and cert) are read from
the server-config.yaml given with -ServerConfig; start-servers.ps1 passes its own. The ICA key
and its password file are needed only with -ListenIp; the two certificates are published on every
start. Set them there (create_web_server.py adds the section with null values); relative paths in
it are relative to this script's folder. The other settings (webServer, auth_server.config.ListenAddress,
the Minecraft server's motd and server-port) were taken from src/config.yaml when
create_web_server.py generated this script: re-run it after changing them.

With -ListenIp (the IP changed, or the first start):
1. Generates server.key and a server certificate signed by the ICA, for that IP, and saves them in
   nginx\certs (server.crt holds the chain: server cert, then ICA cert).
2. Sets the IP nginx listens on for port @@AUTH_PORT@@ (Drasl) and port @@WEB_PORT@@ (web content),
   and sets it as both servers' server_name.
Without it, the key, certificate, listen IP and server_name are kept as they are.
3. Publishes the web content that depends on the IP, on every start:
   - www\cert\root-ca.crt and ica.crt: the certificates from certs.rca.cert and certs.ica.cert, for
     players to install. Only the certificate is exported, never a key. A path that is not set
     or not a certificate is a warning, and the file already in www\cert is kept.
   - www\intro.html: intro.template.html (next to this script) with this IP's URLs, the
     launcher files in www\client and the modpacks in www\modpack filled in.
4. Starts Drasl, unless it is already running.
5. Starts nginx. With -ListenIp a running nginx is restarted, so it picks up the new certificate
   and IP; without it, a running nginx is left running.
6. Checks that both ports answer over TLS 1.3 with the certificate in nginx\certs.

Deciding whether the IP changed is up to the caller: server\start-server.ps1 keeps the last IP.

The ICA key's password is read from the DPAPI file certs.ica.keyPasswordDpapiFile.
It must be readable by the current Windows user, in either format:
  - text from ConvertFrom-SecureString, created with:
      Read-Host -AsSecureString 'ICA key password' | ConvertFrom-SecureString | Set-Content <file>
  - a raw DPAPI blob (CurrentUser scope) of the UTF-8 password.

.PARAMETER ListenIp
Optional. The new IP address nginx listens on, e.g. 192.168.1.10 or 127.0.0.1.
0.0.0.0 (or ::) listens on all addresses; the checks then use the loopback address.

.PARAMETER ServerConfig
Required. The path of server-config.yaml (next to start-servers.ps1). A relative path is relative
to the current folder.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\auth-server\start-auth-server.ps1 -ServerConfig server\server-config.yaml 192.168.1.10
.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\auth-server\start-auth-server.ps1 -ServerConfig server\server-config.yaml
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$ListenIp = '',
    [string]$ServerConfig = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# From src/config.yaml and create_web_server.py when this script was generated.
$OpenSsl = '@@OPENSSL@@'
$AuthPort = @@AUTH_PORT@@
$WebPort = @@WEB_PORT@@
$CertValidityYears = @@CERT_VALIDITY_YEARS@@
$DraslHost = '@@DRASL_HOST@@'
$DraslPort = @@DRASL_PORT@@
$ServerName = '@@SERVER_NAME@@'  # minecraft.server.properties.motd, for intro.html
$McPort = @@MC_PORT@@             # minecraft.server.properties.server-port, for intro.html

$ServerDir = $PSScriptRoot
$NginxDir = Join-Path $ServerDir 'nginx'
$NginxExe = Join-Path $NginxDir 'nginx.exe'
$NginxConf = Join-Path $NginxDir 'conf\nginx.conf'
$CertsDir = Join-Path $NginxDir 'certs'
$ServerKey = Join-Path $CertsDir 'server.key'
$ServerCert = Join-Path $CertsDir 'server.crt'
$DraslDir = Join-Path $ServerDir 'drasl'
$DraslExe = Join-Path $DraslDir 'drasl.exe'
$DraslLogDir = Join-Path $DraslDir 'logs'
$WwwDir = Join-Path $ServerDir 'www'
$WwwCertDir = Join-Path $WwwDir 'cert'
$IntroTemplate = Join-Path $ServerDir 'intro.template.html'
$IntroPage = Join-Path $WwwDir 'intro.html'

function Write-Step([string]$Message) { Write-Host "[start-auth-server] $Message" }

function Write-Warn([string]$Message) { Write-Host "[start-auth-server] WARNING: $Message" -ForegroundColor Yellow }

function Resolve-ConfigPath([string]$Value) {
    # A path from server-config.yaml: environment variables expanded, relative to this script's folder.
    $path = [Environment]::ExpandEnvironmentVariables($Value)
    if (-not [System.IO.Path]::IsPathRooted($path)) { $path = Join-Path $ServerDir $path }
    return [System.IO.Path]::GetFullPath($path)
}

function Stop-WithError([string]$Message) {
    Write-Host "[start-auth-server] ERROR: $Message" -ForegroundColor Red
    exit 1
}

function Invoke-Native {
    # Runs a native command and returns its stdout lines. Native stderr would turn into
    # terminating errors under ErrorActionPreference=Stop, so it is merged in instead.
    param([string]$What, [string]$Exe, [string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $Exe @Arguments 2>&1 | ForEach-Object { "$_" }
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($LASTEXITCODE -ne 0) { Stop-WithError "$What failed:`n$($output -join "`n")" }
    return $output
}

function Test-TcpPort([string]$Address, [int]$Port) {
    # A TcpClient made without an address family only speaks IPv4.
    $parsed = $null
    $family = if ([System.Net.IPAddress]::TryParse($Address, [ref]$parsed)) { $parsed.AddressFamily } else { [System.Net.Sockets.AddressFamily]::InterNetwork }
    $client = New-Object System.Net.Sockets.TcpClient($family)
    try {
        $task = $client.ConnectAsync($Address, $Port)
        return ($task.Wait(1000) -and $client.Connected)
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-OwnProcess([string]$Name, [string]$Path) {
    # The comma keeps an empty or one-item result an array when it is returned.
    return ,@(Get-Process -Name $Name -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $Path })
}

function Get-CertificateThumbprint([string]$Path) {
    # The first certificate in a PEM file (server.crt also holds the ICA certificate).
    $match = [regex]::Match((Get-Content -LiteralPath $Path -Raw),
        '-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----', 'Singleline')
    if (-not $match.Success) { Stop-WithError "$Path holds no PEM certificate" }
    $der = [Convert]::FromBase64String(($match.Groups[1].Value -replace '\s', ''))
    return (New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 (, $der)).Thumbprint
}

function Read-ServerConfig([string]$Path) {
    # Reads the simple YAML in server-config.yaml ("key: value" lines, nested by indentation) into
    # a hashtable with keys like 'subnet', 'webServer.authPort' and 'certs.ica.key'.
    # A key with nothing after it starts a section. Values may be plain or quoted ('it''s' or "x");
    # a # after a plain value starts a comment; a plain null or ~ reads as ''.
    $values = @{}
    $sections = New-Object System.Collections.ArrayList  # the open sections: @{ Indent; Key }
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^\s*(#|$)') { continue }
        if ($line -notmatch '^(\s*)([^:\s#]+)\s*:\s*(.*)$') { Stop-WithError "Cannot read this line of ${Path}: $line" }
        $indent, $key, $rest = $Matches[1].Length, $Matches[2], $Matches[3]
        # A line closes every open section indented as deeply as it is, or more.
        while ($sections.Count -gt 0 -and $sections[$sections.Count - 1].Indent -ge $indent) {
            $sections.RemoveAt($sections.Count - 1)
        }
        $name = (@($sections | ForEach-Object { $_.Key }) + $key) -join '.'
        if ($rest -match "^'((?:[^']|'')*)'") {
            $values[$name] = $Matches[1].Replace("''", "'")
        } elseif ($rest -match '^"([^"]*)"') {
            $values[$name] = $Matches[1]
        } else {
            $value = ($rest -replace '(^|\s+)#.*$', '').Trim()
            if ($value -eq '') { [void]$sections.Add(@{ Indent = $indent; Key = $key }); continue }
            $values[$name] = if ($value -in 'null', '~') { '' } else { $value }  # YAML null: not set
        }
    }
    return $values
}

function Get-IcaKeyPassword([string]$File) {
    if (-not (Test-Path -LiteralPath $File)) { Stop-WithError "certs.ica.keyPasswordDpapiFile $File does not exist" }
    $text = Get-Content -LiteralPath $File -Raw
    if ($text) {
        try {
            # Text written by ConvertFrom-SecureString.
            $secure = ConvertTo-SecureString -String $text.Trim()
            return (New-Object System.Net.NetworkCredential('', $secure)).Password
        } catch {
            # Not that format: try a raw DPAPI blob below.
        }
    }
    Add-Type -AssemblyName System.Security
    try {
        $bytes = [System.IO.File]::ReadAllBytes($File)
        $plain = [System.Security.Cryptography.ProtectedData]::Unprotect(
            $bytes, $null, [System.Security.Cryptography.DataProtectionScope]::CurrentUser)
        return [System.Text.Encoding]::UTF8.GetString($plain).TrimEnd("`r", "`n")
    } catch {
        Stop-WithError "Could not decrypt $File with DPAPI as $env:USERNAME. It must be created by this user, as ConvertFrom-SecureString text or a raw DPAPI blob."
    }
}

# --- arguments and settings ---------------------------------------------------------------

# server-config.yaml, which holds the CA paths: given by the caller (start-servers.ps1).
if ([string]::IsNullOrWhiteSpace($ServerConfig)) {
    Stop-WithError 'Pass the path of server-config.yaml with -ServerConfig (start-servers.ps1 does)'
}
if (-not [System.IO.Path]::IsPathRooted($ServerConfig)) { $ServerConfig = Join-Path (Get-Location).Path $ServerConfig }
$ServerConfig = [System.IO.Path]::GetFullPath($ServerConfig)
if (-not (Test-Path -LiteralPath $ServerConfig -PathType Leaf)) { Stop-WithError "$ServerConfig does not exist; run src/create_servers.py" }

foreach ($required in $NginxExe, $NginxConf, $DraslExe) {
    if (-not (Test-Path -LiteralPath $required)) { Stop-WithError "$required does not exist" }
}

$newIp = -not [string]::IsNullOrWhiteSpace($ListenIp)
if (-not $newIp) {
    # No IP given: keep the one nginx.conf listens on now.
    $match = [regex]::Match((Get-Content -LiteralPath $NginxConf -Raw), "(?m)^\s*listen\s+\[?([^\]\s]+?)\]?:$AuthPort\s+ssl\s*;")
    if (-not $match.Success) { Stop-WithError "No 'listen <ip>:$AuthPort ssl;' line in $NginxConf; re-run create_web_server.py" }
    $ListenIp = $match.Groups[1].Value
}
$ip = $null
$looksLikeIp = ($ListenIp -match '^\d{1,3}(\.\d{1,3}){3}$') -or ($ListenIp -match ':')
if (-not $looksLikeIp -or -not [System.Net.IPAddress]::TryParse($ListenIp, [ref]$ip)) {
    Stop-WithError "'$ListenIp' is not an IP address"
}
$ipText = $ip.ToString()
$isIPv6 = $ip.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6
$listenHost = if ($isIPv6) { "[$ipText]" } else { $ipText }
$isWildcard = $ip.Equals([System.Net.IPAddress]::Any) -or $ip.Equals([System.Net.IPAddress]::IPv6Any)
if ($ip.Equals([System.Net.IPAddress]::Any)) {
    $checkIp = [System.Net.IPAddress]::Loopback
} elseif ($ip.Equals([System.Net.IPAddress]::IPv6Any)) {
    $checkIp = [System.Net.IPAddress]::IPv6Loopback
} else {
    $checkIp = $ip
}


# --- 1. server key and certificate -------------------------------------------------

$haveCert = (Test-Path -LiteralPath $ServerKey) -and (Test-Path -LiteralPath $ServerCert)
if (-not $newIp) {
    if (-not $haveCert) { Stop-WithError "There is no server key and certificate in $CertsDir yet: pass the IP to listen on" }
    Write-Step "Keeping the server key and certificate in $CertsDir and the listen IP $ipText"
} else {
    if (-not $OpenSsl) { Stop-WithError 'openssl was not found when create_web_server.py generated this script' }
    # Not $serverConfig: PowerShell names ignore case, so that would overwrite $ServerConfig.
    $configValues = Read-ServerConfig $ServerConfig
    foreach ($key in 'certs.ica.key', 'certs.ica.keyPasswordDpapiFile', 'certs.ica.cert') {
        if (-not $configValues.ContainsKey($key) -or -not $configValues[$key]) {
            Stop-WithError "$key is not set in $ServerConfig; set the certs paths there"
        }
    }
    $IcaKey = Resolve-ConfigPath $configValues['certs.ica.key']
    $IcaKeyPasswordDpapiFile = Resolve-ConfigPath $configValues['certs.ica.keyPasswordDpapiFile']
    $IcaCert = Resolve-ConfigPath $configValues['certs.ica.cert']
    foreach ($required in $IcaKey, $IcaKeyPasswordDpapiFile, $IcaCert, $OpenSsl) {
        if (-not (Test-Path -LiteralPath $required)) { Stop-WithError "$required does not exist" }
    }
    Write-Step "Generating server.key and server.crt for $ipText, signed by $IcaCert"
    $work = Join-Path ([System.IO.Path]::GetTempPath()) ('start-auth-server-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $keyFile = Join-Path $work 'server.key'
        $csrFile = Join-Path $work 'server.csr'
        $crtFile = Join-Path $work 'server.crt'
        $reqConf = Join-Path $work 'req.cnf'
        $extConf = Join-Path $work 'ext.cnf'

        # Only the listen IP: clients, Drasl's BaseURL and the checks below all use it, and an ICA
        # with name constraints (e.g. IP:192.168.1.0/24 only) rejects any other name. A wildcard
        # listen IP cannot be a name, so it gets the loopback names instead.
        # The CN is a plain label, not a host name: OpenSSL checks a host-name-like CN against
        # the ICA's DNS name constraints.
        $commonName = 'mc-server-builder auth server'
        $sans = New-Object System.Collections.Generic.List[string]
        if ($isWildcard) {
            foreach ($san in 'IP:127.0.0.1', 'IP:::1', 'DNS:localhost') { $sans.Add($san) }
        } else {
            $sans.Add("IP:$ipText")
        }

        # A minimal request config, so openssl does not depend on a default openssl.cnf.
        Set-Content -LiteralPath $reqConf -Encoding Ascii -Value @(
            '[req]', 'prompt = no', 'distinguished_name = dn', '[dn]', "CN = $commonName")
        Set-Content -LiteralPath $extConf -Encoding Ascii -Value @(
            'basicConstraints = critical, CA:FALSE',
            'keyUsage = critical, digitalSignature',
            'extendedKeyUsage = serverAuth',
            "subjectAltName = $($sans -join ', ')",
            'subjectKeyIdentifier = hash',
            'authorityKeyIdentifier = keyid, issuer')

        Invoke-Native 'openssl genpkey' $OpenSsl @('genpkey', '-algorithm', 'EC',
            '-pkeyopt', 'ec_paramgen_curve:P-256', '-out', $keyFile) | Out-Null
        Invoke-Native 'openssl req' $OpenSsl @('req', '-new', '-config', $reqConf,
            '-key', $keyFile, '-out', $csrFile) | Out-Null

        $serialBytes = New-Object byte[] 16
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($serialBytes)
        $serialBytes[0] = $serialBytes[0] -band 0x7F  # keep the serial number positive
        $serial = '0x' + (($serialBytes | ForEach-Object { $_.ToString('x2') }) -join '')

        # webServer.certValidityYears, capped at the ICA's expiry (openssl does not cap it).
        $now = Get-Date
        $days = [int][Math]::Floor(($now.AddYears($CertValidityYears) - $now).TotalDays)
        $icaNotAfter = (New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $IcaCert).NotAfter
        $icaDaysLeft = [int][Math]::Floor(($icaNotAfter - $now).TotalDays)
        if ($icaDaysLeft -lt 1) { Stop-WithError "The ICA certificate $IcaCert expires on $icaNotAfter" }
        if ($icaDaysLeft -lt $days) {
            Write-Step "The ICA expires on $($icaNotAfter.ToString('yyyy-MM-dd')): the certificate is valid for $icaDaysLeft days, not $CertValidityYears years"
            $days = $icaDaysLeft
        }

        $password = Get-IcaKeyPassword $IcaKeyPasswordDpapiFile
        # Passed in an environment variable, not on the command line.
        $env:START_AUTH_SERVER_ICA_PASSWORD = $password
        try {
            Invoke-Native 'openssl x509 (signing with the ICA)' $OpenSsl @('x509', '-req',
                '-in', $csrFile, '-CA', $IcaCert, '-CAkey', $IcaKey,
                '-passin', 'env:START_AUTH_SERVER_ICA_PASSWORD',
                '-set_serial', $serial, '-days', "$days", '-sha256',
                '-extfile', $extConf, '-out', $crtFile) | Out-Null
        } finally {
            Remove-Item Env:START_AUTH_SERVER_ICA_PASSWORD -ErrorAction SilentlyContinue
            $password = $null
        }
        # The ICA is the trust anchor here; it need not chain to a root on this machine.
        Invoke-Native 'openssl verify' $OpenSsl @('verify', '-partial_chain',
            '-CAfile', $IcaCert, $crtFile) | Out-Null

        New-Item -ItemType Directory -Force -Path $CertsDir | Out-Null
        $utf8 = New-Object System.Text.UTF8Encoding $false
        $chain = (Get-Content -LiteralPath $crtFile -Raw).TrimEnd() + "`n" + (Get-Content -LiteralPath $IcaCert -Raw).TrimEnd() + "`n"
        [System.IO.File]::WriteAllText($ServerCert, $chain, $utf8)
        Copy-Item -LiteralPath $keyFile -Destination $ServerKey -Force
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Step "Saved server.key and server.crt (SANs: $($sans -join ', '); $days days) to $CertsDir"
}
$expectedThumbprint = Get-CertificateThumbprint $ServerCert

# --- 2. nginx listen IP -----------------------------------------------------------------

if ($newIp) {
    $conf = Get-Content -LiteralPath $NginxConf -Raw
    foreach ($port in $AuthPort, $WebPort) {
        $pattern = "(?m)^(\s*listen\s+)\S+:$port(\s+ssl\s*;)"
        if ($conf -notmatch $pattern) {
            Stop-WithError "No 'listen <ip>:$port ssl;' line in $NginxConf; re-run create_web_server.py after changing webServer ports"
        }
        $conf = [regex]::Replace($conf, $pattern, "`${1}$($listenHost):$port`${2}")
    }
    # server_name is the listen IP too.
    $namePattern = '(?m)^(\s*server_name\s+)[^;]*;'
    if ($conf -notmatch $namePattern) { Stop-WithError "No 'server_name ...;' line in $NginxConf; re-run create_web_server.py" }
    $conf = [regex]::Replace($conf, $namePattern, "`${1}$listenHost;")
    [System.IO.File]::WriteAllText($NginxConf, $conf, (New-Object System.Text.UTF8Encoding $false))
}
Write-Step "nginx listens on $($listenHost):$AuthPort (Drasl) and $($listenHost):$WebPort (web content)"

# --- 3. web content: certificates and intro.html -----------------------------------------

# The host in the published URLs: the listen IP, or the loopback address for a wildcard.
$pageHost = if ($checkIp.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6) { "[$checkIp]" } else { "$checkIp" }
$authUrl = "https://$($pageHost):$AuthPort"
$webUrl = "https://$($pageHost):$WebPort"
$utf8NoBom = New-Object System.Text.UTF8Encoding $false

# The certificates players install. Only the certificate is exported (as PEM), never a key,
# whatever else the configured file holds.
New-Item -ItemType Directory -Force -Path $WwwCertDir | Out-Null
# Not $serverConfig: PowerShell names ignore case, so that would overwrite $ServerConfig.
$publishValues = Read-ServerConfig $ServerConfig
foreach ($published in @(@('certs.rca.cert', 'root-ca.crt'), @('certs.ica.cert', 'ica.crt'))) {
    $key, $fileName = $published
    $target = Join-Path $WwwCertDir $fileName
    $kept = if (Test-Path -LiteralPath $target) { "; keeping the $fileName already in $WwwCertDir" } else { '' }
    if (-not $publishValues.ContainsKey($key) -or -not $publishValues[$key]) {
        Write-Warn "$key is not set in $ServerConfig, so www\cert\$fileName is not published$kept"
        continue
    }
    $source = Resolve-ConfigPath $publishValues[$key]
    try {
        if (-not (Test-Path -LiteralPath $source)) { throw "it does not exist" }
        $certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $source
    } catch {
        Write-Warn "$key ($source) is not a readable certificate: $($_.Exception.GetBaseException().Message.Trim())$kept"
        continue
    }
    $base64 = [Convert]::ToBase64String($certificate.RawData)
    $pemLines = for ($i = 0; $i -lt $base64.Length; $i += 64) { $base64.Substring($i, [Math]::Min(64, $base64.Length - $i)) }
    $pem = "-----BEGIN CERTIFICATE-----`n$($pemLines -join "`n")`n-----END CERTIFICATE-----`n"
    [System.IO.File]::WriteAllText($target, $pem, $utf8NoBom)
    Write-Step "Published $key as $target ($($certificate.Subject))"
}

function ConvertTo-HtmlText([string]$Text) { return [System.Net.WebUtility]::HtmlEncode($Text) }

function Get-UrlPath([string[]]$Parts) {
    # URL path segments, each percent-encoded.
    return (($Parts | ForEach-Object { [Uri]::EscapeDataString($_) }) -join '/')
}

function Format-LinkList([object[]]$Links, [string]$Empty) {
    # $Links: hashtables with Url and Text. An HTML list, or a note (nothing if $Empty is '')
    # when there is nothing to list.
    if ($Links.Count -eq 0) { if ($Empty) { return "<p class=`"muted`">$(ConvertTo-HtmlText $Empty)</p>" } else { return '' } }
    $items = $Links | ForEach-Object { "  <li><a href=`"$(ConvertTo-HtmlText $_.Url)`">$(ConvertTo-HtmlText $_.Text)</a></li>" }
    return "<ul>`n$($items -join "`n")`n</ul>"
}

if (-not (Test-Path -LiteralPath $IntroTemplate)) {
    Write-Warn "$IntroTemplate does not exist, so $IntroPage is not written; re-run create_web_server.py"
} else {
    $certLinks = @()
    foreach ($cert in @(@('root-ca.crt', 'root certificate (RCA)'), @('ica.crt', 'intermediate certificate (ICA)'))) {
        if (Test-Path -LiteralPath (Join-Path $WwwCertDir $cert[0])) {
            $certLinks += @{ Url = "$webUrl/$(Get-UrlPath @('cert', $cert[0]))"; Text = "$($cert[0]): the $($cert[1])" }
        }
    }
    $clientLinks = @()
    $clientDir = Join-Path $WwwDir 'client'
    if (Test-Path -LiteralPath $clientDir) {
        foreach ($file in Get-ChildItem -LiteralPath $clientDir -File | Where-Object { $_.Extension -in '.exe', '.jar', '.sh' } | Sort-Object Name) {
            $system = switch ($file.Extension) { '.exe' { 'Windows' } '.sh' { 'Linux or macOS' } default { 'any system with Java' } }
            $clientLinks += @{ Url = "$webUrl/$(Get-UrlPath @('client', $file.Name))"; Text = "$($file.Name) ($system)" }
        }
    }
    $playerPacks = @()
    $adminPacks = @()
    $modpackDir = Join-Path $WwwDir 'modpack'
    if (Test-Path -LiteralPath $modpackDir) {
        foreach ($folder in Get-ChildItem -LiteralPath $modpackDir -Directory | Sort-Object Name) {
            foreach ($file in Get-ChildItem -LiteralPath $folder.FullName -File -Filter '*.mrpack' | Sort-Object Name) {
                $url = "$webUrl/$(Get-UrlPath @('modpack', $folder.Name, $file.Name))"
                if ($folder.Name -like '*-admin') { $adminPacks += @{ Url = $url; Text = $url } }
                else { $playerPacks += @{ Url = $url; Text = $url } }
            }
        }
    }
    $values = [ordered]@{
        'SERVER_NAME'          = ConvertTo-HtmlText $ServerName
        'HOST'                 = ConvertTo-HtmlText $pageHost
        'UPDATED'              = ConvertTo-HtmlText (Get-Date).ToString('yyyy-MM-dd HH:mm')
        'MC_ADDRESS'           = ConvertTo-HtmlText "$($pageHost):$McPort"
        'AUTH_HOST'            = ConvertTo-HtmlText "$($pageHost):$AuthPort"
        'AUTH_URL'             = ConvertTo-HtmlText $authUrl
        'INJECTOR_URL'         = ConvertTo-HtmlText "$authUrl/authlib-injector"
        'WEB_URL'              = ConvertTo-HtmlText $webUrl
        'CERT_LINKS'           = Format-LinkList $certLinks 'The certificates are not published yet: ask the server admin.'
        # The page always links www/client; the files are listed too when they are there already
        # (create_mc_client.py may run after this start).
        'CLIENT_LINKS'         = Format-LinkList $clientLinks ''
        'PLAYER_MODPACK_LINKS' = Format-LinkList $playerPacks 'No modpack is published yet: ask the server admin.'
        'ADMIN_MODPACK_LINKS'  = Format-LinkList $adminPacks 'No admin modpack is published.'
    }
    $page = [System.IO.File]::ReadAllText($IntroTemplate, [System.Text.Encoding]::UTF8)
    # The template's first comment is about editing the template; the page gets its own.
    $page = ([regex]'(?s)<!--.*?-->').Replace($page, '<!-- Generated by start-auth-server.ps1 from intro.template.html on every start. Changes here are overwritten. -->', 1)
    foreach ($name in $values.Keys) { $page = $page.Replace("{{$name}}", $values[$name]) }
    $leftover = [regex]::Matches($page, '\{\{[A-Z_]+\}\}') | ForEach-Object { $_.Value } | Sort-Object -Unique
    if ($leftover) { Write-Warn "Unknown placeholders left in $($IntroPage): $($leftover -join ', ')" }
    [System.IO.File]::WriteAllText($IntroPage, $page, $utf8NoBom)
    Write-Step "Wrote $IntroPage ($webUrl/intro.html)"
}

# --- 4. Drasl ------------------------------------------------------------------------------

$drasl = Get-OwnProcess 'drasl' $DraslExe
if ($drasl.Count -gt 0) {
    Write-Step "Drasl is already running (PID $($drasl[0].Id))"
} else {
    New-Item -ItemType Directory -Force -Path $DraslLogDir | Out-Null
    $draslOut = Join-Path $DraslLogDir 'drasl.out.log'
    $draslErr = Join-Path $DraslLogDir 'drasl.err.log'
    # cmd does the log redirection. Start-Process -RedirectStandardOutput would let Drasl inherit
    # this script's own output handle, so anything capturing that output (a pipe, Tee-Object,
    # a scheduled task) would wait until Drasl exits.
    $cmdLine = "/d /c `"`"$DraslExe`" -config config.toml 1>`"$draslOut`" 2>`"$draslErr`"`""
    $wrapper = Start-Process -FilePath $env:ComSpec -ArgumentList $cmdLine `
        -WorkingDirectory $DraslDir -WindowStyle Hidden -PassThru
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-TcpPort $DraslHost $DraslPort)) {
        if ($wrapper.HasExited) {
            # cmd /c exits with Drasl's exit code.
            Stop-WithError "Drasl exited (code $($wrapper.ExitCode)). Last lines of ${draslErr}:`n$((Get-Content -LiteralPath $draslErr -Tail 15) -join "`n")"
        }
        if ((Get-Date) -gt $deadline) { Stop-WithError "Drasl is not listening on $($DraslHost):$DraslPort after 30s" }
        Start-Sleep -Milliseconds 500
    }
    $drasl = Get-OwnProcess 'drasl' $DraslExe
    Write-Step "Started Drasl (PID $(($drasl | ForEach-Object { $_.Id }) -join ', ')); logs in $DraslLogDir"
}
Write-Step "Drasl is listening on $($DraslHost):$DraslPort"

# --- 5. nginx ------------------------------------------------------------------------------

$nginxRunning = (Get-OwnProcess 'nginx' $NginxExe).Count -gt 0
if ($nginxRunning -and -not $newIp) {
    Write-Step 'nginx is already running'
} else {
    Push-Location $NginxDir
    try {
        if ($nginxRunning) {
            Write-Step 'Stopping the running nginx, so it picks up the new certificate and IP'
            $previous = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            & $NginxExe -s stop 2>&1 | Out-Null
            $ErrorActionPreference = $previous
            $deadline = (Get-Date).AddSeconds(15)
            while ((Get-OwnProcess 'nginx' $NginxExe).Count -gt 0) {
                if ((Get-Date) -gt $deadline) { Stop-WithError 'nginx did not stop within 15s' }
                Start-Sleep -Milliseconds 300
            }
        }
        Start-Process -FilePath $NginxExe -WorkingDirectory $NginxDir -WindowStyle Hidden | Out-Null
    } finally {
        Pop-Location
    }
    Start-Sleep -Seconds 1
    if ((Get-OwnProcess 'nginx' $NginxExe).Count -eq 0) {
        $errorLog = Join-Path $NginxDir 'logs\error.log'
        Stop-WithError "nginx did not start. Last lines of ${errorLog}:`n$((Get-Content -LiteralPath $errorLog -Tail 15) -join "`n")"
    }
    Write-Step 'Started nginx'
}

# --- 6. checks ------------------------------------------------------------------------------

function Test-Https([System.Net.IPAddress]$Address, [int]$Port, [string]$Thumbprint) {
    # IPv6 addresses are written in brackets in URLs and Host headers.
    $hostPart = if ($Address.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6) {
        "[$Address]"
    } else {
        "$Address"
    }
    $url = "https://$($hostPart):$Port/"
    $state = @{ Certificate = $null }
    # Record the server certificate; it is compared with the one in nginx\certs instead of
    # being validated against the Windows certificate store, which may not trust the ICA.
    $callback = {
        param($sender, $certificate, $chain, $errors)
        $state.Certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $certificate
        return $true
    }.GetNewClosure()

    $client = New-Object System.Net.Sockets.TcpClient($Address.AddressFamily)
    try {
        if (-not $client.ConnectAsync($Address, $Port).Wait(5000)) { return "FAIL $url - connection timed out" }
        $ssl = New-Object System.Net.Security.SslStream($client.GetStream(), $false,
            [System.Net.Security.RemoteCertificateValidationCallback]$callback)
        $ssl.ReadTimeout = 5000
        $ssl.WriteTimeout = 5000
        $tls13 = [System.Security.Authentication.SslProtocols]12288  # Tls13
        $ssl.AuthenticateAsClient($Address.ToString(), $null, $tls13, $false)
        if ($state.Certificate.Thumbprint -ne $Thumbprint) {
            return "FAIL $url - served certificate $($state.Certificate.Thumbprint) is not the one in $ServerCert ($Thumbprint)"
        }
        $request = [System.Text.Encoding]::ASCII.GetBytes(
            "GET / HTTP/1.1`r`nHost: $($hostPart):$Port`r`nConnection: close`r`n`r`n")
        $ssl.Write($request, 0, $request.Length)
        $statusLine = (New-Object System.IO.StreamReader($ssl)).ReadLine()
        if ($statusLine -match '^HTTP/\d\.\d (\d{3})' -and [int]$Matches[1] -lt 400) {
            return "OK   $url - $statusLine, TLS 1.3, expected certificate"
        }
        return "FAIL $url - $statusLine"
    } catch {
        $message = $_.Exception.Message
        if ($_.Exception.InnerException) { $message += ' ' + $_.Exception.InnerException.Message }
        return "FAIL $url - $message"
    } finally {
        $client.Close()
    }
}

$failed = $false
foreach ($port in $AuthPort, $WebPort) {
    $result = Test-Https $checkIp $port $expectedThumbprint
    if ($result.StartsWith('FAIL')) { $failed = $true; Write-Host "[start-auth-server] $result" -ForegroundColor Red }
    else { Write-Host "[start-auth-server] $result" -ForegroundColor Green }
}
if ($failed) { exit 1 }
Write-Step 'Drasl and the web content server are up'
'''


# --- stop-auth-server.ps1 ----------------------------------------------------------------


def write_stop_script() -> None:
    # BOM: Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
    STOP_SCRIPT.write_text(STOP_SCRIPT_TEMPLATE, encoding="utf-8-sig", newline="\r\n")
    log(f"Wrote {STOP_SCRIPT}")


STOP_SCRIPT_TEMPLATE = r'''# Generated by src/create_web_server.py. Changes here are overwritten.
<#
.SYNOPSIS
Stops what start-auth-server.ps1 started, in reverse order: nginx first, then Drasl.

.DESCRIPTION
1. Stops nginx gracefully (nginx -s quit, so open requests finish); if it is still running
   after 15 seconds, stops it forcefully.
2. Stops Drasl.
Only processes started from this server folder's nginx.exe and drasl.exe are stopped.
Nothing running is not an error.

.PARAMETER ServerConfig
Optional. The path of server-config.yaml, which stop-servers.ps1 passes as it does to
start-auth-server.ps1. Stopping needs no setting from it, so it is not read.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\auth-server\stop-auth-server.ps1
#>
[CmdletBinding()]
param(
    [string]$ServerConfig = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ServerDir = $PSScriptRoot
$NginxDir = Join-Path $ServerDir 'nginx'
$NginxExe = Join-Path $NginxDir 'nginx.exe'
$DraslExe = Join-Path $ServerDir 'drasl\drasl.exe'

function Write-Step([string]$Message) { Write-Host "[stop-auth-server] $Message" }

function Stop-WithError([string]$Message) {
    Write-Host "[stop-auth-server] ERROR: $Message" -ForegroundColor Red
    exit 1
}

function Get-OwnProcess([string]$Name, [string]$Path) {
    # The comma keeps an empty or one-item result an array when it is returned.
    return ,@(Get-Process -Name $Name -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $Path })
}

function Wait-ForExit([string]$Name, [string]$Path, [int]$Seconds) {
    # True once no process of $Path is left, false if some still run after $Seconds.
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-OwnProcess $Name $Path).Count -gt 0) {
        if ((Get-Date) -gt $deadline) { return $false }
        Start-Sleep -Milliseconds 300
    }
    return $true
}

function Stop-Forcefully([string]$Name, [string]$Path) {
    foreach ($process in Get-OwnProcess $Name $Path) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
    if (-not (Wait-ForExit $Name $Path 10)) { Stop-WithError "$Name ($Path) is still running" }
}

# --- 1. nginx (started last, so stopped first) ------------------------------------------

if ((Get-OwnProcess 'nginx' $NginxExe).Count -eq 0) {
    Write-Step 'nginx is not running'
} else {
    Write-Step 'Stopping nginx (graceful quit)'
    Push-Location $NginxDir  # nginx -s finds its pid file relative to its folder
    try {
        $previous = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & $NginxExe -s quit 2>&1 | Out-Null
        $ErrorActionPreference = $previous
    } finally {
        Pop-Location
    }
    if (-not (Wait-ForExit 'nginx' $NginxExe 15)) {
        Write-Step 'nginx did not quit within 15s; stopping it forcefully'
        Stop-Forcefully 'nginx' $NginxExe
    }
    Write-Step 'Stopped nginx'
}

# --- 2. Drasl -------------------------------------------------------------------------------

$drasl = Get-OwnProcess 'drasl' $DraslExe
if ($drasl.Count -eq 0) {
    Write-Step 'Drasl is not running'
} else {
    Write-Step "Stopping Drasl (PID $(($drasl | ForEach-Object { $_.Id }) -join ', '))"
    Stop-Forcefully 'drasl' $DraslExe
    Write-Step 'Stopped Drasl'
}
'''


# --- server-config.yaml ------------------------------------------------------------------

SERVER_CONFIG_HEADER = (
    "# Settings for start-servers.ps1 and stop-servers.ps1 (in this folder) and\n"
    "# <authServer>/start-auth-server.ps1. create_servers.py writes subnet and mcServer.path (keeping\n"
    "# existing values) and webServer; create_web_server.py adds the certs section with null values if\n"
    "# it is missing. Set the certs paths here: no script overwrites them, and they are not in\n"
    "# src/config.yaml.\n"
)
# (indent, key, comment) of each line of the certs section; values are filled in by certs_section().
CERTS_SECTION_LINES = [
    (0, "certs", "read by start-auth-server.ps1; relative paths are relative to <authServer>"),
    (2, "rca", "your root CA"),
    (4, "cert", "its certificate (PEM or DER); published as www/cert/root-ca.crt"),
    (2, "ica", "the intermediate CA that signs the server certificate"),
    (4, "key", "its private key (PEM)"),
    (4, "keyPasswordDpapiFile", "the key's password, encrypted with Windows DPAPI"),
    (4, "cert", "its certificate (PEM); also published as www/cert/ica.crt"),
]


def yaml_path(value) -> str:
    """A path for server-config.yaml: null, or single-quoted (backslashes stay as they are)."""
    if value is None or str(value).strip() == "":
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


def certs_section(rca_cert=None, ica_key=None, ica_pass=None, ica_cert=None) -> str:
    """The certs section, with the given paths (None: null)."""
    values = iter([rca_cert, ica_key, ica_pass, ica_cert])
    lines = []
    for indent, key, comment in CERTS_SECTION_LINES:
        line = " " * indent + key + ":"
        if indent == 4:  # a value line
            line += " " + yaml_path(next(values))
        lines.append(f"{line.ljust(32)} # {comment}\n")
    return "".join(lines)


def split_server_config(text: str) -> list[tuple[str | None, str]]:
    """Split server-config.yaml into (top-level key, text) blocks, keeping every line as it is.

    A block starts at an unindented "key:" line; lines before the first one (the header
    comments) have the key None. Lets a script rewrite its own sections and copy the others
    unchanged, comments and quoting included.
    """
    blocks: list[tuple[str | None, str]] = []
    key: str | None = None
    lines: list[str] = []
    for line in text.splitlines(keepends=True):
        match = re.match(r"([^\s#:'\"][^:]*):", line)
        if match:
            if lines:
                blocks.append((key, "".join(lines)))
            key, lines = match.group(1).strip(), [line]
        else:
            lines.append(line)
    if lines:
        blocks.append((key, "".join(lines)))
    return blocks


def ensure_certs_section() -> None:
    """Add the certs section, with null values, to server-config.yaml if it has none.

    An existing certs section is kept as it is. A top-level ica section (the layout before
    certs existed) is replaced by a certs section with the same values, in the same place.
    """
    text = SERVER_CONFIG.read_text(encoding="utf-8") if SERVER_CONFIG.exists() else ""
    blocks = split_server_config(text)
    if any(key == "certs" for key, _ in blocks):
        log(f"{SERVER_CONFIG} has a certs section; keeping it")
        return
    old = next((block for key, block in blocks if key == "ica"), None)
    if old is not None:
        ica = (yaml.safe_load(old) or {}).get("ica") or {}
        section = certs_section(ica.get("rootCert"), ica.get("key"), ica.get("keyPasswordDpapiFile"), ica.get("cert"))
        text = "".join(section if key == "ica" else block for key, block in blocks)
        SERVER_CONFIG.write_text(text, encoding="utf-8")
        log(f"Moved the ica section of {SERVER_CONFIG} to certs.ica, keeping its values; "
            "set the root CA certificate's path in certs.rca.cert")
        return
    if not text.strip():
        text = SERVER_CONFIG_HEADER
    text = text.rstrip("\n") + "\n" + certs_section()
    SERVER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    SERVER_CONFIG.write_text(text, encoding="utf-8")
    log(f"Added a certs section with null values to {SERVER_CONFIG}: set the CA paths there")


# --- main ------------------------------------------------------------------------------


def main() -> int:
    if os.name != "nt":
        log("ERROR: create_web_server.py installs the Windows build of nginx; run it on Windows")
        return 1
    try:
        config = load_config()
        configure(config)
        version = latest_nginx_version()
        log(f"nginx {version}")
        listen_host = current_listen_host(NGINX_DIR / "conf" / "nginx.conf")  # before an upgrade replaces it
        install_nginx(version)
        settings = web_server_settings(config)
        upstream = drasl_upstream(config)
        write_nginx_conf(settings, upstream, listen_host)
        write_stop_script()
        write_start_script(settings, upstream, intro_settings(config))
        write_intro_template()
        ensure_certs_section()
        for old in OLD_SCRIPTS:
            if old.exists() and old not in (START_SCRIPT, STOP_SCRIPT):
                old.unlink()
                log(f"Removed {old} (now in {AUTH_DIR})")
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1

    log(f"Done. Start with: powershell -ExecutionPolicy Bypass -File {START_SCRIPT} -ServerConfig {SERVER_CONFIG} <IP>")
    log(f"      Stop with:  powershell -ExecutionPolicy Bypass -File {STOP_SCRIPT}")
    log("      (start-servers.ps1 and stop-servers.ps1, next to server-config.yaml, call them for you)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
