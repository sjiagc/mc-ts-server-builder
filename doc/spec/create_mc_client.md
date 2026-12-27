# create_mc_client.py

## 1. Purpose

Builds the Minecraft client launcher, a fork of HMCL (Hello Minecraft! Launcher), from source and installs its release `.jar`, `.exe` and `.sh` in two places:

- `<client>`, i.e. `installation.client`, default `client`.
- `<authServer>/www/client`, i.e. `installation.authServer`, default `server/auth-server`. nginx serves this folder on the `webPort`, so players can download the launcher there.

The script:

1. Clones `minecraft.client.repository` at `minecraft.client.branch` into `build/mc-ts-client`, or updates an existing clone to the branch's latest commit. An update discards local changes and old build output.
2. Takes the release version from the latest release tag (`vX.Y.Z`) in the branch's history. This is the upstream HMCL release the branch is based on, e.g. `3.17.3`.
3. Builds the release `.jar`, `.exe` and `.sh` with Gradle, the way HMCL's own release builds are made: `gradlew makeExecutables` with `VERSION_TYPE=stable`, `VERSION_ROOT=X.Y` and `BUILD_NUMBER=Z`. Gradle needs a JDK, either from `JAVA_HOME` or the `java` on PATH.
4. Copies `HMCL-X.Y.Z.jar`, `.exe` and `.sh` into both folders. Files an earlier run put there are replaced. Other files are left alone.

The module docstring must state these steps, the unsigned-build note (section 9), the re-run statement ("Re-running is safe: it rebuilds from the branch's latest commit") and the usage line.

## 2. Invocation

```
D:\develop\py-envs\mc\python.exe src/create_mc_client.py
```

- Arguments: none. Any arguments are ignored; there is no argument parsing.
- Working directory: any. All paths come from `installation.py`.
- Entry point: `if __name__ == "__main__": sys.exit(main())`.
- Exit codes:
  - `0`: success.
  - `1`: a `BuildError`. It is logged as `ERROR: <message>`, with no traceback.
  - Non-zero, with a traceback: any other exception, e.g. a missing or invalid `config.yaml`, a malformed manifest JSON, or a locked target file. These are not caught.
- Log line prefix: every line the script prints itself is `[create_mc_client] <message>` (`flush=True`). The captured output of child processes is printed as is, without the prefix.

## 3. Dependencies

**Python modules**

- Standard library: `json`, `os`, `re`, `shutil`, `stat`, `subprocess`, `sys`, `pathlib.Path`. The module also has `from __future__ import annotations`.
- Third party: `yaml` (PyYAML), used only for `yaml.safe_load`.
- From `installation.py`:
  - `BUILD_DIR`, imported as `BUILD_ROOT`: `<repo>/build`.
  - `CONFIG_PATH`: `<repo>/src/config.yaml`.
  - `ROOT_DIR`: the repo root.
  - `installation_dirs(config) -> dict[str, Path]`. It returns absolute paths for `client`, `server` and `authServer`, taken from `config["installation"]` with the defaults `client`, `server/mc` and `server/auth-server`. `~` and environment variables are expanded, and a relative path is resolved against `ROOT_DIR`. Only `["client"]` and `["authServer"]` are used here.
  - `servers_dir(dirs) -> Path`: `dirs["authServer"].parent`, the folder next to `<authServer>` that holds `start-servers.ps1` (default `<repo>/server`).

**External tools**

- `git` on PATH. The script looks it up with `shutil.which` and calls it by its full path.
- A JDK, either at `JAVA_HOME` (`<JAVA_HOME>/bin/java[.exe]`) or as `java` on PATH. The upstream release build uses Java 25.
- The Gradle wrapper of the cloned repository: `gradlew.bat` on Windows, `gradlew` elsewhere. Gradle itself is not needed on PATH.

**Network services**

- The git repository in `minecraft.client.repository` (default `https://github.com/sjiagc/mc-ts-client.git`), for clone and fetch.
- The Gradle wrapper distribution and the Maven repositories that the launcher's build uses. Gradle downloads these.

**Prerequisite**

`create_servers.py` must have run already (it is not run from there). The script checks two of
its outputs: `<authServer>/www` (from its `create_web_server.py` step), where the launcher is
installed, and `start-servers.ps1` next to `<authServer>` (written last, so it shows that a run
finished): `start_servers = servers_dir(dirs) / "start-servers.ps1"`, computed in `main()` from the
loaded `installation` folders (default `server/start-servers.ps1`). There is no module constant
for it.

