# create_auth_server.py

## 1. Purpose

Builds the Drasl authentication server (an open-source Yggdrasil-compatible Minecraft auth server) from source and installs it into `<authServer>/drasl`, configured from `src/config.yaml`.

`<authServer>` is `installation.authServer` from `src/config.yaml` (default `server/auth-server`, relative to the repo root).

The script:

1. Resolves the Drasl release tag (the configured one, or the highest `vX.Y.Z` tag).
2. Clones the repository at that tag into `build/drasl`, or updates an existing clone.
3. Builds it with the `go`, `npm` and `node` on PATH. This is the same as Drasl's `make build`, without the Linux-only hardening flags.
4. Copies the binary, `LICENSE` and the `assets`, `view`, `public` and `locales` folders into `<authServer>/drasl`. These are the files Drasl's `make install` installs.
5. Creates `<authServer>/drasl/config.toml` from Drasl's example if it is missing, then sets the top-level keys listed in `auth_server.config`.

It never starts Drasl. Drasl must be started from `<authServer>/drasl` because `DataDirectory` and `StateDirectory` are relative paths:

```
cd server/auth-server/drasl
.\drasl.exe -config config.toml
```

The module docstring must state the steps above, this start command, the re-run safety statement ("config.toml and Drasl's state are kept; build output is replaced") and the usage line.

## 2. Invocation

```
D:\develop\py-envs\mc\python.exe src/create_auth_server.py
```

- Arguments: none. Any arguments are ignored; there is no argument parsing.
- Working directory: any. All paths come from `installation.py`, which resolves them from the script's location.
- Entry point: `if __name__ == "__main__": sys.exit(main())`.
- Exit codes:
  - `0`: success.
  - `1`: a `BuildError` (a problem the user must fix). It is logged as `ERROR: <message>`, with no traceback.
  - Non-zero, with a Python traceback: any other exception. Examples are an unreadable or missing `config.yaml`, invalid YAML, and a missing file during a copy. These exceptions are not caught.
- Log line prefix: every line the script prints itself is `[create_auth_server] <message>`, printed with `flush=True`. The captured output of child processes is printed as is, without the prefix.

## 3. Dependencies

**Python modules**

- Standard library: `json`, `os`, `re`, `shutil`, `subprocess`, `sys`, `pathlib.Path`. The module also has `from __future__ import annotations`.
- Third party: `yaml` (PyYAML), used only for `yaml.safe_load`.
- From `installation.py`:
  - `BUILD_DIR`, imported as `BUILD_ROOT`: `<repo>/build`.
  - `CONFIG_PATH`: `<repo>/src/config.yaml`.
  - `ROOT_DIR`: the repo root, i.e. the parent of `src/`.
  - `installation_dirs(config) -> dict[str, Path]`. It returns absolute paths for the keys `client`, `server` and `authServer`. Each value is taken from `config["installation"]`, falling back to the defaults `client`, `server/mc` and `server/auth-server`. `~` and environment variables are expanded. A relative path is resolved against `ROOT_DIR`. Only `["authServer"]` is used here.

**External tools on PATH**

The script looks these up with `shutil.which` and calls them by their resolved full path:

- `git`
- `go`: it must support `go tool`, because swag is run as a Go tool from Drasl's `go.mod`.
- `npm`
- `node`

`gcc` (or another cgo C compiler) is also needed, because `go build` runs with `CGO_ENABLED=1` for the SQLite driver. The script does not check for it. A missing compiler shows up as a failed `go build`.

**Network services**

- The git repository in `auth_server.repository` (default `https://github.com/unmojang/drasl`). The script uses it for `ls-remote`, `clone` and `fetch`.
- The npm registry, through `npm ci`.
- The Go module proxy, through `go tool swag` and `go build`, which download modules as needed.

Drasl publishes its releases only as git tags, not as GitHub releases. The script therefore never calls the GitHub API.

## 4. Inputs

### 4.1 Configuration (src/config.yaml)

