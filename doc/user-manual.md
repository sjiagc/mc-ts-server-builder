# mc-server-builder user manual

This manual is for the person who sets up and runs the server. It covers:
- the one-time setup;
- building everything;
- starting and stopping the servers;
- managing mods;
- what to tell players.

How the scripts work inside is described in [spec/00-overview.md](spec/00-overview.md).

## 1. What you get

After a build, this machine can run the following. All are reachable at this machine's IP on the
LAN:

| Service | Port | What it is |
|---|---|---|
| Minecraft server (NeoForge) | 20065 | the game |
| Auth server (Drasl, behind nginx) | 20085 (HTTPS) | player accounts and logins, and its web page for registering and managing accounts |
| Web server (nginx) | 20095 (HTTPS) | downloads: the launcher in `/client/`, the modpacks in `/modpack/` |

Players log in with accounts on your Drasl server, not with Microsoft accounts. They play with
the launcher and the modpack that your web server offers.

The ports are set in `src/config.yaml`; the ones above are the defaults.

### 1.1 Folders

The install folders are set under `installation` in `src/config.yaml`. This manual names them:

| Name | Setting | Default | Holds |
|---|---|---|---|
| `<authServer>` | `installation.authServer` | `server\auth-server` | `drasl\`, `nginx\`, `www\`, `start-auth-server.ps1`, `stop-auth-server.ps1` |
| `<servers>` | the folder that holds `<authServer>` | `server` | `start-servers.ps1`, `stop-servers.ps1`, `create-shortcuts.ps1` and the shortcuts it makes, `server-config.yaml`, `lastIp` |
| `<mc>` | `installation.server` | `server\mc` | the Minecraft server |

Relative paths are relative to the repository. `{minecraft.version}` in a path is replaced by the
Minecraft version set in the same file, for example `..\test\{minecraft.version}\server`. With it,
changing the version installs a new server in a new folder, with a new world: copy your world there
yourself, and set `mcServer.path` in `server-config.yaml` to the new folder, because a build keeps
the old value.

If you changed these settings, use your folders
wherever this manual shows `<authServer>`, `<servers>` or `<mc>`.

## 2. Requirements

On the server machine:

| Need | Used for |
|---|---|
| Windows with PowerShell 5.1 | running everything |
| [uv](https://docs.astral.sh/uv/) on PATH | the build scripts; it installs the right Python version itself |
| A JDK, Java 25 or newer (`JAVA_HOME` set, `java` on PATH) | the Minecraft server, and building mods and the launcher |
| git | cloning Drasl, the launcher and source mods |
| go, npm, node, gcc on PATH | building Drasl |
| openssl 1.1.1 or newer on PATH (Windows doesn't include it; e.g. `winget install ShiningLight.OpenSSL.Light`) | issuing the HTTPS certificate when the IP changes (`start-auth-server.ps1`); needed on the machine that runs the servers, not to build |
| Your own CA: a root CA and an intermediate CA (ICA) that can sign certificates for your LAN IPs | the HTTPS certificate for the auth and web servers |
| A fixed subnet, e.g. `192.168.1.0/24` | finding this machine's IP at start-up |

## 3. One-time setup

### 3.1 Python and its packages

In the repository folder, run:

```powershell
uv sync
```

This creates the folder `.venv` with Python and the packages the build scripts need.

### 3.2 Accept the Minecraft EULA

Read the EULA at https://aka.ms/MinecraftEULA. If you accept it, set this in `src/config.yaml`:

```yaml
minecraft:
  eula: true
```

The scripts never accept it for you.

### 3.3 The ICA, for the HTTPS certificate

Each time the server's IP changes, `start-auth-server.ps1` issues a new server certificate, signed
by your ICA. For that it needs three files:
- the ICA's private key (PEM);
- the ICA's certificate (PEM);
- a file holding the key's password, encrypted with Windows DPAPI.

On every start it also publishes your root CA's certificate and the ICA's certificate for players,
as `https://<IP>:20095/cert/root-ca.crt` and `ica.crt`. It exports only the certificates, never a
key.

1. **Create the password file.** Run this as the Windows user that will run the start scripts;
   only that user can decrypt the file:

   ```powershell
   Read-Host -AsSecureString "ICA key password" | ConvertFrom-SecureString | Set-Content -Encoding ascii D:\ca\...\ica.pass.dpapi
   ```

