"""Owner inbox:  python owner.py
Shows refund/cancel requests waiting for approval and questions the agent could not answer.
Answers you type here are saved, so the agent can answer the same question next time."""
from agent import tools


def main():
    while True:
        appr = tools.pending_approvals()
        tick = tools.open_tickets()
        print("\n=== OWNER INBOX ===")
        if not appr and not tick:
            print("Nothing waiting. Done.")
            return
        for a in appr:
            print(f"[{a['id']}] APPROVAL  {a['kind']}  order {a['order_id']}  {a['detail']}")
        for t in tick:
            print(f"[{t['id']}] QUESTION  ({t['reason']})  {t['message']}")
        choice = input("\nType an id (like A-0001 or T-0001), or press Enter to stop: ").strip().upper()
        if not choice:
            return
        if choice.startswith("A-"):
            what = input("Approve or reject? (a/r): ").strip().lower()
            status = "approved" if what.startswith("a") else "rejected"
            tools.set_status(tools.APPROVALS_FILE, choice, status)
            print(f"{choice} marked {status}.")
        elif choice.startswith("T-"):
            rec = next((t for t in tick if t["id"] == choice), None)
            if not rec:
                print("No such open ticket.")
                continue
            ans = input("Your answer for the customer (Enter = just close it): ").strip()
            if ans:
                tools.learn_owner_answer(rec["message"], ans)
                print("Saved. The agent will use this answer next time.")
            tools.set_status(tools.TICKETS_FILE, choice, "closed")
            print(f"{choice} closed.")
        else:
            print("Please type an id that starts with A- or T-.")


if __name__ == "__main__":
    main()
