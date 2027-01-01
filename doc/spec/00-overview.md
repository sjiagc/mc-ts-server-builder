# mc-server-builder: functional specification, overview

This is the first chapter of the functional specification of the scripts in `src/`. It describes
what the system is, how the parts fit together, and why the design is the way it is. The other
chapters specify each part in enough detail to write it from. For the commands to run, see
`AGENTS.md`.

## 1. Chapters

| Chapter | Covers |
|---|---|
| [00-overview.md](00-overview.md) | this chapter: purpose, principles, architecture, design decisions |
| [common.md](common.md) | runtime, `installation.py`, the conventions every script follows, the `config.yaml` and `server-config.yaml` schemas, who writes which file |
| [create_servers.md](create_servers.md) | `create_servers.py`, and the `start-servers.ps1` and `stop-servers.ps1` it generates |
| [create_mc_server.md](create_mc_server.md) | `create_mc_server.py` |
| [create_auth_server.md](create_auth_server.md) | `create_auth_server.py` |
| [create_web_server.md](create_web_server.md) | `create_web_server.py`, and the `nginx.conf`, `start-auth-server.ps1` and `stop-auth-server.ps1` it generates |
| [setup_mods.md](setup_mods.md) | `setup_mods.py` |
| [create_mc_client.md](create_mc_client.md) | `create_mc_client.py` |

This chapter gives the reasons for the design. The rules are in the other chapters: when they
disagree with this one, they are right. When a script changes, update its chapter in the same
commit.

## 2. Purpose

mc-server-builder builds a self-hosted Minecraft setup on one Windows machine. It has five parts:

- a **NeoForge Minecraft server**;
- a **Drasl auth server**, a Yggdrasil-compatible login server, so players log in to accounts on
  this server and not to Mojang;
- **nginx**, which puts TLS in front of Drasl and serves a small download site (modpacks, launcher);
- the **mods**, downloaded from Modrinth or built from source, for the server and for the clients;
- a **client launcher**, a fork of HMCL, for players.

The Python scripts in `src/` build and configure all of this. They also generate the PowerShell
scripts that start and stop the servers.

## 3. Principles

- **One configuration file.** `src/config.yaml` is the single source of truth for versions,
  ports, install folders and mods. No script hardcodes a version.
- **Machine-specific settings and secrets stay outside git.** `server-config.yaml` (next to the
  auth server folder, by default `server/server-config.yaml`) is git-ignored. It holds:
  - the subnet;
  - the Minecraft server's folder (`mcServer.path`) and the auth server's (`authServer.path`);
  - the paths to the intermediate CA (ICA) key, its DPAPI-encrypted password file, and its
    certificate.

  The ICA paths are never in `config.yaml` or written into a script.
- **Safe to re-run.** Every script can run again on an existing setup. It skips work that is
  done, updates what changed, and keeps user data: the world, Drasl's database, and an existing
  `server-config.yaml`.
- **Build time vs. run time.** The Python scripts run at build time. They write PowerShell
  scripts with the settings they need already written in, so at run time nothing reads
  `config.yaml` and nothing needs Python. After changing `config.yaml`, re-run the build. The
  machine-specific settings, the Minecraft server's folder among them, are read at run time from
  `server-config.yaml` instead.
- **Callable from any folder.** Scripts never depend on the current directory:
  - The Python scripts resolve relative paths against the repository root.
  - The generated PowerShell scripts resolve them against their own folder.
- **The user decides what is accepted.** The Minecraft EULA is accepted only through
  `minecraft.eula: true`. Downloads come from official sources, and are checked against
  checksums when the source publishes them.

How these principles turn into rules is in [common.md](common.md).

## 4. Architecture

### 4.1 Build

```mermaid
flowchart LR
    CS[create_servers.py] --> MC[create_mc_server.py]
    CS --> AS[create_auth_server.py]
    CS --> WS[create_web_server.py]
    CS --> SM[setup_mods.py]
    CS --> SS[start-servers.ps1<br/>stop-servers.ps1]
    WS --> SAS[start-auth-server.ps1<br/>stop-auth-server.ps1]
    CS -. run first .-> CL[create_mc_client.py]
```

`create_servers.py` runs the four build scripts in this order. `setup_mods.py` comes last because
it needs the server and the `www` folder. It then writes the top-level start and stop scripts.

`create_mc_client.py` is not one of its steps: the launcher build is slow and changes rarely, so
it runs on its own, after `create_servers.py`. It stops at once if `<authServer>/www` or
`start-servers.ps1` (next to `<authServer>`) is missing.

| Script | Builds |
|---|---|
| `create_mc_server.py` | the NeoForge server in `<server>`: install, EULA, `server.properties`, `authlib-injector.jar` |
| `create_auth_server.py` | Drasl from source, installed in `<authServer>/drasl`, with its `config.toml` keys |
| `create_web_server.py` | nginx in `<authServer>/nginx`: two TLS 1.3 servers, one for Drasl and one for `www`; the auth-server start and stop scripts; the `certs` section of `server-config.yaml` |
| `setup_mods.py` | the mods (from Modrinth, or built from source): installed in `<server>/mods`, and the players' and admins' modpacks in `<authServer>/www/modpack`; the mods' manuals in `<authServer>/www/doc` and their bot plugins in `<authServer>/www/bot` |
| `create_mc_client.py` | the HMCL launcher (`.jar`, `.exe`, `.sh`) in `<client>` and `<authServer>/www/client` |

