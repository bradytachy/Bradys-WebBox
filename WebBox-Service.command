#!/bin/bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
if [ "$#" -eq 0 ]; then
    set -- status
fi

if [ -n "${WEBBOX_PYTHON:-}" ]; then
    candidates=("$WEBBOX_PYTHON")
else
    candidates=("$(command -v python3 || true)" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3)
fi
for candidate in "${candidates[@]}"; do
    [ -n "$candidate" ] || continue
    if "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
        exec "$candidate" "$script_dir/webbox_service.py" "$@"
    fi
done
echo "WebBox needs Python 3.9 or newer. Install Python 3 or set WEBBOX_PYTHON to its executable." >&2
exit 1
