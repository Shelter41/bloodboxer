#!/usr/bin/env bash
# Only format a fresh image or a new thin volume on a private loop device.
set -euo pipefail
case ${1:-} in
    --help) echo "Usage: $0 --file | --lvm"; exit ;;
    --file|--lvm) mode=$1 ;;
    *) echo "Usage: $0 --file | --lvm" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
base=$PWD
runner=()
if [[ $mode == --lvm ]]; then
    [[ $EUID == 0 ]] || { echo "Disposable LVM test requires root" >&2; exit 1; }
    runner=(setpriv --reuid=nobody --regid=kvm --clear-groups --no-new-privs)
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/bloodboxer.XXXXXXXX")
loop= vg= pid=
cleanup() {
    if [[ -n $pid ]]; then kill -KILL "$pid" 2>/dev/null || true; wait "$pid" || true; fi
    if [[ -n $vg ]]; then vgremove --devices "$loop" -fy "$vg"; fi
    if [[ -n $loop ]]; then losetup -d "$loop"; fi
    rm -rf "$work"
}
trap cleanup EXIT
cd "$work"
mkdir root
tar -xzf "$base/ubuntu.tar.gz" --no-same-owner -C root
install -m 755 "$base/disk-init" root/usr/sbin/init
truncate -s 256M base.img
mkfs.ext4 -q -F -d root base.img
rm -rf root
if [[ $mode == --lvm ]]; then
    truncate -s 1G pool.img
    loop=$(losetup --find --show "$work/pool.img")
    name="bb_${work##*.}"
    vgcreate --devices "$loop" "$name" "$loop"
    vg=$name
    lvcreate --devices "$loop" -L 640M -T "$vg/pool"
    lvcreate --devices "$loop" -V 256M -T "$vg/pool" -n origin
    dd if=base.img of="/dev/$vg/origin" bs=1M conv=fsync status=none
    lvcreate --devices "$loop" -s -kn -ay -n guest "$vg/origin"
    target="/dev/$vg/guest"
    chmod 711 "$work"
    chown nobody:kvm "$target"
else
    target="$work/base.img"
fi
ln -s "$target" rootfs
cmdline=$(cat "$base/tests/disk-cmdline")
for pass in 1 2; do
    "${runner[@]}" "$base/bloodboxer" linux-block "$base/vmlinux" rootfs "$cmdline" >console 2>&1 &
    pid=$!
    deadline=$((SECONDS + 60))
    grown=0
    while kill -0 "$pid" 2>/dev/null; do
        if (( SECONDS >= deadline )); then tail -50 console; exit 1; fi
        if (( pass == 1 && !grown )) && grep -q '^BB_GROW' console; then
            if [[ $mode == --lvm ]]; then
                lvextend --devices "$loop" -L 384M "$vg/guest"
            else
                truncate -s 384M "$target"
            fi
            kill -USR1 "$pid"
            grown=1
        fi
        sleep 0.1
    done
    rc=0
    wait "$pid" || rc=$?
    pid=
    cat console
    [[ $rc == 0 ]]
    grep -q '^BB_CLEAN' console
    if [[ $pass == 1 ]]; then
        grep -q '^BB_ROOT 268435456' console
        grep -q '^BB_RESIZED 402653184' console
    else
        grep -q '^BB_ROOT 402653184' console
        grep -q '^BB_PERSISTED' console
    fi
    e2fsck -fn "$target"
done
if [[ $mode == --lvm ]]; then
    cmp base.img "/dev/$vg/origin"
fi
echo "Disk test passed ($mode)"