## 4. Inputs

### 4.1 Configuration (src/config.yaml)

| Key | Type | Required / default | Meaning | Validation |
|-----|------|--------------------|---------|------------|
| `installation.client` | string (path) | optional; default `client` | First install folder. | Handled by `installation_dirs` (an empty value means the default; `~` and `$VARS` are expanded; relative to the repo root). |
| `installation.authServer` | string (path) | optional; default `server/auth-server` | `<authServer>/www/client` is the second install folder; its parent folder must hold `start-servers.ps1`. | Same as above. `<authServer>/www` must already be a directory. |
| `minecraft.client` | mapping | optional (null or missing is treated as `{}`), but its two keys are required | The launcher settings. | — |
| `minecraft.client.repository` | string (git URL) | **required** | The launcher's (HMCL fork's) repository. | Must be truthy, else `minecraft.client.repository is not set in <CONFIG_PATH>`. |
| `minecraft.client.branch` | string | **required** | The branch to build, at its latest commit, e.g. `ts/release`. | Must be truthy, else `minecraft.client.branch is not set in <CONFIG_PATH>`. `repository` is checked first. |

No other section of `config.yaml` is read. There is no version key: the version comes from the git tags (6.4).

### 4.2 Files read

- `src/config.yaml`, read as UTF-8 and parsed with `yaml.safe_load`. An empty file means `{}`.
- `<dest>/.mc-server-builder-client.json` in each install folder, if it exists. This is the manifest of the previous run. Its JSON key `files` is a list of file names, and a missing key means `[]`.
- The build outputs in `build/mc-ts-client/HMCL/build/libs/`.

### 4.3 Environment

- Read:
  - `JAVA_HOME`, to choose and log the JDK.
  - `PATH`, through `shutil.which` for `git` and `java`.
  - Environment variables in the installation paths, through `installation_dirs`.
- Set for the Gradle child process only: `dict(os.environ, VERSION_TYPE="stable", VERSION_ROOT="<X.Y>", BUILD_NUMBER="<Z>")`. All git commands inherit the environment unchanged.
- The script never changes its own `os.environ`. It does not set `JAVA_HOME`; Gradle picks the JDK itself.

## 5. Outputs

| Path | Created or modified | Content rules |
|------|---------------------|---------------|
| `build/` | Created if missing, on a fresh clone only. | — |
| `build/mc-ts-client/` | Created by a partial clone (`--filter=blob:none`: full history, file contents fetched only as needed), or updated. | A local branch named `minecraft.client.branch` at the fetched tip, with all tags. After an update, the clone is cleaned of all untracked and ignored files (`git clean -fdx`) before the build. |
| `build/mc-ts-client/HMCL/build/libs/HMCL-<X.Y.Z>.jar`, `.exe`, `.sh` | Produced by Gradle. | The release artifacts. |
| `<client>/` and `<authServer>/www/client/` | Created if missing (`parents=True`). | — |
| `<dest>/HMCL-<X.Y.Z>.jar`, `.exe`, `.sh` | Copied with `shutil.copy2`, overwriting. | Exact copies. On non-Windows systems the `.sh` also gets `u+x`, `g+x` and `o+x` added. |
| `<dest>/<old file>` | Deleted if the previous manifest lists it, it is not among the new names, and it is a regular file. | E.g. `HMCL-3.17.2.*` after an upgrade to `3.17.3`. |
| `<dest>/.mc-server-builder-client.json` | Overwritten on each run. | `json.dumps({"files": [<jar>, <exe>, <sh>]}, indent=2) + "\n"`, UTF-8, with names in the order `.jar`, `.exe`, `.sh`. |
| `build/mc-ts-client/gradlew` (non-Windows only) | Mode changed: `u+x` added. | — |
| `build/mc-ts-client.build.json` | Deleted before a build; written after a successful one (common §7). | `{"key": {"repository", "branch", "commit"}, "artifacts": [<jar>, <exe>, <sh>]}` |

Other files in the install folders are never touched.

## 6. Behaviour

**Constants**

- `BUILD_DIR = installation.BUILD_DIR / "mc-ts-client"`.
- `ARTIFACTS_DIR = BUILD_DIR / "HMCL" / "build" / "libs"`.
- `GRADLEW = "gradlew.bat" if os.name == "nt" else "gradlew"`.
- `EXTENSIONS = [".jar", ".exe", ".sh"]`. This order is used for the build checks, the copies and the manifest.
- `MANIFEST = ".mc-server-builder-client.json"`.

