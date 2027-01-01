#!/bin/bash
# Keep the original inodes. Copying a paired disk would break its label.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
die() { echo "seal-checkpoint: $*" >&2; exit 1; }
if [[ ${1:-} == --help ]]; then
    cat <<'HELP'
Usage: seal-checkpoint.sh CHECKPOINT_DIRECTORY
Run as root on a trusted, stopped checkpoint in a protected root-owned
0700 parent. Changes ownership and modes in place for read-only sharing.
Exclude writers and nested mounts. This does not authenticate guest data.
HELP
    exit 0
fi
[[ $# == 1 && $EUID == 0 && -d $1 && ! -L $1 ]] || die 'see --help'
job=$(realpath -e -- "$1")
[[ $job =~ ^/[a-zA-Z0-9_./-]+$ && $(stat -c '%u:%a:%F' "${job%/*}") == 0:700:directory ]] || die 'unsafe parent'
[[ -d $job/snapshot && ! -L $job/snapshot ]] || die 'need a published snapshot'
files=("$job"/snapshot/{state,memory,disk})
entries=$(find "$job" -xdev -printf x)
[[ $entries == xxxxx ]] || die 'expected one generation'
for file in "${files[@]}"; do
    [[ -f $file && ! -L $file && -s $file && $(stat -c %h "$file") == 1 ]] || die 'need unshared regular files'
done
# Trust requires an offline generation. Changing file modes cannot revoke
# another process's open writable file description.
chown -h 0:0 "$job" "$job/snapshot" "${files[@]}"
chmod 0444 "${files[@]}"
chmod 0555 "$job/snapshot" "$job"
