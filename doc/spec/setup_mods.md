# setup_mods.py

Functional specification for `src/setup_mods.py`. It describes the script's behaviour in enough
detail to regenerate it. "The repo root" is the parent of `src/`. `<server>` and `<authServer>`
are the installation folders (section 3.1).

## 1. Purpose

Get the mods listed under `minecraft.modpack.mods` in `src/config.yaml` and install them:

- Each mod comes from one of two places:
  - **Modrinth**: the newest *release* version for `minecraft.version` on NeoForge.
  - **Source**: a git repository, built with its Gradle wrapper and published to a local Maven
    repository (`build/mvn-repo`). Other source mods can then build against it.
- Mods with `server: true` go into `<server>/mods`. The script removes jars that it installed
  there before and that are no longer wanted.
- Mods with `client: true` go into two client modpacks under `<authServer>/www/modpack/`. Both
  are rebuilt on every run:
  - `<minecraft.version>/` is for players. It leaves out the mods with `admin: true`.
  - `<minecraft.version>-admin/` is for admins. It holds every client mod, the admin mods
    included.

  Each pack has a `mods/` folder, a `modpack.json` index and a Modrinth `.mrpack` file.
- The mods' documentation goes into `<authServer>/www/doc/`: `mods.html`, with a section for each
  mod, and a page for each mod built from source (5.7).
- The bot plugins of the mods built from source go into `<authServer>/www/bot/<id>/` (5.8).

The script runs as the last build step after `create_mc_server.py` and `create_web_server.py`.
`create_servers.py` runs it. You can also run it alone.

## 2. Invocation

```
uv run src/setup_mods.py
```

- It takes no arguments and no options. It reads nothing from stdin.
- It is safe to re-run.
- Exit code `0`: success. The last line is
  `[setup_mods] Done. Restart the Minecraft server if its mods changed.`
- Exit code `1`: a user-fixable error (`BuildError`). The script prints
  `[setup_mods] ERROR: <message>` with no traceback.
- Any other exception, such as a network error or a non-404 HTTP error, is not caught. Python
  prints a traceback and exits with code 1.
- The working directory does not matter, because every path comes from the script's own
  location.
- Every log line has the prefix `[setup_mods] ` and is flushed at once.

## 3. Dependencies

### 3.1 Project module `installation.py` (same folder)

Only these names are used:

| Name | Value |
|---|---|
| `ROOT_DIR` | the repo root (parent of `src/`, resolved) |
| `CONFIG_PATH` | `src/config.yaml` |
| `BUILD_DIR` | `<root>/build` |
| `installation_dirs(config)` | Returns a dict of absolute paths for `client`, `server` and `authServer`, from `config["installation"]`. A missing or empty value uses its default: `client`, `server/mc` and `server/auth-server`. Each value goes through `~` expansion, then environment-variable expansion. A relative path is resolved against the repo root. Only `server` and `authServer` are used here. |

It also uses `build_state.py` (see [common.md](common.md)) and `mod_docs.py`, which writes the
documentation pages: `write_mod_docs(mods, www_dir)` and `DOC_FILES` (5.7).

### 3.2 Python

- Standard library: `hashlib`, `json`, `os`, `re`, `shutil`, `stat`, `subprocess`, `sys`,
  `urllib.error`, `urllib.parse`, `urllib.request`, `zipfile` and `pathlib`.
- Third party: PyYAML (`pyyaml>=6.0` in `pyproject.toml`). Only `yaml.safe_load` is used.
  `mod_docs.py` uses markdown-it-py (`markdown-it-py>=4.0`).
- Python 3.15, in the uv environment `.venv`.

### 3.3 External tools

These are needed only when at least one mod has `src`:

- `git` on PATH, found with `shutil.which("git")`. The script uses the resolved path.
- A JDK. The script uses `JAVA_HOME` if `JAVA_HOME/bin/java.exe` exists (`java` outside
  Windows); otherwise it uses `java` on PATH. The script does not run Java itself; the Gradle
  wrapper does.
- The mod's own Gradle wrapper: `gradlew.bat` on Windows (`os.name == "nt"`), `gradlew`
  elsewhere. It must be in the root of the clone.

### 3.4 Modrinth API

- Base URL: `MODRINTH_API = "https://api.modrinth.com/v2"`.
- Every request (API calls and downloads) is a GET sent with `urllib.request` and the header
  `User-Agent: mc-server-builder`. It sends no other headers and no authentication.
- Timeouts: 60 s for API calls, 120 s for jar downloads.

| Purpose | Request |
|---|---|
| Project | `GET /project/{quote(name)}`, where `name` is the configured slug or id, encoded with `urllib.parse.quote` (default safe characters). The script uses the fields `id`, `slug`, `title`, `client_side` and `server_side`. |
| Versions | `GET /project/{project.id}/version?loaders=["neoforge"]&game_versions=["<minecraft.version>"]`. Both values are JSON arrays made with `json.dumps` and encoded with `urllib.parse.urlencode`, so the actual query is `loaders=%5B%22neoforge%22%5D&game_versions=%5B%2226.3%22%5D`. Per version, the script uses `id`, `version_number`, `version_type`, `date_published`, `files[]` (`filename`, `url`, `size`, `primary`, `hashes.sha1`, `hashes.sha512`) and `dependencies[]` (`project_id`, `dependency_type`). |
| Slugs of missing dependencies | `GET /projects?ids=<quote(json.dumps(sorted ids))>`, for example `ids=%5B%22P7dR8mSH%22%5D`. The script uses `id` and `slug` from each project. |
| Jar download | `GET <file.url>`, the CDN URL from the version file |

## 4. Inputs

### 4.1 Configuration (src/config.yaml)

The script loads the file with `yaml.safe_load`. An empty file counts as `{}`.

#### Top-level keys used

