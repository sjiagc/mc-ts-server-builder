"""Skip a source build when nothing it is built from has changed.

A build that succeeds records what it was built from (its key: the repository, the ref and the
commit, plus anything else that changes the output) in a small JSON state file next to its build
tree in build/. The next run asks the remote for the ref's current commit with git ls-remote,
without fetching anything, and builds again only if the key differs, the state file is missing,
or an output is gone. The state file is removed before a build starts, so a failed build is never
taken for a good one.

To force a rebuild, delete the state file (or the whole build tree).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


def remote_commit(git: str, repository: str, kind: str, ref: str) -> str | None:
    """The commit that branch or tag `ref` points to in `repository`, or None if it cannot be found.

    `kind` is "branch" or "tag". For an annotated tag, the commit it points to (the peeled ref)
    is returned when the remote lists it. Nothing is fetched.
    """
    if kind == "branch":
        refs = [f"refs/heads/{ref}"]
    elif kind == "tag":
        refs = [f"refs/tags/{ref}", f"refs/tags/{ref}^{{}}"]
    else:
        raise ValueError(f"kind must be 'branch' or 'tag', not {kind!r}")
    result = subprocess.run(
        [git, "ls-remote", repository, *refs], stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        return None
    found = {}
    for line in result.stdout.splitlines():
        sha, _, name = line.partition("\t")
        found[name.strip()] = sha.strip()
    for name in reversed(refs):  # the peeled tag first
        if found.get(name):
            return found[name]
    return None


def head_commit(git: str, clone: Path) -> str:
    """The full commit a clone has checked out."""
    result = subprocess.run(
        [git, "rev-parse", "HEAD"], cwd=clone, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return result.stdout.strip()


def load(state_file: Path) -> dict | None:
    """The state a successful build recorded, or None."""
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def is_current(state_file: Path, key: dict, outputs: list[Path]) -> bool:
    """True if the last successful build had this key and all its outputs still exist.

    A key with a None value (for example, a commit that could not be looked up) is never current.
    """
    if any(value is None for value in key.values()) or not outputs:
        return False
    if not all(path.exists() for path in outputs):
        return False
    state = load(state_file)
    return state is not None and state.get("key") == key


def forget(state_file: Path) -> None:
    """Remove the state before building, so an interrupted or failed build is built again."""
    state_file.unlink(missing_ok=True)


def record(state_file: Path, key: dict, **extra) -> None:
    """Record a successful build: its key, and anything else the next run needs (such as outputs)."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"key": key, **extra}, indent=2) + "\n", encoding="utf-8")
