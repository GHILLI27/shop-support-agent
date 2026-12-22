"""The support agent: plan -> tools -> answer -> guard -> (retry | safe escalation)."""
import re

from . import config, tools, tracing
from .guard import judge, numeric_check
from .llm import extract_json, get_llm

INTENTS = [
    "returns_refunds",  # general question about return / refund rules
    "refund_request",  # customer wants a refund or return for THEIR order
    "cancellation",
    "damaged_item",
    "order_status",
    "shipping",
    "payment",
    "contact",
    "other",
]
NEEDS_ORDER = {"refund_request", "cancellation", "damaged_item", "order_status"}

PLAN_SYSTEM = (
    "You classify a customer message for a small online shop. The message may be in English or Tamil. "
    "Pick exactly one intent:\n"
    "returns_refunds = general question about return or refund rules (no specific order)\n"
    "refund_request = customer wants a refund or return for their own order\n"
    "cancellation = wants to cancel an order\n"
    "damaged_item = item arrived damaged, broken or wrong\n"
    "order_status = asking where their order is or its status\n"
    "shipping = delivery time or shipping fee question\n"
    "payment = payment methods\n"
    "contact = support hours or contact\n"
    "other = anything else, including product questions, warranty, discounts, or anything not clearly above\n"
    'Reply with JSON only: {"intent": "<one of the above>"}'
)

ANSWER_SYSTEM = (
    "You are the customer support assistant of {shop}, a small online shop. "
    "Answer the customer using ONLY the FACTS given. Never add any policy, number, date, amount or promise "
    "that is not in FACTS. Never say a refund or cancellation is done unless FACTS say so; if FACTS say it was "
    "sent to the owner for approval, say exactly that. Be polite and short (maximum 4 sentences). "
    "Reply in {language}. Do not mention the word FACTS."
)

TEXT = {
    "escalate": {
        "en": "I don't have a confirmed answer for this, so I have passed it to the shop owner (ticket {id}). They will reply during support hours, 10 AM to 7 PM IST, Monday to Saturday.",
        "ta": "இதற்கு உறுதியான பதில் என்னிடம் இல்லை. அதனால் கடை உரிமையாளருக்கு அனுப்பிவிட்டேன் (டிக்கெட் {id}). ஆதரவு நேரத்தில், திங்கள் முதல் சனி வரை காலை 10 மணி முதல் மாலை 7 மணி வரை, அவர் பதில் சொல்வார்.",
    },
    "ask_order": {
        "en": "Please share your order ID (for example ORD-1001) so I can check it.",
        "ta": "உங்கள் ஆர்டர் ஐடியை (எடுத்துக்காட்டு: ORD-1001) தெரிவியுங்கள், நான் சரிபார்க்கிறேன்.",
    },
    "no_order": {
        "en": "I could not find order {id}. Please check the order ID and send it again.",
        "ta": "{id} என்ற ஆர்டர் எனக்குக் கிடைக்கவில்லை. ஆர்டர் ஐடியை சரிபார்த்து மீண்டும் அனுப்புங்கள்.",
    },
    "error": {
        "en": "Sorry, I am having a technical problem. I have passed your message to the shop owner (ticket {id}).",
        "ta": "மன்னிக்கவும், தொழில்நுட்பப் பிரச்சனை உள்ளது. உங்கள் செய்தியை கடை உரிமையாளருக்கு அனுப்பிவிட்டேன் (டிக்கெட் {id}).",
    },
}

ORDER_RE = re.compile(r"ORD[-\s]?(\d{3,6})", re.I)
TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")


def detect_language(text):
    return "ta" if TAMIL_RE.search(text) else "en"


