# create_mc_server.py

## 1. Purpose

Builds or updates a NeoForge Minecraft dedicated server in the `installation.server` folder
(default `server/mc`), configured from `src/config.yaml`. It:

1. Picks the NeoForge version (the configured one, or the latest stable build for the Minecraft version).
2. Checks that the `java` on PATH is new enough for that Minecraft version.
3. Installs the server with the NeoForge installer, kept in `build/` and downloaded only when
   it is not there or does not match its published SHA-256.
4. Runs the server once so it writes `eula.txt`.
5. Accepts the EULA, but only if `minecraft.eula` is `true` in `config.yaml`.
6. Writes the configured `server.properties` values.
7. If the EULA is accepted: starts the server once and stops it, so it generates the world and the full
   `server.properties`, then writes the configured values again.
8. Downloads the latest authlib-injector (SHA-256 checked) to `<server>/authlib-injector.jar`. This is
   the Java agent that makes the server authenticate players against Drasl. This script only downloads
   it; `start-servers.ps1` wires it into the JVM arguments.

The script is idempotent. Finished steps are skipped and the properties are written again on every run.

## 2. Invocation

```
D:\develop\py-envs\mc\python.exe src/create_mc_server.py
```

- Arguments: none. Any arguments given are ignored (`sys.argv` is not read).
- The working directory does not matter. All paths come from the script's own location (through
  `installation.py`) and from `config.yaml`.
- Entry point: `main()` returns the exit code and runs as `sys.exit(main())` under `if __name__ == "__main__"`.
  Other scripts, such as `create_servers.py`, can import the module and call `main()`.
- Exit codes:
  - `0`: success. This includes a run where the EULA was left unaccepted.
  - `1`: a handled error (`BuildError`). The script logs `ERROR: <message>` without a traceback.
  - Other exceptions (network errors, malformed JSON or YAML, missing JSON keys, OS errors,
    Ctrl+C) are not caught. Python prints a traceback and exits with a non-zero code (1 for an
    uncaught exception).
- Log lines: every line the script itself prints has the form `[create_mc_server] <message>` and is flushed
  right away. Output from the NeoForge installer and the Minecraft server is passed through as is,
  with no prefix.

## 3. Dependencies

**Python standard library:** `hashlib`, `json`, `os`, `re`, `shutil`, `subprocess`, `sys`, `threading`,
`urllib.request`, `pathlib.Path`. `from __future__ import annotations` is used.

**Third-party:** `yaml` (PyYAML, `pyyaml>=6.0` in `src/requirements.txt`). Only `yaml.safe_load` is used.

