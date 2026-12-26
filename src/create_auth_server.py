"""Build the Drasl auth server into <authServer>/drasl, configured from src/config.yaml.

<authServer> is installation.authServer in config.yaml (default server/auth-server).

Steps:
  1. Resolve the Drasl release tag (latest vX.Y.Z tag if auth_server.version is null).
  2. Clone the repository at that tag into build/drasl (or update an existing clone).
  3. Build it with the go, npm and node on PATH (cgo also needs gcc, for SQLite):
       npm ci -> swag (swagger.json) -> node esbuild.config.js -> go build
     Steps 2 and 3 are skipped when build/drasl already holds a build of the same repository, tag
     and commit (recorded in build/drasl.build.json; see build_state.py). Delete that file to
     force a rebuild.
  4. Copy the binary, LICENSE and the assets, view, public and locales folders
     into <authServer>/drasl.
  5. Create <authServer>/drasl/config.toml from Drasl's example if it is missing,
     and set the top-level keys listed in auth_server.config (Domain, DefaultAdmins...).

Start Drasl from <authServer>/drasl, since DataDirectory and StateDirectory are relative:
  cd server/auth-server/drasl
  .\\drasl.exe -config config.toml

Re-running is safe: config.toml and Drasl's state are kept; build output is replaced, or kept
when the source has not changed.

Usage:
  D:\\develop\\py-envs\\mc\\python.exe src/create_auth_server.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

import build_state
from installation import BUILD_DIR as BUILD_ROOT
from installation import CONFIG_PATH, ROOT_DIR, installation_dirs

BUILD_DIR = BUILD_ROOT / "drasl"
STATE_FILE = BUILD_ROOT / "drasl.build.json"  # what build/drasl was last built from
# Set from installation.authServer in config.yaml by load_config().
OUTPUT_DIR = Path()

BINARY = "drasl.exe" if os.name == "nt" else "drasl"
# What Drasl's `make install` installs, besides the binary.
ARTIFACT_DIRS = ["assets", "view", "public", "locales"]
ARTIFACT_FILES = ["LICENSE"]


class BuildError(Exception):
    """A problem the user needs to fix; printed without a traceback."""


def log(message: str) -> None:
    print(f"[create_auth_server] {message}", flush=True)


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


def load_config() -> dict:
    global OUTPUT_DIR
    with open(CONFIG_PATH, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    OUTPUT_DIR = installation_dirs(config)["authServer"] / "drasl"
    auth = config.get("auth_server") or {}
    if not auth.get("repository"):
        raise BuildError(f"auth_server.repository is not set in {CONFIG_PATH}")
    values = auth.get("config") or {}
    if not isinstance(values, dict):
        raise BuildError("auth_server.config must be a mapping of Drasl config keys to values")
    for key, value in values.items():
        toml_value(key, value)  # validate early
    return auth


# --- source --------------------------------------------------------------------


def _tag_key(tag: str) -> tuple[int, ...]:
    return tuple(int(part) for part in tag[1:].split("."))


def resolve_tag(git: str, repository: str, configured: str | None) -> str:
    """Return the configured tag, or the highest release tag (vX.Y.Z, no pre-release suffix).

    Drasl publishes releases only as git tags, not as GitHub releases.
    """
    output = run([git, "ls-remote", "--tags", "--refs", repository], ROOT_DIR, "Listing tags")
    tags = [line.rsplit("refs/tags/", 1)[-1] for line in output.splitlines() if "refs/tags/" in line]

    if configured:
        if configured not in tags:
            raise BuildError(f"Tag {configured} does not exist in {repository}")
        return configured

    releases = [t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    if not releases:
        raise BuildError(f"No release tags (vX.Y.Z) found in {repository}")
    return max(releases, key=_tag_key)


def checkout(git: str, repository: str, tag: str) -> None:
    if (BUILD_DIR / ".git").exists():
        run([git, "fetch", "--depth", "1", "origin", "tag", tag], BUILD_DIR, f"Fetching {tag}")
        run([git, "-c", "advice.detachedHead=false", "checkout", "--force", tag], BUILD_DIR, f"Checking out {tag}")
        # Remove leftovers from an earlier build, but keep node_modules to save a download.
        run([git, "clean", "-fdx", "-e", "node_modules"], BUILD_DIR, "Cleaning the clone")
    else:
        BUILD_DIR.parent.mkdir(parents=True, exist_ok=True)
        if BUILD_DIR.exists():
            raise BuildError(f"{BUILD_DIR} exists but is not a git clone; delete it and re-run")
        run(
            [git, "-c", "advice.detachedHead=false", "clone", "--depth", "1", "--branch", tag, repository, str(BUILD_DIR)],
            ROOT_DIR,
            f"Cloning {repository} at {tag}",
        )


# --- build ---------------------------------------------------------------------


def build(go: str, npm: str, node: str) -> None:
    """The steps of Drasl's `make build`, without the Linux-only hardening flags."""
    run([npm, "ci", "--no-audit", "--no-fund"], BUILD_DIR, "Installing npm packages")
    run(
        [go, "tool", "swag", "init", "--generalInfo", "api.go", "--output", "./assets/", "--outputTypes", "json"],
        BUILD_DIR,
        "Generating swagger.json",
    )
    run([node, "esbuild.config.js"], BUILD_DIR, "Bundling the web frontend")

    env = dict(os.environ, CGO_ENABLED="1")  # the SQLite driver needs cgo (and gcc)
    run([go, "build", "-o", BINARY], BUILD_DIR, "Building the Go binary", env=env)
    if not (BUILD_DIR / BINARY).exists():
        raise BuildError(f"go build did not produce {BINARY}")