class SupportAgent:
    def __init__(self):
        self.llm = get_llm()
        self.sessions = {}  # session id -> {"last_order": ...}  (short-term memory)

    # ------------------------------------------------------------------
    def handle(self, message, session_id="default"):
        mem = self.sessions.setdefault(session_id, {"last_order": None})
        with tracing.span("support_agent.handle", "AGENT", input=message) as root:
            root.set("session.id", session_id)
            result = self._run(message, mem, root)
            root.output(result["answer"])
            root.set("agent.intent", result["intent"])
            root.set("agent.action", result["action"])
            root.set("agent.guard_passed", result["guard"].get("passed", False))
        return result

    # ------------------------------------------------------------------
    def _run(self, message, mem, root):
        lang = detect_language(message)
        steps = []
        res = {
            "answer": "", "action": "", "intent": "other", "language": lang,
            "order_id": None, "facts": [], "guard": {}, "ticket": None,
            "approval": None, "steps": steps, "_effects": [],
        }

        # 1) PLAN: which kind of question is this?
        with tracing.span("plan", "CHAIN", input=message) as sp:
            intent = "other"
            try:
                raw = self.llm.call("plan", PLAN_SYSTEM, message, json_mode=True)
                data = extract_json(raw) or {}
                if data.get("intent") in INTENTS:
                    intent = data["intent"]
            except Exception as e:
                steps.append(f"plan failed: {e}")
                return self._escalate(res, message, "error", "llm_error")
            sp.output(intent)
        res["intent"] = intent
        steps.append(f"intent = {intent}")

        # 2) TOOLS
        facts = []
        order = None
        m = ORDER_RE.search(message)
        order_id = f"ORD-{m.group(1)}" if m else (mem["last_order"] if intent in NEEDS_ORDER else None)
        if intent in NEEDS_ORDER:
            if not order_id:
                res["action"] = "asked_order_id"
                res["answer"] = TEXT["ask_order"][lang]
                steps.append("no order id -> asked the customer for it")
                return self._finish(res)
            with tracing.span("tool.get_order", "TOOL", input=order_id) as sp:
                order = tools.get_order(order_id)
                sp.output(order or "not found")
            if not order:
                res["action"] = "order_not_found"
                res["answer"] = TEXT["no_order"][lang].format(id=order_id)
                steps.append(f"{order_id} not found")
                return self._finish(res)
            mem["last_order"] = order_id
            res["order_id"] = order_id
            facts += tools.order_facts(order)
            facts += self._order_actions(intent, order, message, res, steps)

        with tracing.span("tool.retrieve_policy", "RETRIEVER", input=f"{intent}: {message}") as sp:
            policy = tools.retrieve_policy(intent, message)
            sp.output(policy)
        facts += [f for _, f in policy]
        res["facts"] = facts
        steps.append(f"{len(facts)} facts collected")

        if not facts:
            steps.append("no facts -> escalate instead of guessing")
            return self._escalate(res, message, "escalate", "no_supported_answer")

        # 3) ANSWER + 4) GUARD (one retry, then safe escalation)
        facts_text = "\n".join(f"- {f}" for f in facts)
        feedback = ""
        for attempt in (1, 2):
            try:
                with tracing.span(f"answer_attempt_{attempt}", "CHAIN", input=message) as sp:
                    answer = self._compose(message, facts_text, lang, feedback)
                    sp.output(answer)
            except Exception as e:
                steps.append(f"answer failed: {e}")
                return self._escalate(res, message, "error", "llm_error")

            with tracing.span("guard", "GUARDRAIL", input=answer) as gs:
                extra = numeric_check(answer, facts_text, message)
                try:
                    verdict = judge(self.llm, answer, facts_text)
                except Exception as e:
                    verdict = {"supported": False, "unsupported_claims": [f"judge error: {e}"]}
                passed = (not extra) and verdict["supported"]
                gs.set("guard.numeric_extra", extra)
                gs.set("guard.judge_supported", verdict["supported"])
                gs.set("guard.passed", passed)
            res["guard"] = {"passed": passed, "numeric_extra": extra, "judge": verdict, "attempts": attempt}
            steps.append(f"attempt {attempt}: guard {'PASSED' if passed else 'FAILED'}")
            if passed:
                res["answer"] = answer
                res["action"] = res["action"] or "answered"
                self._apply_effects(res)
                return self._finish(res)
            problems = list(extra) + list(verdict.get("unsupported_claims", []))
            feedback = "Your previous answer had unsupported content: " + "; ".join(map(str, problems)) + ". Use only the facts."

        steps.append("guard failed twice -> safe escalation")
        res["action_before"] = res["action"]
        return self._escalate(res, message, "escalate", "guard_failed", keep_guard=True)

    # ------------------------------------------------------------------
    def _order_actions(self, intent, order, message, res, steps):
        """Rules that depend on the order. Done in code so they are always exact."""
        facts = []
        if intent == "refund_request":
            with tracing.span("tool.check_refund_eligibility", "TOOL", input=order["id"]) as sp:
                elig = tools.check_refund_eligibility(order)
                sp.output(elig)
            facts.append(elig["reason"])
            if elig["eligible"]:
                aid = tools.peek_id("A")
                res["_effects"].append(("approval", ("refund", order["id"], f"Refund {elig['refund_amount']} rupees", message)))
                res["approval"] = aid
                res["action"] = "approval_requested"
                facts.append(f"Refund of {elig['refund_amount']} rupees (shipping fee excluded) has been sent to the shop owner for approval as request {aid}. It is not confirmed until the owner approves.")
                steps.append(f"eligible -> approval request {aid} prepared for the owner")
            else:
                res["action"] = "declined_by_policy"
                steps.append("not eligible under policy")
        elif intent == "cancellation":
            if order["status"] == "processing":
                aid = tools.peek_id("A")
                res["_effects"].append(("approval", ("cancellation", order["id"], "Cancel before dispatch", message)))
                res["approval"] = aid
                res["action"] = "approval_requested"
                facts.append(f"The order has not been dispatched, so it can be cancelled. The cancellation request {aid} was sent to the shop owner for confirmation.")
                steps.append(f"cancellation request {aid} prepared for the owner")
            else:
                res["action"] = "declined_by_policy"
                facts.append("The order was already dispatched, so it cannot be cancelled. After delivery the customer can use the return process.")
                steps.append("already dispatched -> cannot cancel")
        elif intent == "damaged_item":
            if order["status"] == "delivered" and order["delivered_days_ago"] <= tools.DAMAGE_WINDOW_DAYS:
                tid = tools.peek_id("T")
                res["_effects"].append(("ticket", ("damage_claim", message, "damaged item within 48 hours", order["id"])))
                res["ticket"] = tid
                res["action"] = "ticket_created"
                facts.append(f"The report is within 48 hours of delivery. A damage claim ticket {tid} was created. The shop owner will contact the customer about the photo and decide between replacement and refund.")
                steps.append(f"damage claim ticket {tid}")
            else:
                tid = tools.peek_id("T")
                res["_effects"].append(("ticket", ("damage_claim_late", message, "damage report outside 48 hours or not delivered", order["id"])))
                res["ticket"] = tid
                res["action"] = "ticket_created"
                facts.append(f"Damage must be reported within 48 hours of delivery. Ticket {tid} was created so the shop owner can review this case.")
                steps.append(f"late damage report ticket {tid}")
        return facts

    def _compose(self, message, facts_text, lang, feedback):
        language = "Tamil (தமிழ்)" if lang == "ta" else "English"
        system = ANSWER_SYSTEM.format(shop=config.SHOP_NAME, language=language)
        user = f"Customer message:\n{message}\n\nFACTS:\n{facts_text}"
        if feedback:
            user += f"\n\n{feedback}"
        return self.llm.call("answer", system, user).strip()

    def _apply_effects(self, res):
        """Only after the guard passed do we really create tickets / approval requests."""
        for kind, args in res.pop("_effects", []):
            made = tools.create_approval(*args) if kind == "approval" else tools.create_ticket(*args)
            res["steps"].append(f"saved {made} for the owner")

    def _escalate(self, res, message, kind, reason, keep_guard=False):
        res["_effects"] = []
        res["approval"] = None
        tid = tools.create_ticket("question", message, reason, res.get("order_id"))
        res["ticket"] = tid
        res["action"] = "escalated"
        key = "error" if kind == "error" else "escalate"
        res["answer"] = TEXT[key][res["language"]].format(id=tid)
        res["steps"].append(f"ticket {tid} created for the owner ({reason})")
        return self._finish(res)

    def _finish(self, res):
        res.setdefault("guard", {})
        res.pop("_effects", None)
        return res
