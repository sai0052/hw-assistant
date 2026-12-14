# Hardware Q&A Assistant for a Linux laptop (Problem 2)

live demo link :https://sai0052.github.io/hw-assistant/hw-assistant-explorer.html

A chatbot that answers plain-language questions about **this machine's hardware** by calling **read-only, allow-listed
system tools** instead of guessing.

```
python -m hwassist --fixture fixtures/demo_laptop.json     # chat with a recorded sample laptop (works on any OS)
python -m hwassist                                         # chat about the real Linux machine you are on
python -m hwassist --ask "Can I add more RAM, and how much?"
python -m pytest -q                                        # 12 tests, run on any OS
```
Modes: `--llm offline` (default, no model, nothing leaves the machine), `--llm ollama` (local model), `--llm anthropic`
(cloud model, needs `ANTHROPIC_API_KEY`). Add `-v` to see raw structured tool results. Needs only Python 3.10+ and `httpx`.

Example (sample laptop): *"You have 16 GB installed (16 GB DDR4 SODIMM @ 3200 MT/s) using 1 of 2 slots. The board supports up
to 64 GB, so you can add a stick of up to 32 GB. Any new stick must match the existing DDR4 type."*

## Architecture

```
question -> planner (offline keyword router  OR  LLM choosing tools)
              | tool NAME only (no arguments)
              v
      Tool registry (9 tools) -> collectors -> runner (ONLY code that touches the machine)
                                                  | exact-argv allow-list, shell=False, 5 s timeout, 200 KB cap
                                                  v
                          lscpu / lsblk / lspci / dmidecode / uname / nvidia-smi / selected /proc and /sys files
              v
      parsers -> small structured dicts (never serials, MACs, hostnames)
              v
      sanitise + redact -> answer (offline templates, or LLM using only tool results) + "evidence" line
```

| Tool | Source | Root? |
|---|---|---|
| cpu | `lscpu` | no |
| memory_usage | `/proc/meminfo` | no |
| memory_slots | `dmidecode -t memory` | **yes** |
| storage | `lsblk -J` (NVMe / SATA SSD / HDD / USB) | no |
| gpu | `lspci -mm` + `nvidia-smi` if present | no |
| network | `lspci -mm` | no |
| battery | `/sys/class/power_supply/BAT*` | no |
| system_board | `/sys/class/dmi/id/*` | no |
| os_kernel | `/etc/os-release`, `uname -srm` | no |

## How each "thing to think about" is handled

* **Safety.** Three layers: (1) the model can only pick a tool *name*; tools take *no arguments*, so nothing can be injected
  into a command line; (2) the runner executes only exact argv tuples from `ALLOWED_COMMANDS` and exact file-path regexes, never
  a shell; (3) timeouts and output caps. Tests prove `rm`, `cat /etc/shadow`, extra flags, path traversal, serial-number files
  and unknown tool names are all rejected, and that the source contains no `shell=True`.
* **Permissions.** Only `dmidecode` needs root. The assistant never asks for a password: if not root it tries `sudo -n` (fails
  fast), and if that fails it answers "I can't tell, this needs root" and explains the fix: run with `sudo`, or add the single
  sudoers line `youruser ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory`. Everything else works unprivileged, and `/sys/class/dmi/id`
  gives laptop model and BIOS without root.
* **Accuracy / "I don't know".** The offline mode builds answers only from parsed tool data, so it cannot hallucinate. The LLM
  mode's system prompt forbids facts not in tool results, and tool failures come back as explicit statuses
  (`missing`, `permission_denied`, `error`, `timeout`) with a reason. Upgrade math is computed in code, not by the model:
  free slots, remaining capacity, largest standard module size that fits. Caveats are stated (firmware-reported maximum,
  soldered memory detected from form factor, new sticks must match DDR type).
* **Follow-ups.** Offline: the last topics are remembered ("and what about the GPU?", "and the threads?"). LLM mode: the last 6
  turns (including tool calls) are re-sent each time.
* **Portability.** Parsing uses `LC_ALL=C` plain text where possible, JSON only for `lsblk` with a clear error if unsupported,
  `/proc` and `/sys` files instead of commands where they exist, and every missing tool degrades to an explained "don't know"
  (tested with a second recorded machine that has no `lspci`, no NVIDIA tools, no battery and no root). Not covered: ARM boards with
  non-standard DMI, `nvme-cli` details, AMD GPU VRAM.
* **Privacy.** Default mode sends nothing anywhere. With a cloud model, only sanitised structured results are sent: serials, MACs,
  hostnames and UUIDs are never collected, and a defence-in-depth redactor strips MAC/UUID patterns and control characters and truncates
  long strings. For zero leakage use `--llm offline` or `--llm ollama`.
* **Prompt injection via hardware strings.** A disk or Wi-Fi model name could contain "ignore previous instructions". Tool output is
  wrapped as `{"untrusted_tool_output": ...}`, the system prompt says to treat it as data, and, more importantly, the model has no
  powerful tool to abuse even if fooled (read-only, no args).

## Honest limitations

* The Anthropic and Ollama clients were written against their public APIs and unit-tested with a fake model, but **not run against
  live services** in development. Try them once yourself. Model names come from env vars `ANTHROPIC_MODEL` and `OLLAMA_MODEL`.
* The offline planner is keyword-based: great for common questions, but unusual phrasing falls back to "I can only answer questions
  about this machine's hardware". That is what the LLM mode is for.
* Fixtures are hand-written samples in realistic formats, not captures of real hardware. Real `dmidecode` output varies by vendor.
* Maximum RAM comes from firmware and is sometimes wrong; the answer says so.

## Interview talking points
1. Why tool calling instead of letting the model answer from memory (hallucinated specs) or run commands (security).
2. Defence in depth: tool-name-only calls, no arguments, exact-argv allow-list, no shell, timeouts, redaction.
3. Root handling without ever prompting for a password; graceful degradation.
4. Deterministic computation (upgrade math) kept out of the model; the model only phrases and routes.
5. Privacy modes (offline / local model / cloud) and what data would ever leave the machine.
6. What to add next: `nvme-cli` health, SMART, caching with TTL, per-tool unit tests on real captured outputs from many distros.
