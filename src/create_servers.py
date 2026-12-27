"""Build the servers: the Minecraft server, the Drasl auth server and nginx, the mods, and the
start/stop scripts. The client launcher is not built here: run create_mc_client.py afterwards.

Steps:
  1. Run create_mc_server.py, create_auth_server.py, create_web_server.py and setup_mods.py,
     in that order, stopping at the first that fails. They install into the folders in the
     installation section of src/config.yaml (create_mc_server.py also downloads authlib-injector).
  2. Write subnet, webServer, mcServer and authServer into server-config.yaml, for start-servers.ps1 and
     stop-servers.ps1:
       subnet             the subnet to find this machine's IP in (default 192.168.1.0/24;
                          an existing value is kept when this script re-runs)
       webServer.authPort copied from src/config.yaml
       mcServer.path      the Minecraft server's folder (default installation.server, relative to
                          this folder; an existing value is kept when this script re-runs)
       authServer.path    the auth server's folder (default ./<name of installation.authServer>,
                          ./auth-server by default; an existing value is kept when this script re-runs)
     Other sections, such as certs (added by create_web_server.py), are copied unchanged.
  3. Write start-servers.ps1, which starts the auth server and then the Minecraft server (see its
     help). It finds both servers at run time, through authServer.path and mcServer.path.
  4. Write stop-servers.ps1, which stops them in reverse order: the Minecraft server (over RCON,
     so it saves first), then the auth server through stop-auth-server.ps1.
  5. Write create-shortcuts.ps1, which creates the Windows shortcuts start-servers.lnk and
     stop-servers.lnk next to itself. This script does not run it. The shortcuts run the two
     scripts with powershell.exe -ExecutionPolicy Bypass, and keep the window open if the script
     fails. They hold absolute paths, so run create-shortcuts.ps1 again after moving the folder.

start-servers.ps1, stop-servers.ps1, create-shortcuts.ps1, server-config.yaml and lastIp (written by start-servers.ps1)
are next to installation.authServer, in its parent folder (default server/).

Usage:
  D:\\develop\\py-envs\\mc\\python.exe src/create_servers.py
"""

from __future__ import annotations

import ipaddress
import subprocess
import sys
from pathlib import Path

import yaml

from create_web_server import SERVER_CONFIG_HEADER, load_config, split_server_config, web_server_settings
from installation import ROOT_DIR, SRC_DIR, installation_dirs, servers_dir, windows_relative

# Set from the installation section of config.yaml by configure().
MC_DIR = Path()       # installation.server: the default for mcServer.path
AUTH_DIR = Path()     # installation.authServer: the default for authServer.path
SERVER_DIR = Path()   # its parent: start-servers.ps1, stop-servers.ps1, server-config.yaml, lastIp
SERVER_CONFIG = Path()
START_SCRIPT = Path()
OLD_START_SCRIPT = Path()  # the name before start-servers.ps1
STOP_SCRIPT = Path()
SHORTCUTS_SCRIPT = Path()

STEPS = [
    "create_mc_server.py", "create_auth_server.py", "create_web_server.py", "setup_mods.py",
]
DEFAULT_SUBNET = "192.168.1.0/24"


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[create_servers] {message}", flush=True)


def configure(config: dict) -> None:
    global MC_DIR, AUTH_DIR, SERVER_DIR, SERVER_CONFIG, START_SCRIPT, OLD_START_SCRIPT, STOP_SCRIPT, SHORTCUTS_SCRIPT
    dirs = installation_dirs(config)
    MC_DIR, AUTH_DIR, SERVER_DIR = dirs["server"], dirs["authServer"], servers_dir(dirs)
    SERVER_CONFIG = SERVER_DIR / "server-config.yaml"
    START_SCRIPT = SERVER_DIR / "start-servers.ps1"
    OLD_START_SCRIPT = SERVER_DIR / "start-server.ps1"
    STOP_SCRIPT = SERVER_DIR / "stop-servers.ps1"
    SHORTCUTS_SCRIPT = SERVER_DIR / "create-shortcuts.ps1"


# --- 1. the other scripts -------------------------------------------------------------


def run_steps() -> None:
    for name in STEPS:
        log(f"=== {name}")
        result = subprocess.run([sys.executable, str(SRC_DIR / name)], cwd=ROOT_DIR)
        if result.returncode != 0:
            raise BuildError(f"{name} failed (exit code {result.returncode})")


