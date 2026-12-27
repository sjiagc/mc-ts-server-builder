"""Build the Minecraft client launcher (an HMCL fork) and install it, from src/config.yaml.

<client> and <authServer> are installation.client and installation.authServer in config.yaml
(defaults client and server/auth-server).

Run create_servers.py first: it creates <authServer>/www and start-servers.ps1 (next to
<authServer>), and this script stops without building if either is missing.

Steps:
  1. Clone minecraft.client.repository at minecraft.client.branch into build/mc-ts-client (or update an existing
     clone to the branch's latest commit, discarding local changes and old build output).
  2. Take the release version from the latest release tag (vX.Y.Z) in the branch's history,
     i.e. the upstream release the branch is based on (e.g. 3.17.3).
  3. Build the release .jar, .exe and .sh with Gradle, as HMCL's release builds are made:
     gradlew makeExecutables with VERSION_TYPE=stable, VERSION_ROOT=X.Y, BUILD_NUMBER=Z.
     Gradle needs a JDK (JAVA_HOME, or java on PATH).
  4. Copy HMCL-X.Y.Z.jar, .exe and .sh into <client> and <authServer>/www/client (served on the
     webPort), replacing the files an earlier run put there. Other files there are left alone.

Steps 1 to 3 are skipped when the branch's latest commit (asked from the remote with git
ls-remote) is the one build/mc-ts-client last built and its files are still there (recorded in
build/mc-ts-client.build.json; see build_state.py). Step 4 always runs. Delete that file to force
a rebuild.

The build is unsigned, so the launcher calls itself unofficial, and it cannot update itself:
HMCL checks for and applies updates only when its own signature verifies, so it never offers
to replace this build with the official HMCL.

Re-running is safe: it rebuilds from the branch's latest commit, or only reinstalls the files
when that commit is already built.

Usage:
  D:\\develop\\py-envs\\mc\\python.exe src/create_mc_client.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import yaml

import build_state
from installation import BUILD_DIR as BUILD_ROOT
from installation import CONFIG_PATH, ROOT_DIR, installation_dirs, servers_dir

BUILD_DIR = BUILD_ROOT / "mc-ts-client"
STATE_FILE = BUILD_ROOT / "mc-ts-client.build.json"  # what build/mc-ts-client was last built from
ARTIFACTS_DIR = BUILD_DIR / "HMCL" / "build" / "libs"
GRADLEW = "gradlew.bat" if os.name == "nt" else "gradlew"
EXTENSIONS = [".jar", ".exe", ".sh"]

# Lists the files this script installed in a folder, so the next run can replace them.
MANIFEST = ".mc-server-builder-client.json"


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[create_mc_client] {message}", flush=True)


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


# --- config ------------------------------------------------------------------


def load_config() -> tuple[dict, dict[str, Path]]:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    client = (config.get("minecraft") or {}).get("client") or {}
    for key in "repository", "branch":
        if not client.get(key):
            raise BuildError(f"minecraft.client.{key} is not set in {CONFIG_PATH}")
    return client, installation_dirs(config)


# --- source --------------------------------------------------------------------


def checkout(git: str, repository: str, branch: str) -> None:
    """Clone or update to the branch's latest commit, with its history and tags (for the version).

    The clone is partial (--filter=blob:none): full history, but file contents only as needed.
    """
    if (BUILD_DIR / ".git").exists():
        run([git, "remote", "set-url", "origin", repository], BUILD_DIR, "Setting the remote")
        shallow = run([git, "rev-parse", "--is-shallow-repository"], BUILD_DIR, "Checking the clone").strip()
        fetch = [git, "fetch", "--tags", "--force"] + (["--unshallow"] if shallow == "true" else [])
        run(fetch + ["origin", branch], BUILD_DIR, f"Fetching {branch}")
        run([git, "checkout", "--force", "-B", branch, "FETCH_HEAD"], BUILD_DIR, f"Checking out {branch}")
        run([git, "clean", "-fdx"], BUILD_DIR, "Cleaning the clone")  # old build output too
    else:
        BUILD_DIR.parent.mkdir(parents=True, exist_ok=True)
        if BUILD_DIR.exists():
            raise BuildError(f"{BUILD_DIR} exists but is not a git clone; delete it and re-run")
        run(
            [git, "clone", "--filter=blob:none", "--branch", branch, repository, str(BUILD_DIR)],
            ROOT_DIR,
            f"Cloning {repository} at {branch}",
        )
    commit = run([git, "log", "-1", "--format=%h %s"], BUILD_DIR, "Reading the commit").strip()
    log(f"Building {branch} at {commit}")


def resolve_version(git: str) -> tuple[str, str]:
    """Return (versionRoot, build number) for the release version, e.g. ("3.17", "3").

    From the latest release tag (vX.Y.Z, not the vX.Y.0.N development builds) in the branch's
    history: the upstream release the branch is based on.
    """
    output = run(
        [git, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*", "--exclude", "v*.*.*.*"],
        BUILD_DIR, "Finding the release this branch is based on",
    )
    tag = output.strip()
    match = re.fullmatch(r"v(\d+\.\d+)\.(\d+)", tag)
    if not match:
        raise BuildError(f"Release tag {tag!r} is not of the form vX.Y.Z (e.g. v3.17.3)")
    return match.group(1), match.group(2)


# --- build ---------------------------------------------------------------------


def find_java_home() -> None:
    """Gradle runs on JAVA_HOME, or the java on PATH; fail early with a clear message if neither."""
    java_home = os.environ.get("JAVA_HOME")
    java_name = "java.exe" if os.name == "nt" else "java"
    if java_home and (Path(java_home) / "bin" / java_name).exists():
        log(f"Using the JDK at JAVA_HOME={java_home}")
        return
    java = shutil.which("java")
    if java is None:
        raise BuildError("No JDK found: set JAVA_HOME or put java on PATH (the release build uses Java 25)")
    log(f"Using the java on PATH: {java}")


def build(version_root: str, build_number: str) -> list[Path]:
    """Build the release .jar, .exe and .sh, version <version_root>.<build_number>; return their paths."""
    gradlew = BUILD_DIR / GRADLEW
    if not gradlew.exists():
        raise BuildError(f"{gradlew} does not exist; is {BUILD_DIR} the launcher's repository?")
    if os.name != "nt":
        gradlew.chmod(gradlew.stat().st_mode | stat.S_IXUSR)
    version = f"{version_root}.{build_number}"
    log(f"Building release version {version} (stable channel)")
    # How HMCL's own release builds are versioned: VERSION_ROOT.BUILD_NUMBER, channel VERSION_TYPE.
    env = dict(os.environ, VERSION_TYPE="stable", VERSION_ROOT=version_root, BUILD_NUMBER=build_number)
    run([str(gradlew), "makeExecutables", "--no-daemon"], BUILD_DIR, "Building the launcher", env=env)

    artifacts = []
    for extension in EXTENSIONS:
        path = ARTIFACTS_DIR / f"HMCL-{version}{extension}"
        if not path.is_file():
            raise BuildError(f"The build did not produce {path}")
        artifacts.append(path)
        log(f"Built {path.name}")
    return artifacts


# --- install -------------------------------------------------------------------


def install(artifacts: list[Path], dest: Path) -> None:
    """Copy the artifacts into dest, removing the files an earlier run installed there."""
    dest.mkdir(parents=True, exist_ok=True)
    manifest = dest / MANIFEST
    previous = []
    if manifest.exists():
        previous = json.loads(manifest.read_text(encoding="utf-8")).get("files", [])

    names = [artifact.name for artifact in artifacts]
    for name in previous:
        if name not in names and (dest / name).is_file():
            (dest / name).unlink()
            log(f"Removed {name} from {dest}")
    for artifact in artifacts:
        target = dest / artifact.name
        shutil.copy2(artifact, target)
        if artifact.suffix == ".sh" and os.name != "nt":
            target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    manifest.write_text(json.dumps({"files": names}, indent=2) + "\n", encoding="utf-8")
    log(f"Installed {', '.join(names)} into {dest}")


def main() -> int:
    try:
        client, dirs = load_config()
        www = dirs["authServer"] / "www"
        start_servers = servers_dir(dirs) / "start-servers.ps1"  # written last by create_servers.py
        for needed in www, start_servers:
            if not needed.exists():
                raise BuildError(f"{needed} does not exist: run create_servers.py first")
        git = require_tool("git")

        key = {
            "repository": client["repository"],
            "branch": client["branch"],
            "commit": build_state.remote_commit(git, client["repository"], "branch", client["branch"]),
        }
        state = build_state.load(STATE_FILE) or {}
        artifacts = [ARTIFACTS_DIR / name for name in state.get("artifacts", [])]
        if build_state.is_current(STATE_FILE, key, artifacts):
            log(f"{BUILD_DIR} already holds {client['branch']} at {key['commit'][:12]}: "
                "no change in the source, skipping the build")
        else:
            find_java_home()
            build_state.forget(STATE_FILE)
            checkout(git, client["repository"], client["branch"])
            artifacts = build(*resolve_version(git))
            key["commit"] = build_state.head_commit(git, BUILD_DIR)  # what was actually built
            build_state.record(STATE_FILE, key, artifacts=[artifact.name for artifact in artifacts])
        for dest in dirs["client"], www / "client":
            install(artifacts, dest)
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1
    log("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
