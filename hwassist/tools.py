"""Tool registry. The LLM (or the offline planner) can only pick a tool NAME from this list. Tools take NO
arguments, so there is nothing for a model (or an attacker) to inject into a command line."""
import json

from . import parsers as P
from . import runner as R


def _res(tool, status, data=None, source="", note=""):
    return {"tool": tool, "status": status, "data": data, "source": source, "note": note}


def _fail(tool, r, source, hint):
    msgs = {"missing": f"`{source.split()[0]}` is not installed or not available. {hint}",
            "permission_denied": f"Needs root permission. {hint}",
            "timeout": "The command timed out.", "error": f"The command failed: {r.get('err', '')[:120]}"}
    return _res(tool, r["status"], None, source, msgs.get(r["status"], r["status"]))


def cpu():
    r = R.run(("lscpu",))
    return _fail("cpu", r, "lscpu", "Install util-linux.") if r["status"] != "ok" else _res("cpu", "ok", P.parse_lscpu(r["out"]), "lscpu")


def memory_usage():
    r = R.read_file("/proc/meminfo")
    return _fail("memory_usage", r, "/proc/meminfo", "") if r["status"] != "ok" else _res("memory_usage", "ok", P.parse_meminfo(r["out"]), "/proc/meminfo")


def memory_slots():
    argv = ("dmidecode", "-t", "memory")
    r = R.run(argv, as_root=True)
    hint = "Run the assistant with sudo, or allow exactly `dmidecode -t memory` in sudoers (see README)."
    if r["status"] != "ok":
        return _fail("memory_slots", r, "dmidecode -t memory", "Install dmidecode, then run with sudo." if r["status"] == "missing" else hint)
    d = P.parse_dmidecode_memory(r["out"])
    return _res("memory_slots", "ok", d, "dmidecode -t memory") if d["modules"] or d["slots"] else _res("memory_slots", "error", None, "dmidecode -t memory", "No memory data in output.")


def storage():
    r = R.run(("lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,TYPE,ROTA,TRAN,MODEL"))
    if r["status"] != "ok":
        return _fail("storage", r, "lsblk", "Install util-linux.")
    try:
        return _res("storage", "ok", P.parse_lsblk(r["out"]), "lsblk")
    except ValueError:
        return _res("storage", "error", None, "lsblk", "Could not parse lsblk output (old version without JSON?).")


def _pci(tool, classes, extra=None):
    r = R.run(("lspci", "-mm"))
    if r["status"] != "ok":
        return _fail(tool, r, "lspci", "Install pciutils.")
    devs = [d for d in P.parse_lspci(r["out"]) if d["class"] in classes]
    if extra:
        devs = extra(devs)
    return _res(tool, "ok", devs, "lspci -mm" + (" + nvidia-smi" if extra and any(d.get("vram_mib") for d in devs) else ""))


def _nvidia(devs):
    r = R.run(("nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"))
    if r["status"] == "ok":
        for line in r["out"].strip().splitlines():
            name, mem, drv = [x.strip() for x in line.split(",")][:3]
            for d in devs:
                if d["vendor"].lower().startswith("nvidia"):
                    d.update({"vram_mib": int(mem.split()[0]) if mem.split()[0].isdigit() else None, "driver": drv, "smi_name": name})
    return devs


def gpu():
    return _pci("gpu", {"VGA compatible controller", "3D controller", "Display controller"}, _nvidia)


def network():
    return _pci("network", {"Network controller", "Ethernet controller"})


def battery():
    dirs = R.list_dirs("/sys/class/power_supply/BAT*")
    if not dirs:
        return _res("battery", "missing", None, "/sys/class/power_supply", "No battery found (desktop, or not exposed).")
    out = []
    for d in dirs:
        g = lambda f: (R.read_file(f"{d}/{f}") or {}).get("out", "").strip()
        full = g("energy_full") or g("charge_full")
        design = g("energy_full_design") or g("charge_full_design")
        out.append({"name": d.rsplit("/", 1)[-1], "percent": int(g("capacity")) if g("capacity").isdigit() else None,
                    "status": g("status") or None, "cycles": int(g("cycle_count")) if g("cycle_count").isdigit() else None,
                    "health_percent": round(100 * int(full) / int(design)) if full.isdigit() and design.isdigit() and int(design) else None})
    return _res("battery", "ok", out, "/sys/class/power_supply")


def system_board():
    names = ["sys_vendor", "product_name", "product_version", "board_name", "bios_version", "bios_date"]
    d = {n: R.read_file(f"/sys/class/dmi/id/{n}")["out"].strip() for n in names if R.read_file(f"/sys/class/dmi/id/{n}")["status"] == "ok"}
    return _res("system_board", "ok", d, "/sys/class/dmi/id") if d else _res("system_board", "missing", None, "/sys/class/dmi/id", "DMI info not exposed (VM, ARM board or container).")


def os_kernel():
    a, b = R.read_file("/etc/os-release"), R.run(("uname", "-srm"))
    if a["status"] != "ok" and b["status"] != "ok":
        return _fail("os_kernel", b, "uname", "")
    d = P.parse_os_release(a["out"]) if a["status"] == "ok" else {}
    d["kernel"] = b["out"].strip() if b["status"] == "ok" else None
    return _res("os_kernel", "ok", d, "/etc/os-release + uname -srm")


TOOLS = {
    "cpu": (cpu, "CPU model, cores, threads and max clock speed."),
    "memory_usage": (memory_usage, "Total usable RAM and currently available RAM (no root needed)."),
    "memory_slots": (memory_slots, "RAM slots, installed modules (size, type, speed) and the board's maximum capacity. Needs root."),
    "storage": (storage, "Physical disks: size, model and whether each is NVMe SSD, SATA SSD, HDD or USB."),
    "gpu": (gpu, "Graphics cards (integrated and discrete) and VRAM when NVIDIA drivers are present."),
    "network": (network, "Wi-Fi and Ethernet adapters."),
    "battery": (battery, "Battery charge, status, cycle count and wear (health)."),
    "system_board": (system_board, "Laptop vendor, model, board name and BIOS version."),
    "os_kernel": (os_kernel, "Linux distribution and kernel version."),
}


def tool_specs():
    return [{"name": n, "description": d} for n, (_, d) in TOOLS.items()]


def call_tool(name, args=None):
    if name not in TOOLS:
        return _res(str(name)[:40], "error", None, "", "Unknown tool. Allowed: " + ", ".join(TOOLS))
    if args:
        return _res(name, "error", None, "", "Tools take no arguments.")
    try:
        return TOOLS[name][0]()
    except R.NotAllowed as e:
        return _res(name, "error", None, "", str(e))
