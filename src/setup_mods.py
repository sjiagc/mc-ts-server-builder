"""Get the mods listed in minecraft.modpack.mods in src/config.yaml and install them for the server and the client modpack.

Each entry in minecraft.modpack.mods has an id (unique; deps refer to it) and comes from one of two places:
  - Modrinth (https://modrinth.com), when it has no src: name is the Modrinth project, and the
    latest release (not beta or alpha) for minecraft.version and minecraft.loader.type is used.
  - Its source, when it has src: repo (a git repository), ref (a branch or tag, default main),
    and deps (ids of other mods in minecraft.modpack.mods that it is built against). It is built with Gradle.

Steps:
  1. Check that the Minecraft server is installed in installation.server (default server/mc)
     and that <authServer>/www exists (installation.authServer, default server/auth-server);
     stop with an error if not. Run create_servers.py first (it also runs this script).
  2. Resolve each Modrinth mod's version and download its jar into build/mods (SHA-512 checked;
     jars already there are reused). A required dependency that is not in minecraft.modpack.mods is an error.
  3. Build the mods with src, each after its deps (a dependency cycle is an error):
       a. Clone src.repo at src.ref into build/mods-src/<id> (or update an existing
          clone, discarding local changes and old build output).
       b. Set mvn_repo=<build/mvn-repo> in local.properties in the clone's folder, so the mod
          can publish to that local Maven repository and build against its deps published there.
       c. Build it (gradlew build) and publish it (gradlew publish), with the JDK at JAVA_HOME
          or on PATH. The mod's jar is the NeoForge mod (it has META-INF/neoforge.mods.toml)
          without a classifier (not -sources, -javadoc, -dev...) in build/libs, or in a
          subproject's build/libs (e.g. neoforge/build/libs in a multi-loader project).
     A mod is not built again when its ref still points to the commit it was last built
     from (asked from the remote with git ls-remote), its source-built deps were not rebuilt, and
     its jar is still there; that is recorded in build/mods-src/<id>.build.json (see
     build_state.py). Delete that file to force a rebuild. A mod with src may be neither client
     nor server: then it is only built and published, for other mods to build against.
  4. Mods with server: true are copied into <server>/mods. Jars this script copied there before
     that are no longer wanted (removed from minecraft.modpack.mods, or replaced by a newer version) are deleted;
     other jars in <server>/mods are left alone. The list is kept in
     <server>/mods/.mc-server-builder-mods.json.
  5. Mods with client: true make up the modpack in <authServer>/www/modpack/<minecraft.version>/,
     rebuilt on each run, without the mods with admin: true; <minecraft.version>-admin/ has the
     same with every client mod, admin ones included, for admins:
       mods/                 the client mod jars
       modpack.json          an index: Minecraft and loader versions, and each mod's file,
                             version, size and SHA-512
       <name>.mrpack         the same pack in Modrinth's modpack format, which launchers such as
                             Prism Launcher and the Modrinth App can import; it downloads the
                             Modrinth mods from Modrinth and carries the mods built from source
                             in its overrides/mods folder
  6. Write the mods' documentation into <authServer>/www/doc (see mod_docs.py): mods.html, with a
     section for each mod, and mods/<id>.html for each mod built from source, made from its
     doc/user-manual/user-manual.md, or its README.md if it has none. Modrinth mods link to their
     Modrinth page.
  7. Copy the bot folder of each mod built from source that has one, its plugin for mc-ts-bot, to
     <authServer>/www/bot/<id>, with the names and recipes it reads from the mod's resources, so
     that it works without the mod's repository, and a files.json with the SHA-256 of each file,
     with which mc-ts-bot downloads it. www/bot is replaced on every run.

Restart the Minecraft server after changing its mods.

Usage:
  uv run src/setup_mods.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import yaml

import build_state
import mod_docs
from installation import BUILD_DIR, CONFIG_PATH, ROOT_DIR, installation_dirs

MODS_BUILD_DIR = BUILD_DIR / "mods"
MODS_SRC_DIR = BUILD_DIR / "mods-src"
MVN_REPO = BUILD_DIR / "mvn-repo"
MODRINTH_API = "https://api.modrinth.com/v2"
USER_AGENT = "mc-server-builder"
SERVER_MANIFEST_NAME = ".mc-server-builder-mods.json"
GRADLEW = "gradlew.bat" if os.name == "nt" else "gradlew"
DEFAULT_REF = "main"
# Jars in build/libs that are not the mod itself.
CLASSIFIER_JARS = re.compile(r"-(sources|javadoc|dev|slim|api|all|shadow|test-?fixtures|tests?)\.jar$")
NEOFORGE_MODS_TOML = "META-INF/neoforge.mods.toml"
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# What mc-ts-bot reads from a mod's resource folders: names and recipes.
BOT_RESOURCES = re.compile(r"assets/[^/]+/lang/en_us\.json|data/[^/]+/recipe/.+\.json")


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[setup_mods] {message}", flush=True)


def run(command: list[str], cwd: Path, what: str, env: dict | None = None) -> str:
    """Run a command, echoing its output; raise BuildError if it fails. Returns stdout."""
    log(f"{what}: {' '.join(command)}")
    result = subprocess.run(
        command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
    )
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n", flush=True)
    if result.returncode != 0:
        raise BuildError(f"{what} failed (exit code {result.returncode})")
    return result.stdout


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise BuildError(f"{name} was not found on PATH")
    return path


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
    minecraft = config.get("minecraft") or {}
    if not minecraft.get("version"):
        raise BuildError(f"minecraft.version is not set in {CONFIG_PATH}")
    if (minecraft.get("loader") or {}).get("type") != "neoforge":
        raise BuildError("minecraft.loader.type must be 'neoforge'; setup_mods.py supports only NeoForge")

    # The earlier layouts: ignoring them would build empty modpacks and remove the installed mods.
    if "mods" in config:
        raise BuildError(f"mods in {CONFIG_PATH} must move under minecraft.modpack (minecraft.modpack.mods)")
    if "modpack" in config:
        raise BuildError(f"modpack in {CONFIG_PATH} must move under minecraft (minecraft.modpack)")
    modpack = minecraft.get("modpack") or {}
    if not isinstance(modpack, dict):
        raise BuildError(f"minecraft.modpack in {CONFIG_PATH} must be a mapping")
    if not isinstance(modpack.get("mods") or [], list):
        raise BuildError(f"minecraft.modpack.mods in {CONFIG_PATH} must be a list")
    validate_mods(config_mods(config))
    return config


def config_mods(config: dict) -> list:
    return ((config.get("minecraft") or {}).get("modpack") or {}).get("mods") or []


def validate_mods(mods: list) -> None:
    ids: set[str] = set()
    names: set[str] = set()
    for index, mod in enumerate(mods):
        if not isinstance(mod, dict) or not mod.get("id"):
            raise BuildError(f"minecraft.modpack.mods[{index}] in {CONFIG_PATH} needs an id")
        mod_id = str(mod["id"])
        where = f"minecraft.modpack.mods[{index}] ({mod_id})"
        if not ID_PATTERN.fullmatch(mod_id):
            raise BuildError(f"{where}: the id may contain only letters, digits, '.', '_' and '-'")
        if mod_id in ids:
            raise BuildError(f"The id {mod_id} is used twice in minecraft.modpack.mods")
        ids.add(mod_id)
        for field in ("client", "server", "admin"):
            if not isinstance(mod.get(field, False), bool):
                raise BuildError(f"{where}: {field} must be true or false")
        if mod.get("admin") and not mod.get("client"):
            raise BuildError(f"{where}: admin: true is for client mods; set client: true too")

        src = mod.get("src")
        if src is None:
            if not mod.get("name"):
                raise BuildError(f"{where} needs a name (a Modrinth project slug or id), or a src section")
            if mod["name"] in names:
                raise BuildError(f"The Modrinth project {mod['name']} is listed twice in minecraft.modpack.mods")
            names.add(mod["name"])
            if not mod.get("client") and not mod.get("server"):
                raise BuildError(f"{where} is neither client nor server: set one to true")
            continue

        if not isinstance(src, dict) or not src.get("repo"):
            raise BuildError(f"{where}: src needs a repo (a git repository)")
        for old in ("tag", "branch"):  # the earlier keys: ignoring them would build the default ref
            if old in src:
                raise BuildError(f"{where}: src.{old} is now src.ref; rename it")
        deps = src.get("deps") or []
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise BuildError(f"{where}: src.deps must be a list of mod ids")
    for mod in mods:
        for dep in (mod.get("src") or {}).get("deps") or []:
            if dep not in ids:
                raise BuildError(f"{mod['id']} depends on {dep}, which is not an id in minecraft.modpack.mods")
            if dep == mod["id"]:
                raise BuildError(f"{mod['id']} depends on itself")


def installed_neoforge_version(server_dir: Path) -> str:
    """The NeoForge version installed in server_dir; an error if the server is not installed."""
    versions_dir = server_dir / "libraries" / "net" / "neoforged" / "neoforge"
    versions = [d.name for d in versions_dir.iterdir() if d.is_dir()] if versions_dir.is_dir() else []
    if not (server_dir / "run.bat").exists() or not versions:
        raise BuildError(f"The Minecraft server is not installed in {server_dir}: run create_servers.py first")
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
        "id": str(mod["id"]),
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
        "admin": bool(mod.get("admin")),
        "required": [d["project_id"] for d in version["dependencies"]
                     if d["dependency_type"] == "required" and d.get("project_id")],
    }


def check_dependencies(resolved: list[dict]) -> None:
    """Every required dependency must be in minecraft.modpack.mods, on every side its dependents are on."""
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
                            "which is not in minecraft.modpack.mods")
    if problems:
        raise BuildError("Missing required dependencies; add them to minecraft.modpack.mods in config.yaml:\n  "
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


# --- mods built from source ------------------------------------------------------------------------


def build_order(mods: list[dict]) -> list[dict]:
    """The mods with src, each after the mods with src it depends on; a cycle is an error."""
    by_id = {str(mod["id"]): mod for mod in mods if mod.get("src") is not None}
    order: list[dict] = []
    state: dict[str, str] = {}  # id -> "visiting" or "done"

    def visit(mod_id: str, path: list[str]) -> None:
        if state.get(mod_id) == "done":
            return
        if state.get(mod_id) == "visiting":
            cycle = path[path.index(mod_id):] + [mod_id]
            raise BuildError(f"The mods depend on each other in a cycle: {' -> '.join(cycle)}")
        state[mod_id] = "visiting"
        for dep in by_id[mod_id]["src"].get("deps") or []:
            if dep in by_id:  # deps on Modrinth mods need no build
                visit(dep, path + [mod_id])
        state[mod_id] = "done"
        order.append(by_id[mod_id])

    for mod_id in by_id:  # in config order, where the deps allow
        visit(mod_id, [])
    return order


def find_java() -> None:
    """Gradle runs on JAVA_HOME, or the java on PATH; fail early with a clear message if neither."""
    java_home = os.environ.get("JAVA_HOME")
    if java_home and (Path(java_home) / "bin" / ("java.exe" if os.name == "nt" else "java")).exists():
        log(f"Building with the JDK at JAVA_HOME={java_home}")
    elif shutil.which("java"):
        log(f"Building with the java on PATH: {shutil.which('java')}")
    else:
        raise BuildError("No JDK found to build the mods with src: set JAVA_HOME or put java on PATH")


def resolve_ref(git: str, src: dict) -> tuple[str, str, str | None]:
    """The kind ("tag" or "branch") and name of src.ref, and the commit it points to in the remote.

    A tag wins over a branch of the same name. If the remote has neither, or can't be reached, the
    kind is "branch" and the commit None: fetching it then fails with git's own message.
    """
    ref = str(src.get("ref") or DEFAULT_REF)  # str: YAML reads 1.0 as a number
    commit = build_state.remote_commit(git, src["repo"], "tag", ref)
    if commit:
        return "tag", ref, commit
    return "branch", ref, build_state.remote_commit(git, src["repo"], "branch", ref)


def _checkout_tag(git: str, clone: Path, tag: str) -> None:
    run([git, "fetch", "--depth", "1", "--force", "origin", "tag", tag], clone, f"Fetching tag {tag}")
    run([git, "-c", "advice.detachedHead=false", "checkout", "--force", f"refs/tags/{tag}"],
        clone, f"Checking out {tag}")


def checkout_source(git: str, mod: dict, clone: Path, kind: str, ref: str) -> str:
    """Clone or update the mod's source at the tag or branch ref; return a description of the commit."""
    src = mod["src"]
    if (clone / ".git").exists():
        run([git, "remote", "set-url", "origin", src["repo"]], clone, "Setting the remote")
        # Full ref names: a short one is ambiguous if a tag and a branch share it.
        if kind == "tag":
            _checkout_tag(git, clone, ref)
        else:
            run([git, "fetch", "--depth", "1", "origin", f"refs/heads/{ref}"], clone, f"Fetching branch {ref}")
            run([git, "checkout", "--force", "-B", ref, "FETCH_HEAD"], clone, f"Checking out {ref}")
        try:
            run([git, "clean", "-fdx"], clone, "Cleaning the clone")  # old build output too
        except BuildError:
            # Usually a folder another program (an editor, Explorer) has open. The build replaces its
            # output, and mod_jar() refuses to choose between an old and a new jar.
            log(f"WARNING: could not remove everything in {clone} (is it open in another program?); building anyway")
    else:
        if clone.exists():
            raise BuildError(f"{clone} exists but is not a git clone; delete it and re-run")
        clone.parent.mkdir(parents=True, exist_ok=True)
        run(
            [git, "-c", "advice.detachedHead=false", "clone", "--depth", "1", "--branch", ref, src["repo"], str(clone)],
            ROOT_DIR, f"Cloning {src['repo']} at {ref}",
        )
        if kind == "tag":  # clone --branch prefers a branch of the same name
            _checkout_tag(git, clone, ref)
    return f"{ref} at " + run([git, "log", "-1", "--format=%h"], clone, "Reading the commit").strip()