| Key | Use | Rule and message |
|---|---|---|
| `minecraft.version` | Used in Modrinth `game_versions`, the modpack folder and file names, and the pack indexes. It goes through `str()`, so quote it in YAML. | It must be truthy. Otherwise: `minecraft.version is not set in <CONFIG_PATH>` |
| `minecraft.loader.type` | Only the value is checked. The script always sends `"neoforge"` to Modrinth. | It must equal `"neoforge"`. Otherwise: `minecraft.loader.type must be 'neoforge'; setup_mods.py supports only NeoForge` |
| `minecraft.modpack.name` | The start of the pack's display name and of its `.mrpack` file name; both add the Minecraft version (5.6). If it is missing or falsy, `minecraft.server.properties.motd` is used (each missing level counts as empty), and if that is falsy too, `"Minecraft"`. | none |
| `installation.server` and `installation.authServer` | The two installation folders, through `installation_dirs` | none |
| `minecraft.modpack` | A mapping. A missing or null value counts as `{}`. | It must be a mapping. Otherwise: `minecraft.modpack in <CONFIG_PATH> must be a mapping` |
| `minecraft.modpack.mods` | The list of mods. A missing or null value counts as `[]`. | It must be a list. Otherwise: `minecraft.modpack.mods in <CONFIG_PATH> must be a list` |
| `mods` (top level) | The old place of the list; not read. | It must be absent. Otherwise: `mods in <CONFIG_PATH> must move under minecraft.modpack (minecraft.modpack.mods)` |
| `modpack` (top level) | The old place of the section; not read. | It must be absent. Otherwise: `modpack in <CONFIG_PATH> must move under minecraft (minecraft.modpack)` |

`minecraft.loader.version` is **not** read. The NeoForge version comes from the installed server
(section 6, step 2).

#### Schema of a `minecraft.modpack.mods` entry

| Field | Type | Default | Meaning |
|---|---|---|---|
| `id` | string (it goes through `str()`) | required | A unique key. `src.deps` refer to it. It names the clone folder `build/mods-src/<id>`. |
| `name` | string | Required without `src`; optional with `src` | Without `src`: the Modrinth project slug or id. With `src`: a display name; if it is missing, the `id` is used. |
| `client` | bool | `false` | Put the mod in the client modpacks. |
| `server` | bool | `false` | Install the mod into `<server>/mods`. |
| `admin` | bool | `false` | Put the mod only in the admin modpack. It needs `client: true`. |
| `src` | mapping or absent | absent | Build the mod from source. If `src` is absent or `null`, the mod comes from Modrinth. |
| `src.repo` | string | required | The git repository URL or path. |
| `src.ref` | string or scalar | `main` | The branch or tag to build; the script finds out which it is (section 6, step 7). It goes through `str()`, because YAML reads `1.0` as a number. |
| `src.deps` | list of strings | `[]` | The ids of other entries that this mod is built against. |

A `src` mod may be neither client nor server. It is then only built and published to
`build/mvn-repo`, for other mods to build against.

#### Validation

The script checks the entries in list order and stops at the first error. In each message,
`<where>` is `minecraft.modpack.mods[<index>] (<id>)`.

1. The entry is not a mapping, or its `id` is falsy:
   `minecraft.modpack.mods[<index>] in <CONFIG_PATH> needs an id`
2. `str(id)` does not fully match `[A-Za-z0-9][A-Za-z0-9._-]*`:
   `<where>: the id may contain only letters, digits, '.', '_' and '-'`
3. The id is already in use: `The id <id> is used twice in minecraft.modpack.mods`
4. For each of `client`, `server` and `admin` in that order: the value is present and not a
   bool. An explicit `null` counts as not a bool. Message: `<where>: <field> must be true or false`
5. `admin` is truthy and `client` is not:
   `<where>: admin: true is for client mods; set client: true too`
6. When `src` is `None` (a Modrinth mod):
   - `name` is falsy:
     `<where> needs a name (a Modrinth project slug or id), or a src section`
   - The same `name` value is already used by another Modrinth entry (exact comparison; source
     mods are not counted): `The Modrinth project <name> is listed twice in mods`
   - Neither `client` nor `server` is truthy:
     `<where> is neither client nor server: set one to true`
7. When `src` is present:
   - `src` is not a mapping, or `src.repo` is falsy:
     `<where>: src needs a repo (a git repository)`
   - `src` has the key `tag` or `branch` (the earlier layout, checked in that order):
     `<where>: src.<key> is now src.ref; rename it`
   - `src.deps` (`null` counts as `[]`) is not a list, or holds a value that is not a string:
     `<where>: src.deps must be a list of mod ids`
8. After all entries pass, the script checks each dep of each entry, in order:
   - The dep is not an id of any entry: `<id> depends on <dep>, which is not an id in mods`
   - The dep is the entry's own id: `<id> depends on itself`

   A dep may name a Modrinth mod. This passes validation, but it has no effect on the build
   order.

The script finds dependency cycles later, while it computes the build order (section 6,
step 6).

### 4.2 Files read

| File | Use |
|---|---|
| `src/config.yaml` | the configuration (4.1) |
| `<server>/run.bat` | Only checked to exist, as proof that the server is installed. This check applies on every OS. |
| `<server>/libraries/net/neoforged/neoforge/*/` | The folder names give the installed NeoForge versions. |
| `<server>/mods/.mc-server-builder-mods.json` | The manifest from the previous run, if it exists |
| `build/mods/<file>` | Jars that are already downloaded. The script hashes them to decide whether to reuse them. |
| `build/mods-src/<id>/.git` | Its existence means the clone already exists. |
| `build/mods-src/<id>/local.properties` | Existing lines are kept. |
| `build/mods-src/<id>/{build/libs,*/build/libs}/*.jar` | The built jars. The script opens them as zips. |
| `<server>/mods/<file>` | Hashed, to skip copying jars that are unchanged |