2. **Run the build once** (section 4). It creates `<servers>\server-config.yaml`.
3. **Set the four paths** in `<servers>\server-config.yaml`:

   ```yaml
   certs:
     rca:
       cert: 'D:\ca\...\root-ca.crt'
     ica:
       key: 'D:\ca\...\ica.key'
       keyPasswordDpapiFile: 'D:\ca\...\ica.pass.dpapi'
       cert: 'D:\ca\...\ica.crt'
   ```

   `rca.cert` is your root CA's certificate (PEM or DER), not its key. If it isn't set, the start
   script warns and players can't download it. If your file still has the older top-level `ica:`
   section, the next build moves it under `certs`, keeping its values; then add `rca.cert`.

   Use single quotes for Windows paths. A relative path is relative to `<authServer>`.
   This file is git-ignored, and no script changes these values, so keep the key and password
   file outside the repository.

The server certificate holds only the IP, not a host name. If your ICA has Name Constraints, they
must allow your subnet's IPs.

### 3.4 Make Java trust your CA

The Minecraft server checks logins against `https://<IP>:20085`, so the server's Java must trust
your root CA. Import it into the JDK's trust store, in a PowerShell window run as administrator:

```powershell
keytool -importcert -cacerts -alias mc-server-root-ca -file D:\ca\...\root-ca.crt
```

The default trust store password is `changeit`. Players need the same: see section 9.

### 3.5 Firewall

Allow incoming TCP on 20065, 20085 and 20095. Windows usually asks the first time `java.exe` and
`nginx.exe` start.

Don't open the RCON port (20075) to the network. It is meant for `stop-servers.ps1` on this
machine.

### 3.6 Check the settings

In `src/config.yaml`, check at least:
- **`minecraft.server.properties`:** the world name, `motd`, `max-players`, `server-port`, and
  the RCON settings. Change `rcon.password` from its example value.
- **`webServer`:** the ports, and the certificate validity in years.
- **`auth_server.config.DefaultAdmins`:** the user names that are Drasl admins.
- **`minecraft.modpack`:** the modpack's `name` and its `mods`; see section 7.

In `<servers>\server-config.yaml`, after the first build, check:
- **`subnet`:** the network to find this machine's IP in.
- **`mcServer.path`:** the Minecraft server's folder, relative to `<servers>`. It defaults to
  `<mc>` (`mc` with the default folders). The start and stop scripts find the server through it.
  The build writes it only when it is missing, so you can point it at another folder; a later
  build doesn't change it back.
- **`authServer.path`:** the auth server's folder, relative to `<servers>`. It defaults to
  `./auth-server` (the name of `<authServer>`). The start and stop scripts find the auth server
  through it. Like `mcServer.path`, the build writes it only when it is missing.

## 4. Building

Run only these three scripts. The other scripts in `src/` are steps of `create_servers.py`; don't
run them yourself.

| Script | Does | Needs first |
|---|---|---|
| `src/create_servers.py` | builds the servers: the Minecraft server, Drasl, nginx, the mods, and the start and stop scripts (not the launcher) | nothing: run it first, and again after most changes to `src/config.yaml` |
| `src/setup_mods.py` | gets the mods, installs the server mods, builds the modpacks | one run of `create_servers.py`: it needs the Minecraft server and the web folder |
| `src/create_mc_client.py` | builds the launcher and puts it on the web server | one run of `create_servers.py`: it stops if that hasn't run |

Run each one with `uv run <script>` in the repository folder. From another folder, use
`uv run --project <repository> <repository>\src\<script name>`. For example:

```powershell
uv run src/create_servers.py
```

- **How long it takes:** the first build takes a while, because it downloads and compiles a lot.
  Later runs are faster: Drasl, the launcher and the mods built from source are built again only
  when their source has a new commit (or a mod they are built against was rebuilt). Each run
  checks this with the git repository, without downloading anything, and logs
  `no change in the source, skipping the build`.
- **To force a rebuild,** delete the build's state file in `build\`: `drasl.build.json`,
  `mc-ts-client.build.json`, or `mods-src\<id>.build.json` for a mod.
- **Safe to re-run:** every run keeps your world, Drasl's accounts and your `server-config.yaml`.
- **`create_servers.py` includes `setup_mods.py`:** run `setup_mods.py` on its own only to update
  just the mods.
