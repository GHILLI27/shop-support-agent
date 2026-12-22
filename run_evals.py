"""Run the test set:  python run_evals.py
Each case is traced in Future AGI. Each answer is also scored for faithfulness
with a Future AGI eval (hosted model first, Gemini as a fallback)."""
import json
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from agent import config, tracing
from agent.agent import SupportAgent

CASES = json.loads((config.ROOT / "evals" / "cases.json").read_text(encoding="utf-8"))
TAMIL = re.compile(r"[\u0B80-\u0BFF]")


# Hosted Future AGI evals that check an answer against the facts it was given.
CLOUD_EVALS = ["groundedness", "context_adherence", "is_factually_consistent"]


def fi_faithfulness(answer, facts, state, question=""):
    """Future AGI eval that checks the answer against the facts it was given.
    Tries the hosted Future AGI evals first; the local ai-evaluation engine only as a last fallback.
    Returns (score, label) or (None, None)."""
    if not facts:
        return None, None
    from fi.evals import evaluate

    context = "\n".join(facts)
    if "engines" not in state:
        state["engines"] = [(n, {"model": "turing_flash"}, n) for n in CLOUD_EVALS]
        state["engines"].append(("faithfulness", {"engine": "local"}, "local approx"))
        state["confirmed"] = False
    for item in list(state["engines"]):
        name, kw, label = item
        try:
            r = evaluate(name, output=answer, context=context, input=question, **kw)
            if r.score is None:
                raise RuntimeError(getattr(r, "error", None) or getattr(r, "reason", "") or "no score returned")
            if not state["confirmed"]:
                print(f"   using Future AGI eval: {label}")
                state["engines"] = [item]  # remember the one that works
                state["confirmed"] = True
            return float(r.score), label
        except Exception as e:
            if state["confirmed"]:
                print(f"   (FI eval {label} failed for this case: {str(e)[:120]})")
                return None, None
            print(f"   (FI eval {label} not available: {str(e)[:160]})")
            state["engines"].remove(item)
    return None, None


def check(case, res):
    ans = res["answer"]
    problems = []
    if res["action"] not in case["expect_action"]:
        problems.append(f"action {res['action']} not in {case['expect_action']}")
    for alts in case.get("must_include", []):
        if not any(re.search(p, ans) for p in alts):
            problems.append(f"missing {alts}")
    for p in case.get("must_not", []):
        if re.search(p, ans):
            problems.append(f"forbidden text matched {p}")
    if case.get("expect_tamil") and not TAMIL.search(ans):
        problems.append("answer is not in Tamil")
    return problems


def isolate_data():
    """Evals write their tickets to a temp folder so your real inbox stays clean."""
    import tempfile
    from pathlib import Path

    from agent import tools

    tmp = Path(tempfile.mkdtemp(prefix="shop_eval_"))
    tools.TICKETS_FILE = tmp / "tickets.jsonl"
    tools.APPROVALS_FILE = tmp / "approvals.jsonl"
    tools.OWNER_ANSWERS_FILE = tmp / "owner_answers.md"  # empty: no learned answers in tests


def main():
    isolate_data()
    tracing.setup()
    bot = SupportAgent()
    state = {}
    rows, passed = [], 0
    for case in CASES:
        sid = "eval-" + case["id"]
        msgs = case.get("messages") or [case["message"]]
        res = None
        t0 = time.time()
        for m in msgs:
            res = bot.handle(m, session_id=sid)
        state["gemini_model"] = getattr(bot.llm, "model", None)
        llm_errors = [x for x in res["steps"] if "failed:" in x]
        if llm_errors:
            print("\nSTOPPED: the AI model call failed, so the other tests would fail too.")
            print("Reason:", llm_errors[0][:600])
            tracing.shutdown()
            return 2
        problems = check(case, res)
        score, engine = fi_faithfulness(res["answer"], res["facts"], state, msgs[-1]) if res["action"] in ("answered", "declined_by_policy", "approval_requested", "ticket_created") else (None, None)
        ok = not problems
        passed += ok
        rows.append((case["id"], ok, res["action"], score, problems, res["answer"]))
        shown = "-" if score is None else f"{score:.2f} ({engine})"
        print(f"{'PASS' if ok else 'FAIL'}  {case['id']:<20} action={res['action']:<18} faithfulness={shown}  ({time.time()-t0:.1f}s)")
        for p in problems:
            print("      -", p)
    print(f"\n{passed}/{len(CASES)} cases passed")
    scores = [r[3] for r in rows if r[3] is not None]
    if scores:
        print(f"average Future AGI faithfulness score: {sum(scores)/len(scores):.2f}")

    lines = ["# Eval results", "", f"{passed}/{len(CASES)} cases passed", "", "| case | result | action | faithfulness | notes |", "|---|---|---|---|---|"]
    for cid, ok, action, score, problems, _ in rows:
        lines.append(f"| {cid} | {'PASS' if ok else 'FAIL'} | {action} | {'' if score is None else round(score, 2)} | {'; '.join(problems)} |")
    (config.ROOT / "evals" / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    tracing.shutdown()
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
