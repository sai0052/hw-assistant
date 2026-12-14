"""Raw command output -> small structured dicts. Deliberately never extracts serial numbers, MACs or hostnames."""
import json
import re
import shlex

UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4,
         "KIB": 1024, "MIB": 1024 ** 2, "GIB": 1024 ** 3, "TIB": 1024 ** 4}


def size_to_bytes(s):
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?i?B)\b", s or "", re.I)
    return int(float(m[1]) * UNITS[m[2].upper()]) if m else None     # "No Module Installed" -> None


def _kv(text):
    d = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            d.setdefault(k.strip(), v.strip())
    return d


def parse_lscpu(text):
    d = _kv(text)
    num = lambda k: int(d[k]) if d.get(k, "").isdigit() else None
    cores, sockets = num("Core(s) per socket"), num("Socket(s)")
    try:
        mhz = float(d["CPU max MHz"])
    except (KeyError, ValueError):
        mhz = None
    return {"model": d.get("Model name"), "arch": d.get("Architecture"), "logical_cpus": num("CPU(s)"),
            "threads_per_core": num("Thread(s) per core"), "physical_cores": cores * sockets if cores and sockets else None,
            "max_mhz": mhz, "virtualization": d.get("Virtualization")}


def parse_meminfo(text):
    d = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            d[m[1]] = int(m[2]) * 1024
    return {"total_bytes": d.get("MemTotal"), "available_bytes": d.get("MemAvailable"), "swap_bytes": d.get("SwapTotal")}


def parse_dmidecode_memory(text):
    arrays, mods = [], []
    for block in re.split(r"\n\s*\n", text):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        kv = {}
        for l in lines[1:]:
            if ":" in l:
                k, v = l.strip().split(":", 1)
                kv[k.strip()] = v.strip()
        names = {l.strip() for l in lines}
        if "Physical Memory Array" in names:
            n = kv.get("Number Of Devices", "")
            arrays.append({"use": kv.get("Use"), "max_capacity_bytes": size_to_bytes(kv.get("Maximum Capacity")),
                           "slots": int(n) if n.isdigit() else None})
        elif "Memory Device" in names:
            sp = re.match(r"(\d+)", kv.get("Configured Memory Speed") or kv.get("Speed") or "")
            mods.append({"locator": kv.get("Locator"), "size_bytes": size_to_bytes(kv.get("Size")), "type": kv.get("Type"),
                         "form_factor": kv.get("Form Factor"), "speed_mts": int(sp[1]) if sp else None,
                         "manufacturer": kv.get("Manufacturer")})
    sysarr = [a for a in arrays if a["use"] in (None, "System Memory")] or arrays
    caps = [a["max_capacity_bytes"] for a in sysarr if a["max_capacity_bytes"]]
    slots = [a["slots"] for a in sysarr if a["slots"]]
    return {"max_capacity_bytes": sum(caps) or None, "slots": sum(slots) or len(mods) or None, "modules": mods}


def parse_lsblk(text):
    flag = lambda v: str(v).lower() in ("1", "true")
    out = []
    for d in json.loads(text).get("blockdevices", []):
        if d.get("type") != "disk" or str(d.get("name", "")).startswith(("zram", "ram")) or not int(d.get("size") or 0):
            continue
        tran, name = (d.get("tran") or "").lower(), d.get("name", "")
        kind = "nvme" if tran == "nvme" or name.startswith("nvme") else "usb" if tran == "usb" else "hdd" if flag(d.get("rota")) else "ssd"
        out.append({"name": name, "size_bytes": int(d["size"]) if d.get("size") else None, "kind": kind,
                    "transport": tran or None, "model": (d.get("model") or "").strip() or None})
    return out


def parse_lspci(text):
    devs = []
    for line in text.splitlines():
        try:
            t = shlex.split(line)
        except ValueError:
            continue
        if len(t) >= 4:
            devs.append({"slot": t[0], "class": t[1], "vendor": t[2], "device": t[3]})
    return devs


def parse_os_release(text):
    d = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v.strip().strip('"')
    return {"name": d.get("PRETTY_NAME") or d.get("NAME"), "version_id": d.get("VERSION_ID")}
