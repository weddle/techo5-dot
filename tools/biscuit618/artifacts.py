# SPDX-License-Identifier: MIT
"""Inspect a Biscuit Kbuild output and stage only kernel-side artifacts."""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from sources import ROOT, WORK, check, digest, require

KERNEL = WORK / "kernel"
BOOT = KERNEL / "arch/arm/boot"
OUT = WORK / "out"
RELEASE = "6.18.68-techo5-biscuit"
BLOB = "techo5-dot-kernel-618-biscuit.zImage-dtb"
RADIO = ("mt8163_wmt_detect", "mt8163_btif", "mt8163_stp_wmt",
         "mt8163_stp_bt", "mt8163_wmt_wifi", "mt8163_wlan")
AUDIO = ("amzn-mt-spi-pcm", "snd-soc-mt8163", "snd-soc-mt8163-radar-puffin", "biscuit_h2w")
CROSS = os.environ.get("CROSS_COMPILE", "arm-linux-gnueabihf-")


def run(*args):
    return subprocess.check_output(args, text=True, env=dict(os.environ, LC_ALL="C")).strip()


def arm_elf(path, kind):
    with path.open("rb") as f:
        header = f.read(52)
        require(len(header) == 52 and header[:7] == b"\x7fELF\x01\x01\x01" and
                struct.unpack_from("<HH", header, 16) == (kind, 40) and header[39] == 5,
                f"{path}: expected little-endian ARM ELF32 EABI5")
        if kind == 2:
            # ELF32 executable: no PT_INTERP or PT_DYNAMIC in the program table.
            offset, = struct.unpack_from("<I", header, 28)
            size, count = struct.unpack_from("<HH", header, 42)
            require(size == 32 and count > 0, "missing WMT program table")
            f.seek(offset)
            for _ in range(count):
                entry = f.read(size)
                require(len(entry) == size and struct.unpack_from("<I", entry)[0] not in (2, 3),
                        "expected a static WMT loader")


def check_magic(magic):
    require(magic.startswith(RELEASE + " ") and {"ARMv7", "SMP", "preempt", "modversions"}
            <= set(magic.split()), f"unexpected vermagic: {magic}")


def modules():
    order = (WORK / "conn/modules.load").read_text().splitlines()
    names = [s.partition("#")[0].strip().removesuffix(".ko") for s in order]
    require(tuple(filter(None, names)) == RADIO, "unexpected CONSYS order")
    files = {}
    exports = {}
    for directory in (KERNEL, WORK / "conn", WORK / "jack"):
        for path in directory.rglob("*.ko"):
            require(path.stem in RADIO + AUDIO and path.stem not in files and not path.is_symlink(),
                    f"foreign or duplicate module: {path}")
            files[path.stem] = path
        for line in (directory / "Module.symvers").read_text().splitlines():
            crc, symbol, owner = line.split()[:3]
            exports[symbol] = int(crc, 16), Path(owner).name.replace("-", "_")
    require(set(files) == set(RADIO + AUDIO), "incomplete module set")
    magic = run("modinfo", "-F", "vermagic", files[RADIO[0]])
    check_magic(magic)
    loaded = set()
    for name in RADIO + AUDIO:
        path = files[name]
        arm_elf(path, 1)
        ident = name.replace("-", "_")
        require(run("modinfo", "-F", "name", path) == ident and
                run("modinfo", "-F", "vermagic", path) == magic, f"{name}: name or vermagic mismatch")
        depends = run("modinfo", "-F", "depends", path).replace("-", "_")
        versions = {symbol: int(crc, 16) for crc, symbol in
                    (s.split() for s in run("modprobe", "--show-modversions", path).splitlines())}
        imports = {s.split()[1] for s in run(CROSS + "nm", "-u", path).splitlines() if s.split()[0] == "U"}
        require(imports | {"module_layout"} == versions.keys(), f"{name}: unversioned import")
        providers = set()
        for symbol, crc in versions.items():
            require(symbol in exports and exports[symbol][0] == crc, f"{name}: wrong CRC for {symbol}")
            providers.add(exports[symbol][1])
        require(providers - {"vmlinux"} == set(filter(None, depends.split(","))) <= loaded,
                f"{name}: dependencies or load order mismatch")
        loaded.add(ident)
    require(run("modinfo", "-F", "firmware", files[AUDIO[0]]) == "i2s_to_spi_v34.bin",
            "unexpected FPGA firmware requirement")
    print(f"Verified {len(loaded)} modules, symbol CRCs and load order: {magic}")
    return files