| Key | Type | Required / default | Meaning | Validation |
|-----|------|--------------------|---------|------------|
| `installation.authServer` | string (path) | optional; default `server/auth-server` | Install root. Drasl goes into `<authServer>/drasl`. | Handled by `installation_dirs`: an empty or null value means the default; `~` and `$VARS` are expanded; a relative path is resolved against the repo root. |
| `auth_server` | mapping | optional (null or missing is treated as `{}`), but `repository` inside it is required | The Drasl settings. | None beyond its keys. |
| `auth_server.repository` | string (git URL) | **required** | The Drasl git repository to clone. | Must be truthy, else BuildError `auth_server.repository is not set in <CONFIG_PATH>`. |
| `auth_server.version` | string or null | optional; default null | The release tag to build, e.g. `"v4.0.2"`. A null or empty value means the latest release tag (the highest `vX.Y.Z`). | When it is set, it must exactly equal one of the remote tag names, else BuildError `Tag <version> does not exist in <repository>`. |
| `auth_server.config` | mapping or null | optional; default `{}` | Top-level keys to write into `config.toml`, as key → value. The order is kept. | Must be a mapping (dict), else BuildError `auth_server.config must be a mapping of Drasl config keys to values`. Each value must be a TOML-formattable string, int, float, bool or list of these (see 6.8). The values are validated in `load_config`, before any tool runs or anything is downloaded. |

The current `auth_server.config` in `config.yaml` sets `Domain`, `BaseURL`, `ListenAddress`, `DefaultAdmins` (a list), `DataDirectory` (`"."`) and `StateDirectory` (`./state`). The script does not know or check Drasl's key names. It writes any key it is given.

No other section of `config.yaml` is read.

### 4.2 Files read

- `src/config.yaml`, read as UTF-8 and parsed with `yaml.safe_load`. An empty file means `{}`.
- `build/drasl/example/config-example.toml`, read only when `<authServer>/drasl/config.toml` does not exist. It is copied as is.
- `<authServer>/drasl/config.toml`, read as UTF-8 when `auth_server.config` is non-empty.
- The build outputs in `build/drasl` (see 6.7).

### 4.3 Environment

- Read: `PATH`, indirectly, through `shutil.which` and the child processes. `installation_dirs` expands environment variables in `installation.authServer`.
- Set for child processes: only `go build` gets a changed environment, `dict(os.environ, CGO_ENABLED="1")`. All other commands inherit the environment unchanged (`env=None`).
- The script never changes its own `os.environ`.

## 5. Outputs

| Path | Created or modified | Content rules |
|------|---------------------|---------------|
| `build/` | Created if missing (`mkdir(parents=True, exist_ok=True)`), on a fresh clone only. | — |
| `build/drasl/` | Created by `git clone`, or updated by fetch, checkout and clean. | A shallow (depth 1) clone at the tag, in detached HEAD. After an update, ignored and untracked files are removed except `node_modules`. The build adds `node_modules/`, `assets/swagger.json`, the bundled frontend and the binary. |
| `<authServer>/drasl/` | Created if missing (`parents=True`). | — |
| `<authServer>/drasl/drasl.exe` (Windows) or `drasl` (other OS) | Overwritten (`shutil.copy2`, so metadata is kept) unless it is an unchanged copy (same size and modification time). | The built binary. |
| `<authServer>/drasl/LICENSE` | Overwritten (`copy2`) unless unchanged, as above. | Copied from the clone. |
| `build/drasl.build.json` | Deleted before a build; written after a successful one (common §7). | `{"key": {"repository", "tag", "commit"}}` |
| `<authServer>/drasl/assets/`, `view/`, `public/`, `locales/` | Replaced on each run: deleted with `shutil.rmtree` if present, then copied with `shutil.copytree`. | Exact copies of those folders in the clone. |
| `<authServer>/drasl/config.toml` | Created from `example/config-example.toml` if missing (`copy2`). Rewritten when `auth_server.config` is non-empty. | Described in 6.8. It is written as UTF-8 with `Path.write_text`, which uses platform newlines (CRLF on Windows). It is rewritten even when nothing changed. |

