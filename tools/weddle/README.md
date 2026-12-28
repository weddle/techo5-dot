# Echo Dot 2 (Biscuit) — local 6.18 trial

This branch combines the [kernel and ten modules](../biscuit618/README.md), the [isolated hotspot](../biscuit-hotspot/apply.sh) and a [pinned revision](techo5.rev) of [the shared native audio build](https://github.com/weddle/techo5/tree/weddle/tools/weddle). No private Git checkout, factory image or attached device is needed to build. Not for Radar or Dot 3. The upstream installer and releases do **not** install this fork.

The pinned daemon brings in [Echo DSP](https://github.com/weddle/echo-dsp) and [Echo Neural Engine](https://github.com/weddle/echo-neural-engine-rs) through its `tools/weddle/components.lock`. Both source trees travel with the daemon, not as floating dependencies. To inspect the exact pair from a local clone, run `git -C ../techo5-audio show "$(cat tools/weddle/techo5.rev):tools/weddle/components.lock"`. Update the shared fork first, then bump `techo5.rev` here.

## Build

Use a case-sensitive Linux build host with the [kernel prerequisites](../biscuit618/README.md) and the [native prerequisites](https://github.com/weddle/techo5/tree/weddle/tools/weddle#native-audio--experimental-fork-builds). Run at this repository's root with a fresh work directory:

```sh
git clone --branch weddle https://github.com/weddle/techo5.git ../techo5-audio
export CACHE="$PWD/../biscuit-cache" WORK="$PWD/../biscuit-build"
make -C tools/biscuit618 fetch
python3 -B tools/weddle/build.py --cache "$CACHE" --fetch-only
make -C tools/biscuit618 build JOBS=4
make -C tools/biscuit618 verify
python3 -B tools/weddle/build.py --cache "$CACHE" --kernel "$WORK/out" \
    --techo5 ../techo5-audio --out ../biscuit-trial
(cd ../biscuit-trial && sha256sum -c SHA256SUMS)
```

Go and Cargo need network access on a cold cache. The Python builder uses `git archive` at the pinned commit, not a dirty working tree. If splitting the kernel and packaging hosts, verify on the first host and transfer the entire `out` directory intact over a trusted channel. Never take an untrusted kernel on the strength of its bundled checksums.

**Outputs are components, not flash targets**: a raw dual-DTB kernel, `initramfs.gz` and `slot.tgz`. No Android header, MTK wrapper, recovery image, signature, flashing or bootloader re-arm is provided. The slot is a modified local artifact, not an upstream-signed release. Keep it paired with this exact initramfs: it checks the slot's startup scripts and native binaries before binding the 6.18 scripts from RAM. It does not accept an arbitrary previous slot as a rollback. Do not deploy through the upstream OTA updater. Preserve a tested recovery path and backup first.

The unit must already supply its own [radio and microphone firmware](../biscuit618/README.md#output-contract) in the TECHO5 store. Transient writes go to tmpfs; the root and slot store are sealed read-only after startup preparation, with isolated writes for slot management. SSH follows upstream preferences. **External** must be selected for strict linked processing; a slot cannot pass the native health gate on Built-in alone. [Computer (Odyssey)](https://github.com/weddle/techo5/tree/weddle/tools/weddle/native) requires compatible local plans. The 6.18 AP trial temporarily replaces station mode on `ap0` and provides DHCP, not routed Internet or captive-portal sign-in. Boot, AP association, reconnection, wake and physical mute all require device qualification.

## Sources, credits and licenses

* [HuskerMinion/techo5-dot](https://github.com/HuskerMinion/techo5-dot/tree/e842bda8a340029c4b7929188261961d0bfbe79f) provides the installer, slot, scripts and image tools. The builder verifies [dot-v1.0.118](https://github.com/HuskerMinion/techo5-dot/releases/tag/dot-v1.0.118)'s signed manifest and the exact rootfs and rescue package hashes before use. [TECHO5](https://github.com/HuskerMinion/techo5) and [EchoLocal](https://github.com/ygelfand/echolocal) provide the daemon and its foundations. Their MIT notices remain in [LICENSE](../../LICENSE) and [NOTICE](../../NOTICE).
* [Linux stable 6.18.68](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tag/?h=v6.18.68), [LibreEcho-Linux-6.1](https://github.com/aslater3/LibreEcho-Linux-6.1/tree/ac890a53b229db1c624a9c4eb6348e20c11cac43) and [LibreEcho MT8163 connectivity](https://github.com/aslater3/LibreEcho-mt8163-connectivity/tree/768c83b72c6e4d5e64b55a7904ac5a44fb999594) are direct sources. Thanks to aslater3, the LibreEcho contributors, MediaTek, Amazon and the kernel authors. See [patch origins and changes](../biscuit618/README.md#sources-and-licensing), [GPL v2](../biscuit618/COPYING) and each file's notices. [LibreEcho-Platform](https://github.com/aslater3/LibreEcho-Platform/tree/37fc39aa6092491bcb5f12b77a8151179ffd122b/tools/mt8163-arm32/initramfs) supplies the pinned wireless regulatory database and signature, downloaded only for local assembly.
* **Independent implementation:** Echo Refurb Research studied Echo firmware behavior on Biscuit: WMT chip detection, patch requests, audio routing, playback references, array processing and wake inference. Those observations and on-device tests from Echo Refurb OS informed the clean-room WMT dispatcher and the shared DSP and Echo Neural Engine work. This is distinct from adapting the open-source kernel drivers. Neither decompiled firmware listings, Android executables, per-device calibration nor model plans are shipped in the fork.
* [Alpine Linux 3.24](https://alpinelinux.org/) supplies the rescue base and [hostapd 2.11-r4](https://pkgs.alpinelinux.org/package/v3.24/main/armv7/hostapd). The [BSD notice](../biscuit-hotspot/hostapd.LICENSE) accompanies hostapd in the slot. This repository publishes source only. A local build is not cleared for redistribution by this README: respect each component's terms, include required notices, and provide complete corresponding source including configurations and build scripts for GPL components. Do not redistribute device firmware, calibration or model data without permission.
