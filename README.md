# Shop Support Agent (Future AGI Hacks, Track 04: Customer support and experience)

A support agent for a small online shop. It answers return, refund, cancellation, damage and delivery
questions in **English and Tamil**, strictly from the shop policy and the customer's real order data.
If it is not sure, it does **not guess**: it hands the question to the shop owner, and learns from the owner's reply.

## The problem
Small shop owners lose time answering the same refund questions all day, and generic chatbots invent
policies ("sure, 30 days!") that the owner then has to honour. This agent only says what the policy
and the order data support, and a human approves anything that costs money.

## How the agent works
`plan -> tools -> answer -> guard -> (retry | safe escalation)`

1. **Plan**: the model classifies the message (refund request, cancellation, damaged item, shipping, ...).
2. **Tools (plain Python, no AI)**: order lookup, exact refund eligibility rules (7 day window, final sale,
   hygiene items), policy retrieval, ticket and approval creation.
3. **Answer**: the model may only use the collected facts and replies in the customer's language.
4. **Guard** (runs on every answer):
   - a number check: every number in the answer must exist in the facts or in the customer's message,
   - an LLM fact-checker: every claim must be supported by the facts.
   If the guard fails, the agent retries once, then escalates instead of showing a risky answer.
5. **Human in the loop**: refunds and cancellations are only *requests* until the owner approves them
   (owner page at `/owner`). Side effects are created only after the guard passes.
6. **Learns**: when the owner answers an escalated question, the answer is stored and used next time.
7. **Memory**: remembers the order in the conversation ("Can I cancel it?" works after "Where is ORD-1004?").

## How it avoids hallucinating (one paragraph for judges)
Rules that must be exact (refund windows, final sale, order status) are computed in code, not by the model.
The model only phrases an answer from a closed list of facts. A number check and a second fact-checking
pass verify each answer before it is shown; failures are retried once and then escalated to the owner with
a ticket instead of guessing. Unknown questions (warranty, Bitcoin, ...) are escalated, never invented.

## Future AGI usage
- **Tracing** (traceAI): every conversation is one trace with spans for plan, tools, retrieval, each answer
  attempt and the guard. Model calls are traced automatically.
- **Evals** (`ai-evaluation`): `run_evals.py` runs a 20 case test set (policy traps, Tamil, memory,
  prompt injection, discount bait) with exact checks, and scores every answer for **faithfulness**
  with a Future AGI eval. Results are written to `evals/results.md`.
- Screenshots of traces and eval scores: see the `screenshots/` folder.

## Setup (Windows, free, no credit card)
1. Install Python 3.9 or newer.
2. Create `.env` from `.env.example` and fill `GEMINI_API_KEY` (free, from aistudio.google.com/apikey),
   `FI_API_KEY` and `FI_SECRET_KEY` (from app.futureagi.com, Keys page).
3. Install and run:
```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```
4. Open http://localhost:8000 (customer chat) and http://localhost:8000/owner (owner inbox).
5. Run the tests: `.venv\Scripts\python.exe run_evals.py`
6. Terminal chat instead of web: `python cli.py`. Owner inbox in terminal: `python owner.py`.

Try order IDs `ORD-1001` to `ORD-1006` (sample orders in `data/orders.json`).
To test without any keys, set `LLM_BACKEND=mock` (checks the plumbing only, not answer quality).

## Files
- `agent/agent.py` the agent loop, `agent/tools.py` tools, `agent/guard.py` anti-hallucination guard
- `agent/llm.py` Gemini client (free tier), `agent/tracing.py` Future AGI tracing
- `data/policy.md` the shop policy (fictional demo shop), `data/orders.json` sample orders
- `evals/cases.json` test set, `run_evals.py` eval runner

## Limits (honest)
Demo shop and sample orders only. Customers are not authenticated (a real shop would verify the order with the
phone number). The shop policy is fictional.
