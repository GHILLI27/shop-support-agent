"""Plain-Python tools the agent can use. No AI here, so these never hallucinate."""
import json
import re
import time

from .config import DATA

POLICY_FILE = DATA / "policy.md"
ORDERS_FILE = DATA / "orders.json"
OWNER_ANSWERS_FILE = DATA / "owner_answers.md"
TICKETS_FILE = DATA / "tickets.jsonl"
APPROVALS_FILE = DATA / "approvals.jsonl"

RETURN_WINDOW_DAYS = 7
DAMAGE_WINDOW_DAYS = 2
NON_RETURNABLE = {"earphones", "innerwear"}

INTENT_SECTIONS = {
    "returns_refunds": ["Returns", "Refunds", "Non-returnable items"],
    "refund_request": ["Returns", "Refunds", "Non-returnable items"],
    "cancellation": ["Cancellation"],
    "damaged_item": ["Damaged or wrong items"],
    "shipping": ["Shipping and delivery"],
    "order_status": ["Shipping and delivery"],
    "payment": ["Payments"],
    "contact": ["Contact"],
}

STOP = set(
    "the a an and or of to is are do you i my me we it in on for with can what how when "
    "please your this that be have has will would should if at as from by not no yes".split()
)


# ---------- policy retrieval ----------
def _sections():
    text = POLICY_FILE.read_text(encoding="utf-8")
    out = {}
    for block in re.split(r"^## ", text, flags=re.M)[1:]:
        title, _, body = block.partition("\n")
        out[title.strip()] = [
            l.lstrip("- ").strip() for l in body.splitlines() if l.strip().startswith("-")
        ]
    return out


def _owner_answers():
    if not OWNER_ANSWERS_FILE.exists():
        return []
    items = []
    for block in OWNER_ANSWERS_FILE.read_text(encoding="utf-8").split("\n\n"):
        m = re.search(r"Q:\s*(.*?)\nA:\s*(.*)", block.strip(), flags=re.S)
        if m:
            items.append((m.group(1).strip(), m.group(2).strip()))
    return items


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2}


def retrieve_policy(intent, message):
    """Return a list of (source, fact) strings the answer is allowed to use."""
    facts = []
    secs = _sections()
    for title in INTENT_SECTIONS.get(intent, []):
        for line in secs.get(title, []):
            facts.append((f"policy:{title}", line))
    qwords = _words(message)
    # keyword fallback over every policy line (used mainly when intent is "other")
    if not facts:
        scored = []
        for title, lines in secs.items():
            for line in lines:
                score = len(qwords & _words(line))
                if score >= 2:
                    scored.append((score, title, line))
        for score, title, line in sorted(scored, reverse=True)[:4]:
            facts.append((f"policy:{title}", line))
    # answers the owner gave earlier (the agent learns from these)
    for q, a in _owner_answers():
        if len(qwords & _words(q)) >= 2:
            facts.append(("owner_answer", a))
    return facts


# ---------- orders ----------
def get_order(order_id):
    orders = json.loads(ORDERS_FILE.read_text(encoding="utf-8"))
    o = orders.get(order_id)
    if o:
        o = dict(o, id=order_id)
    return o


def order_facts(o):
    f = [f"Order {o['id']} is for {o['item']}, price {o['price']} rupees, paid by {o['payment']}."]
    if o["status"] == "delivered":
        f.append(f"Order {o['id']} was delivered {o['delivered_days_ago']} days ago.")
    elif o["status"] == "shipped":
        f.append(f"Order {o['id']} has been shipped and is on the way.")
    else:
        f.append(f"Order {o['id']} is still being processed and has not been dispatched.")
    return f


def check_refund_eligibility(o):
    """Exact rule check done in code, not by the AI."""
    if o["status"] != "delivered":
        return {"eligible": False, "reason": "The order has not been delivered yet, so a return is not possible. It can be cancelled before dispatch."}
    if o.get("final_sale"):
        return {"eligible": False, "reason": "This item is marked Final Sale and cannot be returned or refunded."}
    if o["category"] in NON_RETURNABLE:
        return {"eligible": False, "reason": f"{o['item']} cannot be returned because of hygiene rules."}
    if o["delivered_days_ago"] > RETURN_WINDOW_DAYS:
        return {"eligible": False, "reason": f"The return window is {RETURN_WINDOW_DAYS} days from delivery and this order was delivered {o['delivered_days_ago']} days ago."}
    refund = o["price"]
    return {"eligible": True, "reason": f"The order is within the {RETURN_WINDOW_DAYS} day return window.", "refund_amount": refund}


# ---------- tickets and approvals (human in the loop) ----------
def _append(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _read(path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _next_id(path, prefix):
    ids = {r["id"] for r in _read(path)}
    return f"{prefix}-{len(ids) + 1:04d}"


def peek_id(kind):
    """The id the next ticket ('T') or approval ('A') will get."""
    return _next_id(TICKETS_FILE, "T") if kind == "T" else _next_id(APPROVALS_FILE, "A")


def create_ticket(kind, message, reason, order_id=None):
    tid = _next_id(TICKETS_FILE, "T")
    _append(TICKETS_FILE, {"id": tid, "kind": kind, "message": message, "reason": reason, "order_id": order_id, "status": "open", "time": time.strftime("%Y-%m-%d %H:%M:%S")})
    return tid


def create_approval(kind, order_id, detail, message):
    aid = _next_id(APPROVALS_FILE, "A")
    _append(APPROVALS_FILE, {"id": aid, "kind": kind, "order_id": order_id, "detail": detail, "message": message, "status": "pending", "time": time.strftime("%Y-%m-%d %H:%M:%S")})
    return aid


def _latest(path):
    latest = {}
    for r in _read(path):
        latest.setdefault(r["id"], {}).update(r)
    return latest


def open_tickets():
    return [r for r in _latest(TICKETS_FILE).values() if r["status"] == "open"]


def pending_approvals():
    return [r for r in _latest(APPROVALS_FILE).values() if r["status"] == "pending"]


def set_status(path, rid, status, extra=None):
    rec = {"id": rid, "status": status, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    if extra:
        rec.update(extra)
    _append(path, rec)


def learn_owner_answer(question, answer):
    with open(OWNER_ANSWERS_FILE, "a", encoding="utf-8") as f:
        f.write(f"Q: {question.strip()}\nA: {answer.strip()}\n\n")
