"""Package an owner-supplied Radar daemon and assets into a local slot, never a boot image."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

SIBLINGS = Path(__file__).resolve().parents[3]
VERSION = 'v1.0.0-dev.1'
ROOTFS = '1a31ff3508a585b6fadf0f3376b5c15656cf295887fcaa53049293f88e12b15a'
# Original Odyssey bundle: both graphs, manifest, scorer configs and all sidecars.
MODEL_SHA = '7eb5db0b7a70083bfa353c502667d731d79da36aa44fc9926fc168ab53b660f4'
CAL = SIBLINGS / 'echo-dsp/crates/echo-platform/profiles/radar.wola-calibration.json'
CAL_SHA = 'c8a081ba2d858a0b08f6f7fa3f286259ffd9c00dff79f722594dda4a626ec8ac'
LAUNCH = b'''# Keep Viper's cwd search away from the extensionless echod executable.
cd / || exit 1
mkdir -p /run/techo5/voice || exit 1
# echod creates /run/techo5/board after exec. Use the same IDME check as boot.sh.
[ "$({ $BB cat /proc/idme/device_type_id || $BB cat /proc/device-tree/idme/device_type_id/value; } 2>/dev/null | $BB tr -d '\\000\\n')" = A7WXQPH584YP ] &&
    [ "$($BB uname -r)" = 6.18.65-techo5-radar ] || {
    echo "Radar audio: wrong device or kernel" >&2
    exit 1
}
# Keep schedutil and thermal limits; use only an advertised operating point.
policy=/sys/devices/system/cpu/cpu0/cpufreq
if [ "$(cat "$policy/scaling_governor")" = schedutil ] &&
   [ "$(cat "$policy/scaling_min_freq")" = 600000 ] &&
   [ "$(cat "$policy/scaling_max_freq")" -ge 871000 ] &&
   grep -qw 871000 "$policy/scaling_available_frequencies"; then
    echo 871000 > "$policy/scaling_min_freq" || echo "Radar audio: cannot reserve CPU headroom" >&2
fi
export TECHO5_EXCLUSIVE_ASP=radar TECHO5_EXCLUSIVE_ASP_STRICT=radar
export TECHO5_ENE_DIR=/usr/share/techo5/odyssey TECHO5_ENE_STOP_MODE=native
export TECHO5_ASSET_ROOT=/usr/share/techo5/radar TECHO5_RADAR_ODYSSEY_PAIRED=1
export TECHO5_CALIBRATION_PROFILE=$TECHO5_ASSET_ROOT/cal.json
'''


def check(path, expected):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError(f'unexpected SHA-256: {path}')


def package(stock, daemon, qualified_sha, models, assets, output):
    check(stock, ROOTFS)
    check(daemon, qualified_sha)
    policy = SIBLINGS / 'techo5/tools/weddle/update_policy.py'
    subprocess.run([sys.executable, '-B', policy, 'verify', daemon], check=True)
    check(CAL, CAL_SHA)
    extra = {'radar/cal.json': CAL,
             'licenses/NOTICE': SIBLINGS / 'techo5/NOTICE',
             'licenses/LICENSE': SIBLINGS / 'techo5/LICENSE',
             'licenses/echo-dsp.LICENSE': SIBLINGS / 'echo-dsp/LICENSE',
             'licenses/ene.LICENSE': SIBLINGS / 'echo-neural-engine-rs/LICENSE'}
    bank = json.loads(CAL.read_bytes())['capture']['beamformer']
    for key in ('fbfv2', 'wola_proto'):
        name = Path(bank[key + '_path']).name
        check(assets / name, bank[key + '_sha256'])
        extra['radar/' + name] = assets / name
    # Keep the private archive owner-readable only. Publish without replacing an existing file.
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        staged = Path(scratch) / 'slot.tgz'
        with staged.open('xb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            write_slot(stock, daemon, extra, models, stream)
        os.link(staged, output)


class _HashedReader:
    """Hash the bytes tarfile actually consumes, not a separate read of the path."""

    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()

    def read(self, size):
        data = self.source.read(size)
        self.digest.update(data)
        return data


def _add_models(dst, models, expected):
    if models.is_symlink() or not models.is_dir():
        raise ValueError(f'expected a local model directory: {models}')
    inventory = hashlib.sha256()
    # Match the bundle digest's component-wise path order and binary file hashes.
    for path in sorted(models.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'unsupported model link: {path}')
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f'unsupported model entry: {path}')
        name = path.relative_to(models).as_posix()
        member = tarfile.TarInfo('usr/share/techo5/odyssey/' + name)
        member.mode = 0o600
        with path.open('rb') as src:
            member.size = os.fstat(src.fileno()).st_size
            reader = _HashedReader(src)
            dst.addfile(member, reader)
        inventory.update(name.encode('utf-8') + b'\0')
        inventory.update(reader.digest.digest())
    if inventory.hexdigest() != expected:
        raise ValueError(f'unexpected Odyssey bundle SHA-256: {models}')


def write_slot(stock, daemon, extra, models, stream):
    binary, run, release = 'usr/local/bin/echod', 'usr/local/sbin/techo5-run', 'etc/techo5-release'
    pending = {binary, run, release}
    with (tarfile.open(stock, 'r|gz') as src,
          gzip.GzipFile(filename='', fileobj=stream, mode='wb', compresslevel=3, mtime=0) as gz,
          tarfile.open(fileobj=gz, mode='w|', format=tarfile.GNU_FORMAT) as dst):
        for m in src:
            f = src.extractfile(m) if m.isfile() else None
            if m.name not in pending:
                dst.addfile(m, f)
                continue
            pending.remove(m.name)
            if m.name == binary:
                m.size = daemon.stat().st_size
                with daemon.open('rb') as exe:
                    dst.addfile(m, exe)
                continue
            if m.name == run:
                data = f.read()
                marker = b'exec /usr/local/bin/echod run'
                if data.count(marker) != 1:
                    raise ValueError('unexpected supervisor')
                data = data.replace(marker, LAUNCH + marker)
                subprocess.run(['sh', '-n'], input=data, check=True)
            else:
                data = f'techo5-dot {VERSION} (Radar owner, upstream v1.0.120)\n'.encode()
            m.size = len(data)
            dst.addfile(m, io.BytesIO(data))
        if pending:
            raise ValueError(f'incomplete rootfs: {pending}')
        _add_models(dst, models, MODEL_SHA)
        for name, path in extra.items():
            m = tarfile.TarInfo('usr/share/techo5/' + name)
            m.size = path.stat().st_size
            m.mode = 0o644 if name.startswith('licenses/') else 0o600
            with path.open('rb') as f:
                dst.addfile(m, f)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('stock', 'daemon', 'qualified_sha', 'models', 'assets', 'output'):
        parser.add_argument(arg, type=str if arg == 'qualified_sha' else Path)
    package(**vars(parser.parse_args()))