**`run(command, cwd, what, env=None) -> str`** is the same runner as in `create_auth_server.py`:

1. It logs `<what>: <command joined with spaces>`.
2. It runs `subprocess.run(..., cwd=cwd, env=env, stdin=DEVNULL, stdout=PIPE, stderr=STDOUT, text=True, encoding="utf-8", errors="replace")`, without a shell.
3. It prints the captured output, adding a newline only if the output does not end with one.
4. If the exit code is non-zero, it raises `BuildError("<what> failed (exit code <n>)")`.
5. It returns stdout.

**`require_tool(name)`** returns `shutil.which(name)`, or raises `<name> was not found on PATH`.

**Execution order (`main`)**

1. **Load the config.**
   - Parse `CONFIG_PATH` with `yaml.safe_load(f) or {}`.
   - Set `client = (config.get("minecraft") or {}).get("client") or {}`.
   - For `repository`, then `branch`: if the value is falsy, raise `minecraft.client.<key> is not set in <CONFIG_PATH>`.
   - Return `client` and `installation_dirs(config)`.
2. **Check that create_servers.py has run.** Set `www = dirs["authServer"] / "www"` and `start_servers = servers_dir(dirs) / "start-servers.ps1"`. For `www`, then `start_servers`: if the path does not exist, raise `<path> does not exist: run create_servers.py first`. This check comes before any tool lookup or network access.
3. **Find git** with `require_tool("git")`.
3a. **Skip an unchanged build** (common §7). The key is `{"repository": <repository>, "branch":
   <branch>, "commit": remote_commit(git, repository, "branch", branch)}`. The state file is
   `build/mc-ts-client.build.json`; its `artifacts` (file names) give the outputs,
   `ARTIFACTS_DIR/<name>`.
   - If `is_current`: log
     `<BUILD_DIR> already holds <branch> at <first 12 of commit>: no change in the source, skipping the build`,
     use those artifacts, and go to step 8. Steps 4 to 7 do not run, so no JDK is needed.
   - Otherwise run steps 4 to 7, then set the key's `commit` to `head_commit` of `BUILD_DIR` and
     `record` it with `artifacts=[<the three file names>]`. The state is `forget`-ed before
     step 5.
4. **Check the JDK** with `find_java_home()`.
   - If `JAVA_HOME` is set and `<JAVA_HOME>/bin/java.exe` (Windows) or `bin/java` (other OS) exists, log `Using the JDK at JAVA_HOME=<JAVA_HOME>`.
   - Otherwise, if `shutil.which("java")` is `None`, raise `No JDK found: set JAVA_HOME or put java on PATH (the release build uses Java 25)`.
   - Otherwise, log `Using the java on PATH: <path>`.

   The Java version is not checked.
5. **Check out the source** with `checkout(git, repository, branch)`.
   - **If `build/mc-ts-client/.git` exists**, run these in `BUILD_DIR`:
     1. `git remote set-url origin <repository>`, with what=`Setting the remote`. This follows a changed `minecraft.client.repository`.
     2. `git rev-parse --is-shallow-repository`, with what=`Checking the clone`. Strip the output.
     3. `git fetch --tags --force [--unshallow] origin <branch>`, with what=`Fetching <branch>`. `--unshallow` is added only if step 2 printed exactly `true`, because the version step needs the full history. `--force` lets moved tags be updated.
     4. `git checkout --force -B <branch> FETCH_HEAD`, with what=`Checking out <branch>`. This creates or resets the local branch to the fetched tip and discards local changes.
     5. `git clean -fdx`, with what=`Cleaning the clone`. This removes all untracked and ignored files, including old build output.
   - **Otherwise:**
     1. Create `build/` (`parents=True, exist_ok=True`).
     2. If `BUILD_DIR` exists, raise `<BUILD_DIR> exists but is not a git clone; delete it and re-run`.
     3. Run `git clone --filter=blob:none --branch <branch> <repository> <BUILD_DIR>` in `ROOT_DIR`, with what=`Cloning <repository> at <branch>`.
   - Then, in both cases, run `git log -1 --format=%h %s` (one argument, `--format=%h %s`), with what=`Reading the commit`. Strip the output and log `Building <branch> at <short hash> <subject>`.
