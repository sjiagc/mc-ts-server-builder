"""Where things go: the repo layout and the installation section of src/config.yaml.

Fixed:
  build/                        downloads and build trees (Drasl clone, nginx zip, mods)

From installation in src/config.yaml (relative paths are relative to the repo root;
{minecraft.version} in a path is replaced by that setting's value):
  client      (default client)              the Minecraft client
  server      (default server/mc)           the Minecraft server
  authServer  (default server/auth-server)  drasl/, nginx/, www/, start-auth-server.ps1,
                                            stop-auth-server.ps1

Next to authServer, in its parent folder (servers_dir, default server/):
  start-servers.ps1, stop-servers.ps1, server-config.yaml (its mcServer.path points to the
  Minecraft server), lastIp
"""

from __future__ import annotations

import os
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
ROOT_DIR = SRC_DIR.parent
CONFIG_PATH = SRC_DIR / "config.yaml"
BUILD_DIR = ROOT_DIR / "build"

DEFAULTS = {
    "client": "client",
    "server": "server/mc",
    "authServer": "server/auth-server",
}

VERSION_PLACEHOLDER = "{minecraft.version}"


def installation_dirs(config: dict) -> dict[str, Path]:
    """The installation paths from config.yaml, as absolute paths, with defaults for missing ones."""
    section = config.get("installation") or {}
    dirs = {}
    for key, default in DEFAULTS.items():
        value = str(section.get(key) or default)
        if VERSION_PLACEHOLDER in value:
            version = (config.get("minecraft") or {}).get("version")
            if not version:
                raise SystemExit(f"ERROR: installation.{key} uses {VERSION_PLACEHOLDER}, "
                                 f"but minecraft.version is not set in {CONFIG_PATH}")
            value = value.replace(VERSION_PLACEHOLDER, str(version))
        path = Path(os.path.expandvars(os.path.expanduser(value)))
        dirs[key] = path if path.is_absolute() else (ROOT_DIR / path).resolve()
    return dirs


def servers_dir(dirs: dict[str, Path]) -> Path:
    """The folder next to installation.authServer, for the files that run both servers."""
    return dirs["authServer"].parent


def windows_relative(target: Path, base: Path) -> str:
    """target relative to base with backslashes, for the generated PowerShell scripts.

    Absolute if there is no relative path (different drives). Scripts join it to their own folder,
    so the installation folders can be moved together without regenerating them.
    """
    try:
        return os.path.relpath(target, base).replace("/", "\\")
    except ValueError:
        return str(target.resolve())