### 4.3 Environment

- `JAVA_HOME` and `PATH`: used to find the JDK and `git`.
- Environment variables in the `installation` paths are expanded.
- Subprocesses inherit the full environment. Gradle uses `JAVA_HOME` or PATH itself.
- Network access to `api.modrinth.com`, the Modrinth CDN and the git hosts is required.

## 5. Outputs

### 5.1 `build/mods/`

The downloaded Modrinth jars, under their Modrinth `filename`. While a jar downloads, it is
written to `<filename>.part`. The folder is created when it is needed. The script never deletes
old jars from it.

### 5.2 `build/mods-src/<id>/`

A shallow git clone of `src.repo` at the configured ref, plus that clone's Gradle build output.
The script keeps it between runs and updates it in place. Next to it, `build/mods-src/<id>.build.json`
records what it was last built from (step 7, common §7).

### 5.3 `build/mvn-repo/`

A local Maven repository. The script creates it (`mkdir -p`) on every run, even when no mod has
`src`. The mods' `gradlew publish` tasks fill it. The script does not write anything into it
itself.

### 5.4 `build/mods-src/<id>/local.properties`

The file always contains exactly one `mvn_repo` line:

```
mvn_repo=D:/develop/games/mc/mc-server-builder/build/mvn-repo
```

- The value is the absolute, resolved path of `build/mvn-repo`, with forward slashes, because a
  backslash starts an escape in a `.properties` file.
- The script keeps every other existing line, in its original order. It removes each line that
  matches `^\s*mvn_repo\s*[=:]`, then adds the new line at the end.
- The file is joined with `\n` and ends with a single `\n`. It is written as UTF-8.

### 5.5 `<server>/mods/`

- Holds the jars of the mods with `server: true`, under their file names. They are copied with
  `shutil.copy2`, which keeps their timestamps.
- Manifest `<server>/mods/.mc-server-builder-mods.json`: the file names this script installed,
  in `config.yaml` order. It uses 2-space indentation and ends with a newline:

  ```json
  {
    "files": [
      "worldedit-mod-7.4.6.jar",
      "ts_common-1.0.0-26.3.jar"
    ]
  }
  ```

- The script leaves alone any jar that is not in the old manifest.

### 5.6 Client modpacks

The script writes two packs. Each pack is deleted and rebuilt on every run.

| | Players' pack | Admin pack |
|---|---|---|
| Folder | `<authServer>/www/modpack/<mc>/` | `<authServer>/www/modpack/<mc>-admin/` |
| Mods | client mods with `admin` false | all client mods, admin ones included |
| Display name | `<P>-<mc>` | `<P>-<mc> (admin)` |
| `.mrpack` file name | `<F>-<mc>.mrpack` | `<F>-<mc>-admin.mrpack` |

In this table:

- `<mc>` is `str(minecraft.version)`.
- `<P>` is the pack name: `str(minecraft.modpack.name)`; if that is falsy, `str(motd)`; if that is falsy too, `"Minecraft"`.
- `<F>` is `<P>` with each run of characters outside `[A-Za-z0-9._-]` replaced by one `-`, then
  `-` stripped from both ends. If the result is empty, it is `modpack`. `<F>` never contains
  `(admin)`. Example: `TS-ModPack` gives `TS-ModPack-26.3.mrpack` and
  `TS-ModPack-26.3-admin.mrpack`; `Green Hill` gives `Green-Hill-26.3.mrpack`.

Mods appear in `config.yaml` order everywhere. Each pack folder contains:

- `mods/<file>`: a copy of each mod jar (`copy2`).
- `modpack.json`: written with `json.dumps(..., indent=2)` (ASCII-escaped) and a trailing
  newline. Keys appear in this order:

  ```json
  {
    "name": "Green Hill-26.3",
    "version": "960b3665a6ae",
    "minecraft": "26.3",
    "loader": { "type": "neoforge", "version": "26.3.0.119" },
    "mods": [
      {
        "id": "journeymap", "name": "journeymap", "title": "JourneyMap",
        "version": "26.3-6.0.12+neoforge",
        "file": "mods/journeymap-neoforge-26.3-6.0.12.jar",
        "size": 4384504, "sha512": "<hex>",
        "modrinth": { "project": "lfHFW1mp", "version": "ZZivSEyR" }
      },
      {
        "id": "ts_common", "name": "TS Common", "title": "TS Common",
        "version": "main at 0738b8d",
        "file": "mods/ts_common-1.0.0-26.3.jar",
        "size": 16461, "sha512": "<hex>",
        "src": { "repo": "https://github.com/sjiagc/mc-ts-common.git", "ref": "main at 0738b8d" }
      }
    ]
  }
  ```

  For a Modrinth mod, `name` is the configured `name`, `title` is the Modrinth project title,
  and `version` is the Modrinth `version_number`. Each mod has either a `modrinth` key or a
  `src` key, never both.

- `<F>-<mc>[-admin].mrpack`: a ZIP file with `ZIP_DEFLATED` compression. It contains:
  - `modrinth.index.json`: written with `json.dumps(..., indent=2)` and **no** trailing newline:

    ```json
    {
      "formatVersion": 1,
      "game": "minecraft",
      "versionId": "<pack version id>",
      "name": "<display name>",
      "files": [
        {
          "path": "mods/<file>",
          "hashes": { "sha1": "<hex>", "sha512": "<hex>" },
          "env": { "client": "required", "server": "unsupported" },
          "downloads": [ "<Modrinth CDN url>" ],
          "fileSize": 4384504
        }
      ],
      "dependencies": { "minecraft": "<mc>", "neoforge": "<installed NeoForge version>" }
    }
    ```

    `files` lists **only the Modrinth mods**.
  - `overrides/mods/<file>`: one entry for each source mod, which holds the built jar. Launchers
    copy `overrides/` into the instance.

