"""Start/stop only a verified server belonging to this project and experiment."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import psutil

from .workspace import CODE_ROOT, experiment_path, write_json


def _record_path(identifier):
    return experiment_path(identifier) / "runtime/server.json"


def _owned(process, identifier, created=None):
    try:
        args = process.cmdline()
        return (Path(process.cwd()).resolve() == CODE_ROOT.resolve()
                and "lab.cli" in args and "serve" in args and identifier in args
                and (created is None or abs(process.create_time() - created) < 1))
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def status(identifier):
    path = _record_path(identifier)
    if not path.exists():
        return {"running": False, "experiment": identifier}
    record = json.loads(path.read_text(encoding="utf-8"))
    try:
        alive = _owned(psutil.Process(record["pid"]), identifier, record["created"])
    except psutil.NoSuchProcess:
        alive = False
    return {**record, "running": alive}


def start(identifier):
    previous = status(identifier)
    if previous["running"]:
        return previous
    root = experiment_path(identifier)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    url = f"http://{config['api_host']}:{config['api_port']}"
    import socket
    with socket.socket() as probe:
        probe.bind((config["api_host"], config["api_port"]))
    command = [sys.executable, "-m", "lab.cli", "serve", "--experiment", identifier]
    startup, flags = None, 0
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
    with (root / "runtime/server.out.log").open("ab") as out, (root / "runtime/server.err.log").open("ab") as err:
        child = subprocess.Popen(command, cwd=CODE_ROOT, stdin=subprocess.DEVNULL,
                                 stdout=out, stderr=err, startupinfo=startup, creationflags=flags)
    record = {"pid": child.pid, "created": psutil.Process(child.pid).create_time(),
              "experiment": identifier, "url": url}
    write_json(_record_path(identifier), record)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise ValueError(f"Server stopped during startup. See {root / 'runtime/server.err.log'}")
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=2) as response:
                health = json.load(response)
            if health.get("experiment_id") == identifier and health.get("status") == "ready":
                return {**record, "running": True, "health": health}
        except (OSError, ValueError):
            pass
        time.sleep(.5)
    stop(identifier)
    raise ValueError("Server readiness timed out; inspect experiment runtime logs")


def stop(identifier):
    record = status(identifier)
    if not record["running"]:
        return record
    parent = psutil.Process(record["pid"])
    targets = [p for p in parent.children(recursive=True) if _owned(p, identifier)]
    for process in reversed(targets):
        process.terminate()
    try:
        parent.wait(timeout=5)
    except psutil.TimeoutExpired:
        if _owned(parent, identifier, record["created"]):
            parent.terminate()
    _, alive = psutil.wait_procs(targets + [parent], timeout=5)
    for process in alive:
        if _owned(process, identifier):
            process.kill()
    return {**record, "running": False}
