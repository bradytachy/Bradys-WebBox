#!/bin/bash
# Run only on a clean, disposable macOS runner. Uses the runner's real GUI domain.
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
if [[ "$(uname -s)" != Darwin ]]; then
    echo "This smoke check requires macOS." >&2
    exit 1
fi

service_root="$HOME/Library/Application Support/Bradys-WebBox"
service_plist="$HOME/Library/LaunchAgents/com.bradytachy.webbox.plist"
service_target="gui/$(id -u)/com.bradytachy.webbox"
if [[ -e "$service_root/service.json" || -e "$service_plist" ]]; then
    echo "Existing WebBox installation found; refusing to replace it in a smoke test." >&2
    exit 1
fi

fixture_dir="$(mktemp -d)"
fixture="$fixture_dir/Brady's file & video.mp4"
printf '%s' 'WebBox launchd smoke fixture' > "$fixture"
started=false
cleanup() {
    result=$?
    if [[ "$result" != 0 ]]; then
        /bin/launchctl print "$service_target" || true
        /usr/sbin/lsof -nP -iTCP:8767 -sTCP:LISTEN || true
        curl --noproxy '*' --max-time 3 --verbose http://127.0.0.1:8767/status || true
        diagnostic_pid="$(/bin/launchctl print "$service_target" 2>/dev/null |
            awk '/^[[:space:]]*pid =/ { print $3; exit }' || true)"
        if [[ "$diagnostic_pid" =~ ^[0-9]+$ ]]; then
            /bin/ps -p "$diagnostic_pid" -o pid,ppid,state,command || true
            /usr/bin/sample "$diagnostic_pid" 1 1 -file "$fixture_dir/process-sample.txt" || true
            cat "$fixture_dir/process-sample.txt" || true
        fi
        /bin/bash ./WebBox-Service.command logs || true
    fi
    if [[ "$started" == true ]]; then
        /bin/bash ./WebBox-Service.command uninstall || true
    fi
    rm -rf -- "$fixture_dir"
}
trap cleanup EXIT

started=true
/bin/bash ./Install-WebBox-Service.command "$fixture" --copy-source
selected_copy="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["source"])' "$service_root/service.json")"
installed_manager="$service_root/app/WebBox-Service.command"
if [[ ! -f "$installed_manager" ]]; then
    echo "Installed controls are missing." >&2
    exit 1
fi

check_download() {
    curl --noproxy '*' --fail --silent --show-error --max-time 5 \
        http://127.0.0.1:8767/download --output "$fixture_dir/received"
    cmp "$fixture" "$fixture_dir/received"
}
get_pid() {
    /bin/launchctl print "$service_target" |
        awk '/^[[:space:]]*pid =/ { print $3; exit }'
}

check_download
/bin/bash "$installed_manager" status
first_pid="$(get_pid)"
[[ "$first_pid" =~ ^[0-9]+$ ]]
/bin/launchctl kill SIGKILL "$service_target"
recovered=false
for attempt in {1..35}; do
    new_pid="$(get_pid 2>/dev/null || true)"
    if [[ "$new_pid" =~ ^[0-9]+$ && "$new_pid" != "$first_pid" ]] &&
        check_download >/dev/null 2>&1; then
        recovered=true
        break
    fi
    sleep 1
done
[[ "$recovered" == true ]]

/bin/bash "$installed_manager" stop
if /bin/launchctl print "$service_target" >/dev/null 2>&1; then
    echo "Service remained loaded after stop." >&2
    exit 1
fi
/bin/bash "$installed_manager" start
check_download
/bin/bash "$installed_manager" restart
check_download
/bin/bash "$installed_manager" uninstall
started=false
[[ ! -e "$service_plist" ]]
[[ -f "$fixture" && -f "$selected_copy" ]]
cmp "$fixture" "$selected_copy"
echo "Verified install, installed controls, crash recovery, stop/start, restart, and removal."