# --- 2. server-config.yaml -----------------------------------------------------------------


def write_server_config() -> None:
    """Write subnet, webServer, mcServer and authServer into server-config.yaml; every other section is copied unchanged."""
    text = SERVER_CONFIG.read_text(encoding="utf-8") if SERVER_CONFIG.exists() else ""
    existing = (yaml.safe_load(text) or {}) if text.strip() else {}
    subnet = str(existing.get("subnet") or DEFAULT_SUBNET)
    mc_path, mc_kept = _kept_path(existing, "mcServer", windows_relative(MC_DIR, SERVER_DIR))
    # The auth server is always in this folder (installation.authServer's parent).
    auth_path, auth_kept = _kept_path(existing, "authServer", f"./{AUTH_DIR.name}")
    try:
        network = ipaddress.ip_network(subnet, strict=False)
    except ValueError as error:
        raise BuildError(f"subnet {subnet!r} in {SERVER_CONFIG} is not a subnet like 192.168.1.0/24") from error

    auth_port = web_server_settings(load_config())["authPort"]
    # Sections this script does not own (such as certs) are kept exactly as they are.
    others = "".join(
        block for key, block in split_server_config(text) if key not in (None, "subnet", "webServer", "mcServer", "authServer")
    )
    # Kept simple: the PowerShell scripts read it without a YAML library.
    SERVER_CONFIG.write_text(
        SERVER_CONFIG_HEADER
        + f"subnet: {network}              # this machine's IP is looked up in this subnet\n"
        + "webServer:\n"
        + f"  authPort: {auth_port}             # authlib-injector uses https://<IP>:<authPort>/authlib-injector\n"
        + "mcServer:\n"
        + f"  path: {_quote(mc_path)}  # the Minecraft server's folder; relative paths are relative to this folder\n"
        + "authServer:\n"
        + f"  path: {_quote(auth_path)}  # the auth server's folder; relative paths are relative to this folder\n"
        + others,
        encoding="utf-8",
    )
    log(f"Wrote subnet ({network}), webServer.authPort ({auth_port}), mcServer.path ({mc_path}{mc_kept}) "
        f"and authServer.path ({auth_path}{auth_kept}) to {SERVER_CONFIG}")


def _kept_path(existing: dict, section: str, default: str) -> tuple[str, str]:
    """<section>.path from the existing server-config.yaml, or default; and " (kept)" if it was kept."""
    block = existing.get(section)
    kept = block.get("path") if isinstance(block, dict) else None
    return (str(kept), " (kept)") if kept else (default, "")


def _quote(path: str) -> str:
    return "'" + path.replace("'", "''") + "'"  # YAML single quotes: backslashes stay as they are


# --- 3. start-servers.ps1 ----------------------------------------------------------------------


def _fill(template: str) -> str:
    """Write the shared functions into a template."""
    return template.replace("@@SERVER_CONFIG_FUNCTIONS@@", SERVER_CONFIG_FUNCTIONS.strip("\n"))


# Read server-config.yaml and find the Minecraft server; used by both scripts.
SERVER_CONFIG_FUNCTIONS = r'''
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

function Get-ConfigDir($Config, [string]$Key) {
    # A folder from server-config.yaml (mcServer.path or authServer.path), as a full path; a
    # relative path is relative to this script's folder.
    $path = if ($Config.ContainsKey($Key)) { $Config[$Key] } else { '' }
    if (-not $path) { Stop-WithError "$Key is not set in $ServerConfig" }
    if (-not [System.IO.Path]::IsPathRooted($path)) { $path = Join-Path $ServerDir $path }
    return [System.IO.Path]::GetFullPath($path)
}
'''


def write_start_script() -> None:
    # BOM: Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
    START_SCRIPT.write_text(_fill(START_SCRIPT_TEMPLATE), encoding="utf-8-sig", newline="\r\n")
    log(f"Wrote {START_SCRIPT}")
    if OLD_START_SCRIPT.exists():
        OLD_START_SCRIPT.unlink()
        log(f"Removed {OLD_START_SCRIPT} (renamed to {START_SCRIPT.name})")