def _same_file(source: Path, target: Path) -> bool:
    """True if target is an unchanged copy of source (copy2 keeps the modification time)."""
    if not target.is_file():
        return False
    a, b = source.stat(), target.stat()
    return a.st_size == b.st_size and a.st_mtime_ns == b.st_mtime_ns


def copy_artifacts() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name in [BINARY, *ARTIFACT_FILES]:
        # An unchanged drasl.exe is not copied again, so a running Drasl does not block a re-run.
        if not _same_file(BUILD_DIR / name, OUTPUT_DIR / name):
            shutil.copy2(BUILD_DIR / name, OUTPUT_DIR / name)
    for name in ARTIFACT_DIRS:
        target = OUTPUT_DIR / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(BUILD_DIR / name, target)
    log(f"Copied {BINARY}, {', '.join(ARTIFACT_FILES + ARTIFACT_DIRS)} to {OUTPUT_DIR}")


# --- config.toml ---------------------------------------------------------------------


def toml_value(key: str, value) -> str:
    """Format a top-level TOML value: string, integer, float, boolean, or a list of those."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        # JSON string escaping is valid for TOML basic strings.
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(key, item) for item in value) + "]"
    raise BuildError(
        f"auth_server.config.{key}: {type(value).__name__} values are not supported; "
        "use a string, number, boolean or list (edit [tables] in config.toml directly)"
    )


def apply_config(values: dict) -> None:
    """Set top-level keys in config.toml, creating it from Drasl's example if it is missing."""
    path = OUTPUT_DIR / "config.toml"
    if not path.exists():
        shutil.copy2(BUILD_DIR / "example" / "config-example.toml", path)
        log(f"Created {path} from Drasl's example config")
    if not values:
        log("No auth_server.config in config.yaml; leaving config.toml as is")
        return

    text = path.read_text(encoding="utf-8")
    # Top-level keys must come before the first [table] header.
    table = re.search(r"^[ \t]*\[", text, re.M)
    head, tail = (text[: table.start()], text[table.start():]) if table else (text, "")

    added = []
    for key, value in values.items():
        line = f"{key} = {toml_value(key, value)}"
        pattern = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=.*$", re.M)
        if pattern.search(head):
            head = pattern.sub(lambda _: line, head, count=1)
        else:
            added.append(line)
    if added:
        # Keep a comment block that sits right above the first [table] attached to it.
        lines = head.rstrip("\n").split("\n")
        attached = []
        while lines and lines[-1].lstrip().startswith("#"):
            attached.insert(0, lines.pop())
        head = "\n".join(lines).rstrip("\n") + "\n\n" + "\n".join(added) + "\n\n"
        if attached:
            head += "\n".join(attached) + "\n"

    path.write_text(head + tail, encoding="utf-8")
    log(f"Set {len(values)} keys in {path}: {', '.join(values)}")


# --- main ------------------------------------------------------------------------------


def main() -> int:
    try:
        auth = load_config()
        git = require_tool("git")

        tag = resolve_tag(git, auth["repository"], auth.get("version"))
        log(f"Drasl {tag}")
        key = {
            "repository": auth["repository"],
            "tag": tag,
            "commit": build_state.remote_commit(git, auth["repository"], "tag", tag),
        }
        outputs = [BUILD_DIR / name for name in [BINARY, *ARTIFACT_FILES, *ARTIFACT_DIRS]]
        outputs.append(BUILD_DIR / "example" / "config-example.toml")  # for a new config.toml
        if build_state.is_current(STATE_FILE, key, outputs):
            log(f"{BUILD_DIR} already holds Drasl {tag} at {key['commit'][:12]}: no change in the source, skipping the build")
        else:
            go = require_tool("go")
            npm = require_tool("npm")
            node = require_tool("node")
            build_state.forget(STATE_FILE)
            checkout(git, auth["repository"], tag)
            build(go, npm, node)
            key["commit"] = build_state.head_commit(git, BUILD_DIR)  # what was actually built
            build_state.record(STATE_FILE, key)
        copy_artifacts()
        apply_config(auth.get("config") or {})
    except BuildError as error:
        log(f"ERROR: {error}")
        return 1

    log(f"Done. Drasl is in {OUTPUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
