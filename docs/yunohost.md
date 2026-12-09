# Installing on YunoHost

This repository ships a native YunoHost package (packaging format 2) at its
root, so it can be installed directly from the repository URL. The app runs
under its own systemd service with a Python virtualenv and is fronted by nginx
and YunoHost's SSO — no Docker involved.

## Install

YunoHost only accepts app-repository URLs whose **repository name ends in
`_ynh`** (it validates the URL against a `…/repo_ynh` pattern). On GitHub,
rename the repository to `audiobookbay-automated_ynh`; GitHub keeps redirects
from the old name, so nothing else breaks.

```bash
# From the repository URL (repository must be named ..._ynh)
yunohost app install https://github.com/vinglyy/audiobookbay-automated_ynh

# From a specific branch (e.g. before it lands on main)
yunohost app install https://github.com/vinglyy/audiobookbay-automated_ynh/tree/dev

# Or from a local clone: the CLI accepts a folder path and skips the
# "_ynh" URL check. Upgrades must then pass the folder again with --file.
git clone https://github.com/vinglyy/audiobookbay-automated /tmp/abb_ynh
yunohost app install /tmp/abb_ynh
```

If the install form says *"YunoHost app repository URLs are expected to look
like https://domain.tld/path/to/repo_ynh"*, that is exactly this naming rule —
it is not a problem with the package.

The install form asks for the domain/path, who may access the app, and the
download-client settings. The client is required: the package validates the
answers and stops with a clear message if something is missing.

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
| App source + virtualenv | `/var/www/audiobookbay-automated/` |
| SQLite log, persisted Flask secret, env file | `/home/yunohost.app/audiobookbay-automated/` |
| systemd unit | `/etc/systemd/system/audiobookbay-automated.service` |
| nginx config | `/etc/nginx/conf.d/<domain>.d/audiobookbay-automated.conf` |

Deployment settings live in `/home/yunohost.app/audiobookbay-automated/env`,
which systemd reads as the `EnvironmentFile` (it is read as root before the
service drops privileges). Edit it and restart the service:

```bash
sudo nano /home/yunohost.app/audiobookbay-automated/env
sudo systemctl restart audiobookbay-automated
```

`COOKIE_SECURE` is set automatically when the domain has a certificate. If you
add HTTPS after installing, set it to `true` in the env file and restart.

## Tor

The package installs Debian's `tor` package. When the system Tor is already
listening on `127.0.0.1:9050`, the app reuses it; in that case the in-app
"renew circuit" button is unavailable (the app does not control that Tor
instance). If nothing is listening and `TOR_AUTOSTART=true` (the default), the
app spawns and manages its own Tor process instead.

## Upgrades, backups, removal

```bash
yunohost app upgrade audiobookbay-automated                         # git installs
yunohost app upgrade audiobookbay-automated --file /tmp/abb_ynh     # local-folder installs
yunohost backup create --apps audiobookbay-automated
yunohost app remove audiobookbay-automated          # keep data
yunohost app remove audiobookbay-automated --purge  # delete data too
```

Backups include the app source, the data directory (SQLite log, secret key,
env file), and the nginx/systemd configuration. The virtualenv is rebuilt on
restore. YunoHost's pre-upgrade safety backups skip the data directory, so data
survives a failed upgrade.

## Upstream license

The upstream repository currently has no license file, so `manifest.toml`
declares `license = "NONE"`. Replace it with a real SPDX identifier before
publishing this package to the YunoHost app catalog.