START_SCRIPT_TEMPLATE = r'''# Generated by src/create_servers.py. Changes here are overwritten.
<#
.SYNOPSIS
Starts the auth server (Drasl behind nginx), then the Minecraft server, on this machine's IP.

.DESCRIPTION
Reads subnet, webServer.authPort, mcServer.path (the Minecraft server's folder) and
authServer.path (the auth server's folder, <authServer> below) from server-config.yaml, next to
this script.

1. Finds this machine's IP address in the subnet.
2. Compares it with the IP in lastIp, saved by the last successful start.
3. If the IP changed (or there is no lastIp yet): sets server-ip in <mcServer.path>\server.properties.
4. Sets Drasl's BaseURL (https://<IP>:<authPort>) and Domain (<IP>) in <authServer>\drasl\config.toml,
   the address Drasl gives authlib-injector and clients. If that changed, a running Drasl is
   stopped so it restarts with it. This runs every time, since create_auth_server.py writes the
   config.yaml values back.
   Then starts the auth server: start-auth-server.ps1 with the IP if it changed (it then issues a
   new certificate and listens on the new IP), without it otherwise. Once that succeeds, saves the
   IP in lastIp.
5. Writes the authlib-injector option into <mcServer.path>\user_jvm_args.txt, between
   "# BEGIN mc-server-builder" and "# END mc-server-builder".
6. Starts the Minecraft server with <mcServer.path>\run.bat, in this window, until the server stops.

Java must trust the CA that signed the auth server's certificate (your root CA or the ICA), for
example by importing it into the JDK's cacerts; this script does not set up any trust.

The auth server is started before the Minecraft server because run.bat runs in the foreground,
and authlib-injector fetches https://<IP>:<authPort>/authlib-injector when the server starts.
run.bat passes its own arguments to Minecraft, not to Java, so -javaagent goes into
user_jvm_args.txt, which run.bat gives to Java.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\start-servers.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ServerDir = $PSScriptRoot
$ServerConfig = Join-Path $ServerDir 'server-config.yaml'
$LastIpFile = Join-Path $ServerDir 'lastIp'
# The servers' folders are mcServer.path and authServer.path in server-config.yaml: $McDir,
# $AuthDir and the files in them are set after reading it.

function Write-Step([string]$Message) { Write-Host "[start-servers] $Message" }

function Stop-WithError([string]$Message) {
    Write-Host "[start-servers] ERROR: $Message" -ForegroundColor Red
    exit 1
}

function Invoke-Native {
    # Runs a native command and returns its output. Native stderr would turn into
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

@@SERVER_CONFIG_FUNCTIONS@@

function Get-SubnetIp([string]$Subnet) {
    # The IP addresses of this machine that are in $Subnet (CIDR, IPv4 or IPv6).
    $parts = $Subnet.Split('/')
    $network = $null
    if ($parts.Count -ne 2 -or -not [System.Net.IPAddress]::TryParse($parts[0], [ref]$network) -or $parts[1] -notmatch '^\d+$') {
        Stop-WithError "subnet '$Subnet' in $ServerConfig is not a subnet like 192.168.1.0/24"
    }
    $prefix = [int]$parts[1]
    $networkBytes = $network.GetAddressBytes()
    if ($prefix -gt $networkBytes.Length * 8) { Stop-WithError "subnet '$Subnet' has a prefix longer than the address" }
    $family = if ($network.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6) { 'IPv6' } else { 'IPv4' }

    $found = @()
    foreach ($entry in Get-NetIPAddress -AddressFamily $family -ErrorAction SilentlyContinue) {
        if ($entry.AddressState -ne 'Preferred') { continue }
        $address = $null
        if (-not [System.Net.IPAddress]::TryParse(($entry.IPAddress -replace '%.*$', ''), [ref]$address)) { continue }
        $bytes = $address.GetAddressBytes()
        $inSubnet = $true
        for ($bit = 0; $bit -lt $prefix; $bit++) {
            $mask = 0x80 -shr ($bit % 8)
            if (($bytes[[int][Math]::Floor($bit / 8)] -band $mask) -ne ($networkBytes[[int][Math]::Floor($bit / 8)] -band $mask)) {
                $inSubnet = $false
                break
            }
        }
        if ($inSubnet) { $found += $address.ToString() }
    }
    return ,@($found | Select-Object -Unique)
}

function Set-Property([string]$Path, [string]$Key, [string]$Value) {
    # Sets key=value in a Java properties file, replacing the key's line or adding one.
    $lines = @(Get-Content -LiteralPath $Path)
    $pattern = '^\s*' + [regex]::Escape($Key) + '\s*='
    $done = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) { $lines[$i] = "$Key=$Value"; $done = $true }
    }
    if (-not $done) { $lines += "$Key=$Value" }
    [System.IO.File]::WriteAllText($Path, (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
}

function Set-JvmArgs([string]$AuthUrl) {
    $begin = '# BEGIN mc-server-builder: written by server\start-servers.ps1'
    $end = '# END mc-server-builder'
    $block = @(
        $begin,
        "-javaagent:authlib-injector.jar=$AuthUrl",
        $end) -join "`n"
    $text = if (Test-Path -LiteralPath $UserJvmArgs) { Get-Content -LiteralPath $UserJvmArgs -Raw } else { '' }
    if ($null -eq $text) { $text = '' }
    $pattern = '(?s)' + [regex]::Escape('# BEGIN mc-server-builder') + '.*?' + [regex]::Escape($end)
    if ($text -match $pattern) {
        $text = [regex]::Replace($text, $pattern, $block.Replace('$', '$$'))
    } else {
        $text = $text.TrimEnd() + "`n`n" + $block + "`n"
    }
    [System.IO.File]::WriteAllText($UserJvmArgs, $text, (New-Object System.Text.UTF8Encoding $false))
    Write-Step "Set -javaagent:authlib-injector.jar=$AuthUrl in $UserJvmArgs"
}

function Set-DraslAddress([string]$BaseUrl, [string]$Domain) {
    # Sets the top-level BaseURL and Domain keys of Drasl's config.toml. Returns $true if either changed.
    $text = Get-Content -LiteralPath $DraslConfig -Raw
    $table = [regex]::Match($text, '(?m)^[ \t]*\[')
    $head = if ($table.Success) { $text.Substring(0, $table.Index) } else { $text }
    $tail = if ($table.Success) { $text.Substring($table.Index) } else { '' }
    $changed = $false
    foreach ($pair in @(@('BaseURL', $BaseUrl), @('Domain', $Domain))) {
        $key, $value = $pair
        $line = "$key = `"$value`""
        $pattern = '(?m)^[ \t]*' + $key + '[ \t]*=.*$'
        $current = [regex]::Match($head, $pattern)
        if ($current.Success) {
            if ($current.Value.Trim() -ne $line) { $head = $head.Remove($current.Index, $current.Length).Insert($current.Index, $line); $changed = $true }
        } else {
            $head = $line + "`n" + $head
            $changed = $true
        }
    }
    if ($changed) { [System.IO.File]::WriteAllText($DraslConfig, $head + $tail, (New-Object System.Text.UTF8Encoding $false)) }
    return $changed
}

# --- settings and IP ------------------------------------------------------------------------

if (-not (Test-Path -LiteralPath $ServerConfig)) { Stop-WithError "$ServerConfig does not exist; run src/create_servers.py" }
$config = Read-ServerConfig $ServerConfig
foreach ($key in 'subnet', 'webServer.authPort') {
    if (-not $config.ContainsKey($key) -or -not $config[$key]) { Stop-WithError "$key is not set in $ServerConfig" }
}
$AuthDir = Get-ConfigDir $config 'authServer.path'
$StartAuthScript = Join-Path $AuthDir 'start-auth-server.ps1'
$DraslConfig = Join-Path $AuthDir 'drasl\config.toml'
$DraslExe = Join-Path $AuthDir 'drasl\drasl.exe'
foreach ($required in $StartAuthScript, $DraslConfig) {
    if (-not (Test-Path -LiteralPath $required)) {
        Stop-WithError "$required does not exist; check authServer.path in $ServerConfig, or run src/create_servers.py"
    }
}
Write-Step "Auth server: $AuthDir (authServer.path)"
$McDir = Get-ConfigDir $config 'mcServer.path'
$ServerProperties = Join-Path $McDir 'server.properties'
$UserJvmArgs = Join-Path $McDir 'user_jvm_args.txt'
$RunBat = Join-Path $McDir 'run.bat'
$AuthlibInjector = Join-Path $McDir 'authlib-injector.jar'  # downloaded by create_mc_server.py
foreach ($required in $ServerProperties, $RunBat, $AuthlibInjector) {
    if (-not (Test-Path -LiteralPath $required)) {
        Stop-WithError "$required does not exist; check mcServer.path in $ServerConfig, or run src/create_servers.py"
    }
}
Write-Step "Minecraft server: $McDir (mcServer.path)"
$subnet = $config['subnet']
$authPort = [int]$config['webServer.authPort']

$ips = Get-SubnetIp $subnet
if ($ips.Count -eq 0) { Stop-WithError "This machine has no IP address in $subnet (subnet in $ServerConfig)" }
$ip = $ips[0]
if ($ips.Count -gt 1) { Write-Step "This machine has several IPs in ${subnet}: $($ips -join ', '); using $ip" }
$lastIp = if (Test-Path -LiteralPath $LastIpFile) { (Get-Content -LiteralPath $LastIpFile -Raw).Trim() } else { '' }
$ipChanged = $ip -ne $lastIp
if ($ipChanged) {
    $was = if ($lastIp) { "was $lastIp" } else { 'no lastIp yet' }
    Write-Step "IP in ${subnet}: $ip ($was)"
} else {
    Write-Step "IP in ${subnet}: $ip (unchanged)"
}

# --- server-ip -------------------------------------------------------------------------------

if ($ipChanged) {
    Set-Property $ServerProperties 'server-ip' $ip
    Write-Step "Set server-ip=$ip in $ServerProperties"
}

# --- auth server -------------------------------------------------------------------------------

$urlHost = if ($ip.Contains(':')) { "[$ip]" } else { $ip }
$baseUrl = "https://$($urlHost):$authPort"
if (Set-DraslAddress $baseUrl $ip) {
    Write-Step "Set BaseURL = `"$baseUrl`" and Domain = `"$ip`" in $DraslConfig"
    foreach ($process in @(Get-Process -Name drasl -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $DraslExe })) {
        Write-Step "Stopping Drasl (PID $($process.Id)) so it restarts with the new address"
        Stop-Process -Id $process.Id -Force
        $process.WaitForExit(10000) | Out-Null
    }
} else {
    Write-Step "Drasl's BaseURL is already $baseUrl"
}

# The auth scripts get server-config.yaml from here; they do not know where it is.
$authArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $StartAuthScript, '-ServerConfig', $ServerConfig)
if ($ipChanged) { $authArgs += $ip }
Write-Step "Starting the auth server: start-auth-server.ps1 $(if ($ipChanged) { $ip } else { '(no IP: keep certificate and listen IP)' })"
& powershell.exe @authArgs
if ($LASTEXITCODE -ne 0) { Stop-WithError "start-auth-server.ps1 failed (exit code $LASTEXITCODE)" }
if ($ipChanged) {
    [System.IO.File]::WriteAllText($LastIpFile, "$ip`n", (New-Object System.Text.UTF8Encoding $false))
    Write-Step "Saved $ip in $LastIpFile"
}

# --- Java options --------------------------------------------------------------------------------

Set-JvmArgs "$baseUrl/authlib-injector"

# --- Minecraft server ------------------------------------------------------------------------------

Write-Step "Starting the Minecraft server with $RunBat (stop it with the 'stop' command)"
Push-Location $McDir
try {
    # .\ because cmd does not run programs from the current folder by bare name when
    # NoDefaultCurrentDirectoryInExePath is set.
    & $env:ComSpec /d /c .\run.bat
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
Write-Step "The Minecraft server exited (code $code)"
exit $code
'''


