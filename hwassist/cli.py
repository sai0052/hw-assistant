"""Chat CLI.  python -m hwassist [--fixture fixtures/demo_laptop.json] [--llm offline|anthropic|ollama] [--ask "..."]"""
import argparse
import os
import sys

from . import runner


def build(args):
    if args.fixture:
        runner.set_backend(runner.FixtureBackend(args.fixture))
    if args.llm == "anthropic":
        from .llm import AnthropicClient, LLMAssistant
        key = os.getenv("ANTHROPIC_API_KEY")
        if not key:
            sys.exit("Set ANTHROPIC_API_KEY, or use --llm ollama (local) or --llm offline.")
        return LLMAssistant(AnthropicClient(key))
    if args.llm == "ollama":
        from .llm import LLMAssistant, OllamaClient
        return LLMAssistant(OllamaClient())
    from .offline import OfflineAssistant
    return OfflineAssistant()


def show(ans, trace, verbose):
    print("\n" + ans)
    srcs = sorted({f"{t['tool']} ({t['source']}, {t['status']})" for t in trace})
    if srcs:
        print("  evidence: " + "; ".join(srcs))
    if verbose:
        for t in trace:
            print("  ", t)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hwassist", description="Ask questions about this machine's hardware.")
    ap.add_argument("--fixture", help="replay a recorded laptop (JSON) instead of reading this machine")
    ap.add_argument("--llm", choices=["offline", "anthropic", "ollama"], default="offline", help="offline = no model, nothing leaves the machine")
    ap.add_argument("--ask", help="ask one question and exit")
    ap.add_argument("-v", "--verbose", action="store_true", help="print raw structured tool results")
    a = ap.parse_args(argv)
    bot = build(a)
    if a.ask:
        show(*bot.ask(a.ask), a.verbose)
        return
    print(f"Hardware assistant ({a.llm}{', fixture' if a.fixture else ''}). Type a question, or 'exit'.")
    while True:
        try:
            q = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("exit", "quit", "q"):
            break
        if q:
            show(*bot.ask(q), a.verbose)


if __name__ == "__main__":
    main()
