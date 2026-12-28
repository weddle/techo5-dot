#!/bin/sh
# Apply only to the caller's scratch copy. There is deliberately no default checkout.
#
# From the Dot checkout, with TECHO5 the path to HuskerMinion/techo5:
#   scratch=$(mktemp -d)
#   git -C "$TECHO5" archive c25c30fe3b9a34d2e8ec4139e65a5ddca111212d echod | tar -x -C "$scratch"
#   tools/biscuit-hotspot/apply.sh "$scratch/echod"
#   (cd "$scratch/echod" && go test -tags dot ./internal/feature/portal)  # Linux
# Build that module with the normal Dot flags. Stage hostapd separately (stage_hostapd.py).
#
# This is an isolated DHCP-only AP trial, NOT a sign-in relay. Only an identified
# Biscuit on 6.18.<number>-techo5-biscuit with mt8163_wlan can switch the station
# to ap0. The normal physical button and network detection still gate entry.
# Requires the Dot's legacy IPv4/IPv6 firewall including mangle and xt_mac.
# Station Wi-Fi returns after cancellation or timeout. Association, leases and
# reconnection still need hardware checks. Radar 6.18 stays disabled; patched
# 3.18 keeps its concurrent p2p0 mode on both boards.
set -eu
if [ "$#" -ne 1 ] || [ "${1#/}" = "$1" ]; then
    echo "usage: $0 /absolute/path/to/scratch/echod" >&2
    exit 2
fi
here=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
cd -P "$1"
if [ ! -f internal/feature/portal/here_dot.go ] ||
    ! grep -qxF 'module github.com/HuskerMinion/techo5/echod' go.mod; then
    echo 'expected an extracted TECHO5 echod module' >&2
    exit 1
fi
# An enclosing checkout otherwise makes git apply skip module-relative paths.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
export GIT_CEILING_DIRECTORIES="$(dirname "$PWD")"
exec git apply --no-index --whitespace=error "$here/echod.patch"