### 4.2 Folders

| Folder | Default | Holds |
|---|---|---|
| `installation.server` | `server/mc` | the Minecraft server |
| `installation.authServer` | `server/auth-server` | `drasl/`, `nginx/`, `www/`, the auth-server scripts |
| `installation.client` | `client` | the client launcher |
| `build/` | fixed | downloads and source clones, `mvn-repo/` |
| `<authServer>`'s parent folder | `server/` | the top-level start and stop scripts, `server-config.yaml`, `lastIp` |

The top-level scripts sit next to the auth server folder, so they move with
`installation.authServer`. They find the Minecraft server through `mcServer.path` and the auth
server through `authServer.path` in `server-config.yaml`, which `create_servers.py` sets (to
`installation.server`, and to `./<auth server folder name>`) only when they have no value yet.

The full list of who writes which file is in [common.md](common.md) §6.

### 4.3 Run time

```mermaid
sequenceDiagram
    participant SS as start-servers.ps1
    participant SAS as start-auth-server.ps1
    participant D as Drasl (127.0.0.1:25585)
    participant N as nginx (IP:20085, IP:20095)
    participant MC as Minecraft server
    SS->>SS: find this machine's IP in the subnet; compare with lastIp
    SS->>SS: if changed, set server-ip; set Drasl BaseURL/Domain to https://IP:20085
    SS->>SAS: IP (only if it changed)
    SAS->>SAS: with an IP, issue the server certificate from the ICA, set nginx listen IP
    SAS->>D: start
    SAS->>N: start (restart with a new IP)
    SAS->>N: check both ports over TLS 1.3
    SS->>SS: save lastIp; write the -javaagent block into user_jvm_args.txt
    SS->>MC: run.bat (authlib-injector -> https://IP:20085/authlib-injector)
```

A player's login goes like this:
1. The launcher, via authlib-injector, sends it to `https://<IP>:20085`.
2. nginx ends TLS there, and passes the request on to Drasl at `127.0.0.1:25585`.
3. The Minecraft server, which has authlib-injector as a Java agent, checks the player against
   the same address.

Stopping goes in the reverse order:
1. `stop-servers.ps1` stops the Minecraft server over RCON, so the world is saved.
2. `stop-auth-server.ps1` stops nginx, then Drasl.

## 5. Design decisions

| Decision | Reason |
|---|---|
| Drasl gets its own port (20085) behind nginx, not a path such as `/auth` | Some Drasl routes ignore its base path, so Drasl doesn't work under a sub-path |
| Drasl listens only on `127.0.0.1`; nginx is its public front | Only TLS 1.3 traffic reaches it from the network |
| Drasl's `BaseURL` and `Domain` are the public `https://IP:20085`, set by `start-servers.ps1` | Drasl redirects to `BaseURL`, and authlib-injector follows the redirects; a `localhost` URL breaks logins from other machines |
| The server certificate's only SAN is the listen IP, and its CN is a fixed name | The ICA has Name Constraints (`IP:192.168.1.0/24`, `DNS:invalid`): a DNS name, or an IP outside the subnet, fails verification |
| A new certificate is issued only when the IP changes (`lastIp`) | Issuing needs the ICA key; without a new IP, the existing certificate stays valid |
| The ICA key's password is stored DPAPI-encrypted, and its paths only in `server-config.yaml` | No secret or private path is in git or in a generated script |
| Java must already trust the ICA (e.g. in the JDK's `cacerts`) | The scripts don't manage a truststore |
| The top-level scripts find the Minecraft server through `mcServer.path` and the auth server through `authServer.path` in `server-config.yaml`, which a re-run keeps | The server folder is a machine-specific setting: it can be pointed elsewhere by hand without regenerating the scripts, and a build does not overwrite it |
| The `-javaagent` line goes into `user_jvm_args.txt`, between marker lines | `run.bat` passes its own arguments after the main class, where the JVM doesn't read them |
| Drasl is started through `cmd /c` | With `Start-Process -RedirectStandardOutput`, Drasl would inherit PowerShell's output handles |
| Mods built from source publish to a shared local Maven repository, `build/mvn-repo` | This is how a mod's `deps` reach it: each mod publishes there, and the mods that depend on it resolve it from there, in build order |
| Source mods go into the `.mrpack`'s `overrides/mods` | They aren't on Modrinth, so a launcher can't download them |
| Players and admins get separate modpacks; the admin one has every client mod | Admins import one complete pack; admin-only mods (e.g. X-ray) stay out of the players' pack |
| The launcher is built as a release (stable channel, `X.Y.Z` from the upstream tag) but unsigned | It is versioned like HMCL's own releases. Unsigned, it calls itself unofficial and can't update itself, so it never offers to replace itself with the official HMCL |
| `server/mods` and the launcher folders keep a list of the files the scripts installed | A re-run can remove what it installed earlier without touching files added by hand |

## 6. Known limitations

- Only NeoForge is supported as a loader.
- Mods built from source are rebuilt on every run, which makes `setup_mods.py` and
  `create_servers.py` slower.
- Source mods must use a Gradle wrapper, and must read `mvn_repo` from `local.properties`
  themselves.
- `git clean` can't remove a folder that another program has open, such as an editor or
  Explorer window on a clone. `setup_mods.py` warns and builds anyway.
- Nothing restricts who can download from the web server, including the admin modpack.
- The chapters list each script's own known gaps (missing checksums, unhandled errors, edge
  cases) in their error and re-run sections.
