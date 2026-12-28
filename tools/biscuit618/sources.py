# SPDX-License-Identifier: MIT
"""Pinned public source archives. Only the fetch command uses the network."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
WORK = Path(os.environ.get("WORK", ROOT / "build/work")).resolve()
CACHE = Path(os.environ.get("CACHE", ROOT / "build/cache")).resolve()
LOCK = json.loads((ROOT / "sources.json").read_text())
QUEUES = {"linux": ("linux-6.18", 40), "conn": ("mt8163-connectivity", 5)}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inputs():
    yield "linux", CACHE / "linux-6.18.68.tar.xz", LOCK["linux"]["url"]
    spec = LOCK["conn"]
    yield ("conn", CACHE / "LibreEcho-mt8163-connectivity.tar.gz",
           f"https://codeload.github.com/{spec['repo']}/tar.gz/{spec['commit']}")


def archives(fetch):
    if fetch:
        CACHE.mkdir(parents=True, exist_ok=True)
    for key, path, url in inputs():
        expected = LOCK[key]["sha256"]
        if fetch and not path.exists():
            print(f"Fetching {url}", flush=True)
            with tempfile.NamedTemporaryFile(dir=CACHE) as f:
                subprocess.run(["curl", "--fail", "--location", "--proto", "=https",
                                "--silent", "--show-error", url], stdout=f, check=True)
                require(digest(Path(f.name)) == expected, f"wrong SHA-256 for {url}")
                os.link(f.name, path)
        else:
            require(path.is_file() and digest(path) == expected, f"missing or corrupt: {path}")
        print(f"Verified {path.name}", flush=True)


def check():
    for name, expected in LOCK["inputs"].items():
        require(digest(ROOT / name) == expected, f"source drift: {name}")
    queues = {}
    for key, (name, count) in QUEUES.items():
        directory = ROOT / "patches" / name
        series = (directory / "series").read_text().splitlines()
        require(len(series) == count and all(Path(p).name == p and p.startswith(f"{i:04d}-")
                and p.endswith(".patch") for i, p in enumerate(series, 1)), f"invalid {name} series")
        require({p.name for p in directory.iterdir()} == {"series", *series}, f"extra/missing {name} files")
        sums = "".join(f"{digest(directory / p)}  {p}\n" for p in ["series", *series])
        require(hashlib.sha256(sums.encode()).hexdigest() == LOCK[key]["queue_sha256"],
                f"patch drift: {name}")
        queues[key] = [directory / p for p in series]
        print(f"Verified {count} {name} patches")
    return queues


def prepare(queues):
    require(not WORK.exists() or not any(WORK.iterdir()), "use an empty WORK directory")
    archives(False)
    # Git must not discover a parent checkout and silently skip every path.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(WORK))
    for key, path, _ in inputs():
        dest = WORK / key
        dest.mkdir(parents=True)
        subprocess.run(["tar", "-xf", path, "--strip-components=1", "-C", dest], check=True)
        for patch in queues[key]:
            subprocess.run(["git", "apply", "--whitespace=nowarn", patch], cwd=dest, env=env, check=True)
        print(f"Applied {len(queues[key])} patches to {key}", flush=True)
    require((WORK / "linux/arch/arm/configs/mt8163_biscuit_arm32_defconfig").is_file(),
            "missing Biscuit defconfig")
    (WORK / "prepared").write_text(digest(ROOT / "sources.json"))


if __name__ == "__main__":
    queues = check()
    match sys.argv[1:]:
        case ["check"]:
            pass
        case ["fetch"]:
            archives(True)
        case ["prepare"]:
            prepare(queues)
        case ["prepared"]:
            marker = WORK / "prepared"
            require(marker.is_file() and marker.read_text() == digest(ROOT / "sources.json"),
                    "run prepare in a fresh WORK first")
        case _:
            raise SystemExit("use check, fetch, prepare or prepared")