#### Pack version id

```
sha256( json.dumps([neoforge_version] + sorted(sha512 of every mod in this pack)) ).hexdigest()[:12]
```

- `json.dumps` uses its default separators (`", "`). The string is UTF-8 encoded before hashing.
- The id is used as `version` in `modpack.json` and as `versionId` in the `.mrpack`.
- It changes exactly when the NeoForge version or the set of jar contents changes. The name and
  the mod order are not part of it.
- If there are no admin mods, both packs have the same id.

### 5.7 Mod documentation

`mod_docs.write_mod_docs(mods, www_dir)` writes these on every run. `<doc>` is
`<authServer>/www/doc`. It deletes `<doc>/mods` first; other files in `<doc>` are left alone. All
pages are UTF-8 with LF newlines.

**`<doc>/mods.html`** links back to `../intro.html` and has one section per mod, in `config.yaml`
order, with `<h2 id="<id>">`, the title, a link, the version and where the mod is used:

| Mod | Link |
|---|---|
| from Modrinth | `https://modrinth.com/mod/<slug>` |
| from source, with `doc/user-manual/user-manual.md` | `mods/<id>.html`, made from that file |
| from source, else with `README.md` in the root | `mods/<id>.html`, made from that file |
| from source, with neither | none; the section says so, and the script logs a warning |

Only that one file, with its images, goes on the web server. A mod's other documents, such as its
specification and design, are not for players and are never copied.

**`<doc>/mods/<id>.html`** links back to `../mods.html` and holds the Markdown file as HTML
(CommonMark, tables and strikethrough):

- HTML in the Markdown is escaped, so it shows as text and can't run scripts on the site.
- Headings get the ids GitHub gives them, so the document's own `#` links work.
- Images in the repository (`.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.svg`) are copied to
  `<doc>/mods/<id>/<path in the repository>`. Images on other sites stay linked.
- Relative links to other files in the repository go to
  `<repo>/blob/<commit>/<path>` (`tree` for a folder) if it is on github.com, and to the repository's
  page on other http(s) hosts or when the path leaves the repository. With a repository that has
  no http(s) URL they are left as they are.

### 5.8 Bot plugins

`copy_bot_plugins(mods, www_dir)` writes `<authServer>/www/bot/` on every run. It deletes the
folder first and creates it again, even if no mod has a plugin. For each mod built from source, in
`config.yaml` order, that has a `bot` folder in the root of its repository (its plugin for
mc-ts-bot), it copies that whole folder to `<authServer>/www/bot/<id>/`. Mods without one, and
Modrinth mods, are skipped without a warning.

**Resources.** The plugin reads the mod's names and recipes from the folders listed in `resources` of
its `plugin.json`, relative to the `bot` folder, such as `../src/main/resources`. So that the copy
works without the repository, the script copies them too:

- Of the n-th folder in the list (from 1), the files `assets/*/lang/en_us.json` and
  `data/*/recipe/**/*.json` go to `resources/<n>/` in the copy, with the same paths. Nothing else in
  these folders is copied.
- The copy's `plugin.json` then has `resources/<n>` in the list. It is written with an indent of 2.
  A folder without such files is left out: an empty folder can't be downloaded.
- A folder inside `bot` is copied already, and stays in the list as it is.
- A folder that is missing or outside the repository, or a `plugin.json` that isn't valid JSON, is a
  `BuildError`. A `bot` folder without `plugin.json` is copied as it is.

**`files.json`.** Each copy gets this file, with which mc-ts-bot downloads the plugin from the web
server. It lists all other files in the copy, sorted, with their SHA-256 in lower-case hex:

```json
{
  "files": {
    "actions.ts": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "plugin.json": "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752"
  }
}
```

## 6. Behaviour

1. **Load and validate the configuration.** Run all the checks in 4.1.
2. **Detect the installed NeoForge version.**
   - Compute the paths with `installation_dirs(config)`. `server_dir` is its `server` entry;
     `www_dir` is `authServer/www`.
   - List the subfolders of `<server>/libraries/net/neoforged/neoforge`. If the folder is
     missing, the list is empty.
   - If `<server>/run.bat` does not exist, or the list is empty, fail with:
     `The Minecraft server is not installed in <server_dir>: run create_servers.py first`
   - Otherwise the version is the highest folder name. To compare names, split each name on the
     regex `[.+-]`, turn each part into an int when it is all digits and into `-1` otherwise,
     and compare the resulting lists.
3. **Check `www`.** If `www_dir` is not a folder, fail with:
   `<www_dir> does not exist: run create_servers.py first`
   This check runs after step 2.
4. **Resolve the Modrinth mods.** Log
   `Minecraft <mc>, NeoForge <neoforge>: <N> mods in config.yaml`, where N is the number of
   entries in `minecraft.modpack.mods`. Then, for each entry with `src` None, in config order:
   1. Fetch the project. On HTTP 404, fail with:
      `<name> is not a Modrinth project (check modrinth.com/mod/<name>)`
      Re-raise any other HTTP error.
   2. Fetch the versions, filtered by loader `neoforge` and game version `<mc>`.
   3. Keep only the versions with `version_type == "release"`. Sort them by `date_published`,
      newest first. This is a string sort of ISO timestamps; ties keep the API's order. Choose
      the first one.
   4. If there are no releases, fail with
      `<name> has no release for Minecraft <mc> on neoforge` and add the suffix
      ` (<K> beta or alpha versions exist)` when the filtered list had K > 0 versions.
   5. The file is the first file with `primary` true. If no file is primary, use `files[0]`.
   6. Warnings: for each side, client then server, if the mod sets that side to true and the
      project's `<side>_side` is `"unsupported"`, log:
      `WARNING: <name> is marked <side>: true, but Modrinth says it does not run on the <side>`
      This does not stop the run.
   7. Make the entry: `id`, `name` (as configured), `project_id`, `slug`, `title`, `version`
      (`version_number`), `version_id`, `file` (`filename`), `url`, `size`, `sha1`, `sha512`,
      `client`, `server`, `admin` (each as a bool), and `required`. `required` is the
      `project_id` of each dependency with `dependency_type == "required"` and a non-empty
      `project_id`.

   After all mods are resolved, log one line for each:
   `  <id>: <version> (<file>) for <sides>`, where `<sides>` is `client`, `server` or
   `client and server`.
