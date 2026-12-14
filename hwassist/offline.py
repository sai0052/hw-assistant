"""Deterministic assistant (no LLM): keyword intent -> tools -> answers written only from tool data.
It cannot hallucinate; anything it can't read, it says it doesn't know. It also keeps the last topic for follow-ups."""
import re

from .tools import call_tool

TOPICS = {
    "memory": r"\b(ram|memory|dimm|sodimm|ddr\d?|slots?)\b",
    "cpu": r"\b(cpu|processor|cores?|threads?|ghz|clock)\b",
    "storage": r"\b(ssd|nvme|hdd|disks?|drives?|storage|hard ?drive)\b",
    "gpu": r"\b(gpu|graphics?|vram|nvidia|radeon|video ?card)\b",
    "network": r"\b(wi-?fi|wireless|network|ethernet|lan)\b",
    "battery": r"\b(battery|charge|cycles?)\b",
    "os": r"\b(os|distro|kernel|linux|ubuntu|fedora|debian|arch)\b",
    "board": r"\b(model|vendor|manufacturer|bios|motherboard|board|brand|laptop)\b",
    "summary": r"\b(specs?|overview|summary|everything|all)\b",
}
FOLLOW = re.compile(r"\b(what about|how about|and (the|my|its)|also|what of)\b|^\s*and\b", re.I)
PRONOUN = re.compile(r"^\s*(?:(?:what|how|which)\s+)?(?:is|are|does|do|can|will|has|have)\s+(?:it|that|this|they|those)\b|^\s*(?:and\s+)?(?:it|its|that|they)\b", re.I)
SLOT_Q = re.compile(r"\b(ddr\d?|speed|mt/s|mhz|slots?|upgrade|add|expand|maximum|max|free|dimm|sodimm|modules?)\b", re.I)
STD = [2, 4, 8, 16, 32, 64, 128]
SCOPE = "I can only answer questions about this machine's hardware: CPU, RAM, storage, GPU, network, battery, OS/kernel and laptop model. I don't know about anything else."


def gib(b):
    g = b / 1024 ** 3
    return f"{g:.0f} GB" if abs(g - round(g)) < 0.05 else f"{g:.1f} GB"


def dec(b):
    return f"{b / 1e12:.1f} TB".replace(".0 TB", " TB") if b >= 1e12 else f"{b / 1e9:.0f} GB"


def _bad(r):
    return f"I don't know: {r['note']}"


def ram_basic(r, _q=""):
    if r["status"] != "ok":
        return _bad(r)
    d = r["data"]
    return f"{gib(d['total_bytes'])} of RAM is usable by the system, with {gib(d['available_bytes'])} available right now. (Exact module sizes and slots need root; ask about upgrading.)"


def ram_slots(mem, slots, q):
    if slots["status"] != "ok":
        tail = f" You have about {gib(mem['data']['total_bytes'])} of usable RAM." if mem["status"] == "ok" else ""
        return f"I can't tell about slots and upgrades: {slots['note']}{tail}"
    d = slots["data"]
    mods = [m for m in d["modules"] if m["size_bytes"]]
    installed = sum(m["size_bytes"] for m in mods)
    desc = ", ".join(f"{gib(m['size_bytes'])} {m['type'] or ''} {m['form_factor'] or ''}".replace("  ", " ").strip() + (f" @ {m['speed_mts']} MT/s" if m["speed_mts"] else "") for m in mods)
    total = d["slots"]
    head = f"You have {gib(installed)} installed ({desc}) using {len(mods)} of {total} slots." if total else f"You have {gib(installed)} installed ({desc})."
    if any((m["form_factor"] or "").lower() in ("row of chips", "chip", "die") for m in mods):
        return head + " That memory looks soldered to the board, so it probably can't be upgraded."
    if not total or not d["max_capacity_bytes"]:
        return head + " I can't determine free slots or the board maximum from this machine's data."
    free, cap = total - len(mods), d["max_capacity_bytes"]
    match = f" Any new stick must match the existing {mods[0]['type']} type." if mods and mods[0]["type"] else ""
    if free <= 0:
        return head + f" All slots are used, so upgrading means replacing modules; the board supports up to {gib(cap)} in total.{match} (The maximum is reported by firmware; verify with the manufacturer.)"
    per = max(cap - installed, 0) / free / 1024 ** 3
    stick = max([s for s in STD if s <= per + 0.01] or [0])
    if not stick:
        return head + f" The board maximum is {gib(cap)}, which you already have."
    return head + f" The board supports up to {gib(cap)}, so you can add a stick of up to {stick} GB in a free slot.{match} (Maximum is reported by firmware; verify with the manufacturer.)"


