#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")"
base=$(realpath "${WORK:?run via make}")
src=$base/linux
k=$base/kernel
export GIT_CEILING_DIRECTORIES=$base ARCH=arm LOCALVERSION=
export KBUILD_BUILD_USER=techo5 KBUILD_BUILD_HOST=biscuit KBUILD_BUILD_VERSION=1
export SOURCE_DATE_EPOCH=1797651139 LC_ALL=C TZ=UTC
KBUILD_BUILD_TIMESTAMP=$(date -ud "@$SOURCE_DATE_EPOCH")
export KBUILD_BUILD_TIMESTAMP KCFLAGS="-ffile-prefix-map=$base=/usr/src/biscuit"
mk() { make -C "$src" O="$k" LD="${CROSS_COMPILE}ld.bfd" "$@"; }

mk mt8163_biscuit_arm32_defconfig
"$src/scripts/kconfig/merge_config.sh" -m -O "$k" "$k/.config" "$PWD/biscuit.fragment"
mk olddefconfig
while IFS= read -r line; do
    case $line in
        CONFIG_*|'# CONFIG_'*) grep -Fxq "$line" "$k/.config" || {
            echo "Dropped kernel requirement: $line" >&2; exit 1; };;
    esac
done < biscuit.fragment
mk -j"$JOBS" zImage modules mediatek/libreecho-biscuit-puffin{,-minevt}.dtb
make -C "$base/conn" KDIR="$k" LD="${CROSS_COMPILE}ld.bfd" -j"$JOBS"
mkdir -p "$base/jack"
cp jack/{Kbuild,biscuit_h2w.c} "$base/jack/"
mk M="$base/jack" modules
"${CROSS_COMPILE}gcc" -static -Os -std=gnu99 -Wall -Wextra -Werror -s \
    wmt_bringup.c -o "$base/wmt_bringup"
