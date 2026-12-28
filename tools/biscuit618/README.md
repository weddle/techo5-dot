# Biscuit: opt-in Linux 6.18.68 build

This recipe builds the **Echo Dot 2nd generation (Biscuit, MT8163, ARM32)** kernel,
its two device trees, ten matching modules and a static WMT dispatcher. It does
not replace a release asset, change the installer or build a bootable image.
There is no initramfs, slot, firmware, daemon, hotspot service or flash step.

## Build on Linux

Use a case-sensitive filesystem, Python 3.11 or newer and a work directory
without spaces. For example, on Debian 12 install the build dependencies:

```sh
sudo apt-get install build-essential bc bison flex libssl-dev libelf-dev \
    python3 git curl ca-certificates xz-utils gcc-arm-linux-gnueabihf \
    binutils-arm-linux-gnueabihf libc6-dev-armhf-cross device-tree-compiler kmod
```

Have `/usr/sbin` on `PATH` for `modinfo` and `modprobe`. No root privileges or
connected device are needed to build.

From the repository root:

```sh
cd tools/biscuit618
export CACHE="$PWD/build/cache" WORK="$PWD/build/work"
make check                 # local input and patch digests, no downloads
make fetch                 # the only network step; two pinned source archives
make build JOBS=4          # offline: prepare, compile, stage
make verify                # recheck build and exact staged set
(cd "$WORK/out" && sha256sum -c SHA256SUMS)
```

`prepare` needs a fresh, empty `WORK` and `stage` refuses to overwrite `out`.
Reuse `CACHE`, not a previous build directory. To inspect the sources before
compiling, **instead of `make build`** run these steps in order:

```sh
make prepare
python3 -B "$WORK/linux/sound/soc/mediatek/mt8163/test_mt8163_wide_playback_contract.py"
python3 -B "$WORK/conn/tests/test_softap_ap0_contract.py"
make compile JOBS=4
make stage
make verify
```

The SoftAP test skips binary checks until the modules exist. The default
`CROSS_COMPILE` is `arm-linux-gnueabihf-`; use the same toolchain for verification.
Source hashes, the build timestamp, release suffix and build identity are fixed;
output hashes can vary with the toolchain. `verify` reads the embedded kernel
config, checks both FDTs, the WMT executable, module ABI, symbol CRCs and load
order, then compares the staged bytes and manifest against the build. It neither
loads modules nor tests a boot, Wi-Fi association or audio on hardware.

To check a copy of `out/` on another host with just Python 3.11 and this
recipe, run `python3 -B artifacts.py verify-out /path/to/out` from this
directory. This checks the exact file set, hashes, load lists, ELF types,
module names and vermagic, embedded kernel config and dual-DTB layout.
It cannot repeat checks against the original build's `Module.symvers` or
authenticate the manifest. Use `make verify` before transferring, and obtain
the manifest from a trusted source.

## Output contract

- `out/techo5-dot-kernel-618-biscuit.zImage-dtb`: bare `zImage` followed by
  `evt` and `min_evt` DTBs, without padding, MTK header or Android envelope.
  **Not a flash target.** Do not mix modules from a different kernel build.
- `out/biscuit/`: `radio.load` and `audio.load` list module stems in `insmod`
  order (append `.ko`), alongside the ten files and `wmt_bringup`.
- `out/SHA256SUMS`: paths relative to `out/`.

A separate runtime must expose the unit's own firmware under `/lib/firmware`.
The radio needs `WMT_SOC.cfg`, both `ROMv2_lm_patch_1_{0,1}_hdr.bin` patches
and `WIFI_RAM_CODE_8163`. After loading `radio.load` and seeing `/dev/wmtdetect`,
keep one `wmt_bringup -c 0x8163 -m btif -p /lib/firmware` running. Wait for its
fresh `/tmp/wmt.ready` and `/dev/wmtWifi`, then enable Wi-Fi and wait for
`wlan0` before using the driver's `ap0` support. Regulatory data and hotspot
policy belong to userspace. `audio.load` needs `i2s_to_spi_v34.bin` **before**
the SPI module probes. Wait for card 0 capture PCM 24 and playback PCM 23 before
starting the audio daemon. The jack adapter exposes `/sys/class/switch/h2w/state`.

## Sources and licensing

[`sources.json`](sources.json) pins the archive SHA-256 values and revisions.
For each queue the digest covers SHA-256 manifest lines (`hex`, two spaces,
filename, LF) for `series` followed by each patch in listed order.

The patch headers retain the original author names and dates. Many of the
MT8163 patches identify [Andy Slater's LibreEcho-Linux-6.1 tree at
ac890a53](https://github.com/aslater3/LibreEcho-Linux-6.1/tree/ac890a53b229db1c624a9c4eb6348e20c11cac43)
as their source. The Echo Refurb port adapted the series for Linux 6.18
and added Biscuit-specific changes. Public source preparation by weddle on
2026-12-28 removed embedded FPGA data, captured padding and built-in
firmware settings (0014, 0025, 0037 and 0038), and normalized contact
metadata. These are not unmodified upstream patches.

The [connectivity base](https://github.com/aslater3/LibreEcho-mt8163-connectivity/tree/768c83b72c6e4d5e64b55a7904ac5a44fb999594)
is the out-of-tree continuation of the LibreEcho Linux 6.1 MediaTek
drivers. This repository ships the patch queue, not an independently
relicensed vendor tree. Linux changes are GPL-2.0-only subject to the
individual file notices. The user-space `wmt_bringup.c` is distinct:
Echo Refurb's clean-room analysis of Echo firmware and the public driver
interface informed a replacement for `wmt_loader` and `wmt_launcher`.
Neither Android executable nor a decompiler listing is included.

- [Linux stable v6.18.68](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tag/?h=v6.18.68),
  with 40 patches including the MT8163 port by **aslater3 and the LibreEcho
  contributors** ([LibreEcho-Linux](https://github.com/aslater3/LibreEcho-Linux)
  and [LibreEcho-Linux-6.1](https://github.com/aslater3/LibreEcho-Linux-6.1)),
  forward ports, Biscuit device trees and board fixes. The SPI driver requests
  firmware at runtime and sends zero padding; no firmware or captured padding
  bytes are carried in the patches. Both defconfigs leave extra firmware empty.
- [LibreEcho-mt8163-connectivity](https://github.com/aslater3/LibreEcho-mt8163-connectivity)
  by aslater3 and contributors, with five patches for CONSYS, Bluetooth,
  firmware loading, SoftAP and 6.18 compatibility. The vendor driver retains
  its upstream notices and licenses.
- The Linux kernel, its patches and the jack module are provided under
  [GPL-2.0](COPYING); retain the individual source notices and additional
  license choices. The build scripts and clean-room WMT dispatcher are under
  the repository's [MIT license](../../LICENSE). If distributing a kernel or
  modules, provide the corresponding source, configuration and build scripts
  as required by their licenses. A checksum file is not a source distribution.