5. **Check the dependencies.** This step covers the Modrinth mods only.
   - Index the resolved mods by `project_id`. For each mod and each required project id:
     - If the id is not in the index, record the mod as a dependent of that missing id.
     - Otherwise, for each side (client, then server): if the mod has the side and the
       dependency does not, add the problem
       `<mod name> (<side>) requires <dep name>, which is not <side>: true`.
   - If any ids are missing, make one `/projects?ids=` request for the sorted missing ids, to map
     id to slug. For each missing id in sorted order, add the problem
     `<sorted dependent names joined by ", "> requires <slug, or the id if not returned>, which is not in mods`.
     These problems come after the side problems.
   - If there are any problems, fail with
     `Missing required dependencies; add them to mods in config.yaml:\n  ` followed by the
     problems joined with `\n  `.
   - The check does not look at `admin`. It does not check dependencies of source mods, or
     Modrinth dependencies on source mods.
6. **Download.** For each resolved mod, in order:
   - The target is `build/mods/<file>`. Create the folder if it is missing.
   - If the file exists and its SHA-512 equals Modrinth's value, reuse it without logging.
   - Otherwise log `Downloading <file>`, stream the URL into `<file>.part` and compute its
     SHA-512.
     - On a mismatch, delete the `.part` file and fail with:
       `<file> does not match the SHA-512 Modrinth lists for it`
     - On a match, atomically replace `<file>` with the `.part` file.
   - The script does not check SHA-1.
   - It records a map from file name to path. If two Modrinth mods have the same file name, the
     later one wins without a warning.
   - Hashes are computed in 1 MiB chunks.
7. **Build the source mods.**
   1. Create `build/mvn-repo`.
   2. Compute the build order. It covers only the entries with `src`.
      - Visit them in config order with a depth-first search. For each mod, first visit its
        `src.deps` in the listed order, then add the mod to the order (post-order).
      - Skip deps that are not source mods.
      - A mod already `done` is skipped.
      - A mod that is reached again while still `visiting` is a cycle. Fail with:
        `The mods depend on each other in a cycle: a -> b -> a`
        The list is the path from the first occurrence of the repeated id, with that id added
        again at the end.
   3. If no mod has `src`, skip the rest of this step, so git and the JDK are not needed.
   4. Otherwise:
      - Find `git`, or fail with `git was not found on PATH`.
      - Find the JDK (3.3) and log either
        `Building with the JDK at JAVA_HOME=<path>` or
        `Building with the java on PATH: <path>`. If there is none, fail with:
        `No JDK found to build the mods with src: set JAVA_HOME or put java on PATH`
      - Log
        `Building <n> mods from source, in this order: <comma-separated ids>`.
   5. For each mod in build order:
      1. Log `=== Building <id> from <repo>`.
      2. **Check out the source.**
         - The clone is `build/mods-src/<id>`, and `ref = str(src.ref or "main")`.
         - **Kind of ref:** it is a tag if `build_state.remote_commit(git, repo, "tag", ref)` finds
           one, otherwise a branch, looked up the same way. So a tag wins over a branch of the same
           name. If neither is found (or the remote can't be reached), it is taken as a branch with
           commit `None`, and the git command below fails with git's own message. This lookup is
           done before the check that skips an unchanged mod, and gives that check its commit.
         - **If `<clone>/.git` exists**, update the clone:
           - `git remote set-url origin <repo>`
           - For a tag:
             - `git fetch --depth 1 --force origin tag <ref>`
             - `git -c advice.detachedHead=false checkout --force refs/tags/<ref>`
           - For a branch:
             - `git fetch --depth 1 origin refs/heads/<ref>`
             - `git checkout --force -B <ref> FETCH_HEAD`
           - `git clean -fdx`. This removes untracked and ignored files: old build output and
             `local.properties`. If it fails, log
             `WARNING: could not remove everything in <clone> (is it open in another program?); building anyway`
             and continue.
         - **If `<clone>` exists without `.git`**, fail with:
           `<clone> exists but is not a git clone; delete it and re-run`
         - **Otherwise**, create `build/mods-src` and run this command from the repo root:
           `git -c advice.detachedHead=false clone --depth 1 --branch <ref> <repo> <clone>`
           For a tag, then run the two tag commands above, because `clone --branch` prefers a branch
           of the same name.
         - Then run `git log -1 --format=%h`. The commit description is
           `<ref> at <short hash>`.
      3. **Write `local.properties`** (5.4) and log `Wrote <line> into <path>`.
      4. **Check for the Gradle wrapper.** If `<clone>/<GRADLEW>` is missing, fail with:
         `<id> has no <GRADLEW> in <clone>: only Gradle builds are supported`
         Outside Windows, add the owner's execute bit to the wrapper.
      5. **Run Gradle** in the clone:
         - `<abs gradlew> build --no-daemon`, described as `Building <id>`
         - `<abs gradlew> publish --no-daemon`, described as `Publishing <id> to <build/mvn-repo>`
      6. **Choose the jar.**
         - Candidates are all `build/libs/*.jar` and `*/build/libs/*.jar` files in the clone.
           Only subprojects one level deep count.
         - Drop the names that match this regex (searched, not anchored at the start):

           ```
           -(sources|javadoc|dev|slim|api|all|shadow|test-?fixtures|tests?)\.jar$
           ```

         - Sort the rest by path.
         - Keep the jars whose ZIP entry list contains `META-INF/neoforge.mods.toml`. A file
           that is not a valid ZIP does not count.
         - There must be exactly one such jar. Otherwise fail with
           `Expected one NeoForge mod jar in <id>'s build/libs folders; found <what>: <list>`.
           `<list>` holds paths relative to the clone, joined by `, `.
           - With two or more NeoForge jars, `<what>` is `NeoForge mod jars` and `<list>` is
             those jars.
           - With none, `<what>` is `jars, but none with META-INF/neoforge.mods.toml` and
             `<list>` is the candidates, or `no jars` if there were no candidates.
      7. **Make the entry.** Read the jar and log `Built <jar name> (<commit>)`. The entry has:
         - `id`
         - `name` and `title`: both `str(name or id)`
         - `version`: the commit description
         - `file`: the jar's name
         - `size`, `sha1`, `sha512`: computed from the jar's bytes
         - `client`, `server`, `admin`: as bools
         - `src`: `{"repo": <repo>, "ref": <commit description>}`
         - `path`: the jar inside the clone. The jar is not copied into `build/mods`.

      **Skipping an unchanged build** (common §7), before step 1. The state file is
      `build/mods-src/<id>.build.json`. The key is `{"repo": <repo>, "tag" or "branch" (its kind): <ref>,
      "commit": remote_commit(git, repo, kind, ref), "deps": {<dep id>: <its commit>},
      "mvnRepo": <MVN_REPO as a full POSIX path>}`. `deps` holds the source-built deps, sorted,
      with the commit each was built from in this run (or found current), so a rebuilt dep
      rebuilds the mods built against it. The output is `<clone>/<the recorded jar path>`.
      - If the recorded `jar` exists, `build/mvn-repo` is a non-empty folder (the mods built
        against this one need what it published), and `is_current`: log
        `=== <id>: <recorded version> is already built, no change in the source; skipping the build`,
        and make the entry (step 7) from the recorded jar and version.
      - Otherwise `forget` the state and run steps 1 to 6. After step 6 set the key's `commit`
        to `head_commit` of the clone and `record` it with `jar` (relative to the clone, POSIX)
        and `version` (the commit description).

      Either way, the mod's commit is noted for the mods built after it.
   6. Add each built jar to the file-name map. If the name is already in the map (from Modrinth
      or from an earlier build), fail with:
      `<id> builds <file>, a file name another mod already has`
8. **Order.** Combine the Modrinth and built entries and sort them by their index in `minecraft.modpack.mods`
   (`config.yaml` order).
9. **Install the server mods.** These are the entries with `server` true.
   - Create `<server>/mods`. Read the old manifest's `files` list (`[]` if the manifest or the
     key is missing).
   - The wanted list is the file names of the server mods, in order.
   - Delete each old file that is not wanted and still exists, and log
     `Removed <file> from <mods_dir>`.
   - For each server mod, if the target is missing or its SHA-512 differs, copy the jar there
     (`copy2`) and log `Installed <file> into <mods_dir>`.
   - Write the new manifest (5.5) and log `Server mods: <n> in <mods_dir>`.
   - If a jar that someone else put there has a wanted file name, the script overwrites it, and
     from then on the jar is managed.