def write_local_properties(clone: Path) -> None:
    """Set mvn_repo in the clone's local.properties, keeping any other lines in it."""
    path = clone / "local.properties"
    # Forward slashes: a backslash starts an escape in a .properties file.
    line = f"mvn_repo={MVN_REPO.resolve().as_posix()}"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [existing for existing in lines if not re.match(r"\s*mvn_repo\s*[=:]", existing)] + [line]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"Wrote {line} into {path}")


def _is_neoforge_mod(jar: Path) -> bool:
    try:
        with zipfile.ZipFile(jar) as zf:
            return NEOFORGE_MODS_TOML in zf.namelist()
    except zipfile.BadZipFile:
        return False


def mod_jar(mod_id: str, clone: Path) -> Path:
    """The NeoForge mod jar the build made: in build/libs of the project or of a subproject
    (e.g. neoforge/ in a multi-loader project), without a classifier, with a neoforge.mods.toml."""
    candidates = sorted(
        p for p in [*clone.glob("build/libs/*.jar"), *clone.glob("*/build/libs/*.jar")]
        if not CLASSIFIER_JARS.search(p.name)
    )
    jars = [p for p in candidates if _is_neoforge_mod(p)]
    if len(jars) != 1:
        found = ", ".join(str(p.relative_to(clone)) for p in (jars or candidates)) or "no jars"
        what = "NeoForge mod jars" if jars else f"jars, but none with {NEOFORGE_MODS_TOML}"
        raise BuildError(f"Expected one NeoForge mod jar in {mod_id}'s build/libs folders; found {what}: {found}")
    return jars[0]


