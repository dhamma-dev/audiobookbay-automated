# Installing on YunoHost

This repository ships a native YunoHost package (packaging format 2) at its
root, so it can be installed directly from the repository URL. The app runs
under its own systemd service with a Python virtualenv and is fronted by nginx
and YunoHost's SSO — no Docker involved.

## Install

YunoHost only accepts app-repository URLs whose **repository name ends in
`_ynh`** (it validates the URL against a `…/repo_ynh` pattern), which is why
this fork is named `sktorrent-automated_ynh`.

```bash
# From the repository URL (repository must be named ..._ynh)
yunohost app install https://github.com/vinglyy/sktorrent-automated_ynh

# From a specific branch (e.g. before it lands on main)
yunohost app install https://github.com/vinglyy/sktorrent-automated_ynh/tree/dev

# Or from a local clone: the CLI accepts a folder path and skips the
# "_ynh" URL check. Upgrades must then pass the folder again with --file.
git clone https://github.com/vinglyy/sktorrent-automated_ynh /tmp/skt_ynh
yunohost app install /tmp/skt_ynh
```

If the install form says *"YunoHost app repository URLs are expected to look
like https://domain.tld/path/to/repo_ynh"*, that is exactly this naming rule —
it is not a problem with the package.

The install form asks for the domain/path, who may access the app, one shared
**Sktorrent.eu account** (username + password), and the download-client
settings. Both the account and the client are required: Sktorrent.eu is
semi-private and returns no search results to anonymous requests, so the package
validates the answers and stops with a clear message if something is missing.
Use a dedicated tracker account rather than your personal one if possible.

- **qBittorrent / Transmission:** host, WebUI/RPC port, username, password.
- **Deluge:** full Deluge Web UI URL (`http://host:8112`) and password.
- **Put.io:** either an OAuth client ID + secret (then log in from the app) or
  a static access token.

All other feature keys (Gemini, Audiobookshelf, Hardcover) can be set later on
the in-app **Settings** page. `LOG_ADMIN_USERS` is set at install time.

### If qBittorrent is the YunoHost `qbittorrent` app

That package generates a random 24-character WebUI password at install and
stores it as an app setting (the WebUI username is `admin`, unless changed
later in qBittorrent's own settings). Since both apps run on the same host, use
qBittorrent's internal port directly — no need to go through nginx/SSO:

```bash
sudo yunohost app setting qbittorrent password   # WebUI password
sudo yunohost app setting qbittorrent port       # internal WebUI port
```

Enter `127.0.0.1` as the host and that port as the port. The app talks to
qBittorrent's local API; the public `/qbittorrent/` URL is SSO-protected and
not what the app should use. If you change the password in qBittorrent's WebUI,
update `DL_PASSWORD` in this app's env file as well (YunoHost's `password`
setting then goes stale).

## Where things live

| What | Where |
| --- | --- |
| App source + virtualenv | `/var/www/sktorrent-automated/` |
| SQLite log, persisted Flask secret, env file | `/home/yunohost.app/sktorrent-automated/` |
| systemd unit | `/etc/systemd/system/sktorrent-automated.service` |
| nginx config | `/etc/nginx/conf.d/<domain>.d/sktorrent-automated.conf` |

Deployment settings live in `/home/yunohost.app/sktorrent-automated/env`,
which systemd reads as the `EnvironmentFile` (it is read as root before the
service drops privileges). Edit it and restart the service:

```bash
sudo nano /home/yunohost.app/sktorrent-automated/env
sudo systemctl restart sktorrent-automated
```

`COOKIE_SECURE` is set automatically when the domain has a certificate. If you
add HTTPS after installing, set it to `true` in the env file and restart.

## Tor

The package installs Debian's `tor` package, but **Tor routing is off by
default**: rotating exit IPs while logged into a personal Sktorrent.eu account
can trigger the tracker's account protections. When a user opts in and the
system Tor is already listening on `127.0.0.1:9050`, the app reuses it; in that
case the in-app "renew circuit" button is unavailable (the app does not control
that Tor instance). If nothing is listening, the app spawns and manages its own
Tor process instead.

The SKT account is stored in `/home/yunohost.app/sktorrent-automated/env`
(mode `600`). If you prefer pasting `uid`/`pass` session cookies instead of
username/password, set `SKT_UID` and `SKT_PASS` there and leave the login fields
blank. Searches stay within the `Mluvené slovo` category (`SKT_CATEGORY=24`)
unless you change that variable.

## Upgrades, backups, removal

```bash
# Git installs: the app is not in the YunoHost catalog, so the repo URL must be
# passed explicitly (a bare `yunohost app upgrade` stops with "url required").
yunohost app upgrade sktorrent-automated \
    --url https://github.com/vinglyy/sktorrent-automated_ynh

# Local-folder installs
yunohost app upgrade sktorrent-automated --file /tmp/skt_ynh

yunohost backup create --apps sktorrent-automated
yunohost app remove sktorrent-automated          # keep data
yunohost app remove sktorrent-automated --purge  # delete data too
```

Backups include the app source, the data directory (SQLite log, secret key,
env file), and the nginx/systemd configuration. The virtualenv is rebuilt on
restore. YunoHost's pre-upgrade safety backups skip the data directory, so data
survives a failed upgrade.

## Upstream license

The upstream repository currently has no license file, so `manifest.toml`
declares `license = "NONE"`. Replace it with a real SPDX identifier before
publishing this package to the YunoHost app catalog.
