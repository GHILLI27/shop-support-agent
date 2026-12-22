"""Chat with the agent in the terminal:  python cli.py"""
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from agent import tracing
from agent.agent import SupportAgent

tracing.setup()
bot = SupportAgent()
print("Support agent ready. Type a message (English or Tamil). Type quit to stop.\n")
try:
    while True:
        try:
            msg = input("You: ").strip()
        except EOFError:
            break
        if msg.lower() in {"quit", "exit"}:
            break
        if not msg:
            continue
        r = bot.handle(msg, session_id="cli")
        print(f"\nAgent: {r['answer']}")
        print(f"   [intent={r['intent']} action={r['action']} guard={'ok' if r['guard'].get('passed') else 'n/a'}]\n")
finally:
    tracing.shutdown()
