#!/bin/bash
# Keep privileged setup in the host's service manager and util-linux.
# No setuid binary, persistent unit, named netns or host interface.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
die() { echo "run-jailed: $*" >&2; exit 1; }
if [[ ${1:-} == --help ]]; then
    cat <<'HELP'
Usage: run-jailed.sh [--template DIR] BINARY USER VM_DIR MEMORY_MIB CPU_PERCENT TASKS IO_MB_S [MAC GUEST_IPV4 HOST_IPV4]
Runs one foreground API instance on Linux with systemd >=257 and cgroup v2.
Use a dedicated non-root service account and its private 0700 directory.
Use positive integer limits. IO_MB_S is per direction, use 0 only on tmpfs.
Optional networking creates an isolated tap0 with /24 addressing and no route out.
--template mounts a protected checkpoint read-only at /vm/template.
Run as root, API at VM_DIR/api.sock. Stop with systemctl stop bloodboxer-UID.
HELP
    exit 0
fi
template=
if [[ ${1:-} == --template ]]; then
    [[ $# == 12 && -d $2 ]] || die 'a template needs a networked jail'
    template=$(realpath -e -- "$2")
    shift 2
fi
[[ $# == 7 || $# == 10 ]] || die 'see --help'
[[ $EUID == 0 && $(uname -sm) == 'Linux x86_64' ]] || die 'requires x86-64 Linux root'
[[ $(systemd-run --version | awk 'NR==1 {print $2}') -ge 257 ]] || die 'requires systemd 257'
[[ -f /sys/fs/cgroup/cgroup.controllers ]] || die 'requires cgroup v2'
bin=$(realpath -e -- "$1")
user=$2
vm=$(realpath -e -- "$3")
[[ $user =~ ^[a-z_][a-z0-9_-]{0,30}$ ]] || die 'invalid service user'
uid=$(id -u "$user")
gid=$(id -g "$user")
[[ $uid != 0 && $(id -G "$user") == "$gid" && $gid != 0 ]] || die 'use a dedicated user with no extra groups'
[[ -f $bin && -x $bin && -d $vm && $(stat -c %u:%a "$vm") == "$uid:700" ]] || die 'check binary and VM directory'
# Only regular, unshared files in the private tree. The caller must
# control staging and exclude other writers for the lifetime of the VM.
unsafe=$(find "$vm" -xdev ! -type d ! \( -type f -links 1 \) -print -quit)
[[ -z $unsafe ]] || die 'VM directory contains a link or special file'
[[ ! -e $vm/api.sock && ! -L $vm/api.sock ]] || die 'socket in use or stale'
# systemd path words can expand specifiers. Require literal trusted paths
# and prevent a service user replacing its directory during setup.
# Inspect the entire ancestry in one stat invocation. Spawning stat and
# dirname per component is expensive when many jails start together.
parents=()
for path in "$vm" "$bin" ${template:+"$template"}; do
    [[ $path =~ ^/[a-zA-Z0-9_./-]+$ && $path != / ]] || die 'invalid path'
    if [[ $path == "$vm" ]]; then path=${path%/*}; fi
    while [[ -n $path ]]; do
        parents+=("$path")
        path=${path%/*}
    done
done
details=$(stat -c '%u %a %F' -- "${parents[@]}")
while read -r owner mode kind; do
    [[ $owner == 0 ]] || die 'untrusted owner'
    [[ $kind == directory && $mode == 1777 ]] || (( (8#$mode & 0022) == 0 )) || die 'unprotected path'
done <<< "$details"
for limit in "$4" "$5" "$6"; do [[ $limit =~ ^[1-9][0-9]{0,7}$ ]] || die 'invalid limit'; done
args=(--quiet --wait --collect --service-type=exec --unit="bloodboxer-$uid"
      -p "User=$user" -p SupplementaryGroups=kvm -p UMask=0077
      -p NoNewPrivileges=yes -p CapabilityBoundingSet= -p RestrictSUIDSGID=yes
      -p RestrictNamespaces=yes -p RestrictRealtime=yes -p LockPersonality=yes
      -p MemoryDenyWriteExecute=yes -p RestrictAddressFamilies=AF_UNIX
      -p PrivatePIDs=yes -p PrivateIPC=yes -p ProtectHostname=yes
      -p ProtectProc=invisible -p ProcSubset=pid -p PrivateDevices=yes
      -p NoExecPaths=/vm -p ProtectControlGroups=yes -p ProtectKernelTunables=yes
      -p ProtectKernelModules=yes -p ProtectKernelLogs=yes -p ProtectClock=yes
      -p 'InaccessiblePaths=-/dev/shm -/dev/hugepages -/dev/mqueue -/sys/firmware -/sys/devices'
      -p DevicePolicy=closed -p 'DeviceAllow=/dev/kvm rw'
      -p 'TemporaryFileSystem=/:ro' -p "BindPaths=$vm:/vm:norbind"
      -p "BindReadOnlyPaths=$bin /lib/x86_64-linux-gnu/libc.so.6 /lib64/ld-linux-x86-64.so.2 /dev/kvm"
      -p "MemoryMax=${4}M" -p MemorySwapMax=0 -p "CPUQuota=$5%" -p "TasksMax=$6"
      -p LimitCORE=0 -p LimitNOFILE=256 -p TimeoutStopSec=3s -p KillMode=control-group -p OOMPolicy=kill
      -p StandardOutput=null -p StandardError=journal
      --setenv="BLOODBOXER_JAIL_MEMORY=$(($4 * 1048576))" --setenv="BLOODBOXER_JAIL_TASKS=$6"
      --setenv="BLOODBOXER_JAIL_CPU=$5" --setenv=BLOODBOXER_JAILED=1 --setenv=BLOOD_THREADS=2)
if [[ $(findmnt -n -o FSTYPE -T "$vm") == tmpfs ]]; then
    [[ $7 == 0 ]] || die 'tmpfs has no block I/O controller'
else
    [[ $7 =~ ^[1-9][0-9]{0,7}$ ]] || die 'block storage needs an I/O limit'
    args+=(-p "IOReadBandwidthMax=$vm ${7}M" -p "IOWriteBandwidthMax=$vm ${7}M")
fi
args+=(--setenv="BLOODBOXER_JAIL_IO=$(($7 * 1000000))")
if [[ -n $template ]]; then
    # Only expose one immutable generation. No recursive bind, other files,
    # links or writable descendants. Parent directories remain host-private.
    [[ ! -e $vm/template && ! -L $vm/template && $template != "$vm" ]] || die 'template mount in use'
    [[ $(stat -c '%u:%a:%F' "${template%/*}") == '0:700:directory' ]] || die 'use a private template parent'
    # Count entries without parsing untrusted filenames. stat without -L
    # rejects symlinks. The size of an empty memory/disk file is irrelevant
    # to this check, so do not rely on the localized %F file type string.
    entries=$(find "$template" -xdev -printf x)
    [[ $entries == xxxxx ]] || die 'unexpected template contents'
    details=$(stat -c '%u %a %f %h' "$template" "$template/snapshot" "$template"/snapshot/{state,memory,disk})
    index=0
    while read -r owner mode bits links; do
        [[ $owner == 0 ]] || die 'untrusted template owner'
        if ((index < 2)); then
            [[ $mode == 555 ]] && (( (16#$bits & 0170000) == 0040000 )) || die 'untrusted template directory'
        else
            [[ $mode == 444 && $links == 1 ]] && (( (16#$bits & 0170000) == 0100000 )) || die 'untrusted template file'
        fi
        ((++index))
    done <<< "$details"
    args+=(-p "BindReadOnlyPaths=$template:/vm/template:norbind")
fi
cmd=("$bin" --api-sock /vm/api.sock --id "$user")
if [[ $# == 7 ]]; then
    exec systemd-run "${args[@]}" -p PrivateNetwork=yes "${cmd[@]}"
fi
# The launcher owns the namespace until systemd has joined it. All link
# operations run after unshare succeeds. No route or bridge to the host.
[[ $8 =~ ^([0-9a-f]{2}:){5}[0-9a-f]{2}$ && $8 != 00:00:00:00:00:00 ]] || die 'invalid MAC'
[[ $8 =~ ^[0-9a-f][02468ace]: ]] || die 'require unicast MAC'
for ip in "$9" "${10}"; do
    [[ $ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die 'invalid IPv4'
    IFS=. read -r a b c d <<< "$ip"
    for octet in "$a" "$b" "$c" "$d"; do
        [[ $octet == 0 || $octet != 0* ]] && ((octet <= 255)) || die 'invalid IPv4'
    done
    ((a > 0 && a < 224 && a != 127 && d > 0 && d < 255)) || die 'require unicast IPv4'
done
[[ ${9%.*} == "${10%.*}" && $9 != "${10}" ]] || die 'require two addresses on one /24'
args+=(-p 'DeviceAllow=/dev/net/tun rw' -p BindPaths=/dev/net/tun --setenv="BLOODBOXER_JAIL_MAC=$8")
exec unshare --net -- bash -euc '
    uid=$1 mac=$2 guest=$3 host=$4
    shift 4
    ip tuntap add dev tap0 mode tap user "$uid"
    # Preserve the cached gateway identity across isolated restores.
    printf -v last "%02x" "$((16#${mac:15:2} ^ 1))"
    ip -batch - <<IP
link set tap0 address ${mac:0:15}$last
addr add $host/24 dev tap0
IP
    # u32 offsets are relative to the network header. Check the actual
    # ethertype as well, so only untagged IPv4 and Ethernet/IPv4 ARP pass.
    raw=${mac//:/}
    IFS=. read -r a b c d <<< "$guest"
    printf -v hi "0x%02x%02x" "$a" "$b"
    printf -v lo "0x%02x%02x" "$c" "$d"
    tc -batch - <<TC
qdisc add dev tap0 clsact
filter add dev tap0 ingress protocol all pref 30 u32 match u32 0 0 action drop
filter add dev tap0 ingress protocol ip pref 10 u32 match ether src $mac  match u16 0x0800 0xffff at -2 match ip src $guest/32 action pass
filter add dev tap0 ingress protocol arp pref 20 u32 match ether src $mac  match u16 0x0806 0xffff at -2 match u32 0x00010800 0xffffffff at 0  match u16 0x0604 0xffff at 4 match u32 0x${raw:0:8} 0xffffffff at 8  match u16 0x${raw:8:4} 0xffff at 12 match u16 $hi 0xffff at 14  match u16 $lo 0xffff at 16 action pass
TC
    ip link set tap0 up
    exec systemd-run -p "NetworkNamespacePath=/proc/$$/ns/net" "$@"
' jail-net "$uid" "$8" "$9" "${10}" "${args[@]}" "${cmd[@]}"
