# Installing on YunoHost

This repository ships a native YunoHost package (packaging format 2) at its
root, so it can be installed directly from the repository URL. The app runs
under its own systemd service with a Python virtualenv and is fronted by nginx
and YunoHost's SSO — no Docker involved.

## Install

```bash
# From the repository URL
yunohost app install https://github.com/vinglyy/audiobookbay-automated

# From a specific branch (e.g. before it lands on main)
yunohost app install https://github.com/vinglyy/audiobookbay-automated/tree/dev

# Or from a local checkout (useful while developing the package)
yunohost app install /path/to/audiobookbay-automated
```

The install form asks for the domain/path, who may access the app, and the
download-client settings. The client is required: the package validates the
answers and stops with a clear message if something is missing.

- **qBittorrent / Transmission:** host, WebUI/RPC port, username, password.
- **Deluge:** full Deluge Web UI URL (`http://host:8112`) and password.
- **Put.io:** either an OAuth client ID + secret (then log in from the app) or
  a static access token.

All other feature keys (Gemini, Audiobookshelf, Hardcover) can be set later on
the in-app **Settings** page. `LOG_ADMIN_USERS` is set at install time.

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
yunohost app upgrade audiobookbay-automated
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
