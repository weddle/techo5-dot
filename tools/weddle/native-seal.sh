#!/bin/busybox.static sh
# Run once, after the slot's firmware, service users and SSH links are ready.
set -eu
BB=/bin/busybox.static
run=/run/biscuit

# A missing mount must never redirect transient or private writes into the slot.
$BB awk '
    BEGIN { n = split("/run /tmp /dev/shm /var/log /var/tmp", dirs) }
    $3 == "tmpfs" { ram[$2] = 1 }
    $1 == "/dev/mmcblk0p15" && $3 == "ext4" { cache[$2] = 1 }
    $1 == "/dev/mmcblk0p16" && $2 == "/data" && $3 == "ext4" {
        opts = "," $4 ","
        data = opts ~ /,rw,/ && opts ~ /,noatime,/ && opts ~ /,commit=60,/
    }
    END {
        if (!cache["/"] || !cache["/store"] || !data) exit 1
        for (i = 1; i <= n; i++) if (!ram[dirs[i]]) exit 1
    }' /proc/mounts

# DHCP renewals overwrite this file. BlueALSA bind-mounts its state later.
if [ "$($BB readlink /etc/resolv.conf || :)" != /run/resolv.conf ]; then
    $BB ln -sfn /run/resolv.conf /etc/resolv.conf
fi
$BB touch /run/resolv.conf
$BB mkdir -p /var/lib/bluealsa /usr/var/lib/bluealsa

# Both originals were hash-checked before switch_root. Preserve them in RAM,
# not under the slot directory that an install/rollback might replace.
for name in slotctl techo5-vendor-wake-adopt; do
    tool=/usr/local/sbin/$name
    [ "$($BB readlink -f "$tool")" = "$tool" ]
    $BB cp -p "$tool" "$run/$name"
    $BB mount --bind "$run/store-rw" "$tool"
done

# Both mounts share a superblock. Change each mount, not the filesystem.
for path in / /store; do
    $BB mount -o remount,bind,ro,noatime none "$path"
    $BB grep -Eq "^/dev/mmcblk0p15 $path ext4 ro,([^ ]*,)?noatime(,| )" /proc/mounts
done