The script never touches anything else in `<authServer>/drasl`. In particular it never creates, deletes or changes Drasl's state (by default `<authServer>/drasl/state/`, which holds its database and keys) or other user files there.

## 6. Behaviour

**Constants**

- `BUILD_DIR = installation.BUILD_DIR / "drasl"`, i.e. `<repo>/build/drasl`.
- `OUTPUT_DIR`: a module global, initially `Path()`. `load_config()` sets it to `installation_dirs(config)["authServer"] / "drasl"`.
- `BINARY = "drasl.exe" if os.name == "nt" else "drasl"`.
- `ARTIFACT_DIRS = ["assets", "view", "public", "locales"]`.
- `ARTIFACT_FILES = ["LICENSE"]`.

**Command runner `run(command, cwd, what, env=None) -> str`**

1. It logs `<what>: <command items joined with single spaces>`. The first item is the full path of the tool.
2. It runs `subprocess.run(command, cwd=cwd, env=env, stdin=DEVNULL, stdout=PIPE, stderr=STDOUT, text=True, encoding="utf-8", errors="replace")`. There is no shell. stdout and stderr are merged and captured, and printed only after the process ends.
3. If there is output, it prints it as is, adding a final newline only if the output does not already end with one, and flushes.
4. If the exit code is non-zero, it raises `BuildError("<what> failed (exit code <n>)")`.
5. It returns the captured output.

**`require_tool(name)`** returns `shutil.which(name)`. If that is `None`, it raises `BuildError("<name> was not found on PATH")`.

**Execution order (`main`)**

1. **Load the config.**
   - Open `CONFIG_PATH` as UTF-8 and parse it with `yaml.safe_load(f) or {}`.
   - Set `OUTPUT_DIR = installation_dirs(config)["authServer"] / "drasl"`.
   - Set `auth = config.get("auth_server") or {}`.
   - If `auth.get("repository")` is falsy, raise BuildError (4.1).
   - Set `values = auth.get("config") or {}`. If it is not a dict, raise BuildError.
   - Call `toml_value(key, value)` on every item, to fail early on unsupported types.
   - Return `auth`.
2. **Find git.** A missing `git` raises a BuildError. `go`, `npm` and `node` are looked up only
   when a build is needed (step 3a).
3. **Resolve the tag** with `resolve_tag(git, repository, auth.get("version"))`.
   - Run `git ls-remote --tags --refs <repository>` in `ROOT_DIR`, with what=`Listing tags`.
   - The tags are, for each output line that contains `refs/tags/`, the text after the last `refs/tags/`. `--refs` leaves out peeled `^{}` entries.
   - If a version is configured (truthy): return it if it is in the tag list, else raise `Tag <configured> does not exist in <repository>`. The check is an exact string match. There is no `v` prefixing and no normalisation.
   - Otherwise, keep the tags that match `re.fullmatch(r"v\d+\.\d+\.\d+", tag)`. Pre-releases such as `v4.0.0-rc1` and other names do not match. If none are left, raise `No release tags (vX.Y.Z) found in <repository>`. Otherwise return the maximum by the numeric key `tuple(int(p) for p in tag[1:].split("."))`, so `v4.10.0 > v4.9.3`.
   - Then log `Drasl <tag>`.
3a. **Skip an unchanged build** (common §7). The key is `{"repository": <repository>, "tag": <tag>,
   "commit": remote_commit(git, repository, "tag", tag)}`; the outputs are `BUILD_DIR/<BINARY>`,
   `LICENSE`, the four artifact folders and `example/config-example.toml`. The state file is
   `build/drasl.build.json`.
   - If `is_current`: log
     `<BUILD_DIR> already holds Drasl <tag> at <first 12 of commit>: no change in the source, skipping the build`
     and go to step 6.
   - Otherwise find `go`, `npm`, `node` in that order (the first missing one raises a
     BuildError), `forget` the state, run steps 4 and 5, set the key's `commit` to `head_commit`
     of `BUILD_DIR`, and `record` it.