- **The launcher is separate:** `create_servers.py` doesn't build it. Run `create_mc_client.py`
  after the first `create_servers.py`, and again only when you want a new launcher build.

**Which to run after changing `src/config.yaml`:**

| Changed | Run |
|---|---|
| `minecraft.modpack` | `setup_mods.py` |
| `minecraft.client` | `create_mc_client.py` |
| anything else | `create_servers.py` |

The start and stop scripts get their settings written in when `create_servers.py` generates
them, and don't read `config.yaml`.

## 5. Starting and stopping

**Shortcuts:** to get two Windows shortcuts for the commands below, run

```powershell
powershell -ExecutionPolicy Bypass -File <servers>\create-shortcuts.ps1
```

It creates **start-servers.lnk** and **stop-servers.lnk** in `<servers>`; double-click them, or pin
them to the Start menu or taskbar. If a script fails, its window stays open until you press a key,
so you can read the error. The shortcuts contain the folder's full path: after moving `<servers>`
(for example to another machine), run `create-shortcuts.ps1` there again. It doesn't need Python.

**Start everything.** This starts the auth server, then the Minecraft server:

```powershell
powershell -ExecutionPolicy Bypass -File <servers>\start-servers.ps1
```

1. **IP:** it finds this machine's IP in `subnet`.
2. **If the IP changed since the last start:** it sets the new IP in `server.properties` and in
   Drasl's settings, issues a new certificate, and restarts nginx on the new IP.
3. **Auth server:** it starts Drasl and nginx, and checks that both HTTPS ports answer.
4. **Minecraft server:** it starts in this window. Type server commands there.

**Stop everything.** This stops the Minecraft server, saving the world, then the auth server.
Run it from another window:

```powershell
powershell -ExecutionPolicy Bypass -File <servers>\stop-servers.ps1
```

It stops only the Minecraft server running from `mcServer.path`. Other Minecraft servers on this
machine keep running. If RCON is off or doesn't answer, it stops the server forcefully, which
loses changes since the last autosave.

You can also start or stop only the auth server, with
`<authServer>\start-auth-server.ps1 -ServerConfig <servers>\server-config.yaml [IP]` and
`<authServer>\stop-auth-server.ps1`. The start script needs `-ServerConfig`: it doesn't know where
`server-config.yaml` is, and `start-servers.ps1` passes it for you.

## 6. Accounts

Registering on Drasl needs an invite.

### 6.1 The first admin account

1. **Start the servers** (section 5). While Drasl has no accounts at all, it writes an invite
   link to its error log, `<authServer>\drasl\logs\drasl.err.log` (not `drasl.out.log`), in a
   line like `No users found! Here's an invite URL: https://<IP>:20085/web/registration?invite=...`.
   Each start overwrites this log, and a new start writes a new link while there are still no
   accounts.
2. **Open the whole link,** `?invite=...` included, and register with a user name from
   `DefaultAdmins` (e.g. `mcgm`). That account is an admin. Without the invite part, the
   registration page refuses you.

### 6.2 Player accounts

1. **Create an invite:** log in as an admin at `https://<IP>:20085`, and create an invite on the
   admin page.
2. **Send it:** give the invite link to the player.

## 7. Managing mods

Mods are listed under `minecraft.modpack.mods` in `src/config.yaml`. `minecraft.modpack.name` is the modpack's name;
without it, the server's `motd` is used. The launcher shows it with the Minecraft version, for
example `TS-ModPack-26.3` (the admin pack adds " (admin)").

### 7.1 Each entry

| Field | Meaning |
|---|---|
| `id` | a unique name; other mods' `deps` use it |
| `name` | for a Modrinth mod, its project slug, as in `modrinth.com/mod/<slug>`. For a mod built from source, a display name |
| `client` | `true`: in the players' modpack (default `false`) |
| `server` | `true`: installed on the server (default `false`) |
| `admin` | `true`: only in the admins' modpack (default `false`; needs `client: true`) |
| `src` | build it from source instead of downloading it from Modrinth: `repo`, `ref` (a branch or tag, default `main`; a tag wins over a branch of the same name), `deps` |

### 7.2 Examples

