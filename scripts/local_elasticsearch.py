"""Project-local, loopback-only Elasticsearch for issue #7; no global installation."""
import argparse
import hashlib
import json
import os
import shutil
import signal
import struct
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".cache/elasticsearch"
VERSION = "8.17.10"
CLUSTER_NAME = "skill-routing-experiment"
ARCHIVE = LOCAL / ("elasticsearch-" + VERSION + "-darwin-aarch64.tar.gz")
DIST = LOCAL / ("elasticsearch-" + VERSION)
URL = "https://artifacts.elastic.co/downloads/elasticsearch/" + ARCHIVE.name
LIMIT = 5_000_000_000


def size():
    return sum(p.stat().st_size for directory in (".venv", ".models", ".cache")
               for p in (ROOT / directory).rglob("*") if p.is_file())


def install():
    LOCAL.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(URL, method="HEAD"), timeout=60) as response:
        compressed = int(response.headers["Content-Length"])
    with urllib.request.urlopen(urllib.request.Request(URL, headers={"Range": "bytes=-4"}), timeout=60) as response:
        if response.status != 206:
            raise RuntimeError("cannot estimate official archive size; stop for user review")
        unpacked = struct.unpack("<I", response.read(4))[0]
    projected = (size() + (0 if ARCHIVE.exists() else compressed)
                 + (0 if (DIST / "bin/elasticsearch").exists() else unpacked) + 200_000_000)
    if projected > LIMIT:
        raise RuntimeError("projected total exceeds 5 GB; ask user before proceeding: " + str(projected))
    print(json.dumps({"projected_bytes_with_200MB_index_reserve": projected,
                      "compressed_bytes": compressed, "tar_bytes": unpacked}), flush=True)
    expected = urllib.request.urlopen(URL + ".sha512", timeout=60).read().decode().split()[0]
    digest = hashlib.sha512()
    if not ARCHIVE.exists():
        temporary = ARCHIVE.with_suffix(".part")
        with urllib.request.urlopen(URL, timeout=120) as source, temporary.open("wb") as stream:
            copied = 0
            while True:
                chunk = source.read(4 * 1024 * 1024)
                if not chunk:
                    break
                stream.write(chunk)
                copied += len(chunk)
                if copied > compressed:
                    raise RuntimeError("archive exceeded declared size")
        os.replace(temporary, ARCHIVE)
    if ARCHIVE.stat().st_size != compressed:
        raise RuntimeError("archive size mismatch")
    with ARCHIVE.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise RuntimeError("official SHA-512 mismatch")
    if not (DIST / "bin/elasticsearch").exists():
        with tarfile.open(ARCHIVE, "r:gz") as archive:
            for member in archive.getmembers():
                target = LOCAL / member.name
                if not target.resolve().is_relative_to(LOCAL.resolve()) or member.isdev():
                    raise RuntimeError("unsafe archive member")
                if member.issym() and not (target.parent / member.linkname).resolve().is_relative_to(LOCAL.resolve()):
                    raise RuntimeError("unsafe archive link")
                if member.islnk() and not (LOCAL / member.linkname).resolve().is_relative_to(LOCAL.resolve()):
                    raise RuntimeError("unsafe archive hardlink")
            archive.extractall(LOCAL)
    report = {"version": VERSION, "url": URL, "sha512": expected, "projected_bytes": projected, "actual_total_bytes": size()}
    (LOCAL / "install.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report), flush=True)


def _running_group_commands(pid):
    # The launcher and server share the new process group, but can exit in either order.
    listing = subprocess.check_output(["ps", "-Aww", "-o", "pgid=,stat=,command="],
                                      text=True, errors="replace")
    commands = []
    for line in listing.splitlines():
        fields = line.split(maxsplit=2)
        if len(fields) >= 2 and fields[0] == str(pid) and not fields[1].startswith("Z"):
            commands.append(fields[2] if len(fields) == 3 else "")
    return commands


def start():
    if not (DIST / "bin/elasticsearch").exists():
        raise RuntimeError("run install first")
    if (LOCAL / "pid").exists():
        pid = int((LOCAL / "pid").read_text())
        if _running_group_commands(pid):
            raise RuntimeError("local Elasticsearch already running: " + str(pid))
    conf = LOCAL / "config"
    shutil.copytree(DIST / "config", conf, dirs_exist_ok=True)
    for name in ("tmp", "data", "logs", "home", "prefs"):
        (LOCAL / name).mkdir(exist_ok=True)
    settings = {"cluster.name": CLUSTER_NAME, "node.name": "skill-routing-dev",
                "network.host": "127.0.0.1", "http.port": 19200, "transport.port": 19300,
                "discovery.type": "single-node", "xpack.security.enabled": False,
                "xpack.ml.enabled": False, "xpack.watcher.enabled": False,
                "xpack.license.self_generated.type": "basic", "ingest.geoip.downloader.enabled": False,
                "path.data": str(LOCAL / "data"), "path.logs": str(LOCAL / "logs")}
    (conf / "elasticsearch.yml").write_text("\n".join(key + ": " + json.dumps(value) for key, value in settings.items()) + "\n")
    env = dict(os.environ, ES_PATH_CONF=str(conf), ES_TMPDIR=str(LOCAL / "tmp"))
    env["ES_JAVA_OPTS"] = ("-Xms512m -Xmx512m -XX:-UsePerfData -Djava.io.tmpdir=" + str(LOCAL / "tmp")
                           + " -Duser.home=" + str(LOCAL / "home") + " -Djava.util.prefs.userRoot=" + str(LOCAL / "prefs"))
    with (LOCAL / "console.log").open("ab") as log:
        process = subprocess.Popen([str(DIST / "bin/elasticsearch")], cwd=DIST, env=env,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    (LOCAL / "pid").write_text(str(process.pid))
    for _ in range(60):
        if process.poll() is not None:
            raise RuntimeError("Elasticsearch exited; inspect project .cache/elasticsearch/console.log")
        try:
            with urllib.request.urlopen("http://127.0.0.1:19200", timeout=2) as response:
                info = json.load(response)
            if info["version"]["number"] != VERSION or info["cluster_name"] != CLUSTER_NAME:
                raise RuntimeError("port is occupied by a different node")
            print(json.dumps({"pid": process.pid, "url": "http://127.0.0.1:19200", "ready": True,
                              "log": str(LOCAL / "console.log")}))
            return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(1)
    raise RuntimeError("node not ready after 60s; inspect log and stop managed process before retrying")


def stop():
    path = LOCAL / "pid"
    if not path.exists():
        print("No managed process")
        return
    pid = int(path.read_text())
    commands = _running_group_commands(pid)
    if commands:
        if not any(str(DIST) in command for command in commands):
            raise RuntimeError("refusing to stop an unrelated process group")
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass  # The group exited between ps and killpg.
        deadline = time.monotonic() + 60
        while _running_group_commands(pid):
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Elasticsearch group {pid} still running after 60s; retained {path}")
            time.sleep(0.2)
    path.unlink()
    print("Stopped managed Elasticsearch process", pid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "start", "stop"])
    args = parser.parse_args()
    {"install": install, "start": start, "stop": stop}[args.command]()


if __name__ == "__main__":
    main()