4. **Check out the source** with `checkout(git, repository, tag)`.
   - **If `build/drasl/.git` exists** (an existing clone):
     1. Run `git fetch --depth 1 origin tag <tag>` in `BUILD_DIR`, with what=`Fetching <tag>`.
     2. Run `git -c advice.detachedHead=false checkout --force <tag>` in `BUILD_DIR`, with what=`Checking out <tag>`.
     3. Run `git clean -fdx -e node_modules` in `BUILD_DIR`, with what=`Cleaning the clone`. This removes leftovers from earlier builds but keeps `node_modules` to save a download.

     The remote URL of the existing clone is not changed. It keeps fetching from its `origin`.
   - **Otherwise:**
     1. Create `build/` (`parents=True, exist_ok=True`).
     2. If `build/drasl` exists (it is not a clone), raise `<BUILD_DIR> exists but is not a git clone; delete it and re-run`.
     3. Run `git -c advice.detachedHead=false clone --depth 1 --branch <tag> <repository> <BUILD_DIR>` in `ROOT_DIR`, with what=`Cloning <repository> at <tag>`.
5. **Build** with `build(go, npm, node)`. All commands run in `BUILD_DIR`, in this order:
   1. `npm ci --no-audit --no-fund`, with what=`Installing npm packages`.
   2. `go tool swag init --generalInfo api.go --output ./assets/ --outputTypes json`, with what=`Generating swagger.json`.
   3. `node esbuild.config.js`, with what=`Bundling the web frontend`.
   4. `go build -o <BINARY>`, with env `os.environ` plus `CGO_ENABLED=1`, with what=`Building the Go binary`.
   5. If `BUILD_DIR/<BINARY>` does not exist, raise `go build did not produce <BINARY>`.
6. **Copy the artifacts** with `copy_artifacts()`.
   - Create `OUTPUT_DIR` (`parents=True, exist_ok=True`).
   - `shutil.copy2` each of `[BINARY, "LICENSE"]` from `BUILD_DIR` to `OUTPUT_DIR`, overwriting,
     unless the target is a file with the same size and `st_mtime_ns` (an unchanged copy, since
     `copy2` keeps the time). So an unchanged `drasl.exe` is not copied over a running Drasl.
   - For each of `assets`, `view`, `public`, `locales`: `rmtree` the target if it exists, then `copytree` it from `BUILD_DIR`.
   - Log `Copied <BINARY>, LICENSE, assets, view, public, locales to <OUTPUT_DIR>`, i.e. `ARTIFACT_FILES + ARTIFACT_DIRS` joined with `", "`.
7. **Write config.toml** with `apply_config(auth.get("config") or {})` (see 6.8).
8. Log `Done. Drasl is in <OUTPUT_DIR>` and return 0.

If any step raises a `BuildError`, `main` logs `ERROR: <message>` and returns 1. Later steps do not run.

**6.8 config.toml: creation and how keys are written**

*Value formatting, `toml_value(key, value) -> str`.* The checks run in this order:

| YAML value (Python type) | TOML text |
|--------------------------|-----------|
| `bool` (checked before int, because bool is a subclass of int) | `true` / `false` |
| `int` or `float` | `str(value)`, e.g. `25585`, `1.5` |
| `str` | `json.dumps(value)`: a double-quoted basic string with JSON escaping, which is valid TOML. Non-ASCII characters become `\uXXXX`. Example: `localhost` → `"localhost"`. |
| `list` | `"[" + ", ".join(toml_value(key, item) for item in value) + "]"`. Items are formatted recursively, so nested lists work. Example: `[mcgm]` → `["mcgm"]`, and an empty list → `[]`. |
| anything else (`None`, dict, date, …) | BuildError `auth_server.config.<key>: <type name> values are not supported; use a string, number, boolean or list (edit [tables] in config.toml directly)`. `<type name>` is `type(value).__name__`, e.g. `NoneType`, `dict`. |

