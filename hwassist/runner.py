"""The ONLY place that touches the machine. Everything is allow-listed:
  * commands: exact argv tuples, never a shell (shell=False), 5 s timeout, 200 KB output cap
  * files:    exact path regex (no serial numbers, no MACs, no home dirs)
Backends: RealBackend (this machine) or FixtureBackend (recorded sample laptop, works on any OS)."""
import fnmatch
import glob as _glob
import json
import os
import posixpath
import re
import shutil
import subprocess

ALLOWED_COMMANDS = {
    ("lscpu",),
    ("lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,TYPE,ROTA,TRAN,MODEL"),
    ("lspci", "-mm"),
    ("uname", "-srm"),
    ("nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"),
    ("dmidecode", "-t", "memory"),
}
ROOT_COMMANDS = {("dmidecode", "-t", "memory")}          # may be run via `sudo -n` (never prompts)
FILE_RE = re.compile(r"^/(proc/meminfo|etc/os-release|sys/class/dmi/id/(sys_vendor|product_name|product_version|board_name|"
                     r"board_vendor|bios_version|bios_date)|sys/class/power_supply/BAT\d+/(capacity|status|energy_full|"
                     r"energy_full_design|charge_full|charge_full_design|cycle_count|technology))$")
GLOB_ALLOWED = {"/sys/class/power_supply/BAT*"}
MAX_OUT = 200_000
DENIED_HINTS = ("permission", "not permitted", "password is required", "must be root", "a terminal is required", "sudo:")


class NotAllowed(Exception):
    pass


class RealBackend:
    def exec(self, cmd):
        env = {**os.environ, "LC_ALL": "C", "LANG": "C"}
        try:
            p = subprocess.run(list(cmd), capture_output=True, text=True, timeout=5, env=env, shell=False)
        except FileNotFoundError:
            return {"status": "missing", "out": "", "err": ""}
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "out": "", "err": ""}
        if p.returncode != 0:
            denied = any(h in (p.stderr or "").lower() for h in DENIED_HINTS)
            return {"status": "permission_denied" if denied else "error", "out": "", "err": (p.stderr or "")[:300]}
        return {"status": "ok", "out": p.stdout[:MAX_OUT], "err": ""}

    def read(self, path):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return {"status": "ok", "out": f.read(MAX_OUT), "err": ""}
        except FileNotFoundError:
            return {"status": "missing", "out": "", "err": ""}
        except PermissionError:
            return {"status": "permission_denied", "out": "", "err": ""}

    def glob(self, pattern):
        return sorted(_glob.glob(pattern))


class FixtureBackend:
    """Replays a recorded machine from JSON so the assistant can be demoed/tested anywhere."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        self.cmds, self.files, self.denied = d["commands"], d["files"], set(d.get("denied", []))

    def exec(self, cmd):
        k = " ".join(cmd).removeprefix("sudo -n ")
        if k in self.denied:
            return {"status": "permission_denied", "out": "", "err": "permission denied"}
        if k in self.cmds:
            return {"status": "ok", "out": self.cmds[k], "err": ""}
        return {"status": "missing", "out": "", "err": ""}

    def read(self, path):
        if path in self.files:
            return {"status": "ok", "out": self.files[path], "err": ""}
        return {"status": "missing", "out": "", "err": ""}

    def glob(self, pattern):
        return sorted({posixpath.dirname(f) for f in self.files if fnmatch.fnmatch(posixpath.dirname(f), pattern)})


_backend = RealBackend()


def set_backend(b):
    global _backend
    _backend = b


def is_root():
    return getattr(os, "geteuid", lambda: 1)() == 0


def run(argv, as_root=False):
    """Run one allow-listed command. Anything not in ALLOWED_COMMANDS raises NotAllowed."""
    t = tuple(argv)
    if t not in ALLOWED_COMMANDS:
        raise NotAllowed("command not allowed: " + " ".join(t))
    cmd = t
    if as_root and not is_root():
        if t not in ROOT_COMMANDS:
            raise NotAllowed("command may not run as root: " + " ".join(t))
        if isinstance(_backend, RealBackend) and shutil.which("sudo") is None:
            return {"status": "permission_denied", "out": "", "err": "sudo not available"}
        cmd = ("sudo", "-n") + t                       # -n: fail instead of asking for a password
    return _backend.exec(cmd)


def read_file(path):
    if not FILE_RE.match(path):
        raise NotAllowed("file not allowed: " + path)
    return _backend.read(path)


def list_dirs(pattern):
    if pattern not in GLOB_ALLOWED:
        raise NotAllowed("glob not allowed: " + pattern)
    return _backend.glob(pattern)