6. **Resolve the version** with `resolve_version(git)`.
   - Run `git describe --tags --abbrev=0 --match v[0-9]*.[0-9]*.[0-9]* --exclude v*.*.*.*` in `BUILD_DIR`, with what=`Finding the release this branch is based on`. This gives the nearest tag reachable from HEAD, by commit distance, that matches the glob `v[0-9]*.[0-9]*.[0-9]*` and is not a four-part tag (`v*.*.*.*`). The four-part tags are HMCL's `vX.Y.0.N` development builds.
   - Strip the output to get `tag`, then apply `re.fullmatch(r"v(\d+\.\d+)\.(\d+)", tag)`. If it does not match (e.g. `v3.17.3-rc1`, which passes the glob), raise `Release tag '<tag>' is not of the form vX.Y.Z (e.g. v3.17.3)`. The tag is shown with `repr`, so it is in quotes.
   - Return `(group(1), group(2))`, e.g. `("3.17", "3")`. These are `version_root` and `build_number`.
7. **Build** with `build(version_root, build_number)`.
   - Set `gradlew = BUILD_DIR / GRADLEW`. If it does not exist, raise `<gradlew> does not exist; is <BUILD_DIR> the launcher's repository?`.
   - On non-Windows systems, add `stat.S_IXUSR` to its mode.
   - Set `version = f"{version_root}.{build_number}"` and log `Building release version <version> (stable channel)`.
   - Run `<full path of gradlew> makeExecutables --no-daemon` in `BUILD_DIR`, with env `os.environ` plus `VERSION_TYPE=stable`, `VERSION_ROOT=<version_root>` and `BUILD_NUMBER=<build_number>`, and what=`Building the launcher`.
   - For each extension in `EXTENSIONS`: `path = ARTIFACTS_DIR / f"HMCL-{version}{extension}"`. If it is not a regular file, raise `The build did not produce <path>`. Otherwise add it to the list and log `Built <file name>`.
   - Return the three paths.
8. **Install** with `install(artifacts, dest)`, for `dest` in this order: `dirs["client"]`, then `www / "client"`.
   1. Create `dest` (`parents=True, exist_ok=True`).
   2. Read the previous manifest's `files` list, or use `[]` if there is no manifest.
   3. Set `names` to the artifacts' file names.
   4. For each previous name that is not in `names` and is a regular file in `dest`: delete it and log `Removed <name> from <dest>`.
   5. `copy2` each artifact to `dest/<name>`. On non-Windows systems, add `u+x`, `g+x` and `o+x` to the mode of the `.sh`.
   6. Write the manifest (section 5).
   7. Log `Installed <names joined with ", "> into <dest>`.
9. Log `Done.` and return 0.

If any step raises a `BuildError`, `main` logs `ERROR: <message>` and returns 1. Later steps, and later destinations, do not run.

## 7. Re-run behaviour

- Re-running is safe. If the branch's latest remote commit is the one recorded in
  `build/mc-ts-client.build.json` and the built files are there, the build is skipped and only the
  install runs. Otherwise the run rebuilds from that commit and discards local edits in
  `build/mc-ts-client`. Delete the state file to force a rebuild.
- A shallow clone (e.g. one made by hand) is converted to a full one, so `git describe` can see the tags.
- If `minecraft.client.repository` changed, the existing clone's remote is updated to the new URL.
- The install is manifest-driven. Files installed by an earlier run that are not part of the new version are deleted. Files with the same names are overwritten. Files the script did not install are never deleted, even if they look like launcher builds.
- The manifest is rewritten on each successful install, even when nothing changed.
- If `build/mc-ts-client` exists without `.git`, the run fails until the user deletes it.

## 8. Error handling

All BuildErrors are logged as `[create_mc_client] ERROR: <message>`, and the exit code is 1.