def build_from_source(git: str, mod: dict, built: dict[str, str]) -> dict:
    """Clone, build and publish one mod; return its entry, like resolve() does for Modrinth mods.

    `built` maps the id of each source mod handled so far to the commit it was built from; this
    mod's commit is added to it. The build is skipped when nothing it is built from has changed.
    """
    mod_id = str(mod["id"])
    clone = MODS_SRC_DIR / mod_id
    state_file = MODS_SRC_DIR / f"{mod_id}.build.json"
    src = mod["src"]
    kind, ref, remote_commit = resolve_ref(git, src)
    key = {
        "repo": src["repo"], kind: ref,
        "commit": remote_commit,
        # Built against its deps from the local Maven repository: a rebuilt dep means a rebuild.
        "deps": {dep: built[dep] for dep in sorted(src.get("deps") or []) if dep in built},
        "mvnRepo": MVN_REPO.resolve().as_posix(),
    }
    state = build_state.load(state_file) or {}
    jar = clone / state["jar"] if state.get("jar") else None
    # The mods built against it need what it published there: an empty repository means a rebuild.
    published = MVN_REPO.is_dir() and any(MVN_REPO.iterdir())
    if jar is not None and published and build_state.is_current(state_file, key, [jar]):
        commit = state["version"]
        log(f"=== {mod_id}: {commit} is already built, no change in the source; skipping the build")
    else:
        log(f"=== Building {mod_id} from {src['repo']}")
        build_state.forget(state_file)
        commit = checkout_source(git, mod, clone, kind, ref)
        write_local_properties(clone)

        gradlew = clone / GRADLEW
        if not gradlew.exists():
            raise BuildError(f"{mod_id} has no {GRADLEW} in {clone}: only Gradle builds are supported")
        if os.name != "nt":
            gradlew.chmod(gradlew.stat().st_mode | stat.S_IXUSR)
        run([str(gradlew), "build", "--no-daemon"], clone, f"Building {mod_id}")
        run([str(gradlew), "publish", "--no-daemon"], clone, f"Publishing {mod_id} to {MVN_REPO}")

        jar = mod_jar(mod_id, clone)
        key["commit"] = build_state.head_commit(git, clone)  # what was actually built
        build_state.record(state_file, key, jar=jar.relative_to(clone).as_posix(), version=commit)
        log(f"Built {jar.name} ({commit})")
    built[mod_id] = key["commit"]
    data = jar.read_bytes()
    return {
        "id": mod_id,
        "name": str(mod.get("name") or mod_id),
        "title": str(mod.get("name") or mod_id),
        "version": commit,
        "file": jar.name,
        "size": len(data),
        "sha1": hashlib.sha1(data).hexdigest(),
        "sha512": hashlib.sha512(data).hexdigest(),
        "client": bool(mod.get("client")),
        "server": bool(mod.get("server")),
        "admin": bool(mod.get("admin")),
        "src": {"repo": mod["src"]["repo"], "ref": commit},
        "path": jar,
        "clone": clone,
        "commit": key["commit"],
    }


