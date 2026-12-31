# Echo 2 (Radar) and Echo Dot 2 (Biscuit) — v1.0.0-dev.1

These are **local build tools**, not an installer or an OTA release. The two boards use different 6.18 kernels, launchers and slot bases. Never interchange their images or use the upstream updater with these components. Keep a verified backup and working recovery path. The owner daemon uses manual updates only.

## Shared sources

Use case-sensitive Linux, Python 3.11+, Git and the [shared daemon build prerequisites](https://github.com/weddle/techo5/tree/weddle/tools/weddle). Keep all four repositories side by side. From the `techo5-dot` root:

```sh
for repo in techo5 echo-dsp echo-neural-engine-rs; do
    git clone --branch owner-v1.0.0-dev.1 --depth 1 "https://github.com/weddle/$repo.git" "../$repo"
done
git -C ../techo5 checkout --detach "$(cat tools/weddle/techo5.rev)"
```

Use the matching dev release of both Rust projects. The build reads their working trees, not bundled snapshots. Start with clean sources and record both revisions. Go and Cargo may need network access on a cold cache. Neither daemon build requires a connected device or model files.

## Original Odyssey models

Use a complete, authorized model directory from hardware you own. Its root contains `pryon.manifest`, `pryon.config`, `encoder/primed_encoder.int8-streaming.onnx` and `multi-wakeword-wakeworddecoder/odyssey_msww.streaming.fixed.int8.onnx`. Keep all original sidecars, subdirectories and relative filenames together. The Rust listener imports the graphs and settings directly and packs weights in memory when it opens the directory.

## Radar: local rootfs only

This targets an **existing Echo 2nd generation running `6.18.65-techo5-radar`** with its matching boot environment, drivers and device firmware. This repository does **not** build that kernel, provision the hardware or convert a stock device. The launcher checks both Radar IDME and the exact kernel release before starting `echod`. Neither the older upstream 6.1 kernel nor the Biscuit build below is a substitute.

Build the daemon in a fresh directory:

```sh
sh ../techo5/tools/weddle/build.sh radar "$PWD/../radar-native"
sha256sum ../radar-native/echod
```

For the slot, supply the original `arm-dot` rootfs from [dot-v1.0.120](https://github.com/HuskerMinion/techo5-dot/releases/tag/dot-v1.0.120) in `STOCK`. Set `MODELS` to the [original Odyssey directory](#original-odyssey-models) and `BANKS` to a directory containing your `radar_fbfv2.cfg` and `wola_768.cfg`. Keep these and the output outside all checkouts. Set `DAEMON_SHA256` to the recorded SHA-256 of the specific Radar daemon you approved, not a digest inferred from an untrusted input.

```sh
python3 -B tools/weddle/radar.py "$STOCK" ../radar-native/echod \
    "$DAEMON_SHA256" "$MODELS" "$BANKS" ../radar-slot.tgz
sha256sum ../radar-slot.tgz
```

The packager checks the stock archive, daemon digest, manual-update policy, [Echo DSP](https://github.com/weddle/echo-dsp) profile and bank hashes. It also checks the entire Odyssey directory against the pinned SHA-256 in [radar.py](radar.py). Missing, modified, extra or renamed files, including configuration files, fail verification. Do not add links or generated files. The packager preserves the upstream supervisor and replaces its launch settings, the daemon and the release label. **The output contains your models and banks. Do not publish it.** Use a fresh filename on a filesystem supporting hard links.

The launcher enables strict Radar capture, paired Odyssey and native Stop. On schedutil with the expected 600 MHz minimum and an advertised 871 MHz operating point it raises the minimum to 871 MHz; this may increase power use. Packaging does not change stored settings. Select **Computer (Native)** (`ene_computer`, not `computer`) for this path. Check the actual device's capture, mute, wake, Stop, Home Assistant connection and slot health separately.

## Biscuit: kernel, initramfs and local slot

Install the [kernel prerequisites](../biscuit618/README.md). This build combines Linux `6.18.68-techo5-biscuit`, ten matching modules, the [isolated hotspot](../biscuit-hotspot/apply.sh) and a [pinned daemon source](techo5.rev). Use fresh work and output directories:

```sh
export CACHE="$PWD/../biscuit-cache" WORK="$PWD/../biscuit-build"
make -C tools/biscuit618 fetch
python3 -B tools/weddle/build.py --cache "$CACHE" --fetch-only
make -C tools/biscuit618 build JOBS=4
make -C tools/biscuit618 verify
python3 -B tools/weddle/build.py --cache "$CACHE" --kernel "$WORK/out" \
    --techo5 ../techo5 --out ../biscuit-trial
(cd ../biscuit-trial && sha256sum -c SHA256SUMS)
```

The Python builder exports `echod` and `tools/weddle` via `git archive` at the pinned `techo5` commit and runs `sh tools/weddle/build.sh biscuit NEW_OUTPUT_DIRECTORY` with the hotspot patch. If splitting the kernel and packaging hosts, verify on the first host and transfer the entire `out` directory intact over a trusted channel. Never take an untrusted kernel on the strength of its bundled checksums.

**Outputs are components, not flash targets**: a raw dual-DTB kernel, `initramfs.gz` and `slot.tgz`. No Android header, MTK wrapper, recovery image, signature, flashing or bootloader re-arm is provided. The slot is a modified local artifact, not an upstream-signed release. Keep it paired with this exact initramfs: it checks the slot's startup scripts and native binaries before binding the 6.18 scripts from RAM. It does not accept an arbitrary previous slot as a rollback. Do not deploy through the upstream OTA updater. Preserve a tested recovery path and backup first.

The unit must already supply its own [radio and microphone firmware](../biscuit618/README.md#output-contract) in the TECHO5 store. Transient writes go to tmpfs; the root and slot store are sealed read-only after startup preparation, with isolated writes for slot management. SSH follows upstream preferences. **External** must be selected for strict linked processing; a slot cannot pass the native health gate on Built-in alone. For **Computer (Native)**, use `/data/techo5-linux/odyssey/` as the [original Odyssey directory](#original-odyssey-models), with `pryon.manifest` directly inside it. The Biscuit builder does not package models. The 6.18 AP trial temporarily replaces station mode on `ap0` and provides DHCP, not routed Internet or captive-portal sign-in. Boot, AP association, reconnection, wake and physical mute all require device qualification.

## Sources, credits and licenses

* [HuskerMinion/techo5-dot](https://github.com/HuskerMinion/techo5-dot/tree/e842bda8a340029c4b7929188261961d0bfbe79f) provides the installer, slot, scripts and image tools. The builder verifies [dot-v1.0.118](https://github.com/HuskerMinion/techo5-dot/releases/tag/dot-v1.0.118)'s signed manifest and the exact rootfs and rescue package hashes before use. [TECHO5](https://github.com/HuskerMinion/techo5) and [EchoLocal](https://github.com/ygelfand/echolocal) provide the daemon and its foundations. Their MIT notices remain in [LICENSE](../../LICENSE) and [NOTICE](../../NOTICE).
* [Linux stable 6.18.68](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tag/?h=v6.18.68), [LibreEcho-Linux-6.1](https://github.com/aslater3/LibreEcho-Linux-6.1/tree/ac890a53b229db1c624a9c4eb6348e20c11cac43) and [LibreEcho MT8163 connectivity](https://github.com/aslater3/LibreEcho-mt8163-connectivity/tree/768c83b72c6e4d5e64b55a7904ac5a44fb999594) are direct sources. Thanks to aslater3, the LibreEcho contributors, MediaTek, Amazon and the kernel authors. See [patch origins and changes](../biscuit618/README.md#sources-and-licensing), [GPL v2](../biscuit618/COPYING) and each file's notices. [LibreEcho-Platform](https://github.com/aslater3/LibreEcho-Platform/tree/37fc39aa6092491bcb5f12b77a8151179ffd122b/tools/mt8163-arm32/initramfs) supplies the pinned wireless regulatory database and signature, downloaded only for local assembly.
* **Independent implementation:** Echo Refurb Research studied Echo firmware behavior on Biscuit: WMT chip detection, patch requests, audio routing, playback references, array processing and wake inference. Those observations and on-device tests from Echo Refurb OS informed the clean-room WMT dispatcher and the shared DSP and Echo Neural Engine work. This is distinct from adapting the open-source kernel drivers. Neither decompiled firmware listings, Android executables, per-device calibration nor models are shipped in the fork.
* [Alpine Linux 3.24](https://alpinelinux.org/) supplies the rescue base and [hostapd 2.11-r4](https://pkgs.alpinelinux.org/package/v3.24/main/armv7/hostapd). The [BSD notice](../biscuit-hotspot/hostapd.LICENSE) accompanies hostapd in the slot. This repository publishes source only. A local build is not cleared for redistribution by this README: respect each component's terms, include required notices, and provide complete corresponding source including configurations and build scripts for GPL components. Do not redistribute device firmware, calibration or model data without permission.
