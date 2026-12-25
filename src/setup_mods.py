"""Download the mods listed in src/config.yaml and install them for the server and the client modpack.

Mods come from Modrinth (https://modrinth.com). For each entry in mods, the latest release
(not beta or alpha) for minecraft.version and loader.type is used.

Steps:
  1. Check that the Minecraft server is installed in installation.server (default server/mc)
     and that <authServer>/www exists (installation.authServer, default server/auth-server);
     stop with an error if not. Run create_mc_server.py and create_web_server.py first.
  2. Resolve each mod's version and download its jar into build/mods (SHA-512 checked; jars
     already there are reused). A required dependency that is not in mods is an error.
  3. Mods with server: true are copied into <server>/mods. Jars this script copied there before
     that are no longer wanted (removed from mods, or replaced by a newer version) are deleted;
     other jars in <server>/mods are left alone. The list is kept in
     <server>/mods/.mc-server-builder-mods.json.
  4. Mods with client: true make up the modpack in <authServer>/www/modpack/<minecraft.version>/,
     rebuilt on each run:
       mods/                 the client mod jars
       modpack.json          an index: Minecraft and loader versions, and each mod's file,
                             version, size and SHA-512
       <name>.mrpack         the same pack in Modrinth's modpack format, which launchers such as
                             Prism Launcher and the Modrinth App can import; it downloads the
                             jars from Modrinth

Restart the Minecraft server after changing its mods.

Usage:
  D:\\develop\\py-envs\\mc\\python.exe src/setup_mods.py
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import yaml

from installation import BUILD_DIR, CONFIG_PATH, installation_dirs

MODS_BUILD_DIR = BUILD_DIR / "mods"
MODRINTH_API = "https://api.modrinth.com/v2"
USER_AGENT = "mc-server-builder"
SERVER_MANIFEST_NAME = ".mc-server-builder-mods.json"


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[setup_mods] {message}", flush=True)


def _open(url: str, timeout: int = 60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)


def fetch_json(url: str):
    with _open(url) as response:
        return json.load(response)


def _sha512(path: Path) -> str:
    digest = hashlib.sha512()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- config and checks ----------------------------------------------------------------------


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    if not (config.get("minecraft") or {}).get("version"):
        raise BuildError(f"minecraft.version is not set in {CONFIG_PATH}")
    if (config.get("loader") or {}).get("type") != "neoforge":
        raise BuildError("loader.type must be 'neoforge'; setup_mods.py supports only NeoForge")

    mods = config.get("mods") or []
    if not isinstance(mods, list):
        raise BuildError(f"mods in {CONFIG_PATH} must be a list")
    names = set()
    for index, mod in enumerate(mods):
        if not isinstance(mod, dict) or not mod.get("name"):
            raise BuildError(f"mods[{index}] in {CONFIG_PATH} needs a name (a Modrinth project slug or id)")
        for side in ("client", "server"):
            if not isinstance(mod.get(side, False), bool):
                raise BuildError(f"mods[{index}].{side} ({mod['name']}) must be true or false")
        if not mod.get("client") and not mod.get("server"):
            raise BuildError(f"mods[{index}] ({mod['name']}) is neither client nor server: set one to true")
        if mod["name"] in names:
            raise BuildError(f"{mod['name']} is listed twice in mods")
        names.add(mod["name"])
    return config


def installed_neoforge_version(server_dir: Path) -> str:
    """The NeoForge version installed in server_dir; an error if the server is not installed."""
    versions_dir = server_dir / "libraries" / "net" / "neoforged" / "neoforge"
    versions = [d.name for d in versions_dir.iterdir() if d.is_dir()] if versions_dir.is_dir() else []
    if not (server_dir / "run.bat").exists() or not versions:
        raise BuildError(f"The Minecraft server is not installed in {server_dir}: run create_mc_server.py first")
    return max(versions, key=lambda v: [int(p) if p.isdigit() else -1 for p in re.split(r"[.+-]", v)])


# --- Modrinth ----------------------------------------------------------------------------------


def resolve(mod: dict, minecraft_version: str, loader: str) -> dict:
    """The mod's Modrinth project and the latest release version file for this Minecraft and loader."""
    name = mod["name"]
    try:
        project = fetch_json(f"{MODRINTH_API}/project/{urllib.parse.quote(name)}")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise BuildError(f"{name} is not a Modrinth project (check modrinth.com/mod/{name})") from error
        raise
    query = urllib.parse.urlencode({
        "loaders": json.dumps([loader]),
        "game_versions": json.dumps([minecraft_version]),
    })
    versions = fetch_json(f"{MODRINTH_API}/project/{project['id']}/version?{query}")
    releases = sorted(
        (v for v in versions if v["version_type"] == "release"),
        key=lambda v: v["date_published"],
        reverse=True,
    )
    if not releases:
        other = f" ({len(versions)} beta or alpha versions exist)" if versions else ""
        raise BuildError(f"{name} has no release for Minecraft {minecraft_version} on {loader}{other}")
    version = releases[0]
    file = next((f for f in version["files"] if f["primary"]), version["files"][0])

    for side in ("client", "server"):
        if mod.get(side) and project.get(f"{side}_side") == "unsupported":
            log(f"WARNING: {name} is marked {side}: true, but Modrinth says it does not run on the {side}")
    return {
        "name": name,
        "project_id": project["id"],
        "slug": project["slug"],
        "title": project["title"],
        "version": version["version_number"],
        "version_id": version["id"],
        "file": file["filename"],
        "url": file["url"],
        "size": file["size"],
        "sha1": file["hashes"]["sha1"],
        "sha512": file["hashes"]["sha512"],
        "client": bool(mod.get("client")),
        "server": bool(mod.get("server")),
        "required": [d["project_id"] for d in version["dependencies"]
                     if d["dependency_type"] == "required" and d.get("project_id")],
    }


