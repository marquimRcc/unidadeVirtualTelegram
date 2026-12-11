#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_root"

bash packaging/regataos-install.sh

restart_service=true
if systemctl --user is-active --quiet televault.service; then
    if status_json="$(~/.local/bin/televault service-control status 2>/dev/null)"; then
        if python3 -c '
import json
import sys

status = json.load(sys.stdin)
raise SystemExit(0 if status.get("uploads", {}).get("uploading", 0) else 1)
' <<<"$status_json"; then
            printf '%s\n' "Upload em andamento; vou manter o serviço ativo para não interrompê-lo."
            restart_service=false
        fi
    else
        printf '%s\n' "Não consegui confirmar a fila; vou manter o serviço ativo por segurança."
        restart_service=false
    fi
fi

if [[ "$restart_service" == true ]]; then
    systemctl --user restart televault.service
fi

exec "$HOME/.local/bin/televault" desktop