def check_image(zimage):
    require(struct.unpack_from("<III", zimage, 36) == (0x016f2818, 0, len(zimage)), "not a bare ARM zImage")
    raw = zlib.decompress(memoryview(zimage)[zimage.index(b"\x1f\x8b\x08"):], 31)
    config = zlib.decompress(memoryview(raw)[raw.index(b"IKCFG_ST") + 8:], 31)
    require(f"Linux version {RELEASE} ".encode() in raw, "unexpected kernel release")
    lines = set(config.decode().splitlines())
    for line in (ROOT / "biscuit.fragment").read_text().splitlines():
        if line.startswith(("CONFIG_", "# CONFIG_")):
            require(line in lines, f"missing kernel requirement: {line}")
    for option in ("ARM", "AEABI", "BASIC_MODVERSIONS", "BLK_DEV_INITRD", "MMC_MTK", "EXT4_FS",
                   "USB_CONFIGFS_ACM", "SND_JACK_INPUT_DEV", "AMZ_PRIVACY", "MTK_THERMAL", "FW_LOADER",
                   "MTK_MT8163_CONSYS_HOST", "CFG80211", "CFG80211_WEXT", "BT", "PACKET"):
        require(f"CONFIG_{option}=y" in lines, f"missing kernel support for {option}")
    return config


def kernel_blob():
    zimage = (BOOT / "zImage").read_bytes()
    require(check_image(zimage) == (KERNEL / ".config").read_bytes(), "embedded config mismatch")
    trees = []
    for suffix, version in (("", "evt"), ("-minevt", "min_evt")):
        path = BOOT / f"dts/mediatek/libreecho-biscuit-puffin{suffix}.dtb"
        data = path.read_bytes()
        require(struct.unpack_from(">II", data) == (0xd00dfeed, len(data)) and len(data) <= 65536,
                f"invalid FDT extent: {path}")
        require(run("fdtget", "-t", "s", path, "/", "compatible").split() ==
                ["amazon,biscuit-puffin", "libreecho,biscuit-puffin", "mediatek,mt8163"] and
                run("fdtget", "-t", "s", path, "/", "version") == version, f"wrong Biscuit {version} tree")
        reserve = "/reserved-memory/consys-reserve-memory@5f600000"
        require(run("fdtget", "-t", "x", path, reserve, "reg") == "0 5f600000 0 200000" and
                "no-map" in run("fdtget", "-p", path, reserve).split(), "unexpected CONSYS reservation")
        trees.append(data)
    return b"".join([zimage, *trees])


def payload(kernel, loader, files):
    result = {BLOB: kernel, "biscuit/wmt_bringup": loader}
    for group, names in (("radio", RADIO), ("audio", AUDIO)):
        result[f"biscuit/{group}.load"] = "".join(name + "\n" for name in names).encode()
        for name in names:
            result[f"biscuit/{name}.ko"] = files[name]
    return result


def verify(directory, files):
    names = {p.relative_to(directory).as_posix() for p in directory.rglob("*")}
    require(names == {"biscuit", "SHA256SUMS", *files} and not (directory / "biscuit").is_symlink(),
            "unexpected or missing staged files")
    sums = []
    for name, source in files.items():
        path = directory / name
        require(not path.is_symlink() and path.is_file(), f"invalid file: {name}")
        actual = digest(path)
        if source != path:
            expected = digest(source) if isinstance(source, Path) else hashlib.sha256(source).hexdigest()
            require(actual == expected, f"changed {name}")
        sums.append(f"{actual}  {name}\n")
    manifest = directory / "SHA256SUMS"
    require(not manifest.is_symlink() and manifest.read_bytes() == "".join(sums).encode(), "wrong SHA256SUMS")
    require(os.access(directory / "biscuit/wmt_bringup", os.X_OK), "WMT loader is not executable")