def check_dependencies(resolved: list[dict]) -> None:
    """Every required dependency must be in mods, on every side its dependents are on."""
    by_id = {mod["project_id"]: mod for mod in resolved}
    missing: dict[str, set[str]] = {}
    problems = []
    for mod in resolved:
        for dependency in mod["required"]:
            if dependency not in by_id:
                missing.setdefault(dependency, set()).add(mod["name"])
                continue
            for side in ("client", "server"):
                if mod[side] and not by_id[dependency][side]:
                    problems.append(f"{mod['name']} ({side}) requires {by_id[dependency]['name']}, "
                                    f"which is not {side}: true")
    if missing:
        projects = fetch_json(f"{MODRINTH_API}/projects?ids=" + urllib.parse.quote(json.dumps(sorted(missing))))
        slugs = {p["id"]: p["slug"] for p in projects}
        for dependency, dependents in sorted(missing.items()):
            problems.append(f"{', '.join(sorted(dependents))} requires {slugs.get(dependency, dependency)}, "
                            "which is not in mods")
    if problems:
        raise BuildError("Missing required dependencies; add them to mods in config.yaml:\n  "
                         + "\n  ".join(problems))


def download(mod: dict) -> Path:
    MODS_BUILD_DIR.mkdir(parents=True, exist_ok=True)
    path = MODS_BUILD_DIR / mod["file"]
    if path.exists() and _sha512(path) == mod["sha512"]:
        return path
    log(f"Downloading {mod['file']}")
    tmp = path.with_name(path.name + ".part")
    with _open(mod["url"], timeout=120) as response, open(tmp, "wb") as out:
        shutil.copyfileobj(response, out)
    if _sha512(tmp) != mod["sha512"]:
        tmp.unlink()
        raise BuildError(f"{mod['file']} does not match the SHA-512 Modrinth lists for it")
    tmp.replace(path)
    return path


# --- server -------------------------------------------------------------------------------------