# --- 4. stop-servers.ps1 ----------------------------------------------------------------------------


def write_stop_script() -> None:
    # BOM: Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
    STOP_SCRIPT.write_text(_fill(STOP_SCRIPT_TEMPLATE), encoding="utf-8-sig", newline="\r\n")
    log(f"Wrote {STOP_SCRIPT}")


STOP_SCRIPT_TEMPLATE = r'''# Generated by src/create_servers.py. Changes here are overwritten.
<#
.SYNOPSIS
Stops what start-servers.ps1 started, in reverse order: the Minecraft server, then the auth server.

.DESCRIPTION
1. Stops the Minecraft server started from <mcServer.path>\run.bat (mcServer.path is read from
   server-config.yaml, next to this script; <mcServer.path>\server.properties must exist). Only a
   NeoForge server whose working directory is mcServer.path is stopped: sends "stop" over RCON, so it saves the world first,
   and waits up to 60 seconds for it to exit. RCON settings (enable-rcon, rcon.port,
   rcon.password, server-ip) are read from <mcServer.path>\server.properties. If RCON is off or does not
   answer, or the server does not exit in time, it is stopped forcefully, which loses changes
   since its last autosave.
2. Runs stop-auth-server.ps1 in authServer.path (read from server-config.yaml), which stops nginx,
   then Drasl.
Nothing running is not an error.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\stop-servers.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ServerDir = $PSScriptRoot
$ServerConfig = Join-Path $ServerDir 'server-config.yaml'
# The servers' folders are mcServer.path and authServer.path in server-config.yaml: $McDir and
# $AuthDir are set after reading it.
$StopTimeoutSeconds = 60

function Write-Step([string]$Message) { Write-Host "[stop-servers] $Message" }

function Stop-WithError([string]$Message) {
    Write-Host "[stop-servers] ERROR: $Message" -ForegroundColor Red
    exit 1
}

@@SERVER_CONFIG_FUNCTIONS@@

# Reads another process's working directory (from its PEB), which Win32_Process does not give.
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class McServerBuilderProcessDir {
    [StructLayout(LayoutKind.Sequential)]
    struct ProcessBasicInformation {
        public IntPtr ExitStatus, PebBaseAddress, AffinityMask, BasePriority, UniqueProcessId, InheritedFromUniqueProcessId;
    }
    [DllImport("ntdll.dll")]
    static extern int NtQueryInformationProcess(IntPtr process, int infoClass, ref ProcessBasicInformation info, int size, out int returned);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(int access, bool inherit, int pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool ReadProcessMemory(IntPtr process, IntPtr address, byte[] buffer, IntPtr size, out IntPtr read);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool IsWow64Process(IntPtr process, out bool wow64);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    static byte[] Read(IntPtr process, long address, int size) {
        byte[] buffer = new byte[size];
        IntPtr read;
        if (!ReadProcessMemory(process, new IntPtr(address), buffer, new IntPtr(size), out read) || read.ToInt64() != size) return null;
        return buffer;
    }

    // The working directory of a 64-bit process, or null if it cannot be read.
    public static string Get(int pid) {
        if (IntPtr.Size != 8) return null;
        IntPtr process = OpenProcess(0x0400 | 0x0010, false, pid);  // PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
        if (process == IntPtr.Zero) return null;
        try {
            bool wow64;
            if (!IsWow64Process(process, out wow64) || wow64) return null;
            ProcessBasicInformation info = new ProcessBasicInformation();
            int returned;
            if (NtQueryInformationProcess(process, 0, ref info, Marshal.SizeOf(info), out returned) != 0) return null;
            byte[] parameters = Read(process, info.PebBaseAddress.ToInt64() + 0x20, 8);  // PEB.ProcessParameters
            if (parameters == null) return null;
            // RTL_USER_PROCESS_PARAMETERS.CurrentDirectory.DosPath: a UNICODE_STRING at 0x38.
            byte[] text = Read(process, BitConverter.ToInt64(parameters, 0) + 0x38, 16);
            if (text == null) return null;
            byte[] chars = Read(process, BitConverter.ToInt64(text, 8), BitConverter.ToUInt16(text, 0));
            return chars == null ? null : Encoding.Unicode.GetString(chars);
        } finally {
            CloseHandle(process);
        }
    }
}
"@

function Get-MinecraftServerProcess {
    # The java that run.bat starts in $McDir: java @user_jvm_args.txt @libraries/net/neoforged/neoforge/...
    # Its command line has only relative paths, so the working directory tells which server it is.
    # A process whose working directory cannot be read is left alone.
    # The comma keeps an empty or one-item result an array when it is returned.
    $want = $McDir.TrimEnd('\')
    return ,@(Get-CimInstance Win32_Process -Filter "Name='java.exe'" | Where-Object {
        $_.CommandLine -and $_.CommandLine -like '*@user_jvm_args.txt*' -and
        $_.CommandLine -like '*libraries/net/neoforged/neoforge/*'
    } | Where-Object {
        $dir = [McServerBuilderProcessDir]::Get([int]$_.ProcessId)
        if ($null -eq $dir) {
            Write-Step "Cannot read the working directory of NeoForge server PID $($_.ProcessId); leaving it alone"
            return $false
        }
        return $dir.TrimEnd('\') -eq $want  # -eq ignores case, as Windows paths do
    })
}

function Read-Properties([string]$Path) {
    $values = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $values }
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^\s*([^#!=\s][^=]*?)\s*=\s*(.*)$') { $values[$Matches[1]] = $Matches[2].Trim() }
    }
    return $values
}

function Send-RconCommand([string]$HostName, [int]$Port, [string]$Password, [string]$Command) {
    # Minecraft RCON: little-endian int32 length, request id, type, then a NUL-terminated ASCII
    # body and one more NUL. Type 3 logs in (the reply id is -1 if the password is wrong),
    # type 2 runs a command. Returns the command's reply text.
    $address = [System.Net.IPAddress]::Parse($HostName)
    $client = New-Object System.Net.Sockets.TcpClient($address.AddressFamily)
    try {
        if (-not $client.ConnectAsync($address, $Port).Wait(5000)) { throw "connection to $($HostName):$Port timed out" }
        $stream = $client.GetStream()
        $stream.ReadTimeout = 10000
        $stream.WriteTimeout = 10000

        $send = {
            param([int]$Id, [int]$Type, [string]$Body)
            $bodyBytes = [System.Text.Encoding]::ASCII.GetBytes($Body)
            $packet = New-Object System.IO.MemoryStream
            $writer = New-Object System.IO.BinaryWriter($packet)  # little-endian
            $writer.Write([int](4 + 4 + $bodyBytes.Length + 2))
            $writer.Write($Id)
            $writer.Write($Type)
            $writer.Write($bodyBytes)
            $writer.Write([byte]0)
            $writer.Write([byte]0)
            $bytes = $packet.ToArray()
            $stream.Write($bytes, 0, $bytes.Length)
        }
        $receive = {
            $reader = New-Object System.IO.BinaryReader($stream)
            $length = $reader.ReadInt32()
            $id = $reader.ReadInt32()
            $null = $reader.ReadInt32()  # type
            $body = $reader.ReadBytes($length - 8)
            return @{ Id = $id; Body = [System.Text.Encoding]::ASCII.GetString($body).TrimEnd([char]0) }
        }

        & $send 1 3 $Password
        $login = & $receive
        if ($login.Id -eq -1) { throw 'RCON login failed: rcon.password does not match' }
        & $send 2 2 $Command
        return (& $receive).Body
    } finally {
        $client.Close()
    }
}

function Wait-ForExit($Processes, [int]$Seconds) {
    # True once all $Processes have exited, false if some still run after $Seconds.
    $deadline = (Get-Date).AddSeconds($Seconds)
    foreach ($process in $Processes) {
        while (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue) {
            if ((Get-Date) -gt $deadline) { return $false }
            Start-Sleep -Milliseconds 500
        }
    }
    return $true
}

function Stop-MinecraftServer {
    $servers = Get-MinecraftServerProcess
    if ($servers.Count -eq 0) {
        Write-Step 'The Minecraft server is not running'
        return
    }
    Write-Step "Stopping the Minecraft server (PID $(($servers | ForEach-Object { $_.ProcessId }) -join ', '))"

    $properties = Read-Properties $ServerProperties
    $stopped = $false
    if ($properties['enable-rcon'] -eq 'true' -and $properties['rcon.port'] -and $properties['rcon.password']) {
        # RCON listens on server-ip when it is set, otherwise on every address.
        $rconHost = $properties['server-ip']
        if (-not $rconHost -or $rconHost -in '0.0.0.0', '::') { $rconHost = '127.0.0.1' }
        try {
            $reply = Send-RconCommand $rconHost ([int]$properties['rcon.port']) $properties['rcon.password'] 'stop'
            Write-Step "Sent stop over RCON ($($rconHost):$($properties['rcon.port'])): $reply"
            if (Wait-ForExit $servers $StopTimeoutSeconds) {
                $stopped = $true
            } else {
                Write-Step "The Minecraft server did not exit within $StopTimeoutSeconds seconds"
            }
        } catch {
            Write-Step "RCON stop failed: $($_.Exception.Message)"
        }
    } else {
        Write-Step "RCON is not enabled in $ServerProperties (enable-rcon, rcon.port, rcon.password)"
    }

    if (-not $stopped) {
        Write-Host '[stop-servers] Stopping the Minecraft server forcefully: changes since its last autosave are lost' -ForegroundColor Yellow
        foreach ($server in $servers) {
            Stop-Process -Id $server.ProcessId -Force -ErrorAction SilentlyContinue
        }
        if (-not (Wait-ForExit $servers 15)) { Stop-WithError 'The Minecraft server is still running' }
    }
    Write-Step 'Stopped the Minecraft server'
}

# --- settings -----------------------------------------------------------------------------------------

if (-not (Test-Path -LiteralPath $ServerConfig)) { Stop-WithError "$ServerConfig does not exist; run src/create_servers.py" }
$config = Read-ServerConfig $ServerConfig
$McDir = Get-ConfigDir $config 'mcServer.path'
$AuthDir = Get-ConfigDir $config 'authServer.path'
$StopAuthScript = Join-Path $AuthDir 'stop-auth-server.ps1'
$ServerProperties = Join-Path $McDir 'server.properties'
# Without it there is no RCON to stop the server cleanly, and mcServer.path is likely wrong.
if (-not (Test-Path -LiteralPath $ServerProperties)) {
    Stop-WithError "$ServerProperties does not exist; check mcServer.path in $ServerConfig, or run src/create_servers.py"
}

# --- 1. Minecraft server (started last, so stopped first) ---------------------------------------

Stop-MinecraftServer

# --- 2. auth server ---------------------------------------------------------------------------------

if (-not (Test-Path -LiteralPath $StopAuthScript)) {
    Stop-WithError "$StopAuthScript does not exist; check authServer.path in $ServerConfig, or run src/create_web_server.py"
}
Write-Step 'Stopping the auth server: stop-auth-server.ps1'
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $StopAuthScript -ServerConfig $ServerConfig
if ($LASTEXITCODE -ne 0) { Stop-WithError "stop-auth-server.ps1 failed (exit code $LASTEXITCODE)" }
Write-Step 'Stopped the Minecraft server and the auth server'
'''