def build_sources(mods: list[dict]) -> list[dict]:
    MVN_REPO.mkdir(parents=True, exist_ok=True)
    order = build_order(mods)
    if not order:
        return []
    git = require_tool("git")
    find_java()
    log(f"Building {len(order)} mods from source, in this order: {', '.join(str(m['id']) for m in order)}")
    built: dict[str, str] = {}  # id -> commit, filled in build order, so deps come first
    return [build_from_source(git, mod, built) for mod in order]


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
    name = ((config.get("minecraft") or {}).get("modpack") or {}).get("name")
    if name:
        return str(name)
    motd = (((config.get("minecraft") or {}).get("server") or {}).get("properties") or {}).get("motd")
    return str(motd or "Minecraft")


def build_modpack(
    config: dict, mods: list[dict], jars: dict[str, Path], www_dir: Path, neoforge: str, admin: bool = False,
) -> None:
    """Build the modpack in www/modpack/<version>, or the admin modpack in <version>-admin."""
    minecraft_version = str(config["minecraft"]["version"])
    suffix = "-admin" if admin else ""
    pack_dir = www_dir / "modpack" / f"{minecraft_version}{suffix}"
    if pack_dir.exists():
        shutil.rmtree(pack_dir)  # generated: rebuilt from config.yaml on every run
    (pack_dir / "mods").mkdir(parents=True)
    for mod in mods:
        shutil.copy2(jars[mod["file"]], pack_dir / "mods" / mod["file"])

    name = f"{_pack_name(config)}-{minecraft_version}" + (" (admin)" if admin else "")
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
                "id": mod["id"], "name": mod["name"], "title": mod["title"], "version": mod["version"],
                "file": f"mods/{mod['file']}", "size": mod["size"], "sha512": mod["sha512"],
                **({"src": mod["src"]} if "src" in mod else
                   {"modrinth": {"project": mod["project_id"], "version": mod["version_id"]}}),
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
            if "src" not in mod
        ],
        "dependencies": {"minecraft": minecraft_version, "neoforge": neoforge},
    }
    file_name = re.sub(r"[^A-Za-z0-9._-]+", "-", _pack_name(config)).strip("-") or "modpack"
    mrpack = pack_dir / f"{file_name}-{minecraft_version}{suffix}.mrpack"
    with zipfile.ZipFile(mrpack, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("modrinth.index.json", json.dumps(mrpack_index, indent=2))
        # Mods built from source are not on Modrinth: launchers copy overrides/ into the instance.
        for mod in mods:
            if "src" in mod:
                zf.write(jars[mod["file"]], f"overrides/mods/{mod['file']}")
    log(f"{'Admin' if admin else 'Client'} modpack: {len(mods)} mods in {pack_dir} (and {mrpack.name})")


# --- bot plugins ----------------------------------------------------------------------------------


def copy_bot_plugins(mods: list[dict], www_dir: Path) -> list[str]:
    """Copy each source mod's bot folder to www/bot/<id>, complete; return the ids of the mods that have one."""
    bot_dir = www_dir / "bot"
    if bot_dir.exists():
        shutil.rmtree(bot_dir)  # generated: rebuilt on every run
    bot_dir.mkdir()
    copied = []
    for mod in mods:
        if "src" in mod and (mod["clone"] / "bot").is_dir():
            shutil.copytree(mod["clone"] / "bot", bot_dir / mod["id"])
            _copy_bot_resources(mod, bot_dir / mod["id"])
            _list_files(bot_dir / mod["id"])
            copied.append(mod["id"])
    return copied


def _copy_bot_resources(mod: dict, copy: Path) -> None:
    """Copy what the plugin reads outside its folder into resources/<n>, and point its plugin.json there."""
    clone = mod["clone"].resolve()
    source = clone / "bot"
    plugin_json = copy / "plugin.json"
    if not plugin_json.is_file():
        return
    try:
        plugin = json.loads(plugin_json.read_text(encoding="utf-8"))
    except ValueError as error:
        raise BuildError(f"bot/plugin.json of {mod['id']} is not valid JSON: {error}") from error

    resources = []
    for number, name in enumerate(plugin.get("resources") or [], start=1):
        folder = (source / name).resolve()
        if not folder.is_relative_to(clone) or not folder.is_dir():
            raise BuildError(f"bot/plugin.json of {mod['id']} has the resource folder {name}, which is not in its repository")
        if folder.is_relative_to(source):  # copied already
            resources.append(name)
            continue
        target = copy / "resources" / str(number)
        for file in folder.rglob("*.json"):
            relative = file.relative_to(folder)
            if BOT_RESOURCES.fullmatch(relative.as_posix()):
                (target / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target / relative)
        if target.exists():  # without files, there would be nothing to download
            resources.append(f"resources/{number}")
    if "resources" in plugin:
        plugin["resources"] = resources
        plugin_json.write_text(json.dumps(plugin, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _list_files(folder: Path) -> None:
    """Write files.json: the other files in the folder, with their SHA-256. A download needs to know both."""
    files = {
        file.relative_to(folder).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in sorted(folder.rglob("*")) if file.is_file() and file != folder / "files.json"
    }
    (folder / "files.json").write_text(json.dumps({"files": files}, indent=2) + "\n", encoding="utf-8", newline="\n")


# --- main ------------------------------------------------------------------------------------------


def main() -> int:
    try:
        config = load_config()
        dirs = installation_dirs(config)
        server_dir, www_dir = dirs["server"], dirs["authServer"] / "www"
        neoforge = installed_neoforge_version(server_dir)
        if not www_dir.is_dir():
            raise BuildError(f"{www_dir} does not exist: run create_servers.py first")

        minecraft_version = str(config["minecraft"]["version"])
        mods = config_mods(config)
        log(f"Minecraft {minecraft_version}, NeoForge {neoforge}: {len(mods)} mods in minecraft.modpack.mods")
        resolved = [resolve(mod, minecraft_version, "neoforge") for mod in mods if mod.get("src") is None]
        for mod in resolved:
            sides = " and ".join(side for side in ("client", "server") if mod[side])
            log(f"  {mod['id']}: {mod['version']} ({mod['file']}) for {sides}")
        check_dependencies(resolved)
        jars = {mod["file"]: download(mod) for mod in resolved}

        built = build_sources(mods)
        for mod in built:
            if mod["file"] in jars:
                raise BuildError(f"{mod['id']} builds {mod['file']}, a file name another mod already has")
            jars[mod["file"]] = mod["path"]
        # In config.yaml order.
        order = {str(mod["id"]): index for index, mod in enumerate(mods)}
        everything = sorted(resolved + built, key=lambda m: order[m["id"]])

        install_server_mods([m for m in everything if m["server"]], jars, server_dir)
        client_mods = [m for m in everything if m["client"]]
        # Players get the client mods without the admin ones; admins get all of them.
        build_modpack(config, [m for m in client_mods if not m["admin"]], jars, www_dir, neoforge)
        build_modpack(config, client_mods, jars, www_dir, neoforge, admin=True)

        for mod_id in mod_docs.write_mod_docs(everything, www_dir):
            log(f"WARNING: {mod_id} has no {' or '.join(mod_docs.DOC_FILES)}, so it gets no page in www/doc/mods")
        log(f"Mod docs: {www_dir / 'doc' / 'mods.html'}")

        bots = copy_bot_plugins(everything, www_dir)
        log(f"Bot plugins: {', '.join(bots) or 'none'} in {www_dir / 'bot'}")
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1
    log("Done. Restart the Minecraft server if its mods changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