def install_server_mods(mods: list[dict], jars: dict[str, Path], server_dir: Path) -> None:
    mods_dir = server_dir / "mods"
    mods_dir.mkdir(parents=True, exist_ok=True)
    manifest = mods_dir / SERVER_MANIFEST_NAME
    previous = json.loads(manifest.read_text(encoding="utf-8")).get("files", []) if manifest.exists() else []

    wanted = [mod["file"] for mod in mods]
    for old in previous:
        if old not in wanted and (mods_dir / old).exists():
            (mods_dir / old).unlink()
            log(f"Removed {old} from {mods_dir}")
    for mod in mods:
        target = mods_dir / mod["file"]
        if not target.exists() or _sha512(target) != mod["sha512"]:
            shutil.copy2(jars[mod["file"]], target)
            log(f"Installed {mod['file']} into {mods_dir}")
    manifest.write_text(json.dumps({"files": wanted}, indent=2) + "\n", encoding="utf-8")
    log(f"Server mods: {len(mods)} in {mods_dir}")


# --- client modpack -------------------------------------------------------------------------------


def _pack_name(config: dict) -> str:
    motd = (((config.get("minecraft") or {}).get("server") or {}).get("properties") or {}).get("motd")
    return str(motd or "Minecraft")


def build_modpack(config: dict, mods: list[dict], jars: dict[str, Path], www_dir: Path, neoforge: str) -> None:
    minecraft_version = str(config["minecraft"]["version"])
    pack_dir = www_dir / "modpack" / minecraft_version
    if pack_dir.exists():
        shutil.rmtree(pack_dir)  # generated: rebuilt from config.yaml on every run
    (pack_dir / "mods").mkdir(parents=True)
    for mod in mods:
        shutil.copy2(jars[mod["file"]], pack_dir / "mods" / mod["file"])

    name = _pack_name(config)
    # A version id that changes exactly when the pack's contents change.
    pack_version = hashlib.sha256(
        json.dumps([neoforge] + sorted(m["sha512"] for m in mods)).encode()
    ).hexdigest()[:12]
    index = {
        "name": name,
        "version": pack_version,
        "minecraft": minecraft_version,
        "loader": {"type": "neoforge", "version": neoforge},
        "mods": [
            {
                "name": mod["name"], "title": mod["title"], "version": mod["version"],
                "file": f"mods/{mod['file']}", "size": mod["size"], "sha512": mod["sha512"],
                "modrinth": {"project": mod["project_id"], "version": mod["version_id"]},
            }
            for mod in mods
        ],
    }
    (pack_dir / "modpack.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")

    mrpack_index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": pack_version,
        "name": name,
        "files": [
            {
                "path": f"mods/{mod['file']}",
                "hashes": {"sha1": mod["sha1"], "sha512": mod["sha512"]},
                "env": {"client": "required", "server": "unsupported"},
                "downloads": [mod["url"]],
                "fileSize": mod["size"],
            }
            for mod in mods
        ],
        "dependencies": {"minecraft": minecraft_version, "neoforge": neoforge},
    }
    file_name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "modpack"
    mrpack = pack_dir / f"{file_name}-{minecraft_version}.mrpack"
    with zipfile.ZipFile(mrpack, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("modrinth.index.json", json.dumps(mrpack_index, indent=2))
    log(f"Client modpack: {len(mods)} mods in {pack_dir} (and {mrpack.name})")


# --- main ------------------------------------------------------------------------------------------


def main() -> int:
    try:
        config = load_config()
        dirs = installation_dirs(config)
        server_dir, www_dir = dirs["server"], dirs["authServer"] / "www"
        neoforge = installed_neoforge_version(server_dir)
        if not www_dir.is_dir():
            raise BuildError(f"{www_dir} does not exist: run create_web_server.py first")

        minecraft_version = str(config["minecraft"]["version"])
        mods = config.get("mods") or []
        log(f"Minecraft {minecraft_version}, NeoForge {neoforge}: {len(mods)} mods in config.yaml")
        resolved = [resolve(mod, minecraft_version, "neoforge") for mod in mods]
        for mod in resolved:
            sides = " and ".join(side for side in ("client", "server") if mod[side])
            log(f"  {mod['name']}: {mod['version']} ({mod['file']}) for {sides}")
        check_dependencies(resolved)
        jars = {mod["file"]: download(mod) for mod in resolved}

        install_server_mods([m for m in resolved if m["server"]], jars, server_dir)
        build_modpack(config, [m for m in resolved if m["client"]], jars, www_dir, neoforge)
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1
    log("Done. Restart the Minecraft server if its mods changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