10. **Build the client modpacks.** `client_mods` is the entries with `client` true. Build the
    players' pack from the `client_mods` with `admin` false, then the admin pack from all
    `client_mods`. For each pack:
    - `rmtree` the pack folder if it exists, then create `<pack>/mods`.
    - Copy the jars.
    - Compute the name and the version id.
    - Write `modpack.json`, then write the `.mrpack` (5.6).
    - Log `Client modpack: <n> mods in <pack_dir> (and <mrpack name>)`, or
      `Admin modpack: ...` for the admin pack.

    Both packs are written even if they have no mods.
11. **Write the mod documentation** (5.7), from all mods in `config.yaml` order. For each source
    mod without a document, log `WARNING: <id> has no doc/user-manual/user-manual.md or README.md, so
    it gets no page in www/doc/mods`. Then log `Mod docs: <doc>/mods.html`.
12. **Copy the bot plugins** (5.8). Log `Bot plugins: <ids> in <www>/bot`, with the ids of the mods
    that have one separated by `, `, or `none`.
13. Log `Done. Restart the Minecraft server if its mods changed.` and return 0.

**Command runner.** The script runs every external command the same way:

- It logs `<what>: <command joined with spaces>`.
- stdin is the null device. stdout and stderr are captured together as UTF-8 text, with invalid
  bytes replaced. When the command ends, the script prints the output, adding a newline if the
  output does not end with one.
- On a non-zero exit code it fails with `<what> failed (exit code <n>)`.
- It returns the stdout.
- The environment is inherited. The working directory is the clone, except for `git clone`,
  which runs from the repo root.

## 7. Re-run behaviour

- **Modrinth versions:** resolved again on every run, so a newer release is picked up. Jars
  already in `build/mods` with a matching SHA-512 are not downloaded again. A failed or partial
  download is replaced next time. Old versions stay in `build/mods`.
- **Source mods:** skipped when the ref still points to the recorded commit, no
  source-built dep was rebuilt, the jar is there and `build/mvn-repo` is not empty (step 7).
  Otherwise fetched again, cleaned with `git clean -fdx`, given a fresh `local.properties`, built
  and published. Delete `build/mods-src/<id>.build.json` to force a rebuild. A changed `src.repo` is
  applied with `remote set-url`. Moving between a tag and a branch works through the fetch and
  checkout commands. Published artifacts in `build/mvn-repo` are overwritten by the builds and
  never deleted.
- **Server mods:** the manifest lets the script remove its own jars when they are dropped from
  `minecraft.modpack.mods`, have `server` set to false, or are replaced by a jar with a new file name. Jars that
  are unchanged are not copied again. Other jars are left alone.