The line for a key is `<key> = <toml_value>`, with exactly one space on each side of `=`. The key is written as is, without quoting.

*Steps of `apply_config(values)`:*

1. Set `path = OUTPUT_DIR / "config.toml"`. If it does not exist, `copy2` `BUILD_DIR/example/config-example.toml` to it and log `Created <path> from Drasl's example config`.
2. If `values` is empty, log `No auth_server.config in config.yaml; leaving config.toml as is` and return. The file stays as it was, or as the fresh copy of the example.
3. Read the file as UTF-8. Split it into `head` and `tail` at the first match of `re.search(r"^[ \t]*\[", text, re.M)`, the first line whose first non-blank character is `[`, which is the first table header. If there is no match, `head` is the whole text and `tail` is `""`. Top-level keys must stay in `head`, because in TOML any key after a table header belongs to that table.
4. For each `(key, value)` in config order, with `line = f"{key} = {toml_value(key, value)}"`:
   - Build `re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=.*$", re.M)`.
   - If it matches in `head`, replace **only the first** match with `line`. The replacement is a function (`lambda _: line`), so backslashes in the value are not treated as regex escapes. Any indentation is dropped, and the rest of that one line (including a trailing comment) is replaced.
   - Otherwise, add `line` to the `added` list.
   - Commented-out keys (`# Domain = …`) do not match, because `#` comes before the key.
5. If `added` is non-empty:
   - Split `head.rstrip("\n")` into lines.
   - Pop trailing lines whose `lstrip()` starts with `#` into `attached`, keeping their order. This is the comment block directly above the first table, or at the end of the file. Blank lines between it and the table were already removed by the `rstrip`.
   - Rebuild: `head = "\n".join(lines).rstrip("\n") + "\n\n" + "\n".join(added) + "\n\n"`, then add `"\n".join(attached) + "\n"` if `attached` is non-empty.
   - The result is: the original top-level content, one blank line, the new keys in config order, one blank line, the moved comment block, then the first table header (`tail`). The comment block thus stays attached to its table.
6. Write `head + tail` as UTF-8 and log `Set <len(values)> keys in <path>: <keys joined with ", ">`. The count includes all configured keys, whether replaced or added.

*Limits (keep as is):* only top-level keys are supported. A key whose existing value spans several lines (a multi-line array or string) has only its first line replaced. A line that starts with `[` inside a multi-line value in the head would be taken as the table boundary. All other content of the file (comments, tables, keys not in the config) is kept byte for byte, apart from newline conversion.

## 7. Re-run behaviour

Re-running is safe and idempotent in outcome.

- The tag is resolved again. With `version: null`, a newer release is picked up automatically.
- If the tag still points to the commit recorded in `build/drasl.build.json` and the build outputs
  are there, nothing is fetched or built (step 3a); `go`, `npm` and `node` are not needed.
- Otherwise the existing clone is fetched at the tag, force-checked-out and cleaned. `node_modules` is kept, so `npm ci` reinstalls into it, and the build runs again in full.
- Delete `build/drasl.build.json` to force a rebuild.
- The binary and `LICENSE` are overwritten unless unchanged. The four artifact folders are deleted and copied again, so files removed upstream disappear.
- `config.toml` is never replaced. Configured keys are rewritten in place: the first occurrence in the head, which on a second run is the line written on the first run, so no duplicates appear. Keys added by hand and all other content are kept. Removing a key from `auth_server.config` does not remove it from `config.toml`.
- Drasl's state directory and database are never touched.
- If `build/drasl` exists but is not a git clone, the run fails until the user deletes it.

## 8. Error handling

All BuildErrors are logged as `[create_auth_server] ERROR: <message>`, and the exit code is 1.

