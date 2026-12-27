"""Create a NeoForge Minecraft server in installation.server (default server/mc), configured from src/config.yaml.

Steps:
  1. Resolve the NeoForge version (latest stable for the Minecraft version if not set).
  2. Check that the java on PATH meets the Minecraft version's requirement.
  3. Install the NeoForge server with its installer, kept in build/ and downloaded
     only when it is not there or its SHA-256 does not match the one NeoForge's Maven publishes.
  4. Run the server once to generate eula.txt.
  5. Accept the EULA (only if minecraft.eula is true in config.yaml).
  6. Write minecraft.server.properties from config.yaml into server.properties.
  7. Start the server once and stop it, to generate the world and the full
     server.properties, then re-apply the configured properties.
  8. Download the latest authlib-injector into <server>/authlib-injector.jar (SHA-256 checked),
     the Java agent that makes the server authenticate players against Drasl.

Re-running is safe: finished steps are skipped and properties are re-applied.

Usage:
  D:\\develop\\py-envs\\mc\\python.exe src/create_mc_server.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import yaml

from installation import BUILD_DIR, CONFIG_PATH, installation_dirs

# Set from installation.server in config.yaml by configure().
SERVER_DIR = Path()
AUTHLIB_INJECTOR_JAR = Path()

NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"
NEOFORGE_VERSIONS_API = "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"
MOJANG_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"

AUTHLIB_INJECTOR_LATEST = "https://authlib-injector.yushi.moe/artifact/latest.json"

USER_AGENT = "mc-server-builder"
INIT_TIMEOUT_SECONDS = 600


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[create_mc_server] {message}", flush=True)


# --- network helpers ---------------------------------------------------------


def _open(url: str, timeout: int = 60):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(request, timeout=timeout)


def fetch_json(url: str):
    with _open(url) as response:
        return json.load(response)


def download(url: str, dest: Path) -> None:
    tmp = dest.with_name(dest.name + ".part")
    with _open(url, timeout=120) as response, open(tmp, "wb") as out:
        shutil.copyfileobj(response, out)
    tmp.replace(dest)


# --- config --------------------------------------------------------------------


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    minecraft = config.get("minecraft") or {}
    loader = minecraft.get("loader") or {}
    if not minecraft.get("version"):
        raise BuildError(f"minecraft.version is not set in {CONFIG_PATH}")
    if loader.get("type") != "neoforge":
        raise BuildError(
            f"minecraft.loader.type is {loader.get('type')!r}; create_mc_server.py supports only 'neoforge'"
        )
    return config


# --- versions ------------------------------------------------------------------


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def resolve_neoforge_version(minecraft_version: str, configured: str | None) -> str:
    """Return the configured NeoForge version, or the latest stable one for minecraft_version.

    NeoForge numbers builds as <mc major>.<mc minor>.<mc patch>.<build>, e.g. Minecraft
    26.3 -> 26.3.0.N and 26.1.2 -> 26.1.2.N. Stable builds have no suffix (-beta, -alpha...).
    """
    versions = fetch_json(NEOFORGE_VERSIONS_API)["versions"]

    if configured:
        if configured not in versions:
            raise BuildError(f"NeoForge version {configured} does not exist on {NEOFORGE_MAVEN}")
        return configured

    parts = minecraft_version.split(".")
    while len(parts) < 3:
        parts.append("0")
    prefix = ".".join(parts) + "."

    stable = [v for v in versions if v.startswith(prefix) and re.fullmatch(r"[\d.]+", v)]
    if not stable:
        raise BuildError(f"No stable NeoForge build found for Minecraft {minecraft_version}")
    return max(stable, key=_version_key)


def required_java_major(minecraft_version: str) -> int:
    manifest = fetch_json(MOJANG_MANIFEST)
    entry = next((v for v in manifest["versions"] if v["id"] == minecraft_version), None)
    if entry is None:
        raise BuildError(f"Minecraft {minecraft_version} is not in Mojang's version manifest")
    if entry["type"] != "release":
        raise BuildError(f"Minecraft {minecraft_version} is a {entry['type']}, not a release")
    details = fetch_json(entry["url"])
    return int(details["javaVersion"]["majorVersion"])


def find_java(required_major: int) -> str:
    java = shutil.which("java")
    if java is None:
        raise BuildError(f"java was not found on PATH; install Java {required_major} or newer")

    result = subprocess.run([java, "-version"], capture_output=True, text=True)
    match = re.search(r'version "(\d+)(?:\.(\d+))?', result.stderr + result.stdout)
    if not match:
        raise BuildError(f"Could not read the version of {java}")
    major = int(match.group(1))
    if major == 1:  # old scheme: 1.8.0 means Java 8
        major = int(match.group(2) or 0)

    if major < required_major:
        raise BuildError(f"{java} is Java {major}; this Minecraft version needs Java {required_major}+")
    log(f"Using Java {major} at {java}")
    return java


# --- install and initialize ------------------------------------------------------


def args_file(neoforge_version: str) -> Path:
    name = "win_args.txt" if os.name == "nt" else "unix_args.txt"
    return SERVER_DIR / "libraries" / "net" / "neoforged" / "neoforge" / neoforge_version / name


def neoforge_installer(neoforge_version: str) -> Path:
    """The NeoForge installer in build/, downloaded unless it is there with the published SHA-256."""
    name = f"neoforge-{neoforge_version}-installer.jar"
    installer = BUILD_DIR / name
    url = f"{NEOFORGE_MAVEN}/{neoforge_version}/{name}"
    with _open(url + ".sha256") as response:
        expected = response.read().decode("ascii").split()[0].lower()

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    old = SERVER_DIR / name  # where earlier versions of this script downloaded it
    if old.exists() and not installer.exists():
        shutil.move(old, installer)

    if installer.exists() and _sha256(installer) == expected:
        log(f"Using the NeoForge installer in {installer}")
        return installer

    log(f"Downloading {url}")
    tmp = installer.with_name(name + ".download")
    download(url, tmp)
    actual = _sha256(tmp)
    if actual != expected:
        tmp.unlink()
        raise BuildError(f"{name} has SHA-256 {actual}, expected {expected}")
    tmp.replace(installer)
    log(f"Saved {installer} (SHA-256 verified)")
    return installer


def install_neoforge(java: str, neoforge_version: str) -> None:
    if args_file(neoforge_version).exists():
        log(f"NeoForge {neoforge_version} is already installed in {SERVER_DIR}")
        return

    SERVER_DIR.mkdir(parents=True, exist_ok=True)
    installer = neoforge_installer(neoforge_version)

    log("Running the NeoForge installer (this downloads Minecraft and its libraries)")
    result = subprocess.run(
        [java, "-jar", str(installer), "--install-server", "."],
        cwd=SERVER_DIR,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0 or not args_file(neoforge_version).exists():
        raise BuildError(f"The NeoForge installer failed (exit code {result.returncode})")


def eula_accepted() -> bool:
    eula = SERVER_DIR / "eula.txt"
    return eula.exists() and re.search(r"^\s*eula\s*=\s*true\s*$", eula.read_text(), re.M) is not None


def _server_command(java: str, neoforge_version: str) -> list[str]:
    relative_args = args_file(neoforge_version).relative_to(SERVER_DIR).as_posix()
    return [java, "@user_jvm_args.txt", f"@{relative_args}", "nogui"]


def _run_server(command: list[str], stop_when_ready: bool, what: str) -> None:
    """Run the server, echoing its output. If stop_when_ready, send "stop" once it has started.

    "stop" must wait for the "Done (...)!" line: a command sent earlier fails and the server keeps running.
    """
    process = subprocess.Popen(
        command,
        cwd=SERVER_DIR,
        stdin=subprocess.PIPE if stop_when_ready else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    # Kill the server if it hangs, so the script never blocks forever.
    timed_out = threading.Event()

    def on_timeout() -> None:
        timed_out.set()
        process.kill()

    watchdog = threading.Timer(INIT_TIMEOUT_SECONDS, on_timeout)
    watchdog.start()
    try:
        for line in process.stdout:
            print(line, end="", flush=True)
            if stop_when_ready and re.search(r"\]: Done \([\d.]+s\)!", line):
                process.stdin.write("stop\n")
                process.stdin.flush()
        process.wait()
    finally:
        watchdog.cancel()
        if process.poll() is None:
            process.kill()
    if timed_out.is_set():
        raise BuildError(f"The server's {what} did not finish within {INIT_TIMEOUT_SECONDS}s")


def generate_eula_file(java: str, neoforge_version: str) -> None:
    """First run: with no eula.txt, the server writes one and exits."""
    if (SERVER_DIR / "eula.txt").exists():
        log("eula.txt already exists; skipping first run")
        return
    log("Running the server once to generate eula.txt")
    # The server exits with an error here because the EULA is not accepted yet; that is expected.
    _run_server(_server_command(java, neoforge_version), False, "first run")
    if not (SERVER_DIR / "eula.txt").exists():
        raise BuildError("The server's first run did not create eula.txt")


def generate_world(java: str, neoforge_version: str, level_name: str) -> bool:
    """Start the server once and stop it, so it generates the world and a full server.properties.

    Returns True if the server ran.
    """
    if (SERVER_DIR / level_name).exists():
        log(f"World '{level_name}' already exists; skipping world generation")
        return False
    log(f"Starting the server once to generate world '{level_name}' (it stops itself)")
    _run_server(_server_command(java, neoforge_version), True, "initial start")
    if not (SERVER_DIR / level_name).exists():
        raise BuildError(f"The server did not generate world '{level_name}'; see {SERVER_DIR / 'logs' / 'latest.log'}")
    return True


def accept_eula(config: dict) -> bool:
    if config["minecraft"].get("eula") is not True:
        log("minecraft.eula is not true in config.yaml; leaving the EULA unaccepted")
        return False
    (SERVER_DIR / "eula.txt").write_text(
        "# Accepted via minecraft.eula in src/config.yaml (https://aka.ms/MinecraftEULA)\n"
        "eula=true\n",
        encoding="utf-8",
    )
    log("Accepted the EULA")
    return True


# --- server.properties -------------------------------------------------------------


def _format_value(value) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = ""
    else:
        text = str(value)
    # Java properties escapes: backslash first, then line breaks.
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def apply_properties(config: dict) -> None:
    wanted = ((config["minecraft"].get("server") or {}).get("properties")) or {}
    if not wanted:
        log("No minecraft.server.properties in config.yaml; leaving server.properties as is")
        return

    path = SERVER_DIR / "server.properties"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = {str(k): _format_value(v) for k, v in wanted.items()}

    updated = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "!")) and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in remaining:
                line = f"{key}={remaining.pop(key)}"
        updated.append(line)
    updated.extend(f"{key}={value}" for key, value in remaining.items())

    path.write_text("\n".join(updated) + "\n", encoding="utf-8")
    log(f"Set {len(wanted)} properties in {path}")


def read_property(key: str) -> str | None:
    path = SERVER_DIR / "server.properties"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.lstrip().startswith(("#", "!")) and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip()
    return None


# --- main ----------------------------------------------------------------------------


# --- authlib-injector -----------------------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_authlib_injector() -> None:
    latest = fetch_json(AUTHLIB_INJECTOR_LATEST)
    version, url, expected = latest["version"], latest["download_url"], latest["checksums"]["sha256"].lower()

    if AUTHLIB_INJECTOR_JAR.exists() and _sha256(AUTHLIB_INJECTOR_JAR) == expected:
        log(f"authlib-injector {version} is already in {AUTHLIB_INJECTOR_JAR}")
        return

    log(f"Downloading authlib-injector {version} from {url}")
    SERVER_DIR.mkdir(parents=True, exist_ok=True)
    tmp = AUTHLIB_INJECTOR_JAR.with_name(AUTHLIB_INJECTOR_JAR.name + ".part")
    download(url, tmp)
    actual = _sha256(tmp)
    if actual != expected:
        tmp.unlink()
        raise BuildError(f"authlib-injector download has SHA-256 {actual}, expected {expected}")
    tmp.replace(AUTHLIB_INJECTOR_JAR)
    log(f"Saved {AUTHLIB_INJECTOR_JAR} (SHA-256 verified)")


def configure(config: dict) -> None:
    global SERVER_DIR, AUTHLIB_INJECTOR_JAR
    SERVER_DIR = installation_dirs(config)["server"]
    AUTHLIB_INJECTOR_JAR = SERVER_DIR / "authlib-injector.jar"


def main() -> int:
    try:
        config = load_config()
        configure(config)
        minecraft_version = str(config["minecraft"]["version"])
        neoforge_version = resolve_neoforge_version(minecraft_version, config["minecraft"]["loader"].get("version"))
        log(f"Minecraft {minecraft_version}, NeoForge {neoforge_version}")

        java = find_java(required_java_major(minecraft_version))
        install_neoforge(java, neoforge_version)
        generate_eula_file(java, neoforge_version)
        accepted = accept_eula(config)
        apply_properties(config)
        if accepted:
            level_name = read_property("level-name") or "world"
            if generate_world(java, neoforge_version, level_name):
                apply_properties(config)  # re-apply in case the server rewrote the file
        download_authlib_injector()
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1

    log(f"Done. Server is in {SERVER_DIR}")
    if not accepted:
        log("Set minecraft.eula to true in config.yaml and re-run before starting the server.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