- **Modpacks:** both pack folders are deleted and rebuilt on every run. The version id stays the
  same as long as the contents stay the same. Pack folders for other Minecraft versions are
  never touched. Neither is an old `-admin` folder for another version.
- If the run fails partway, the steps before the failure have already happened. For example,
  downloads and builds may be done while the packs are not updated. Running the script again
  after fixing the error completes the work.

## 8. Error handling

Every message below is printed as `[setup_mods] ERROR: <message>`, and the exit code is 1.
Unless stated otherwise, the run stops at the first error.

| Condition | Behaviour / message |
|---|---|
| `minecraft.version` falsy | `minecraft.version is not set in <CONFIG_PATH>` |
| `minecraft.loader.type` is not `neoforge` | `minecraft.loader.type must be 'neoforge'; setup_mods.py supports only NeoForge` |
| Top-level `mods` present | `mods in <CONFIG_PATH> must move under minecraft.modpack (minecraft.modpack.mods)` |
| Top-level `modpack` present | `modpack in <CONFIG_PATH> must move under minecraft (minecraft.modpack)` |
| `minecraft.modpack` not a mapping | `minecraft.modpack in <CONFIG_PATH> must be a mapping` |
| `minecraft.modpack.mods` not a list | `minecraft.modpack.mods in <CONFIG_PATH> must be a list` |
| Entry is not a mapping, or has no id | `minecraft.modpack.mods[<i>] in <CONFIG_PATH> needs an id` |
| Invalid id characters | `minecraft.modpack.mods[<i>] (<id>): the id may contain only letters, digits, '.', '_' and '-'` |
| Duplicate id | `The id <id> is used twice in minecraft.modpack.mods` |
| `client`, `server` or `admin` not a bool | `minecraft.modpack.mods[<i>] (<id>): <field> must be true or false` |
| `admin` without `client` | `minecraft.modpack.mods[<i>] (<id>): admin: true is for client mods; set client: true too` |
| Modrinth mod without a name | `minecraft.modpack.mods[<i>] (<id>) needs a name (a Modrinth project slug or id), or a src section` |
| Same Modrinth name twice | `The Modrinth project <name> is listed twice in mods` |
| Modrinth mod with neither side | `minecraft.modpack.mods[<i>] (<id>) is neither client nor server: set one to true` |
| `src` not a mapping, or no repo | `minecraft.modpack.mods[<i>] (<id>): src needs a repo (a git repository)` |
| `src.tag` or `src.branch` present | `minecraft.modpack.mods[<i>] (<id>): src.<key> is now src.ref; rename it` |
| Bad `src.deps` | `minecraft.modpack.mods[<i>] (<id>): src.deps must be a list of mod ids` |
| Dep is not an id | `<id> depends on <dep>, which is not an id in mods` |
| Dep on itself | `<id> depends on itself` |
| Server not installed (no `run.bat`, or no NeoForge library folder) | `The Minecraft server is not installed in <server>: run create_servers.py first` |
| No `www` folder | `<www> does not exist: run create_servers.py first` |
| Modrinth project returns 404 | `<name> is not a Modrinth project (check modrinth.com/mod/<name>)` |
| Other HTTP or network error, a malformed API response, or a version with no files | Not caught: Python prints a traceback and the exit code is 1. |
| No release version | `<name> has no release for Minecraft <mc> on neoforge` plus ` (<K> beta or alpha versions exist)` when K > 0 |
| Side marked, but Modrinth says unsupported | Logs `WARNING: <name> is marked <side>: true, but Modrinth says it does not run on the <side>` and continues |
| Required dependency missing, or on the wrong side | `Missing required dependencies; add them to mods in config.yaml:` then one problem per line, indented by 2 spaces (see 6.5) |
| Download hash mismatch | Deletes the `.part` file. Message: `<file> does not match the SHA-512 Modrinth lists for it` |
| Dependency cycle | `The mods depend on each other in a cycle: <a> -> ... -> <a>` |
| No git | `git was not found on PATH` |
| No JDK | `No JDK found to build the mods with src: set JAVA_HOME or put java on PATH` |
| Any git or Gradle command fails, except `git clean` | `<what> failed (exit code <n>)`, for example `Building ts_common failed (exit code 1)` |
| `git clean -fdx` fails | Logs `WARNING: could not remove everything in <clone> (is it open in another program?); building anyway` and continues |
| Clone folder exists but is not a git clone | `<clone> exists but is not a git clone; delete it and re-run` |
| No Gradle wrapper | `<id> has no <gradlew.bat or gradlew> in <clone>: only Gradle builds are supported` |
| Zero or several NeoForge jars | `Expected one NeoForge mod jar in <id>'s build/libs folders; found <what>: <list>` (see 6.7.5.6) |
| A built jar's name collides | `<id> builds <file>, a file name another mod already has` |
| Server manifest is not valid JSON | Not caught: traceback |

## 9. Constraints and invariants

- Only NeoForge is supported. `minecraft.loader.type` must be `neoforge`, Modrinth queries always use
  `neoforge`, and built jars must contain `META-INF/neoforge.mods.toml`.
- The NeoForge version in the packs is the version **installed** in `<server>`, never
  `minecraft.loader.version` from the config.
- Versions are never hardcoded. The Minecraft version comes from `config.yaml`, the NeoForge
  version from the installed server, and the mod versions from Modrinth or git.
- Only release versions are taken from Modrinth. Beta and alpha versions are never used.
- Every Modrinth jar is checked against Modrinth's SHA-512 before use.
- The script only builds with Gradle wrappers, and only builds the configured ref. It always runs
  Gradle with `--no-daemon`.
- The admin modpack is **not access-controlled**. It is served from the same public `www`
  folder as the players' pack. The only difference is the folder name.
