#!/bin/sh
# Run as root inside a Linux guest with exclusive control of CPU hotplug.
set -eu
case "${1:-}" in
    --help) echo "Usage inside guest: $0 ONLINE_COUNT [COMMAND [ARG...]]"; exit 0 ;;
    [1-8]) count=$1; shift ;;
    *) echo "Expected online CPU count from 1 to 8" >&2; exit 2 ;;
esac
root=/sys/devices/system/cpu
read -r present < "$root/present"
case "$present" in
    0) last=0 ;;
    0-[1-7]) last=${present#0-} ;;
    *) echo "Expected contiguous guest CPU IDs from 0 to at most 7" >&2; exit 1 ;;
esac
[ "$count" -le "$((last + 1))" ] || { echo "Count exceeds present CPUs" >&2; exit 1; }

# Undo only our changes, in reverse order, even after a partial failure.
changed=
restore() {
    status=$?
    trap - EXIT
    trap '' HUP INT TERM
    for change in $changed; do
        echo "${change#*:}" > "$root/cpu${change%:*}/online" || status=1
    done
    exit "$status"
}
trap restore EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
i=1
while [ "$i" -le "$last" ]; do
    file="$root/cpu$i/online"
    read -r old < "$file"
    if [ "$i" -lt "$count" ]; then new=1; else new=0; fi
    if [ "$old" != "$new" ]; then
        changed="$i:$old $changed"
        echo "$new" > "$file"
    fi
    i=$((i + 1))
done
if [ "$#" -eq 0 ]; then
    changed=
else
    "$@"
fi
