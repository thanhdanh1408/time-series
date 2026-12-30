"""Start/status/stop only the SHT31 server owned by this launcher."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import psutil

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "experiments" / "sht31_live" / "runtime"
RECORD = RUNTIME / "server.json"
URL = "http://127.0.0.1:8766"


def owned(record):
    try:
        process = psutil.Process(record["pid"])
        return ("lab.hardware_live" in process.cmdline()
                and Path(process.cwd()).resolve() == ROOT
                and abs(process.create_time() - record["created"]) < 1)
    except (KeyError, psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def status():
    record = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else {}
    return {**record, "running": owned(record), "url": URL}


def stop():
    record = status()
    if record["running"]:
        process = psutil.Process(record["pid"])
        # Windows venv python may be a redirector with a separate native Python
        # child holding both ports. Stop only verified descendants of our owner.
        descendants = []
        for child in process.children(recursive=True):
            try:
                if "lab.hardware_live" in child.cmdline() and Path(child.cwd()).resolve() == ROOT:
                    descendants.append(child)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        for child in reversed(descendants):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
        _, alive = psutil.wait_procs(descendants + [process], timeout=10)
        if alive:
            raise RuntimeError("Owned SHT31 server processes did not stop")
    return status()


def start():
    record = status()
    if record["running"]:
        return record
    # Inspect listeners without trying to bind an abruptly closed server's
    # TIME_WAIT sockets. This also avoids SO_REUSEADDR's shared-bind semantics
    # on Windows; an unrelated listener is never stopped by this launcher.
    occupied = {c.laddr.port for c in psutil.net_connections(kind="tcp")
                if c.status == psutil.CONN_LISTEN and c.laddr}
    if occupied.intersection({8766, 18884}):
        raise RuntimeError("SHT31 ports are held by an unowned listener; refusing to replace it")
    RUNTIME.mkdir(parents=True, exist_ok=True)
    startup, flags = None, 0
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
    with (RUNTIME / "server.out.log").open("ab") as out, (RUNTIME / "server.err.log").open("ab") as err:
        child = subprocess.Popen([sys.executable, "-m", "lab.hardware_live"], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=out, stderr=err, startupinfo=startup, creationflags=flags)
    record = {"pid": child.pid, "created": psutil.Process(child.pid).create_time(), "url": URL}
    RECORD.write_text(json.dumps(record, indent=2), encoding="utf-8")
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"SHT31 server exited; inspect {RUNTIME / 'server.err.log'}")
        try:
            with urllib.request.urlopen(URL + "/api/hardware/health", timeout=1) as response:
                health = json.load(response)
            if health.get("application") == "sht31_live" and health.get("status") == "ready":
                return {**record, "running": True, "health": health}
        except (OSError, ValueError):
            pass
        time.sleep(.25)
    stop()
    raise RuntimeError("SHT31 server readiness timed out")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "status", "stop"])
    args = parser.parse_args()
    try:
        result = {"start": start, "status": status, "stop": stop}[args.action]()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