```yaml
minecraft:
  modpack:
    name: TS-ModPack
    mods:
      - id: journeymap            # from Modrinth: latest release for this Minecraft version
        name: journeymap
        client: true
        server: true
      - id: ts_common             # built from source, at the main branch
        name: TS Common
        client: true
        server: true
        src:
          repo: https://github.com/sjiagc/mc-ts-common.git
      - id: ts_blocks             # built after ts_common, against it
        client: true
        server: true
        src:
          repo: https://github.com/sjiagc/mc-ts-blocks.git
          deps: [ts_common]
      - id: advanced-xray         # admins only
        client: true
        admin: true
        src:
          repo: https://github.com/sjiagc/mc-ts-xray.git
          ref: ts/release
```

### 7.3 Applying changes

After changing the list, run:

```powershell
uv run src/setup_mods.py
```

Then restart the Minecraft server, and tell players to update their modpack.

### 7.4 Things to know

- **Modrinth mods:** `setup_mods.py` takes the newest *release* for your Minecraft version and
  NeoForge. A jar already in `build\mods` is downloaded again only when a new release comes out
  (or the file is damaged). If a mod needs another mod that isn't in the list, it stops and tells
  you which one to add.
- **Source mods** are built with Gradle, but only when their branch or tag has a new commit, or a
  source mod they build against was rebuilt. They must use a Gradle wrapper, and read
  `mvn_repo` from `local.properties` so they can publish to, and build against, `build/mvn-repo`.
- **Two modpacks:**
  - `/modpack/<version>/` is the players' pack, without admin mods.
  - `/modpack/<version>-admin/` has every client mod, admin ones included.

  **Anyone who can reach the web server can download either one.** Don't treat the admin pack as
  secret.
- **Mod manuals:** `setup_mods.py` also writes `https://<IP>:20095/doc/mods.html`, which the
  players' guide links to. It has a section for each mod: a Modrinth mod links to its Modrinth page,
  and a mod built from source to a page made from its `doc/user-manual/user-manual.md`, or its
  `README.md` if it has no manual. Don't edit `www\doc\mods.html` or `www\doc\mods\`: every run replaces them.
- **Bot plugins:** if a mod built from source has a `bot` folder, its plugin for mc-ts-bot,
  `setup_mods.py` copies it to `https://<IP>:20095/bot/<mod id>/`, with the mod's names and recipes, so
  the copy works without the mod's repository. That URL can go in `mods` in the configuration of
  mc-ts-bot, which then downloads the plugin. Don't put your own files in
  `www\bot`: every run replaces the folder. Anyone who can reach the web server can read it.
- **Hand-added jars:** jars you put into `<mc>\mods` yourself are left alone. The script only
  replaces or removes jars it installed.

## 8. Updating

| To update | Do |
|---|---|
| Minecraft or NeoForge | change `minecraft.version` (or `minecraft.loader.version`) in `src/config.yaml`, run `create_servers.py` (the NeoForge installer is kept in `build`, so a version is downloaded only once) |
| Drasl | leave `auth_server.version: null` for the newest release (or set a tag), run `create_servers.py` |
| nginx | run `create_servers.py` (it takes the newest stable version), then `start-auth-server.ps1 -ServerConfig <servers>\server-config.yaml <IP>` once, because an nginx update resets its listen IP |
| Mods | run `setup_mods.py` (Modrinth mods move to their newest release; source mods are rebuilt when their branch or tag has a new commit) |
| The launcher | run `create_mc_client.py` (rebuilds when `minecraft.client.branch` has a new commit; otherwise it only reinstalls the files) |

Stop the servers before updating the Minecraft server, Drasl or nginx.

## 9. For players

Send your players to `https://<IP>:20095/intro.html`. Every start of the servers writes that page
from `src/intro.template.html`, with the current IP's URLs, the launcher files and the modpacks
filled in, so it is always up to date. It walks them through the steps below in detail. Their
browser warns until they have installed the certificates in step 1; that is expected.

To change the page, edit `src/intro.template.html` and run `create_servers.py`; the next start
uses it.

1. **Trust the CA.** Download `root-ca.crt` and `ica.crt` from `https://<IP>:20095/cert/`, and
   import them into:
   - **Windows or macOS**, for the browser and the account pages;
   - the **Java** the launcher and the game use, for logging in:
     `keytool -importcert -cacerts -alias mc-server-root-ca -file root-ca.crt` (and the same for
     `ica.crt` with another alias)
