"""Anti-hallucination guard. Two checks run on every answer before the customer sees it."""
import re

from .llm import extract_json

NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _norm(n):
    return n.replace(",", "")


def numeric_check(answer, facts_text, message):
    """Every number in the answer must already appear in the facts or the customer's message."""
    allowed = {_norm(n) for n in NUM.findall(facts_text + " " + message)}
    extra = [n for n in NUM.findall(answer) if _norm(n) not in allowed]
    return extra


JUDGE_SYSTEM = (
    "You are a strict fact checker for a shop support assistant. You get FACTS and an ANSWER. "
    "Set supported to false if the ANSWER states any policy, number, time, amount, promise or "
    "fact that is not in FACTS, or if it says a refund or cancellation is confirmed when FACTS "
    "only say it was requested for owner approval. Translation of FACTS into another language "
    "is fine. Reply with JSON only: {\"supported\": true or false, \"unsupported_claims\": [\"...\"]}"
)


def judge(llm, answer, facts_text):
    raw = llm.call("judge", JUDGE_SYSTEM, f"FACTS:\n{facts_text}\n\nANSWER:\n{answer}", json_mode=True)
    data = extract_json(raw) or {}
    if "supported" not in data:
        return {"supported": False, "unsupported_claims": ["judge reply could not be read"]}
    return {"supported": bool(data["supported"]), "unsupported_claims": data.get("unsupported_claims", [])}
