#!/usr/bin/env python3
"""Build a matched Biscuit slot, kernel and rescue ramdisk. Never write a device."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
LINUX = TOOLS / 'linux'
PORTAL = TOOLS / 'biscuit-hotspot'
sys.path[:0] = [str(TOOLS), str(LINUX), str(PORTAL)]
import dotimage
import mkimage
import stage_hostapd
import techo5lib

VERSION = 'v1.0.0-dev.1'
RELEASE = 'https://github.com/HuskerMinion/techo5-dot/releases/download/dot-v1.0.118/'
DATABASE = ('https://raw.githubusercontent.com/aslater3/LibreEcho-Platform/'
            '37fc39aa6092491bcb5f12b77a8151179ffd122b/tools/mt8163-arm32/initramfs/')
SLOT = 'techo5-dot-rootfs-v1.0.118.tar.gz'
APKS = 'techo5-dot-rescue-apks.tar'
KERNEL = 'techo5-dot-kernel-618-biscuit.zImage-dtb'
PINS = {
    'manifest.json': '2fb342bf49b5bac065d835c23c99421b191478c25906b2e0bafc27378349d5c6',
    'manifest.json.sig': 'cf7e7999ac322fd2214a48b3e24cb465cbc4988bd6f641aa4b542b0d511d1e53',
    SLOT: 'a0e4428c00afd0549789037705a6563233e82f0f338031c360b81dbb185672b8',
    APKS: 'da1374ed849e8044cd7b048b50f36bf447c337b0b4714d1947a89a40d0d1d9b0',
    'alpine.tar.gz': techo5lib.ALPINE_SHA256,
    'regulatory.db': '5560f4f0fdac7d1bb2adf8d4d083f39e3bee5ba55192feadadc091df55a813eb',
    'regulatory.db.p7s': '5dd27969661bed1e021ce435f535a53f201705bda14c2dba0db6353d1cdc6fff',
}
DAEMON = 'usr/local/bin/echod'
RUNNER = 'usr/local/sbin/techo5-run'
HOSTAPD = stage_hostapd.BINARY
STARTUP = ('etc/techo5/boot.sh', 'usr/local/sbin/techo5-bt')
WRITERS = ('usr/local/sbin/slotctl', 'usr/local/sbin/techo5-vendor-wake-adopt')


def require(ok, msg):
    if not ok:
        raise SystemExit(msg)


def run(*cmd, **kwargs):
    subprocess.run(cmd, check=True, **kwargs)


def inputs(cache, fetch):
    if fetch:
        cache.mkdir(parents=True, exist_ok=True)
        run(sys.executable, PORTAL / 'stage_hostapd.py', 'fetch', '--cache', cache)
    for name, sha in PINS.items():
        if fetch:
            url = (DATABASE if name.startswith('regulatory.') else RELEASE) + name
            if name == 'alpine.tar.gz':
                url = techo5lib.ALPINE_URL
            techo5lib.download_checked(url, str(cache / name), sha)
        require(techo5lib.hash_file(cache / name) == sha, 'wrong input: ' + name)
    raw = (cache / 'manifest.json').read_bytes()
    techo5lib.verify_manifest(raw, (cache / 'manifest.json.sig').read_bytes())
    release = json.loads(raw)
    require(release['version'] == 'v1.0.118' and release['rootfs']['arm-dot']['sha256'] == PINS[SLOT]
            and release['assets'][APKS]['sha256'] == PINS[APKS], 'Dot release mismatch')


def native(repo, tmp):
    rev = (HERE / 'techo5.rev').read_text().strip()
    # Export the pinned tree, never the user's working copy or untracked inputs.
    source = tmp / 'techo5'
    source.mkdir()
    with subprocess.Popen(['git', '-C', repo, 'archive', rev, 'echod', 'tools/weddle', 'NOTICE', 'LICENSE'],
                          stdout=subprocess.PIPE) as archive:
        run('tar', '-xf', '-', '-C', source, stdin=archive.stdout)
        require(archive.wait() == 0, 'missing pinned techo5 commit: ' + rev)
    for name in ('echo-dsp', 'echo-neural-engine-rs'):
        sibling = repo.parent / name
        require(sibling.is_dir(), f'missing sibling checkout: {sibling}')
        (tmp / name).symlink_to(sibling, target_is_directory=True)
    run('sh', source / 'tools/weddle/build.sh', 'biscuit', tmp / 'native',
        env=dict(os.environ, BISCUIT_HOTSPOT=str(PORTAL), WEDDLE_REVISION=rev[:12],
                 WEDDLE_VERSION=VERSION))


def replace(text, old, new):
    require(text.count(old) == 1, 'unexpected upstream script at ' + old)
    return text.replace(old, new)


def make_slot(tmp, cache, dest):
    # Stage only the shared-library closure needed by the offline APK checker.
    root = tmp / 'root'
    (root / HOSTAPD).parent.mkdir(parents=True)
    with tarfile.open(cache / SLOT) as src:
        for rel in stage_hostapd.LIBRARIES:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(src.extractfile(rel).read())
        # Patch the scripts of the verified slot, not the moving checkout.
        # Upstream main already differs from v1.0.118 in the Bluetooth guard.
        for rel in STARTUP:
            path = tmp / 'tools/linux/rootfs' / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(src.extractfile(rel).read())
        for rel in (*WRITERS, RUNNER):
            require(src.extractfile(rel).read() == (LINUX / 'rootfs' / rel).read_bytes(), 'slot drift: ' + rel)
        (tmp / 'busybox.static').write_bytes(src.extractfile('bin/busybox.static').read())
    run(sys.executable, PORTAL / 'stage_hostapd.py', 'stage', '--cache', cache, '--rootfs', root)
    run(sys.executable, PORTAL / 'stage_hostapd.py', 'verify', '--rootfs', root)
    runner = replace((LINUX / 'rootfs' / RUNNER).read_text(), 'exec /usr/local/bin/echod run', '''cd / || exit 1
mkdir -p /run/techo5/voice || exit 1
export TECHO5_EXCLUSIVE_ASP=biscuit TECHO5_EXCLUSIVE_ASP_STRICT=biscuit
export TECHO5_BISCUIT_SETUP=1 TECHO5_VOICE_HEALTH=/run/techo5/voice/health
exec /usr/local/bin/echod run''')
    (tmp / 'runner').write_text(runner)
    run('sh', '-n', tmp / 'runner')
    (tmp / 'release').write_text(f'techo5-dot {VERSION} (Biscuit owner, upstream v1.0.118)\n')
    added = {RUNNER: tmp / 'runner', DAEMON: tmp / 'native/echod', HOSTAPD: root / HOSTAPD,
             'etc/techo5-release': tmp / 'release'}
    with tarfile.open(cache / SLOT, 'r|gz') as src, dest.open('wb') as output, gzip.GzipFile(
            filename='', mode='wb', mtime=0, fileobj=output, compresslevel=3) as gz, \
            tarfile.open(fileobj=gz, mode='w|') as dst:
        for member in src:
            require(member.name != HOSTAPD, 'upstream already ships hostapd')
            if member.name in added:
                path = added[member.name]
                require(member.isfile(), 'not a regular file: ' + member.name)
                member.size = path.stat().st_size
                with path.open('rb') as data:
                    dst.addfile(member, data)
            else:
                dst.addfile(member, src.extractfile(member) if member.isfile() else None)
        for rel, path, mode in [(HOSTAPD, added[HOSTAPD], 0o755),
                                ('usr/share/licenses/hostapd/LICENSE', PORTAL / 'hostapd.LICENSE', 0o644),
                                ('usr/share/licenses/owner/NOTICE', tmp / 'techo5/NOTICE', 0o644),
                                ('usr/share/licenses/owner/LICENSE', tmp / 'techo5/LICENSE', 0o644),
                                ('usr/share/licenses/owner/echo-dsp.LICENSE', tmp / 'echo-dsp/LICENSE', 0o644),
                                ('usr/share/licenses/owner/ene.LICENSE', tmp / 'echo-neural-engine-rs/LICENSE', 0o644)]:
            member = tarfile.TarInfo(rel)
            member.size, member.mode = path.stat().st_size, mode
            with path.open('rb') as data:
                dst.addfile(member, data)
    with tarfile.open(dest) as slot:
        bridge = slot.getmember('usr/local/bin/btbridge')
        require(bridge.islnk() and bridge.linkname == DAEMON, 'lost shared btbridge executable')
        sums = []
        for rel in (*added, *STARTUP, *WRITERS):
            digest = hashlib.file_digest(slot.extractfile(rel), 'sha256').hexdigest()
            original = (tmp / 'tools/linux' if rel in STARTUP else LINUX) / 'rootfs' / rel
            require(digest == techo5lib.hash_file(added.get(rel, original)), 'wrong slot: ' + rel)
            sums.append(f'{digest}  {rel}\n')
        return ''.join(sums).encode()


def startup(tmp):
    linux = tmp / 'tools/linux'
    shutil.copyfile(LINUX / 'init', linux / 'init')
    run('git', 'apply', HERE / 'techo5.patch', cwd=tmp,
        env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(tmp.parent)))
    init = linux / 'init'
    text = init.read_text()
    # This build is for local trials, not an unattended persistent installer.
    first = text.index('# --- The bootloader message that brings')
    last = text.index('export PATH=', first)
    init.write_text(text[:first] + text[last:])
    boot = linux / 'rootfs' / STARTUP[0]
    text = boot.read_text()
    net, ssh, clock, users, bt = [text.index(anchor) for anchor in (
        '# --- The network:', '# --- SSH belongs', '# The clock starts in 1970',
        "# --- The services' own users", '# --- Bluetooth, in the background')]
    # Prepare mutable files before sealing; keep upstream's SSH switch authoritative.
    text = text[:net] + text[ssh:clock] + text[users:bt] + '''"$BISCUIT/seal" || {
    say "storage policy failed; withholding network and daemon readiness"
    ( $BB sleep 60; biscuit_failed ) &
    exit 1
}
''' + text[net:ssh] + text[clock:users] + text[bt:]
    boot.write_text(replace(text, '&& biscuit_ready &&', '''&& biscuit_ready &&
        $BB grep -q "^$p2 [0-9]* strict-exclusive$" /run/techo5/voice/health &&'''))
    return linux


def ramdisk(tmp, cache, kernel, slot_sums):
    c = mkimage.Cpio()
    c.dir('dev')
    for name, major, minor in [('console', 5, 1), ('null', 1, 3), ('kmsg', 1, 11)]:
        c.chardev('dev/' + name, major, minor, 0o666 if name == 'null' else 0o600)
    for d in ('proc', 'sys', 'tmp', 'run', 'data', 'android'):
        c.dir(d, 0o1777 if d == 'tmp' else 0o755)
    c.add_tar(cache / 'alpine.tar.gz')
    with tarfile.open(cache / APKS) as src:
        names = sorted((LINUX / 'packages-rescue.txt').read_text().split())
        require(sorted(src.getnames()) == names, 'wrong rescue APKs')
        for name in names:
            path = tmp / name
            path.write_bytes(src.extractfile(name).read())
            c.add_tar(path, skip_dotfiles=True)

    def put(name, data, mode=0o644):
        require(name not in c.seen, 'duplicate rescue path: ' + name)
        c.add_parents(name)
        c.file(name, data, mode)

    def script(name, path):
        run('sh', '-n', path)
        put(name, path.read_bytes(), 0o755)

    put('bin/busybox.static', (tmp / 'busybox.static').read_bytes(), 0o755)
    put('etc/mdev.conf', (LINUX / 'rootfs/etc/mdev.conf').read_bytes())
    for name in ('slotctl', 'techo5-net', 'wifi-set', 'to-twrp', 'techo5-firewall'):
        rel = 'usr/local/sbin/' + name
        script(rel, LINUX / 'rootfs' / rel)
    for db in ('regulatory.db', 'regulatory.db.p7s'):
        put('lib/firmware/' + db, (cache / db).read_bytes())
    linux = startup(tmp)
    script('init', linux / 'init')
    for rel in STARTUP:
        script('biscuit/' + Path(rel).name, linux / 'rootfs' / rel)
    script('biscuit/start.sh', HERE / 'start.sh')
    for name in ('seal', 'store-rw'):
        script('biscuit/' + name, HERE / f'native-{name}.sh')
    product, = (key for key, board in dotimage.BOARD_TYPE_IDS.items() if board == 'biscuit')
    put('biscuit/product.sha256', hashlib.sha256(product.encode()).hexdigest().encode())
    put('biscuit/slot.sha256', slot_sums)
    for path in sorted((kernel / 'biscuit').iterdir()):
        put('biscuit/' + path.name, path.read_bytes(), 0o755 if path.name == 'wmt_bringup' else 0o644)
    raw = c.finish()
    names = set(mkimage.verify_cpio(raw))
    require({'init', 'bin/busybox', 'bin/busybox.static', 'sbin/wpa_supplicant', 'biscuit/wmt_bringup',
             'biscuit/audio.load', 'biscuit/radio.load', 'biscuit/slot.sha256'} <= names, 'incomplete rescue')
    require({p for p in names if p.startswith('lib/firmware/')} ==
            {'lib/firmware/regulatory.db', 'lib/firmware/regulatory.db.p7s'}, 'unexpected firmware')
    return gzip.compress(raw, compresslevel=6, mtime=0)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cache', type=Path, required=True)
    ap.add_argument('--fetch-only', action='store_true')
    ap.add_argument('--techo5', type=Path)
    ap.add_argument('--kernel', type=Path, help='verified biscuit618 out directory')
    ap.add_argument('--out', type=Path)
    args = ap.parse_args()
    cache = args.cache.resolve()
    if args.fetch_only:
        inputs(cache, True)
        return
    require(args.kernel and args.out and args.techo5, 'build needs --kernel, --techo5 and --out')
    require(not args.out.exists(), 'output must not already exist')
    inputs(cache, False)
    kernel = args.kernel.resolve()
    run(sys.executable, '-B', TOOLS / 'biscuit618/artifacts.py', 'verify-out', kernel)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as scratch:
        tmp = Path(scratch).resolve()
        dest = tmp / 'out'
        dest.mkdir()
        native(args.techo5.resolve(), tmp)
        sums = make_slot(tmp, cache, dest / 'slot.tgz')
        (dest / 'initramfs.gz').write_bytes(ramdisk(tmp, cache, kernel, sums))
        shutil.copyfile(kernel / KERNEL, dest / KERNEL)
        (dest / 'SHA256SUMS').write_text(''.join(f'{techo5lib.hash_file(p)}  {p.name}\n'
                                                 for p in sorted(dest.iterdir())))
        dest.rename(args.out)


if __name__ == '__main__':
    main()
