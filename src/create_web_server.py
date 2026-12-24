"""Set up nginx in server/nginx: TLS in front of the Drasl auth server, and a web server for server/www.

Steps:
  1. Find the latest stable nginx version on nginx.org.
  2. Download the Windows zip into server/build and extract it into server/nginx.
  3. Write server/nginx/conf/nginx.conf with two TLS servers, on the ports in the webServer
     section of src/config.yaml:
       - webServer.authPort (default 20085): reverse proxy to Drasl, at the ListenAddress in
         auth_server.config.
       - webServer.webPort (default 20095): serves server/www with directory listing on.
     Both use the server key and certificate at the predefined paths
     server/nginx/certs/server.key and server/nginx/certs/server.crt.
  4. Write server/start-auth-server.ps1, which takes the IP to listen on and:
       - if the IP differs from the one in server/lastIp (or there is no key and certificate yet),
         generates server.key and server.crt (full chain), signed by the ICA (with openssl), into
         server/nginx/certs, and saves the IP in server/lastIp;
       - sets that IP in the listen lines of nginx.conf;
       - starts Drasl and (re)starts nginx;
       - checks that both ports answer over TLS 1.3 with that certificate.
     Its settings are written into it from src/config.yaml (the ica paths, webServer, Drasl's
     ListenAddress) along with the openssl path; it does not read config.yaml. Re-run this script
     after changing them. If an ica path is null, this script stops with an error.
  5. Write server/stop-auth-server.ps1, which stops what the start script started, in reverse
     order: nginx (graceful quit, forced after 15s), then Drasl.

server/nginx/conf/nginx.conf is generated: change the settings below (or NGINX_CONF) instead.

Start everything with:
  powershell -ExecutionPolicy Bypass -File server\\start-auth-server.ps1 <IP>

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

SRC_DIR = Path(__file__).resolve().parent
ROOT_DIR = SRC_DIR.parent
CONFIG_PATH = SRC_DIR / "config.yaml"
BUILD_DIR = ROOT_DIR / "server" / "build"
NGINX_DIR = ROOT_DIR / "server" / "nginx"
CERTS_DIR = NGINX_DIR / "certs"
SERVER_KEY = CERTS_DIR / "server.key"
SERVER_CERT = CERTS_DIR / "server.crt"
WWW_DIR = ROOT_DIR / "server" / "www"
START_SCRIPT = ROOT_DIR / "server" / "start-auth-server.ps1"
STOP_SCRIPT = ROOT_DIR / "server" / "stop-auth-server.ps1"

# nginx settings. Both servers are TLS only; their ports are in the webServer section of config.yaml.
DEFAULT_LISTEN_IP = "127.0.0.1"  # start-auth-server.ps1 replaces it with the IP it is given
DEFAULT_AUTH_PORT = 20085        # webServer.authPort: reverse proxy to Drasl
DEFAULT_WEB_PORT = 20095         # webServer.webPort: serves WWW_DIR
DEFAULT_CERT_VALIDITY_YEARS = 5  # webServer.certValidityYears
SERVER_NAME = "localhost"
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
# and root against its prefix, the folder nginx.exe is started from (server/nginx).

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

    # Web content: server/www, with directory listing.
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


def write_nginx_conf(settings: dict, upstream: str) -> None:
    WWW_DIR.mkdir(parents=True, exist_ok=True)
    CERTS_DIR.mkdir(parents=True, exist_ok=True)

    auth_listen = f"{DEFAULT_LISTEN_IP}:{settings['authPort']}"
    web_listen = f"{DEFAULT_LISTEN_IP}:{settings['webPort']}"
    conf_dir = NGINX_DIR / "conf"
    text = NGINX_CONF.format(
        auth_listen=auth_listen,
        web_listen=web_listen,
        upstream=upstream,
        body_limit=DRASL_BODY_LIMIT,
        server_name=SERVER_NAME,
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


def ica_paths(config: dict) -> dict:
    """The ica paths from config.yaml, made absolute (relative ones are relative to the repo root)."""
    ica = config.get("ica") or {}
    paths = {}
    for key in ("key", "keyPasswordDpapiFile", "cert"):
        value = ica.get(key)
        if not value:
            raise BuildError(f"ica.{key} is not set in {CONFIG_PATH}")
        path = Path(os.path.expandvars(os.path.expanduser(str(value))))
        paths[key] = str(path if path.is_absolute() else (ROOT_DIR / path).resolve())
    return paths


def write_start_script(config: dict, settings: dict, upstream: str) -> None:
    ica = ica_paths(config)
    openssl = find_openssl()
    drasl_host, _, drasl_port = upstream.rpartition(":")
    values = {
        "ICA_KEY": ica["key"],
        "ICA_KEY_PASSWORD_DPAPI_FILE": ica["keyPasswordDpapiFile"],
        "ICA_CERT": ica["cert"],
        "OPENSSL": openssl,
        "AUTH_PORT": str(settings["authPort"]),
        "WEB_PORT": str(settings["webPort"]),
        "CERT_VALIDITY_YEARS": str(settings["certValidityYears"]),
        "DRASL_HOST": drasl_host,
        "DRASL_PORT": drasl_port,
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


START_SCRIPT_TEMPLATE = r'''# Generated by src/create_web_server.py. Changes here are overwritten: edit src/config.yaml and re-run it.
<#
.SYNOPSIS
Starts the Drasl auth server behind nginx, listening on the given IP.

.DESCRIPTION
Its settings were taken from src/config.yaml when create_web_server.py generated it: the ica
paths, webServer and auth_server.config.ListenAddress. Re-run create_web_server.py after changing
them. This script does not read config.yaml.

1. If the IP differs from the one in server\lastIp, or the key or certificate is missing:
   generates server.key and a server certificate signed by the ICA, saves them in nginx\certs
   (server.crt holds the chain: server cert, then ICA cert), and saves the IP in server\lastIp.
   Otherwise the existing key and certificate are kept.
2. Sets the IP nginx listens on for port @@AUTH_PORT@@ (Drasl) and port @@WEB_PORT@@ (web content).
3. Starts Drasl, unless it is already running.
4. Starts nginx, or restarts it if it is running, so it picks up the certificate and IP.
5. Checks that both ports answer over TLS 1.3 with the certificate in nginx\certs.

The ICA key's password is read from the DPAPI file $IcaKeyPasswordDpapiFile.
It must be readable by the current Windows user, in either format:
  - text from ConvertFrom-SecureString, created with:
      Read-Host -AsSecureString 'ICA key password' | ConvertFrom-SecureString | Set-Content <file>
  - a raw DPAPI blob (CurrentUser scope) of the UTF-8 password.

.PARAMETER ListenIp
The IP address nginx listens on, e.g. 192.168.1.10 or 127.0.0.1.
0.0.0.0 (or ::) listens on all addresses; the checks then use the loopback address.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\start-auth-server.ps1 192.168.1.10
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$ListenIp
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# From src/config.yaml and create_web_server.py when this script was generated.
$IcaKey = '@@ICA_KEY@@'
$IcaKeyPasswordDpapiFile = '@@ICA_KEY_PASSWORD_DPAPI_FILE@@'
$IcaCert = '@@ICA_CERT@@'
$OpenSsl = '@@OPENSSL@@'
$AuthPort = @@AUTH_PORT@@
$WebPort = @@WEB_PORT@@
$CertValidityYears = @@CERT_VALIDITY_YEARS@@
$DraslHost = '@@DRASL_HOST@@'
$DraslPort = @@DRASL_PORT@@

$ServerDir = $PSScriptRoot
$LastIpFile = Join-Path $ServerDir 'lastIp'
$NginxDir = Join-Path $ServerDir 'nginx'
$NginxExe = Join-Path $NginxDir 'nginx.exe'
$NginxConf = Join-Path $NginxDir 'conf\nginx.conf'
$CertsDir = Join-Path $NginxDir 'certs'
$ServerKey = Join-Path $CertsDir 'server.key'
$ServerCert = Join-Path $CertsDir 'server.crt'
$DraslDir = Join-Path $ServerDir 'mc-auth-server'
$DraslExe = Join-Path $DraslDir 'drasl.exe'
$DraslLogDir = Join-Path $DraslDir 'logs'

function Write-Step([string]$Message) { Write-Host "[start-auth-server] $Message" }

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

function Get-IcaKeyPassword([string]$File) {
    if (-not (Test-Path -LiteralPath $File)) { Stop-WithError "`$IcaKeyPasswordDpapiFile $File does not exist" }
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

if (-not $OpenSsl) { Stop-WithError 'openssl was not found when create_web_server.py generated this script' }

foreach ($required in $NginxExe, $NginxConf, $DraslExe) {
    if (-not (Test-Path -LiteralPath $required)) { Stop-WithError "$required does not exist" }
}

# --- 1. server key and certificate -------------------------------------------------

$lastIp = if (Test-Path -LiteralPath $LastIpFile) { (Get-Content -LiteralPath $LastIpFile -Raw).Trim() } else { '' }
$haveCert = (Test-Path -LiteralPath $ServerKey) -and (Test-Path -LiteralPath $ServerCert)
if ($haveCert -and $lastIp -eq $ipText) {
    Write-Step "Keeping the server key and certificate in $CertsDir (issued for $ipText, see $LastIpFile)"
} else {
    $reason = if (-not $haveCert) { 'there is no key and certificate yet' } else { "the IP changed from $lastIp" }
    foreach ($required in $IcaKey, $IcaKeyPasswordDpapiFile, $IcaCert, $OpenSsl) {
        if (-not (Test-Path -LiteralPath $required)) { Stop-WithError "$required does not exist" }
    }
    Write-Step "Generating server.key and server.crt for $ipText ($reason), signed by $IcaCert"
    $work = Join-Path ([System.IO.Path]::GetTempPath()) ('start-auth-server-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $keyFile = Join-Path $work 'server.key'
        $csrFile = Join-Path $work 'server.csr'
        $crtFile = Join-Path $work 'server.crt'
        $reqConf = Join-Path $work 'req.cnf'
        $extConf = Join-Path $work 'ext.cnf'

        $commonName = if ($isWildcard) { 'localhost' } else { $ipText }
        $sans = New-Object System.Collections.Generic.List[string]
        foreach ($san in @("IP:$ipText", 'DNS:localhost', 'IP:127.0.0.1', 'IP:::1')) {
            if ($isWildcard -and $san -eq "IP:$ipText") { continue }
            if (-not $sans.Contains($san)) { $sans.Add($san) }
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
        [System.IO.File]::WriteAllText($LastIpFile, "$ipText`n", $utf8)
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Step "Saved server.key and server.crt (SANs: $($sans -join ', '); $days days) to $CertsDir"
}
$expectedThumbprint = Get-CertificateThumbprint $ServerCert

# --- 2. nginx listen IP -----------------------------------------------------------------

$conf = Get-Content -LiteralPath $NginxConf -Raw
foreach ($port in $AuthPort, $WebPort) {
    $pattern = "(?m)^(\s*listen\s+)\S+:$port(\s+ssl\s*;)"
    if ($conf -notmatch $pattern) {
        Stop-WithError "No 'listen <ip>:$port ssl;' line in $NginxConf; re-run create_web_server.py after changing webServer ports"
    }
    $conf = [regex]::Replace($conf, $pattern, "`${1}$($listenHost):$port`${2}")
}
[System.IO.File]::WriteAllText($NginxConf, $conf, (New-Object System.Text.UTF8Encoding $false))
Write-Step "nginx listens on $($listenHost):$AuthPort (Drasl) and $($listenHost):$WebPort (web content)"

# --- 3. Drasl ------------------------------------------------------------------------------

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

# --- 4. nginx ------------------------------------------------------------------------------

Push-Location $NginxDir
try {
    if ((Get-OwnProcess 'nginx' $NginxExe).Count -gt 0) {
        Write-Step 'Stopping the running nginx'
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

# --- 5. checks ------------------------------------------------------------------------------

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

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\stop-auth-server.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ServerDir = $PSScriptRoot
$NginxDir = Join-Path $ServerDir 'nginx'
$NginxExe = Join-Path $NginxDir 'nginx.exe'
$DraslExe = Join-Path $ServerDir 'mc-auth-server\drasl.exe'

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


# --- main ------------------------------------------------------------------------------


def main() -> int:
    if os.name != "nt":
        log("ERROR: create_web_server.py installs the Windows build of nginx; run it on Windows")
        return 1
    try:
        version = latest_nginx_version()
        log(f"nginx {version}")
        install_nginx(version)
        config = load_config()
        settings = web_server_settings(config)
        upstream = drasl_upstream(config)
        write_nginx_conf(settings, upstream)
        write_stop_script()
        write_start_script(config, settings, upstream)  # stops with an error if an ica path is null
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1

    log(f"Done. Start with: powershell -ExecutionPolicy Bypass -File {START_SCRIPT} <IP>")
    log(f"      Stop with:  powershell -ExecutionPolicy Bypass -File {STOP_SCRIPT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
