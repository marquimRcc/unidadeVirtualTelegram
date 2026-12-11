#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
install_root="$HOME/.local"
config_root="$HOME/.config/televault"
systemd_root="$HOME/.config/systemd/user"
applications_root="$HOME/.local/share/applications"
icons_root="$HOME/.local/share/icons/hicolor/scalable/apps"

python3 -m venv "$install_root/share/televault/venv"
"$install_root/share/televault/venv/bin/pip" install --quiet --upgrade pip
"$install_root/share/televault/venv/bin/pip" install --quiet "$repo_root"

mkdir -p "$install_root/bin" "$config_root" "$systemd_root" "$applications_root" "$icons_root"
cat > "$install_root/bin/televault" <<EOF
#!/usr/bin/env bash
exec "$install_root/share/televault/venv/bin/televault" "\$@"
EOF
chmod 700 "$install_root/bin/televault"

install -m 644 "$repo_root/packaging/systemd/televault.service" "$systemd_root/televault.service"
install -m 644 "$repo_root/packaging/icons/televault.svg" "$icons_root/televault.svg"
sed "s|@TELEVAULT_EXEC@|$install_root/bin/televault|" \
    "$repo_root/packaging/televault.desktop" \
    > "$applications_root/televault.desktop"
chmod 644 "$applications_root/televault.desktop"

systemctl --user daemon-reload
echo "TeleVault installed."
echo "Launch it from the application menu or run: televault desktop"
if ! command -v fusermount3 >/dev/null 2>&1 && ! command -v fusermount >/dev/null 2>&1; then
    echo "Warning: FUSE is missing. Install the FUSE 3 runtime before mounting a drive." >&2
fi
