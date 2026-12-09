#!/bin/bash

# Shared helpers for the YunoHost package. Each action script sources
# /usr/share/yunohost/helpers first, then this file.

# Create/refresh the Python virtualenv used by the app.
abb_setup_venv() {
    ynh_script_progression "Setting up the Python virtual environment..."

    rm -rf "$install_dir/venv"
    mkdir -p "$install_dir"
    chown "$app:$app" "$install_dir"

    ynh_exec_as_app python3 -m venv "$install_dir/venv"
    ynh_exec_as_app "$install_dir/venv/bin/python" -m pip install --upgrade --no-cache-dir pip wheel
    ynh_exec_as_app "$install_dir/venv/bin/python" -m pip install --no-cache-dir -r "$install_dir/app/requirements.txt"
}

# Copy the application source into the install dir. The package and the app
# live in the same repository, so there is no upstream tarball to fetch (and
# no sha256 fixed-point problem). The YunoHost core runs action scripts with
# their working directory set to this scripts/ folder, so the app source is
# next to it. During restore the source comes back from the backup instead.
abb_copy_source() {
    local src
    src="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/app"
    [[ -d "$src" ]] || ynh_die "Application source not found at $src."

    rm -rf "$install_dir/app"
    mkdir -p "$install_dir/app"
    cp -a "$src/." "$install_dir/app/"
    chown -R "$app:$app" "$install_dir/app"
}

# Escape a value for systemd's EnvironmentFile parser.
abb_env_escape() {
    local value="$1"
    value="${value//\\/\\\\}"
    value="${value//\"/\\\"}"
    printf '%s' "$value"
}

# Write the systemd EnvironmentFile. It lives in the data dir so it survives
# upgrades and restores. Deployment plumbing (download client, Tor, log) lives
# here; feature keys (Gemini/Audiobookshelf/Hardcover) are editable from the
# in-app Settings page.
abb_write_env() {
    local env_file="$data_dir/env"
    local tmp
    local cookie_secure="false"
    # Only mark the session cookie Secure when this domain actually has a
    # certificate; otherwise the app would be unusable over plain HTTP.
    [[ -f "/etc/yunohost/certs/$domain/crt.pem" ]] && cookie_secure="true"
    tmp="$(mktemp)"

    cat > "$tmp" <<EOF
# Managed by the YunoHost package for $app. Edit, then restart the service.
DOWNLOAD_CLIENT="$(abb_env_escape "${download_client:-}")"
DL_URL="$(abb_env_escape "${dl_url:-}")"
DL_SCHEME="$(abb_env_escape "${dl_scheme:-http}")"
DL_HOST="$(abb_env_escape "${dl_host:-}")"
DL_PORT="$(abb_env_escape "${dl_port:-}")"
DL_USERNAME="$(abb_env_escape "${dl_username:-}")"
DL_PASSWORD="$(abb_env_escape "${dl_password:-}")"
DL_CATEGORY="$(abb_env_escape "${dl_category:-Audiobookbay-Audiobooks}")"
SAVE_PATH_BASE="$(abb_env_escape "${save_path_base:-}")"
PUTIO_CLIENT_ID="$(abb_env_escape "${putio_client_id:-}")"
PUTIO_CLIENT_SECRET="$(abb_env_escape "${putio_client_secret:-}")"
PUTIO_ACCESS_TOKEN="$(abb_env_escape "${putio_access_token:-}")"
PUTIO_SAVE_PARENT_ID="$(abb_env_escape "${putio_save_parent_id:-}")"
PUTIO_REDIRECT_URI="$(abb_env_escape "${putio_redirect_uri:-}")"
USE_TOR="$(abb_env_escape "${use_tor:-true}")"
LOG_DB_PATH="$(abb_env_escape "$data_dir/downloads.db")"
LOG_ADMIN_USERS="$(abb_env_escape "${log_admin_users:-}")"
COOKIE_SECURE="$cookie_secure"
LOG_LEVEL="INFO"
EOF

    install -m 600 -o "$app" -g "$app" "$tmp" "$env_file"
    rm -f "$tmp"
}

# Fail early with a useful message when the answers for the selected client
# are incomplete. The app would also show a banner, but a broken install is
# easier to fix here.
abb_validate_client() {
    case "${download_client:-}" in
        qbittorrent|transmission)
            [[ -n "${dl_host:-}" && -n "${dl_port:-}" && -n "${dl_username:-}" && -n "${dl_password:-}" ]] \
                || ynh_die "Please provide the host, port, username and password of your ${download_client} WebUI/RPC."
            [[ "${dl_port}" =~ ^[0-9]+$ ]] && (( 10#$dl_port >= 1 && 10#$dl_port <= 65535 )) \
                || ynh_die "The download client port must be a number between 1 and 65535."
            ;;
        delugeweb)
            [[ -n "${dl_url:-}" && -n "${dl_password:-}" ]] \
                || ynh_die "Please provide the Deluge Web UI URL and password."
            [[ "${dl_url}" =~ ^https?:// ]] \
                || ynh_die "The Deluge Web UI URL must start with http:// or https://."
            ;;
        putio)
            if [[ -z "${putio_access_token:-}" && ( -z "${putio_client_id:-}" || -z "${putio_client_secret:-}" ) ]]; then
                ynh_die "Provide a Put.io static access token, or both a client ID and client secret."
            fi
            ;;
        *)
            ynh_die "Unknown download client '${download_client:-}'. Choose one of: qbittorrent, transmission, delugeweb, putio."
            ;;
    esac
}

# Create the log directory used by the systemd unit.
abb_prepare_log_dir() {
    mkdir -p "/var/log/$app"
    chown "$app:$app" "/var/log/$app"
    chmod 750 "/var/log/$app"
}
