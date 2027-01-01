#!/bin/bash
# Keep the host-side wrapper disposable. The Blood supervisor owns the
# one-shot claim and will never run the guest on this preparation request.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
die() { echo "run-prepared: $*" >&2; exit 1; }
if [[ ${1:-} == --help ]]; then
    cat <<'HELP'
Usage: run-prepared.sh BINARY USER PRIVATE_PARENT MEMORY_MIB CPU_PERCENT TASKS IO_MB_S MAC GUEST_IPV4 HOST_IPV4 TEMPLATE
Run as root, using an exclusive account and a trusted, root-owned 0700 parent.
TEMPLATE is a sealed checkpoint with eth0 and rootfs. Use a reflink filesystem.
Print the new API socket once the guest is paused. Stop via systemctl stop
bloodboxer-UID. The temporary directory and all writes are discarded on exit.
HELP
    exit 0
fi
[[ $# == 11 && $EUID == 0 ]] || die 'see --help'
launcher=$(dirname "$(realpath -e -- "$0")")/run-jailed.sh
parent=$(realpath -e -- "$3")
[[ $parent =~ ^/[a-zA-Z0-9_./-]+$ && $(stat -c '%u:%a:%F' "$parent") == 0:700:directory ]] || die 'unsafe parent'
[[ $2 =~ ^[a-z_][a-z0-9_-]{0,30}$ ]] || die 'invalid user'
uid=$(id -u "$2")
gid=$(id -g "$2")
[[ $uid != 0 && $gid != 0 ]] || die 'non-root account required'
unit=bloodboxer-$uid.service
[[ $(systemctl show -p LoadState --value "$unit") == not-found ]] || die 'unit in use'
vm=$(mktemp -d "$parent/clone.XXXXXXXX")
sock=$vm/api.sock
# Never remove a caller-provided directory. On an ambiguous unit state
# retain this generation rather than deleting files underneath a live VM.
cleanup() {
    trap '' TERM INT HUP
    if [[ -n ${launcher_pid:-} ]]; then
        # A signal can arrive before systemd has accepted the unit. Do
        # not unlink the staging area while that transaction is pending.
        local deadline=$((SECONDS + 45))
        while kill -0 "$launcher_pid" 2>/dev/null; do
            if [[ -S $sock ]]; then
                systemctl stop "$unit" 2>/dev/null || true
            fi
            (( SECONDS < deadline )) || die "launcher still active, retain $vm"
            sleep .05
        done
        wait "$launcher_pid" || true
    fi
    if [[ $(systemctl show -p LoadState --value "$unit") == not-found &&
          ! -e /sys/fs/cgroup/system.slice/$unit ]]; then
        rm -rf --one-file-system -- "$vm"
    else
        die "check service before removing $vm"
    fi
}
trap cleanup EXIT
trap 'exit 1' TERM HUP INT
chown "$uid:$gid" "$vm"
"$launcher" --template "${11}" "$1" "$2" "$vm" "${@:4:7}" &
launcher_pid=$!
# Only poll readiness. A mutating request must not be replayed after an
# ambiguous response. curl -q also ignores any root user configuration.
until curl -q -fs --max-time 1 --noproxy '*' --unix-socket "$sock" http://localhost/ >/dev/null; do
    kill -0 "$launcher_pid" 2>/dev/null || die 'launcher failed'
    if (( SECONDS >= 45 )); then die 'launcher timed out'; fi
    sleep .02
done
status=$(curl -q -fsS -o /dev/null -w '%{response_code}' --max-time 60 --noproxy '*' --unix-socket "$sock" -X PUT -H 'Content-Type: application/json' \
    --data-binary @- http://localhost/snapshot/prepare <<'JSON'
{"checkpoint_path":"/vm/template","network_overrides":[{"iface_id":"eth0","host_dev_name":"tap0"}],"drive_overrides":[{"drive_id":"rootfs","path_on_host":"/vm/clone"}]}
JSON
)
[[ $status == 204 ]] || die 'preparation failed'
printf '%s\n' "$sock"
wait "$launcher_pid"