| Condition | Behaviour / message |
|-----------|---------------------|
| `auth_server.repository` missing or empty | `auth_server.repository is not set in <CONFIG_PATH>` |
| `auth_server.config` is not a mapping | `auth_server.config must be a mapping of Drasl config keys to values` |
| A config value has an unsupported type (null, mapping, date, …), including inside a list | `auth_server.config.<key>: <type> values are not supported; use a string, number, boolean or list (edit [tables] in config.toml directly)` |
| `git`, `go`, `npm` or `node` not on PATH (checked in that order) | `<name> was not found on PATH` |
| Any child command exits non-zero | Its output is printed first, then `<what> failed (exit code <n>)`. The `what` values are: `Listing tags`, `Fetching <tag>`, `Checking out <tag>`, `Cleaning the clone`, `Cloning <repository> at <tag>`, `Installing npm packages`, `Generating swagger.json`, `Bundling the web frontend`, `Building the Go binary`. |
| The configured version is not a remote tag | `Tag <version> does not exist in <repository>` |
| No `vX.Y.Z` tags on the remote | `No release tags (vX.Y.Z) found in <repository>` |
| `build/drasl` exists without `.git` | `<BUILD_DIR> exists but is not a git clone; delete it and re-run` |
| `go build` succeeded but the binary is missing | `go build did not produce <BINARY>` |
| A missing or invalid `config.yaml`, a missing `LICENSE`, artifact folder or `example/config-example.toml`, a file locked by a running Drasl, or other OS errors | Not caught: Python traceback, non-zero exit. |

## 9. Constraints and invariants

- Versions are never hardcoded. The tag comes from `auth_server.version`, or from the remote tag list.
- Drasl's state is never touched. Only the binary, `LICENSE`, the four artifact folders and `config.toml` in `<authServer>/drasl` are written. `config.toml` is created only if it is missing, and after that only the configured top-level keys are edited.
- The build matches Drasl's `make build` steps (npm ci → swag → esbuild → go build), without the Linux-only hardening flags. The installed file set matches `make install`.
- `CGO_ENABLED=1` is required for the SQLite driver.
- Config values are validated before any network or build work.
- Tools are called by their resolved full paths and never through a shell. Child stdin is always `DEVNULL`, so a prompt cannot hang the build.
- Paths are built with `pathlib`. There are no hardcoded separators. The binary name depends on `os.name`.
- A clone is only ever made at a release tag (detached HEAD, depth 1), never at a branch tip.
- No secrets are written. `DefaultAdmins` holds only usernames.

## 10. Acceptance checks

1. With `auth_server.version: null`, a run logs `Drasl vX.Y.Z`, where the tag is the highest `vX.Y.Z` tag in `git ls-remote --tags --refs <repo>`, and exits 0 with `Done. Drasl is in <authServer>/drasl`.
2. `<authServer>/drasl` contains `drasl.exe` (on Windows), `LICENSE`, `assets/` (including `swagger.json`), `view/`, `public/`, `locales/` and `config.toml`.
3. With the current config, `config.toml`'s top-level section contains exactly these lines:
   - `Domain = "localhost"`
   - `BaseURL = "http://localhost:25585"`
   - `ListenAddress = "127.0.0.1:25585"`
   - `DefaultAdmins = ["mcgm"]`
   - `DataDirectory = "."`
   - `StateDirectory = "./state"`

   All of them come before the first `[table]` header, and the tables of the example are unchanged.
4. A second run produces no duplicate keys. A key added to `config.toml` by hand stays. Files in `state/` are unchanged, with the same modification times.
5. Setting `auth_server.version: "v0.0.0"`, a tag that does not exist, fails with `Tag v0.0.0 does not exist in …` and exit code 1.
6. Setting `auth_server.config.Foo: null` fails before any git command with `auth_server.config.Foo: NoneType values are not supported; …`.
7. Removing `go` from PATH fails with `go was not found on PATH`.
8. Creating a non-git `build/drasl` folder fails with `… exists but is not a git clone; delete it and re-run`.
9. Setting `auth_server.config` to `{}` or null creates `config.toml` from the example if it is missing, and logs `No auth_server.config in config.yaml; leaving config.toml as is`.