- The admin pack is always a superset of the players' pack. Every mod with `admin` true is also
  a client mod.
- Source mods are never fetched from Modrinth. In the `.mrpack`, they appear only under
  `overrides/mods/`. Modrinth mods appear only in `files` and are downloaded by the launcher.
- The `.mrpack` marks every file as `client: required, server: unsupported`.
- The script never deletes server jars that it did not install, according to its manifest.
- Mod order everywhere (manifest, `modpack.json` and `.mrpack`) is `config.yaml` order.
- The script does not change `config.yaml`, does not touch the EULA, and stores no secrets. It
  never starts or stops the server. After the mods change, the user must restart the server.
- File names written to `<server>/mods` and the packs are the Modrinth file names or the built
  jar names, without changes.

## 10. Acceptance checks

1. **Empty `minecraft.modpack.mods`.** With an installed server and `www`:
   - The run succeeds and needs neither git nor Java.
   - `build/mvn-repo` exists.
   - The manifest is `{"files": []}`.
   - Both pack folders exist with empty `mods/`.
   - `modpack.json` has `"mods": []`.
   - Both `.mrpack` files contain only `modrinth.index.json`, with `"files": []`.
   - Both packs have the same `version`.
2. **Missing server.** Without `<server>/run.bat`, or without
   `libraries/net/neoforged/neoforge/<v>/`, the run exits 1 with the "not installed" message
   before any network access.
3. **NeoForge version choice.** With library folders `26.3.0.9` and `26.3.0.119`, the version
   used is `26.3.0.119`, compared numerically and not as strings.
4. **Validation messages.** Each config error in section 8 gives exactly its message, for
   example:
   - `admin: true` without `client` fails.
   - `src` with `tag` or `branch` fails.
   - A dep on an unknown id fails.
   - `client: null` fails with `client must be true or false`.
5. **Modrinth version choice.** Given releases, betas and alphas, the chosen version is the
   release with the latest `date_published`, and its primary file is used.
6. **Dependency check.** A client Modrinth mod that requires a project missing from `minecraft.modpack.mods` fails
   with a message that names the dependency by its slug. A required dependency that is only
   `server: true` fails with `... (client) requires <dep>, which is not client: true`.
7. **Download reuse.**
   - Running the script twice downloads nothing the second time: no `Downloading` lines.
   - A corrupted jar in `build/mods` is downloaded again.
   - A tampered download is rejected and leaves no `.part` file.
8. **Build order.**
   - With deps `ts_floatingbase -> ts_common` and `ts_blocks -> ts_common`, listed in the config
     as `ts_common, ts_floatingbase, ts_blocks`, the order is `ts_common, ts_floatingbase, ts_blocks`.
   - If a mod is listed before its dep, the dep is still built first.
   - `a -> b -> a` fails with `... cycle: a -> b -> a`.
9. **Clones.**
   - A first run clones with `--depth 1 --branch <ref>`. Later runs fetch and check out.
   - `version` is `<ref> at <short hash>`, for example `main at 0738b8d`.
   - With a tag and a branch of the same name, the tag's commit is checked out, on both runs.
   - A tag written as `1.0` in YAML is used as the string `1.0`.
10. **`local.properties`.** An existing file `foo=1\nmvn_repo=old\n` becomes
    `foo=1\nmvn_repo=<abs path with forward slashes>\n`. In practice `git clean -fdx` usually
    removes the file first, unless the repository tracks it.
11. **Jar selection.**
    - With `build/libs/x-1.0.jar` and `x-1.0-sources.jar`, the first is chosen.
    - In a multi-loader project with `common/build/libs/c.jar` (no NeoForge toml) and
      `neoforge/build/libs/n.jar` (with the toml), `n.jar` is chosen.
    - Two NeoForge jars fail with `found NeoForge mod jars: ...`.
12. **Server mods.**
    - After removing a server mod from the config, its jar is deleted from `<server>/mods`.
    - A jar that the user added by hand stays.
    - A newer version replaces the old file, and the manifest lists the current names in config
      order.
13. **Modpacks.** With the sample config (`advanced-xray` has `client` and `admin`):
    - `26.3/` holds journeymap, ts_common, ts_floatingbase and ts_blocks. Its name is
      `Green Hill-26.3` and its file is `Green-Hill-26.3.mrpack`.
    - `26.3-admin/` holds those mods plus advanced-xray. Its name is `Green Hill-26.3 (admin)` and
      its file is `Green-Hill-26.3-admin.mrpack`.
    - worldedit (server only) is in neither pack.
    - Each `.mrpack` lists journeymap in `files`, and the source mods under `overrides/mods/`.
    - The two packs have different `version` ids.
14. **Pack version id.** The id equals
    `sha256(json.dumps([neoforge] + sorted(sha512s)).encode()).hexdigest()[:12]`. It is
    unchanged across re-runs with the same jars. It changes when any jar or the NeoForge version
    changes.
15. **Mod documentation.** With the sample config, `www/doc/mods.html` has six sections. WorldEdit
    and JourneyMap link to modrinth.com; ts_common, ts_blocks and ts_floatingbase to pages made from
    their user manuals; advanced-xray to a page made from its README. The contents links in
    `mods/ts_blocks.html` jump to its headings, and the logo in `mods/advanced-xray.html` shows.
16. **Bot plugins.** With the sample config, `www/bot` has the folders ts_common, ts_floatingbase and
    ts_blocks, each with the files of the mod's `bot` folder, a `resources` folder and
    `files.json`, whose checksums are right. mc-ts-bot loads the
    three copies, with the same names and recipes as from the repositories. A file added to `www/bot`
    by hand is gone after the next run.
17. **Exit codes.** The exit code is 0 on success. On any `BuildError` it is 1, with a single
    `ERROR:` line and no traceback.
