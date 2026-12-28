#!/usr/bin/env python3
"""Fetch the Dot 3's Alpine armv7 hostapd, or stage/verify it offline for Biscuit.

    python3 stage_hostapd.py fetch --cache "$CACHE"
    python3 stage_hostapd.py stage --cache "$CACHE" --rootfs "$DOT_ROOTFS"
    python3 stage_hostapd.py verify --rootfs "$DOT_ROOTFS"

Use an extracted Dot image before repacking. Skip fetch if CACHE already points
at the Dot 3's apks-donut-dot directory. No target binaries are run. Only
usr/sbin/hostapd is added; include the hostapd BSD notice when redistributing.
"""

import argparse
import hashlib
import io
import os
from pathlib import Path
import stat
import struct
import tarfile
import tempfile
import urllib.request


# Alpine v3.24 main, BSD-3-Clause. Also listed in tools/linux/packages-donut.txt.
APK = 'hostapd-2.11-r4.apk'
URL = 'https://dl-cdn.alpinelinux.org/alpine/v3.24/main/armv7/' + APK
APK_SHA256 = 'f932ff857358b3b800c8523217a5aba196c2988bf09e20bae2da5ddd66979efe'
BINARY = 'usr/sbin/hostapd'
BINARY_SHA256 = '3058fec9e998579af47cda0daa0a6b303b8987943f136b8a9c85e03336c8141a'
# PT_INTERP and DT_NEEDED of this exact executable. Supplied by the Dot image.
LIBRARIES = ('lib/ld-musl-armhf.so.1', 'lib/libc.musl-armv7.so.1', 'usr/lib/libcrypto.so.3',
             'usr/lib/libnl-3.so.200', 'usr/lib/libnl-genl-3.so.200', 'usr/lib/libssl.so.3')


def checked(data, digest, name):
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'{name}: SHA-256 mismatch')
    return data


def atomic_write(path, data, mode):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        source = Path(tmp) / path.name
        source.write_bytes(data)
        source.chmod(mode)
        os.replace(source, path)


def package(cache, fetch=False):
    path = cache / APK
    if fetch and not path.exists():
        with urllib.request.urlopen(URL, timeout=30) as response:
            data = checked(response.read(), APK_SHA256, APK)
        cache.mkdir(parents=True, exist_ok=True)
        atomic_write(path, data, 0o644)
        return data
    return checked(path.read_bytes(), APK_SHA256, APK)


def executable(data):
    # APK v2 concatenates gzip-compressed tar streams. Read only the pinned
    # regular file, not the package's configuration, init scripts or symlinks.
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz', ignore_zeros=True) as archive:
        member = archive.getmember(BINARY)
        if not member.isfile():
            raise ValueError(f'{BINARY}: not a regular file')
        return checked(archive.extractfile(member).read(), BINARY_SHA256, BINARY)


def destination(rootfs):
    root = rootfs.resolve(strict=True)
    if root == root.parent or rootfs.is_symlink():
        raise ValueError('expected an extracted rootfs, not / or a symlink')
    for name in LIBRARIES:
        library = (root / name).resolve(strict=True)
        if root not in library.parents or not library.is_file():
            raise ValueError(f'{name}: expected a library inside the rootfs')
        with library.open('rb') as f:
            header = f.read(52)
        # ELF32 little-endian, EM_ARM, EABI5, hard float.
        if (len(header) != 52 or header[:6] != b'\x7fELF\x01\x01' or header[18:20] != b'\x28\x00'
                or struct.unpack_from('<I', header, 36)[0] & 0xff000600 != 0x05000400):
            raise ValueError(f'{name}: expected an ARM hard-float library')
    dest = root / BINARY
    if dest.parent.resolve(strict=True) != dest.parent or dest.is_symlink():
        raise ValueError(f'{BINARY}: refusing symlinked destination')
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='action', required=True)
    fetch = commands.add_parser('fetch', help='download and verify the pinned APK')
    stage = commands.add_parser('stage', help='stage only usr/sbin/hostapd into an extracted Dot rootfs')
    verify = commands.add_parser('verify', help='check the staged binary and its runtime libraries')
    for cmd in (fetch, stage):
        cmd.add_argument('--cache', type=Path, required=True)
    for cmd in (stage, verify):
        cmd.add_argument('--rootfs', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'fetch':
            package(args.cache, fetch=True)
            print('Verified', args.cache / APK)
            return
        dest = destination(args.rootfs)
        if args.action == 'stage':
            atomic_write(dest, executable(package(args.cache)), 0o755)
            print('Staged', dest)
        else:
            if not dest.is_file() or stat.S_IMODE(dest.stat().st_mode) != 0o755:
                raise ValueError(f'{dest}: expected a regular executable with mode 0755')
            checked(dest.read_bytes(), BINARY_SHA256, BINARY)
            print('Verified', dest)
    except (ValueError, OSError, tarfile.TarError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