# --- 5. create-shortcuts.ps1 -------------------------------------------------------------------


def write_shortcuts_script() -> None:
    SHORTCUTS_SCRIPT.write_text(SHORTCUTS_SCRIPT_TEMPLATE, encoding="utf-8-sig", newline="\r\n")
    log(f"Wrote {SHORTCUTS_SCRIPT}")


SHORTCUTS_SCRIPT_TEMPLATE = r'''# Generated by src/create_servers.py. Changes here are overwritten.
<#
.SYNOPSIS
Creates the Windows shortcuts start-servers.lnk and stop-servers.lnk next to this script.

.DESCRIPTION
Each shortcut runs its script in this folder (start-servers.ps1 or stop-servers.ps1) with
powershell.exe -NoProfile -ExecutionPolicy Bypass, starting in this folder. It runs it through
cmd.exe, which pauses when the script fails, so its window stays open and the error can be read.
Existing shortcuts are overwritten.

Shortcuts hold absolute paths: run this script again after moving this folder.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File server\create-shortcuts.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ServerDir = $PSScriptRoot
$PowerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$CmdExe = Join-Path $env:SystemRoot 'System32\cmd.exe'

$shell = New-Object -ComObject WScript.Shell
foreach ($name in 'start-servers', 'stop-servers') {
    $script = Join-Path $ServerDir "$name.ps1"
    if (-not (Test-Path -LiteralPath $script)) {
        Write-Host "[create-shortcuts] ERROR: $script does not exist; run src/create_servers.py" -ForegroundColor Red
        exit 1
    }
    $link = Join-Path $ServerDir "$name.lnk"
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = $CmdExe
    # /s: cmd strips only the outer quotes. || pause: only when the script fails.
    $shortcut.Arguments = '/s /c ""' + $PowerShellExe + '" -NoProfile -ExecutionPolicy Bypass -File "' + $script + '" || pause"'
    $shortcut.WorkingDirectory = $ServerDir
    $shortcut.IconLocation = $PowerShellExe + ',0'
    $shortcut.Description = "Run $name.ps1"
    $shortcut.Save()
    Write-Host "[create-shortcuts] Wrote $link"
}
'''


# --- main ------------------------------------------------------------------------------------------


def main() -> int:
    try:
        configure(load_config())
        run_steps()
        log("=== create_servers.py")
        write_server_config()
        write_start_script()
        write_stop_script()
        write_shortcuts_script()
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1
    log(f"Done. Start everything with: powershell -ExecutionPolicy Bypass -File {START_SCRIPT}")
    log(f"      Stop everything with:  powershell -ExecutionPolicy Bypass -File {STOP_SCRIPT}")
    log(f"      Create their shortcuts with: powershell -ExecutionPolicy Bypass -File {SHORTCUTS_SCRIPT}")
    log(f"      Build the client launcher with: {sys.executable} {SRC_DIR / 'create_mc_client.py'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
