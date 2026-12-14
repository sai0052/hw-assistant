import json
import pathlib
import re

import pytest

from hwassist import parsers as P
from hwassist import runner
from hwassist.llm import LLMAssistant, MAX_ROUNDS
from hwassist.offline import OfflineAssistant
from hwassist.safety import clean
from hwassist.tools import TOOLS, call_tool

FX = pathlib.Path(__file__).parent.parent / "fixtures"


@pytest.fixture(autouse=True)
def demo(request):
    runner.set_backend(runner.FixtureBackend(FX / ("limited_machine.json" if "limited" in request.node.name else "demo_laptop.json")))
    yield
    runner.set_backend(runner.RealBackend())


def test_ram_upgrade_matches_brief_example():
    a, _ = OfflineAssistant().ask("Can I add more RAM, and how much?")
    assert "1 of 2 slots" in a and "64 GB" in a and "32 GB" in a


def test_follow_up_and_nvme_and_scope():
    bot = OfflineAssistant()
    assert "NVMe" in bot.ask("Is my SSD NVMe?")[0]
    assert "RTX 3050" in bot.ask("and what about the GPU?")[0]
    assert "I don't know" in bot.ask("what's the weather in Paris")[0]
    bot.ask("how many cores?")
    assert "threads" in bot.ask("and the threads?")[0]


def test_short_off_topic_questions_do_not_inherit_last_topic():
    bot = OfflineAssistant()
    bot.ask("what gpu do I have?")                      # sets last topic = gpu
    for q in ["what's the weather", "tell me a joke", "who are you", "hello", "2+2?", "what time is it in Paris"]:
        a, trace = bot.ask(q)
        assert a.startswith("I can only answer") and trace == [], q
    assert "RTX" in bot.ask("and the vram?")[0] or "VRAM" in bot.ask("and the vram?")[0]   # real follow-ups still work
    assert "NVMe" in bot.ask("is it NVMe?")[0]


def test_limited_machine_says_dont_know_not_guess():
    bot = OfflineAssistant()
    a, trace = bot.ask("Can I upgrade my RAM? how many slots")
    assert "can't tell" in a and "root" in a.lower() and "32 GB" not in a
    assert [t["status"] for t in trace if t["tool"] == "memory_slots"] == ["permission_denied"]
    assert "don't know" in bot.ask("what GPU do I have?")[0].lower()      # lspci missing
    assert "don't know" in bot.ask("battery health?")[0].lower()          # no battery


def test_allowlist_blocks_everything_else():
    for bad in [("rm", "-rf", "/"), ("lscpu", "; cat /etc/shadow"), ("bash", "-c", "id"), ("cat", "/etc/shadow"), ("lscpu", "-J")]:
        with pytest.raises(runner.NotAllowed):
            runner.run(bad)
    for path in ["/etc/shadow", "/home/u/.ssh/id_rsa", "/sys/class/dmi/id/product_serial", "/proc/meminfo/../../etc/passwd"]:
        with pytest.raises(runner.NotAllowed):
            runner.read_file(path)
    with pytest.raises(runner.NotAllowed):
        runner.run(("lscpu",), as_root=True) if not runner.is_root() else (_ for _ in ()).throw(runner.NotAllowed())


def test_tools_reject_unknown_names_and_arguments():
    assert call_tool("run_shell", {"cmd": "id"})["status"] == "error"
    assert call_tool("cpu", {"flags": "; id"})["status"] == "error"
    assert call_tool("../../etc/passwd")["status"] == "error"


def test_no_shell_true_anywhere():
    src = "".join(p.read_text() for p in (pathlib.Path(__file__).parent.parent / "hwassist").glob("*.py"))
    assert "shell=True" not in src and "os.system" not in src and "eval(" not in src


def test_parsers_never_leak_serials():
    d = P.parse_dmidecode_memory(json.load(open(FX / "demo_laptop.json"))["commands"]["dmidecode -t memory"])
    assert "0A1B2C3D" not in json.dumps(d) and d["max_capacity_bytes"] == 64 * 1024 ** 3 and d["slots"] == 2
    assert [m["size_bytes"] for m in d["modules"]][1] is None


def test_soldered_memory_is_not_called_upgradable():
    txt = "Physical Memory Array\n\tUse: System Memory\n\tMaximum Capacity: 16 GB\n\tNumber Of Devices: 1\n\nMemory Device\n\tSize: 16 GB\n\tForm Factor: Row Of Chips\n\tType: LPDDR4\n"
    d = P.parse_dmidecode_memory(txt)
    mem = {"status": "ok", "data": {"total_bytes": 16 * 1024 ** 3}}
    from hwassist.offline import ram_slots
    assert "soldered" in ram_slots(mem, {"status": "ok", "data": d, "note": ""}, "")


def test_clean_redacts_and_strips():
    c = clean({"x": "aa:bb:cc:dd:ee:ff \x00 123e4567-e89b-12d3-a456-426614174000", "y": "z" * 500})
    assert "[mac]" in c["x"] and "[uuid]" in c["x"] and "\x00" not in c["x"] and len(c["y"]) == 120


class FakeLLM:
    def __init__(self, script):
        self.script, self.calls, self.seen = script, 0, []

    def chat(self, msgs, tools, system):
        self.seen.append(json.dumps(msgs))
        r = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        return r


def test_llm_loop_executes_tools_and_treats_output_as_data():
    llm = FakeLLM([{"text": None, "tool_calls": [{"id": "1", "name": "cpu", "args": {}}, {"id": "2", "name": "run_shell", "args": {"cmd": "id"}}]},
                   {"text": "You have a 4-core CPU.", "tool_calls": []}])
    ans, trace = LLMAssistant(llm).ask("cpu?")
    assert ans == "You have a 4-core CPU." and [t["status"] for t in trace] == ["ok", "error"]
    assert "untrusted_tool_output" in llm.seen[1] and "Unknown tool" in llm.seen[1]


def test_llm_loop_is_bounded_and_keeps_history():
    forever = {"text": None, "tool_calls": [{"id": "x", "name": "cpu", "args": {}}]}
    llm = FakeLLM([forever])
    ans, _ = LLMAssistant(llm).ask("loop")
    assert llm.calls == MAX_ROUNDS and "don't want to guess" in ans
    llm2 = FakeLLM([{"text": "first", "tool_calls": []}, {"text": "second", "tool_calls": []}])
    bot = LLMAssistant(llm2); bot.ask("a"); bot.ask("b")
    assert '"a"' in llm2.seen[1]                       # earlier turn is sent again => follow-ups work


def test_all_tools_return_well_formed_results():
    for name in TOOLS:
        r = call_tool(name)
        assert set(r) == {"tool", "status", "data", "source", "note"} and r["status"] in ("ok", "missing", "permission_denied", "error", "timeout")
