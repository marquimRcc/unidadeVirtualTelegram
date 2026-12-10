#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
install_root="$HOME/.local"
config_root="$HOME/.config/televault"
systemd_root="$HOME/.config/systemd/user"

python3 -m venv "$install_root/share/televault/venv"
"$install_root/share/televault/venv/bin/pip" install --quiet --upgrade pip
"$install_root/share/televault/venv/bin/pip" install --quiet "$repo_root"

mkdir -p "$install_root/bin" "$config_root" "$systemd_root"
cat > "$install_root/bin/televault" <<EOF
#!/usr/bin/env bash
exec "$install_root/share/televault/venv/bin/televault" "\$@"
EOF
chmod 700 "$install_root/bin/televault"

touch "$config_root/environment"
chmod 600 "$config_root/environment"
install -m 600 "$repo_root/packaging/systemd/televault.service" "$systemd_root/televault.service"

systemctl --user daemon-reload
echo "TeleVault installed."
echo "Configure with:"
echo "  chmod 600 ~/.config/televault/environment"
echo "  printf 'TELEVAULT_BOT_TOKEN=<token>\\nTELEVAULT_CHAT_ID=<chat_id>\\n' > ~/.config/televault/environment"
echo "  systemctl --user enable --now televault.service"