def cpu_ans(r, _q=""):
    if r["status"] != "ok":
        return _bad(r)
    d = r["data"]
    ghz = f", up to {d['max_mhz'] / 1000:.1f} GHz" if d["max_mhz"] else ""
    cores = f"{d['physical_cores']} cores / {d['logical_cpus']} threads" if d["physical_cores"] else f"{d['logical_cpus']} logical CPUs"
    return f"{d['model'] or 'Unknown CPU'}: {cores}{ghz}."


def storage_ans(r, q=""):
    if r["status"] != "ok":
        return _bad(r)
    names = {"nvme": "NVMe SSD", "ssd": "SSD", "hdd": "hard disk (HDD)", "usb": "USB drive"}
    if not r["data"]:
        return "I don't know: no physical disks were reported."
    lines = [f"{d['name']}: {dec(d['size_bytes']) if d['size_bytes'] else '?'} {names[d['kind']]}" + (f" ({d['model']})" if d["model"] else "") for d in r["data"]]
    pre = ""
    if re.search(r"nvme", q, re.I):
        n = [d["name"] for d in r["data"] if d["kind"] == "nvme"]
        pre = ("Yes, NVMe: " + ", ".join(n) + ". ") if n else "No, none of the disks is NVMe. "
    return pre + "; ".join(lines) + "."


def gpu_ans(r, _q=""):
    if r["status"] != "ok":
        return _bad(r)
    if not r["data"]:
        return "No graphics devices were reported by lspci."
    out = []
    for d in r["data"]:
        s = f"{d['vendor']} {d['device']}" + (" (discrete)" if d["class"] == "3D controller" else "")
        if d.get("vram_mib"):
            s += f", {d['vram_mib'] / 1024:.0f} GB VRAM, driver {d['driver']}"
        out.append(s)
    return "; ".join(out) + "."


def net_ans(r, _q=""):
    if r["status"] != "ok":
        return _bad(r)
    return "; ".join(f"{d['class']}: {d['vendor']} {d['device']}" for d in r["data"]) + "." if r["data"] else "No network adapters were reported."


def bat_ans(r, _q=""):
    if r["status"] != "ok":
        return _bad(r)
    return "; ".join(f"{d['name']}: {d['percent']}% ({(d['status'] or 'unknown').lower()})" + (f", wear: holds {d['health_percent']}% of design capacity" if d["health_percent"] else "") + (f", {d['cycles']} cycles" if d["cycles"] else "") for d in r["data"]) + "."


def os_ans(r, _q=""):
    return _bad(r) if r["status"] != "ok" else f"{r['data'].get('name') or 'Linux'}, kernel {r['data'].get('kernel') or 'unknown'}."


def board_ans(r, _q=""):
    if r["status"] != "ok":
        return _bad(r)
    d = r["data"]
    return f"{d.get('sys_vendor', '?')} {d.get('product_version') or d.get('product_name', '')}".strip() + (f", BIOS {d['bios_version']}" if d.get("bios_version") else "") + "."


def detect(q):
    hits = [(m.start(), t) for t, rx in TOPICS.items() if (m := re.search(rx, q, re.I))]
    return [t for _, t in sorted(hits)]


class OfflineAssistant:
    def __init__(self):
        self.last = []

    def ask(self, q):
        topics = detect(q)
        if not topics:
            # A follow-up must LOOK like one ("and the X", "what about X", or a short question with "it/that/they").
            # Merely being short is not enough, otherwise off-topic short questions inherit the last topic.
            if self.last and (FOLLOW.search(q) or (PRONOUN.search(q) and len(q.split()) <= 6)):
                topics = self.last
            else:
                return SCOPE, []
        if "summary" in topics:
            topics = ["cpu", "memory", "storage", "gpu", "os"]
        self.last, trace, parts = topics, [], []
        for t in topics:
            if t == "memory":
                mem = call_tool("memory_usage"); trace.append(mem)
                if SLOT_Q.search(q) or "memory" in self.last and re.search(r"\bupgrade|add|more\b", q, re.I):
                    slots = call_tool("memory_slots"); trace.append(slots)
                    parts.append(ram_slots(mem, slots, q))
                else:
                    parts.append(ram_basic(mem))
                continue
            name, fn = {"cpu": ("cpu", cpu_ans), "storage": ("storage", storage_ans), "gpu": ("gpu", gpu_ans), "network": ("network", net_ans),
                        "battery": ("battery", bat_ans), "os": ("os_kernel", os_ans), "board": ("system_board", board_ans)}[t]
            r = call_tool(name); trace.append(r)
            parts.append(fn(r, q))
        return " ".join(parts), trace