| Condition | Behaviour / message |
|-----------|---------------------|
| `minecraft.client.repository` missing or empty | `minecraft.client.repository is not set in <CONFIG_PATH>` |
| `minecraft.client.branch` missing or empty | `minecraft.client.branch is not set in <CONFIG_PATH>` |
| `<authServer>/www` or `start-servers.ps1` (in `<authServer>`'s parent) missing | `<path> does not exist: run create_servers.py first` |
| `git` not on PATH | `git was not found on PATH` |
| No usable `JAVA_HOME` and no `java` on PATH | `No JDK found: set JAVA_HOME or put java on PATH (the release build uses Java 25)` |
| `build/mc-ts-client` exists without `.git` | `<BUILD_DIR> exists but is not a git clone; delete it and re-run` |
| A child command fails | Its output is printed first, then `<what> failed (exit code <n>)`. The `what` values are: `Setting the remote`, `Checking the clone`, `Fetching <branch>`, `Checking out <branch>`, `Cleaning the clone`, `Cloning <repository> at <branch>`, `Reading the commit`, `Finding the release this branch is based on` (e.g. there is no matching tag in the history), `Building the launcher`. |
| The nearest tag is not exactly `vX.Y.Z` | `Release tag '<tag>' is not of the form vX.Y.Z (e.g. v3.17.3)` |
| There is no Gradle wrapper in the clone | `<BUILD_DIR>/<GRADLEW> does not exist; is <BUILD_DIR> the launcher's repository?` |
| An expected artifact is missing after the build | `The build did not produce <path>` |
| An invalid or missing `config.yaml`, a malformed manifest JSON, a file locked by a running launcher, or other OS errors | Not caught: traceback, non-zero exit. |

## 9. Constraints and invariants

**Why the build is versioned this way.** A regenerated script must keep this behaviour.

- **Stable channel.** The build sets `VERSION_TYPE=stable`, `VERSION_ROOT=X.Y` and `BUILD_NUMBER=Z`, because that is how HMCL's own release builds are versioned (`VERSION_ROOT.BUILD_NUMBER` on the `VERSION_TYPE` channel). The result is a release-style build named `HMCL-X.Y.Z`, not a development or nightly build.
- **The version comes from the latest `vX.Y.Z` tag in the branch's history.** That tag marks the upstream HMCL release the fork's branch is based on, so the launcher reports the upstream version it is built from (e.g. `3.17.3`).
  - Only three-part release tags count. HMCL's four-part `vX.Y.0.N` development-build tags are excluded.
  - The "latest" tag is the nearest one reachable from the branch tip (`git describe`), not the highest tag in the repository.
  - There is deliberately no version key in `config.yaml`: the branch defines the version.
  - Because of this, the clone needs full history and tags. It is partial (`--filter=blob:none`) but never shallow, and an existing shallow clone is unshallowed.
- **An unsigned build never self-updates.** The build is unsigned, so the launcher calls itself unofficial. HMCL checks for and applies updates only when its own signature verifies. This build therefore never offers to replace itself with the official HMCL, even though it carries an official-looking stable version number. The script must not try to sign the build or change the update channel to get around this.

**Other invariants**

- Both install folders always receive the same three files, in the order `<client>` first, then `<authServer>/www/client`.
- Only files listed in this script's own manifest are ever deleted.
- The `create_servers.py` prerequisite is checked before any network or build work.
- Child processes never get stdin (`DEVNULL`) and never run through a shell. Tools are called by their resolved full paths (git, and the gradlew file path).
- Paths are built with `pathlib`. The wrapper name and the executable-bit handling depend on `os.name`.
- Versions are never hardcoded. The script mentions Java 25 only in the error hint; it does not enforce it.

## 10. Acceptance checks

1. Running without `<authServer>/www`, or without `start-servers.ps1` in `<authServer>`'s parent folder (default `server/`), fails immediately with `… does not exist: run create_servers.py first` and exit code 1, before any git command.
2. With the current config (`ts/release`), a run logs `Building ts/release at <hash> <subject>`, then `Building release version X.Y.Z (stable channel)`, where `vX.Y.Z` is the output of `git describe --tags --abbrev=0 --match "v[0-9]*.[0-9]*.[0-9]*" --exclude "v*.*.*.*"` in the clone. It exits 0 with `Done.`.
3. `client/` and `server/auth-server/www/client/` each contain `HMCL-X.Y.Z.jar`, `HMCL-X.Y.Z.exe`, `HMCL-X.Y.Z.sh` and `.mc-server-builder-client.json`, whose content is `{"files": ["HMCL-X.Y.Z.jar", "HMCL-X.Y.Z.exe", "HMCL-X.Y.Z.sh"]}` with indent 2 and a trailing newline.
4. After a new upstream release is merged into the branch, a re-run installs the new version and logs `Removed HMCL-<old>.<ext> from <dest>` for each old file. An unrelated file placed in `client/` stays.
5. A shallow clone in `build/mc-ts-client` is fetched with `--unshallow`, and the version is still found.
6. Removing `minecraft.client.branch` from the config fails with `minecraft.client.branch is not set in …`.
7. With `JAVA_HOME` unset and no `java` on PATH, the run fails with `No JDK found: …`.
8. The built launcher shows itself as unofficial and does not offer to update to the official HMCL.