**From `src/installation.py`** (imported as `from installation import BUILD_DIR, CONFIG_PATH, installation_dirs`;
the script's folder `src/` is on `sys.path` because the script runs from there):

- `BUILD_DIR`: `<repo>/build`. The installer is kept there.
- `CONFIG_PATH`: the absolute path `<repo>/src/config.yaml`, where `<repo>` is the parent of the folder
  that holds `installation.py`.
- `installation_dirs(config) -> dict[str, Path]`: only the `"server"` entry is used. It is
  `config["installation"]["server"]`, or `server/mc` if that value is missing, empty or null (and also
  if `installation` itself is missing or null). `~` and environment variables (`$VAR`, `%VAR%` on Windows)
  in the value are expanded. A relative path is resolved against the repo root to give an absolute
  path. An absolute path is used as given.

**External tools:**

- `java` on PATH, found with `shutil.which("java")`. It runs `java -version`, the NeoForge installer and
  the server. It must be at least the Java major version that Mojang requires for the Minecraft version.
- No other tools are needed (no git, curl or similar).

**Network services** (all requests send `User-Agent: mc-server-builder`):

| Purpose | URL |
|---|---|
| NeoForge release versions list (JSON) | `https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge` |
| NeoForge installer jar | `https://maven.neoforged.net/releases/net/neoforged/neoforge/<nf>/neoforge-<nf>-installer.jar` |
| NeoForge installer SHA-256 | the same URL with `.sha256` appended: the hex digest, optionally followed by whitespace and more text |
| Mojang version manifest (JSON) | `https://piston-meta.mojang.com/mc/game/version_manifest_v2.json` |
| Mojang per-version JSON | the `url` field of the matching manifest entry |
| authlib-injector latest release metadata (JSON) | `https://authlib-injector.yushi.moe/artifact/latest.json` |
| authlib-injector jar | the `download_url` field of that JSON |

The NeoForge installer also downloads the Minecraft server jar and libraries from its own sources.
This script does not control those downloads.

## 4. Inputs

### 4.1 Configuration (src/config.yaml)

The file is read as UTF-8 with `yaml.safe_load`. An empty file is treated as `{}`.

| Key | Type | Required / default | Meaning | Validation |
|---|---|---|---|---|
| `installation.server` | string (path) | optional; default `server/mc` | Server folder. Relative paths are relative to the repo root. | None beyond path resolution (see §3). |
| `minecraft.version` | string | required | Minecraft version, e.g. `"26.3"`. Converted with `str()`. | Must be truthy, or the script fails with the error in §8. It must match an `id` in Mojang's manifest exactly, and that entry's `type` must be `release`. Quote it in YAML: an unquoted `1.20` becomes the float `1.2`. |
| `minecraft.eula` | boolean | optional; default not accepted | `true` means the user accepts the Minecraft EULA. | Only the YAML boolean `true` counts (identity check `is True`). The string `"true"`, `yes` given as a string, `1` and similar values do not count. |
| `minecraft.server.properties` | mapping key → scalar | optional | Values to write into `server.properties`. | Keys are converted with `str()`. Values are formatted as in §6 step 6. Keys are not checked against the Minecraft version. |
| `minecraft.loader.type` | string | required | Mod loader. | Must equal `neoforge` exactly, or the script fails. |
| `minecraft.loader.version` | string or null | optional; default null | NeoForge version, e.g. `"26.3.0.12"`. Null or empty means the latest stable build. | If set, it must be in the NeoForge versions list (exact string match, so it must be a string). |

The script ignores all other keys (`auth_server`, `webServer`, `minecraft.client`, `minecraft.modpack`, `installation.client`,
`installation.authServer`).

The current repo values are `minecraft.version: "26.3"`, `eula: true`, `minecraft.loader.type: neoforge`,
`minecraft.loader.version: null`, and these properties: `level-name: green-hill`, `max-players: 20`,
`motd: Green Hill`, `online-mode: true`, `enable-rcon: true`, `rcon.port: 20075`,
`rcon.password` (the configured value) and `server-port: 20065`.

### 4.2 Files read

- `src/config.yaml` (see §4.1).
- `<server>/libraries/net/neoforged/neoforge/<nf>/win_args.txt` (on Windows, `os.name == "nt"`) or
  `.../unix_args.txt` (everywhere else). The script only checks that it exists, as a marker that NeoForge
  is installed. The server launch passes it as a Java `@argfile`.
- `build/neoforge-<nf>-installer.jar`: if it exists, it is hashed with SHA-256 to decide whether to skip the download.
- `<server>/neoforge-<nf>-installer.jar`: where earlier versions of the script downloaded the installer. If it exists and
  `build/` has no installer for `<nf>`, it is moved there.
- `<server>/eula.txt`: the script checks that it exists.
- `<server>/server.properties`: read as UTF-8 and split into lines, both for updating it and for reading
  `level-name`.
- `<server>/<level-name>`: the script checks that it exists (a file or a folder) to decide whether a world exists.
- `<server>/authlib-injector.jar`: if it exists, it is hashed with SHA-256 to decide whether to skip the download.
- `<server>/user_jvm_args.txt`: not read by the script. The launch command passes it to Java as `@user_jvm_args.txt`.
  The NeoForge installer creates it.

### 4.3 Environment

- `PATH`: must contain `java`.
- Environment variables and `~` in `installation.server` are expanded.
- `os.name` chooses between `win_args.txt` and `unix_args.txt`.
- The script needs outbound HTTPS access to the hosts in §3.
- No environment variables are set or required.

## 5. Outputs

All outputs are under `<server>` (the resolved `installation.server`), except the installer in
`build/`. The script creates the folders with their parents if needed.

| Path | Created/modified by | Content rules |
|---|---|---|
| `<server>/` | step 3 and step 8 | Created with `mkdir(parents=True, exist_ok=True)`. |
| `build/neoforge-<nf>-installer.jar` | step 3 | The installer, downloaded byte for byte and SHA-256 checked. It is kept for later installs. |
| `build/neoforge-<nf>-installer.jar.download` (and its `.part`) | step 3 (temporary) | Download target. It is hashed once complete, renamed to the final name if the hash matches and deleted if not. |
| Everything the NeoForge installer writes (`libraries/`, `run.bat`, `run.sh`, `user_jvm_args.txt`, installer log, etc.) | step 3 | Written by NeoForge, not by this script. |
| `<server>/eula.txt` | step 4 (the server writes it), then step 5 | If `minecraft.eula` is `true`, it is overwritten on every run with exactly the two lines shown below the table. |
| `<server>/server.properties` | step 6 (and again after step 7) | Configured keys are set in place, and missing keys are appended (see §6 step 6). The file is written as UTF-8 text, with each line ending in the platform's line separator (`\r\n` on Windows) and a separator after the last line. |
| `<server>/<level-name>/`, `logs/`, other server-generated files | steps 4 and 7 (the server writes them) | Written by the Minecraft server. |
| `<server>/authlib-injector.jar` | step 8 | The latest authlib-injector jar, verified against the published SHA-256. |
| `<server>/authlib-injector.jar.part` and `<server>/authlib-injector.jar.part.part` | step 8 (temporary) | The generic downloader writes `<dest>.part` and renames it to `<dest>`, where `<dest>` is `authlib-injector.jar.part`. After the hash check, that file is renamed to `authlib-injector.jar`. If the hash does not match, it is deleted. |

The two lines that step 5 writes to `eula.txt`:

```
# Accepted via minecraft.eula in src/config.yaml (https://aka.ms/MinecraftEULA)
eula=true
```

The file is written as UTF-8 and ends with a newline.

The script never writes outside `<server>`. It does not change `config.yaml`, `user_jvm_args.txt`, `run.bat` or `run.sh`.

## 6. Behaviour

**Constants**

| Name | Value |
|---|---|
| `NEOFORGE_MAVEN` | `https://maven.neoforged.net/releases/net/neoforged/neoforge` |
| `NEOFORGE_VERSIONS_API` | `https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge` |
| `MOJANG_MANIFEST` | `https://piston-meta.mojang.com/mc/game/version_manifest_v2.json` |
| `AUTHLIB_INJECTOR_LATEST` | `https://authlib-injector.yushi.moe/artifact/latest.json` |
| `USER_AGENT` | `mc-server-builder` |
| `INIT_TIMEOUT_SECONDS` | `600` |
| JSON request timeout | 60 s (the `urllib` socket timeout, not a limit on total time) |
| Download request timeout | 120 s (the `urllib` socket timeout) |
| SHA-256 read chunk size | 1 MiB (`1 << 20`) |

**Network helpers**

- Every HTTP GET goes through `urllib.request.urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=...)`.
- `fetch_json(url)` parses the response body with `json.load`.
- `download(url, dest)` streams the body into `dest.with_name(dest.name + ".part")`, then renames it over
  `dest` with `Path.replace`. As a result, `dest` exists only if a download completed.
- HTTP and network errors are not caught (see §8).

**Steps, in order**

1. **Load config.** The script reads `CONFIG_PATH` as described in §4.1, with
   `minecraft = config.get("minecraft") or {}` and `loader = minecraft.get("loader") or {}`. It fails if
   `minecraft.version` is falsy, then fails if `minecraft.loader.type != "neoforge"`, in that order.
   It then sets `SERVER_DIR = installation_dirs(config)["server"]` and
   `AUTHLIB_INJECTOR_JAR = SERVER_DIR / "authlib-injector.jar"`, and stores
   `minecraft_version = str(config["minecraft"]["version"])`.

2. **Resolve the NeoForge version.** `configured = config["minecraft"]["loader"].get("version")`.
   - The script always fetches `NEOFORGE_VERSIONS_API` first and reads its `versions` key, a list of strings.
   - If `configured` is truthy, it must be an element of that list, or the script fails. It is then
     used as is.
   - Otherwise:
     1. Split `minecraft_version` on `.` and pad it with `"0"` to at least 3 parts. Join the parts with `.`
        and append `.` to get the prefix. For example, `26.3` gives `26.3.0.` and `26.1.2` gives `26.1.2.`.
        A version that already has 3 or more parts is not truncated.
     2. Candidates are the versions that start with the prefix and fully match the regex `[\d.]+`. This
        keeps only stable builds and drops any `-beta`, `-alpha` or other suffix.
     3. If there are no candidates, the script fails. Otherwise it picks the maximum by numeric
        comparison: the tuple of `int` of each `.`-separated part, so `26.3.0.10` > `26.3.0.9`.
   - Log: `Minecraft <mc>, NeoForge <nf>`.

3. **Determine the required Java version.**
   - Fetch `MOJANG_MANIFEST` and find the first entry in `versions` whose `id` equals `minecraft_version`
     exactly. If there is none, fail. If that entry's `type` is not `release`, fail. Snapshots and old
     betas are rejected.
   - Fetch that entry's `url`. The required major version is `int(details["javaVersion"]["majorVersion"])`.

4. **Find and check Java.**
   - `java = shutil.which("java")`. If it is `None`, fail.
   - Run `[java, "-version"]` with output captured as text. There is no timeout, and the exit code is not checked.
   - Search `stderr + stdout` with the regex `version "(\d+)(?:\.(\d+))?`. If nothing matches, fail.
   - `major` is group 1. If `major == 1` (the old `1.8.0` scheme), `major` becomes group 2, or 0 if
     group 2 is absent.
   - If `major < required`, fail. Otherwise log `Using Java <major> at <java path>`.
   - All later Java commands use this resolved `java` path.

5. **Install NeoForge.**
   - The args file is `SERVER_DIR/libraries/net/neoforged/neoforge/<nf>/win_args.txt` (on Windows) or
     `.../unix_args.txt`.
   - If the args file exists, log `NeoForge <nf> is already installed in <SERVER_DIR>` and skip this step.
   - Otherwise, create `SERVER_DIR` and get the installer:
     - `url = <NEOFORGE_MAVEN>/<nf>/neoforge-<nf>-installer.jar`. Fetch `url + ".sha256"`; the expected
       hash is its first whitespace-separated token, lowercased.
     - Create `BUILD_DIR`. If `SERVER_DIR/neoforge-<nf>-installer.jar` exists and
       `BUILD_DIR/neoforge-<nf>-installer.jar` does not, move the first to the second.
     - If `BUILD_DIR/neoforge-<nf>-installer.jar` exists and its SHA-256 matches, log
       `Using the NeoForge installer in <path>`.
     - Otherwise log `Downloading <url>`, download it to `neoforge-<nf>-installer.jar.download` there,
       and hash it. On a mismatch delete it and fail; otherwise rename it to the final name and log
       `Saved <path> (SHA-256 verified)`.
   - Log `Running the NeoForge installer (this downloads Minecraft and its libraries)`.
   - Run `[java, "-jar", "<absolute path of the installer>", "--install-server", "."]` with the working
     directory `SERVER_DIR` and stdin set to the null device. Its stdout and stderr are inherited, not
     captured. There is no timeout.
   - Fail if the exit code is non-zero or if the args file still does not exist afterwards.

6. **First run to create eula.txt.**
   - If `SERVER_DIR/eula.txt` exists, log `eula.txt already exists; skipping first run` and skip this step.
   - Otherwise, log `Running the server once to generate eula.txt` and run the server (see **Running the server**
     below) without auto-stop. The server writes `eula.txt` and exits because the EULA is not accepted.
     Its non-zero exit code is expected and is not checked.
   - Afterwards, fail if `eula.txt` still does not exist.

7. **Accept the EULA.**
   - If `config["minecraft"].get("eula") is not True`, log
     `minecraft.eula is not true in config.yaml; leaving the EULA unaccepted` and set `accepted = False`.
     An existing `eula.txt` is left unchanged in this case, even if it already says `eula=true`.
   - Otherwise, overwrite `eula.txt` with the exact content in §5, log `Accepted the EULA` and set `accepted = True`.

8. **Apply server.properties.** This step always runs, whether or not the EULA was accepted.
   - `wanted = (config["minecraft"].get("server") or {}).get("properties") or {}`. If it is empty, log
     `No minecraft.server.properties in config.yaml; leaving server.properties as is` and skip this step.
   - Value formatting:
     - `bool`: `true` or `false`.
     - `None`: the empty string.
     - Anything else: `str(value)`, so `20` gives `20` and `1.5` gives `1.5`.
     - Then escape for Java properties: first `\` becomes `\\`, then a newline becomes `\n` and a carriage
       return becomes `\r`. No other characters are escaped (`=`, `:`, `#`, non-ASCII are written as is).
   - Read the existing lines of `server.properties`. If the file does not exist, start with an empty list.
     Build `remaining`, an ordered dict of `str(key) → formatted value`.
   - For each existing line, in order:
     - A line is a property line if, after trimming, it is non-empty, does not start with `#` or `!`, and
       the raw line contains `=`.
     - For a property line, the key is the text before the first `=`, trimmed. If the key is in
       `remaining`, replace the whole line with `key=value` (no spaces around `=`) and remove the key
       from `remaining`.
     - All other lines, such as comments, blank lines and unmanaged keys, are kept unchanged.
     - If a key appears more than once, only its first occurrence is replaced.
   - Append `key=value` for every key still in `remaining`, in config order.
   - Write all lines joined with `\n`, plus a trailing `\n`, as UTF-8 text (the platform translates the
     newlines, see §5).
   - Log `Set <len(wanted)> properties in <path>`.

9. **Generate the world.** This step runs only if `accepted` is true.
   - `level_name` is read from `server.properties`:
     - Consider lines whose left-trimmed text does not start with `#` or `!` and that contain `=`.
     - Split each at the first `=`. The first line whose trimmed key equals `level-name` gives the
       trimmed value. The value is not unescaped.
     - If the file or key is missing, or the value is empty, use `world`.
   - If `SERVER_DIR/<level_name>` exists, log `World '<level_name>' already exists; skipping world generation`
     and skip this step.
   - Otherwise, log `Starting the server once to generate world '<level_name>' (it stops itself)` and run
     the server with auto-stop. Afterwards, fail if `SERVER_DIR/<level_name>` still does not exist.
   - If the server ran, apply the properties again exactly as in step 8. The server may have rewritten
     the file and dropped or reordered values.

10. **Download authlib-injector.**
    - Fetch `AUTHLIB_INJECTOR_LATEST` and read `version`, `download_url` and `checksums.sha256`. The
      checksum is lowercased.
    - If `authlib-injector.jar` exists and its SHA-256 (lowercase hex) equals the expected value, log
      `authlib-injector <version> is already in <jar>` and skip the download.
    - Otherwise:
      1. Log `Downloading authlib-injector <version> from <url>` and create `SERVER_DIR`.
      2. Download to `authlib-injector.jar.part` and hash it.
      3. If the hash does not match, delete the `.part` file and fail.
      4. If it matches, rename it over `authlib-injector.jar` and log `Saved <jar> (SHA-256 verified)`.

11. **Finish.** Log `Done. Server is in <SERVER_DIR>`. If `accepted` is false, also log
    `Set minecraft.eula to true in config.yaml and re-run before starting the server.` Return `0`.

If step 1, 2, 3, 4, 5, 6, 9 or 10 raises a `BuildError`, the script logs `ERROR: <message>` and returns `1`.
Later steps do not run.

**Running the server** (used by steps 6 and 9)

- Command: `[java, "@user_jvm_args.txt", "@libraries/net/neoforged/neoforge/<nf>/<win|unix>_args.txt", "nogui"]`.
  The args-file path is relative to `SERVER_DIR` and always uses forward slashes.
- Working directory: `SERVER_DIR`. stderr is merged into stdout, and stdout is a pipe read as text
  (UTF-8, with undecodable bytes replaced).
- stdin is a pipe when auto-stop is on, and the null device otherwise.
- Watchdog: a timer of `INIT_TIMEOUT_SECONDS` (600 s) starts with the process. When it fires, it sets a
  `timed_out` flag and kills the process.
- Each output line is echoed to stdout unchanged and flushed.
- Readiness: with auto-stop on, the script writes `stop\n` to stdin and flushes when a line matches the
  regex `\]: Done \([\d.]+s\)!` (the server's `[...]: Done (12.345s)! For help, type "help"` line). It
  must not send `stop` earlier. A command sent before that line is lost and the server keeps running.
  The server then saves, stops and closes stdout.
- After stdout ends, the script waits for the process. In all cases, including errors and Ctrl+C, it
  cancels the watchdog and kills the process if it is still running.
- If the watchdog fired, it fails with the timeout message in §8. The server's exit code is never checked.

## 7. Re-run behaviour

| Item | Second run |
|---|---|
| NeoForge version lookup, Mojang Java check, `java -version` | Always repeated (network access needed). With `minecraft.loader.version: null`, a newer stable NeoForge build may be picked, which causes a fresh install next to the old one. |
| Installer download | Only when NeoForge `<nf>` is not installed yet. Skipped if `build/neoforge-<nf>-installer.jar` matches its published SHA-256; a missing or corrupt one is downloaded again. |
| NeoForge install | Skipped if the args file for `<nf>` exists. |
| First run (eula.txt) | Skipped if `eula.txt` exists. |
| EULA acceptance | If `minecraft.eula: true`, `eula.txt` is rewritten every run. Otherwise it is left as is and never reverted. |
| server.properties | Configured keys are always written again. Other keys, comments and order are kept. |
| World generation | Skipped if `<server>/<level-name>` exists. Changing `level-name` to a new name causes a new world to be generated on the next run (only if the EULA is accepted). |
| authlib-injector | Skipped if the existing jar's SHA-256 matches the latest release. Replaced when a newer release (a different hash) is published. |
| Server data (worlds, logs, mods, other files) | Never deleted. |

## 8. Error handling

All `BuildError` messages are printed as `[create_mc_server] ERROR: <message>`, and the exit code is 1.

| Condition | Behaviour / message |
|---|---|
| `minecraft.version` missing or empty | `minecraft.version is not set in <CONFIG_PATH>` |
| `minecraft.loader.type` is not `neoforge` (including missing) | `minecraft.loader.type is <repr(type)>; create_mc_server.py supports only 'neoforge'` (e.g. `minecraft.loader.type is 'fabric'; ...`, `minecraft.loader.type is None; ...`) |
| Configured `minecraft.loader.version` not in the NeoForge versions list | `NeoForge version <v> does not exist on https://maven.neoforged.net/releases/net/neoforged/neoforge` |
| No stable NeoForge build for the Minecraft version | `No stable NeoForge build found for Minecraft <mc>` |
| Minecraft version not in Mojang's manifest | `Minecraft <mc> is not in Mojang's version manifest` |
| Minecraft version is not a release | `Minecraft <mc> is a <type>, not a release` (e.g. `snapshot`) |
| `java` not on PATH | `java was not found on PATH; install Java <required> or newer` |
| `java -version` output has no version | `Could not read the version of <java path>` |
| Java too old | `<java path> is Java <major>; this Minecraft version needs Java <required>+` |
| Installer exits non-zero, or the args file is missing afterwards | `The NeoForge installer failed (exit code <rc>)` |
| First run did not create eula.txt | `The server's first run did not create eula.txt` |
| Server run exceeds 600 s (process killed) | `The server's first run did not finish within 600s` or `The server's initial start did not finish within 600s` |
| World folder missing after the start/stop run | `The server did not generate world '<level>'; see <SERVER_DIR>/logs/latest.log` |
| NeoForge installer hash does not match | The downloaded file is deleted. Message: `neoforge-<nf>-installer.jar has SHA-256 <actual>, expected <expected>` |
| authlib-injector hash does not match | The `.part` file is deleted. Message: `authlib-injector download has SHA-256 <actual>, expected <expected>` |
| HTTP/network errors, timeouts, invalid JSON or YAML, missing JSON keys, file permission errors, Ctrl+C | Not handled. The exception propagates with a traceback and a non-zero exit. A partial download is left only as a `.part` file, never under the final name. A running server child is killed (`finally`). |

## 9. Constraints and invariants

- **EULA:** never accept the EULA on the user's behalf. Write `eula=true` only when `minecraft.eula` is the YAML
  boolean `true`. Never change `config.yaml`. Never start the server with auto-stop (world generation)
  unless the EULA was accepted in this run.
- **Versions** come only from `config.yaml` (or are resolved from the official APIs when null). Never
  hardcode a Minecraft or NeoForge version.
- **Official sources only:** NeoForge from `maven.neoforged.net`, Java requirements from Mojang's
  `piston-meta`, and authlib-injector from `authlib-injector.yushi.moe`. The authlib-injector jar must pass
  its published SHA-256 before it is put in place, and so must the NeoForge installer.
- **Secrets:** property values, including `rcon.password`, are written only to `server.properties`. They are never
  logged, and the log reports only the number of properties set.
- **No hang:** each server run is limited to 600 s. The child process is always killed on exit from the run helper.
- **Atomic downloads:** final file names appear only after a complete download (`.part` and then rename).
- **Scope:** the script writes only under `<server>`. It does not touch the auth server, mods, `user_jvm_args.txt`
  or the start/stop scripts.
- **Paths:** use `pathlib` for all paths. The only hard separator is the `/` in the `@argfile` argument
  (accepted by Java on all platforms).
- **Property keys:** keys are written exactly as configured (real `server.properties` names such as `server-port`). They
  are not validated or renamed.

## 10. Acceptance checks

1. With `minecraft.loader.version: null` and `minecraft.version: "26.3"`, the chosen NeoForge version is the numerically highest
   entry of the versions API that starts with `26.3.0.` and contains only digits and dots. With
   `minecraft.version: "26.1.2"`, the prefix is `26.1.2.`.
2. A configured `minecraft.loader.version` that is not in the list fails with exit code 1 and the "does not exist" message.
   `minecraft.loader.type: fabric` fails before any network call.
3. If `java` is older than Mojang's `javaVersion.majorVersion`, the script exits with code 1 before anything is
   downloaded into `<server>`. `java -version` outputs `version "1.8.0_392"` and `version "21.0.2"` parse as 8 and 21.
4. After a clean run with `eula: true`:
   - `<server>/libraries/net/neoforged/neoforge/<nf>/win_args.txt` exists (on Windows).
   - `eula.txt` has exactly the two lines in §5.
   - `<server>/green-hill/` exists.
   - `server.properties` contains `level-name=green-hill`, `max-players=20`, `motd=Green Hill`, `online-mode=true`,
     `enable-rcon=true`, `rcon.port=20075`, `server-port=20065` and `rcon.password=<configured value>`, each
     exactly once, along with the server's other default keys.
   - `authlib-injector.jar` exists, and its SHA-256 equals `checksums.sha256` from `latest.json`.
   - No `.part` files remain.
   - The exit code is 0.
5. During world generation, `stop` is sent only after the `]: Done (Ns)!` line. The server exits by itself, and no
   Java process is left running.
6. With `eula: false` on a clean folder:
   - The server runs once (no auto-stop), `eula.txt` is left with the server's `eula=false`, and
     `server.properties` gets the configured values.
   - No world folder is created, and authlib-injector is still downloaded.
   - The final log line is the "Set minecraft.eula to true..." hint, and the exit code is 0.
7. A second run with nothing changed:
   - Logs "already installed", "eula.txt already exists", "Accepted the EULA", "Set 8 properties",
     "World 'green-hill' already exists" and "authlib-injector ... is already in".
   - Starts no server process and downloads no jars.
   - Leaves `server.properties` content unchanged.
8. If a user edits `server.properties` (e.g. `max-players=5`, a new comment, an unmanaged key), the next run
   sets `max-players=20` again and keeps the comment and the unmanaged key in their positions.
9. Property formatting:
   - `true`/`false` become `true`/`false`, and `null` becomes an empty value.
   - A value containing `\` is written with `\\`, and a value containing a newline is written with `\n`.
   - Lines have no spaces around `=`. A new key is appended at the end of the file.
10. A server that never prints the `Done` line is killed after 600 s. The script then exits with code 1 and the
    "did not finish within 600s" message.
11. A corrupted `authlib-injector.jar` (wrong hash) is replaced on the next run. A tampered download (hash mismatch)
    leaves no `authlib-injector.jar.part` and exits with code 1.
12. Each log line from the script starts with `[create_mc_server] `, and `rcon.password` never appears in the
    script's own log lines.