2. **Register.** Open the invite link you sent them in a browser and create an account. Accounts
   are created on Drasl's site, not in the launcher. The launcher's *Register* link under the auth
   server opens the registration page without the invite, so registering there fails.
3. **Get the launcher** from `https://<IP>:20095/client/`:
   - Windows: `HMCL-<version>.exe`;
   - Linux or macOS: `.sh` or `.jar`.

   It needs Java. Windows may warn that the `.exe` is unsigned: click *More info* → *Run anyway*.
4. **Add the account.** In the launcher's *Account List*, click *New Auth Server* at the bottom
   left, enter `https://<IP>:20085/authlib-injector`, then *Next >* and *Finish*. Then click that
   server (*Drasl*) under *Add Account* and log in with the Drasl user name and password. Not
   *Offline*: the server refuses offline accounts.
5. **Install the modpack.** In the launcher, open *All Instances* and select the game directory
   **Current** on the left, then *Install Modpack* → *Download from URL* with
   `https://<IP>:20095/modpack/<version>/<name>-<version>.mrpack`. Admins use the one in
   `<version>-admin/` instead.

   Give the launcher the `.mrpack` file's own URL, not the folder's (`.../modpack/<version>/`).
   The folder URL returns a web page listing the files, and the launcher fails with "Failed to
   identify this modpack". In a browser, open the folder, right-click the `.mrpack` file and copy
   its link. To install a downloaded file instead, note that the launcher's file picker shows only
   `*.zip` files: change the file-type filter or type the file name.
6. **Play.** Connect to `<IP>:20065`.

The launcher calls itself "unofficial". That's expected: it is a custom build.

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| A build step stops with `ERROR: ...` | The message says what to fix. For example: a tool is not on PATH; a mod needs another mod; `create_servers.py` hasn't run yet |
| `... is not set in server-config.yaml; set the certs paths there` | Set the `certs` paths (section 3.3) |
| `mcServer.path is not set in ...`, or `... does not exist; check mcServer.path in ...` | Set `mcServer.path` in `server-config.yaml` to the Minecraft server's folder (section 3.6), or delete the line and run `create_servers.py` to get the default back |
| `authServer.path is not set in ...`, or `... does not exist; check authServer.path in ...` | Set `authServer.path` in `server-config.yaml` to the auth server's folder (section 3.6), or delete the line and run `create_servers.py` to get the default back |
| `Could not decrypt ... with DPAPI` | Create the password file again, as the user who runs the start script |
| `openssl verify failed ... permitted subtree violation` | The ICA's Name Constraints don't allow this IP: check `subnet` and the ICA |
| The start script says a port doesn't answer | Look in `<authServer>\nginx\logs\error.log` and `<authServer>\drasl\logs\`. Check that nothing else uses 20085 or 20095 |
| The start script warns `certs.rca.cert is not set` or `is not a readable certificate` | Set `certs.rca.cert` (and `certs.ica.cert`) in `server-config.yaml` to the certificate files, not the keys (section 3.3) |
| The launcher says "Failed to identify this modpack" | It was given the folder URL `.../modpack/<version>/`. Give it the `.mrpack` file's URL (section 9, step 5) |
| nginx listens on 127.0.0.1, so players can't reach 20085 or 20095 | Run `<authServer>\start-auth-server.ps1 -ServerConfig <servers>\server-config.yaml <IP>` once |
| The IP changed but nothing was updated | Delete `<servers>\lastIp`, and start again |
| Players can't log in to the game | Their Java, or the server's, doesn't trust the CA (section 3.4 and section 9), or the server was started without `start-servers.ps1`, which sets up authlib-injector |
| `WARNING: could not remove everything in build\mods-src\...` | Another program has that folder open (an editor, Explorer). Close it; the build went on anyway |
| A source mod fails to build | Read the Gradle output above the error. Often a mod's `deps` changed name or version: fix it in the mod's repository |

### 10.1 Logs

- **Minecraft:** `<mc>\logs\latest.log` (the folder in `mcServer.path`)
- **Drasl:** `<authServer>\drasl\logs\drasl.out.log` (requests) and `drasl.err.log` (start-up
  messages, including the first invite link)
- **nginx:** `<authServer>\nginx\logs\`
