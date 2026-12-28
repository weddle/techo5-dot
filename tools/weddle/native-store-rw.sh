#!/bin/busybox.static sh
# Bound over the two pinned store writers. Direct invocation is for root
# maintenance, including the one-time commissioning marker.
set -eu
BB=/bin/busybox.static
case ${0##*/} in
    slotctl)
        if [ "${1:-}" = status ]; then exec /run/biscuit/slotctl "$@"; fi
        set -- /run/biscuit/slotctl "$@" ;;
    techo5-vendor-wake-adopt) set -- /run/biscuit/techo5-vendor-wake-adopt "$@" ;;
    store-rw) [ "$#" -gt 0 ] ;;
    *) exit 1 ;;
esac
# Even SIGKILL cannot strand a writable mount in the appliance namespace.
exec "$BB" unshare -m --propagation private "$BB" sh -ec '
    /bin/busybox.static mount -o remount,bind,rw,noatime none /store
    exec "$@"
' store-rw "$@"