def root_properties(tree):
    # Only the root node is needed to distinguish evt from min_evt.
    pos, strings = struct.unpack_from(">II", tree, 8)
    require(tree[pos:pos + 8] == b"\0\0\0\1\0\0\0\0", "missing FDT root")
    pos += 8
    props = {}
    while True:
        token, = struct.unpack_from(">I", tree, pos)
        pos += 4
        if token == 4:  # FDT_NOP
            continue
        if token != 3:  # FDT_PROP
            return props
        size, offset = struct.unpack_from(">II", tree, pos)
        pos += 8
        start = strings + offset
        name = tree[start:tree.index(b"\0", start)]
        props[name] = tree[pos:pos + size]
        pos += (size + 3) & ~3


def verify_out(directory):
    """Check a transported payload without Kbuild, kmod, dtc or a cross compiler."""
    loader = directory / "biscuit/wmt_bringup"
    files = {name: directory / f"biscuit/{name}.ko" for name in RADIO + AUDIO}
    verify(directory, payload(directory / BLOB, loader, files))
    arm_elf(loader, 2)
    magic = None
    for name, path in files.items():
        arm_elf(path, 1)
        data = path.read_bytes()
        ident = name.replace("-", "_").encode()
        require(b"name=" + ident + b"\0" in data, f"wrong module: {name}")
        start = data.index(b"vermagic=") + len(b"vermagic=")
        current = data[start:data.index(b"\0", start)].decode()
        if magic is None:
            check_magic(current)
            magic = current
        require(current == magic, f"wrong vermagic: {name}")

    # No dtc installation is needed on the receiving host.
    blob = (directory / BLOB).read_bytes()
    pos, = struct.unpack_from("<I", blob, 44)
    check_image(blob[:pos])
    for revision in (b"evt", b"min_evt"):
        tag, size = struct.unpack_from(">II", blob, pos)
        require(tag == 0xd00dfeed and 40 <= size <= 65536 and pos + size <= len(blob), "bad FDT extent")
        props = root_properties(blob[pos:pos + size])
        compatible = b"amazon,biscuit-puffin\0libreecho,biscuit-puffin\0mediatek,mt8163\0"
        require(props.get(b"compatible") == compatible and props.get(b"version") == revision + b"\0",
                "wrong board or DTB order")
        pos += size
    require(pos == len(blob), "unexpected data after min_evt DTB")
    print(f"Verified transported {RELEASE} payload in {directory}")


def stage(files):
    require(not OUT.exists(), f"refusing to replace {OUT}")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        dest = Path(tmp) / "out"
        (dest / "biscuit").mkdir(parents=True)
        with (dest / "SHA256SUMS").open("w") as manifest:
            for name, source in files.items():
                path = dest / name
                if isinstance(source, Path):
                    shutil.copy(source, path)
                else:
                    path.write_bytes(source)
                manifest.write(f"{digest(path)}  {name}\n")
        verify(dest, files)
        dest.rename(OUT)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "verify-out":
        verify_out(Path(sys.argv[2]))
        sys.exit(0)
    require(sys.argv[1:] in (["stage"], ["verify"]), "use stage, verify or verify-out DIRECTORY")
    check()
    loader = WORK / "wmt_bringup"
    arm_elf(loader, 2)
    files = payload(kernel_blob(), loader, modules())
    if sys.argv[1] == "stage":
        stage(files)
    else:
        verify(OUT, files)
    print(f"Verified {BLOB}, WMT and module payload in {OUT}")
