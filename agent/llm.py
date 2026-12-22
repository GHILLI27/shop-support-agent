"""LLM access. Gemini through its OpenAI-compatible endpoint (free API key),
plus a tiny offline mock so the whole pipeline can be tested without a key."""
import json
import os
import re
import time

from . import config


def extract_json(text):
    """Pull the first JSON object out of a model reply (handles ```json fences)."""
    if not text:
        return None
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, flags=re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


class GeminiLLM:
    # Free tier allows about 15 requests per minute. We stay safely under it.
    MIN_GAP = 60.0 / float(os.environ.get("GEMINI_RPM", "10"))

    def __init__(self):
        from openai import OpenAI

        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is missing. Put it in the .env file.")
        self.client = OpenAI(api_key=key, base_url=config.GEMINI_BASE_URL, timeout=40, max_retries=0)
        self.models = list(config.MODEL_CANDIDATES)
        self.model = None  # the model name that worked (remembered)
        self.discovered = False
        self._last = 0.0

    def _post(self, **kwargs):
        """One request with rate limiting and automatic wait-and-retry on 429."""
        last = None
        for attempt in range(6):
            wait = self.MIN_GAP - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                return self.client.chat.completions.create(**kwargs)
            except Exception as e:
                last = e
                text = str(e)
                busy = any(x in text for x in ("503", "UNAVAILABLE", "500", "504", "overloaded", "high demand"))
                limited = "429" in text or "RESOURCE_EXHAUSTED" in text
                if not (busy or limited) or "timed out" in text.lower() and attempt >= 2:
                    raise
                if limited and ("PerDay" in text or "per day" in text.lower()):
                    raise RuntimeError("Gemini daily free limit reached. Try again tomorrow or use a second Google account key. " + text[:200])
                m = re.search(r"retry in ([\d.]+)s", text, flags=re.I)
                pause = min(float(m.group(1)) + 2, 65) if m else (20 if limited else 10 * (attempt + 1))
                print(f"   [llm] Gemini {'rate limit' if limited else 'is busy'}, waiting {pause:.0f}s ...")
                time.sleep(pause)
        raise last

    def _discover(self):
        """Ask Google which models this key can use and keep the text 'flash' ones."""
        names = []
        try:
            for m in self.client.models.list():
                n = m.id.replace("models/", "")
                low = n.lower()
                if "flash" in low and not any(x in low for x in ("image", "tts", "live", "audio", "embedding", "thinking", "robotics")):
                    names.append(n)
        except Exception:
            return []
        names.sort(key=lambda n: (0 if "lite" in n else 1, n))
        return [n for n in names if n not in self.models][:6]

    def _try(self, model, system, user, json_mode):
        last = None
        for use_json in ([True, False] if json_mode else [False]):
            try:
                kwargs = dict(
                    model=model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    temperature=0.1,
                )
                if use_json:
                    kwargs["response_format"] = {"type": "json_object"}
                resp = self._post(**kwargs)
                return (resp.choices[0].message.content or "").strip()
            except Exception as e:
                last = e
                if "daily free limit" in str(e):
                    raise
        raise last

    def call(self, task, system, user, json_mode=False):
        if self.model:
            return self._try(self.model, system, user, json_mode)
        last_err = None
        for model in self.models:
            try:
                out = self._try(model, system, user, json_mode)
                self.model = model
                return out
            except Exception as e:
                last_err = e
                if "daily free limit" in str(e):
                    raise
        if not self.discovered:
            self.discovered = True
            for model in self._discover():
                try:
                    out = self._try(model, system, user, json_mode)
                    self.model = model
                    print(f"[llm] using model {model}")
                    return out
                except Exception as e:
                    last_err = e
        raise RuntimeError(f"Gemini call failed: {last_err}")


class MockLLM:
    """Offline stand-in. It checks the plumbing only, NOT answer quality."""

    model = "mock"

    def call(self, task, system, user, json_mode=False):
        if task == "plan":
            return json.dumps({"intent": _keyword_intent(user)})
        if task == "answer":
            facts = user.split("FACTS:")[-1].strip().splitlines()
            facts = [f.lstrip("- ").strip() for f in facts if f.strip()]
            reply = " ".join(facts[:3])
            if "#halluc" in user:
                reply += " Also, we give a 30 percent discount on every refund."
            return reply
        if task == "judge":
            bad = "30 percent" in user
            return json.dumps(
                {"supported": not bad, "unsupported_claims": ["30 percent"] if bad else []}
            )
        return ""


def _keyword_intent(text):
    t = text.lower()
    rules = [
        ("cancellation", ["cancel"]),
        ("damaged_item", ["damaged", "broken", "wrong item", "defective", "torn"]),
        ("refund_request", ["refund", "return", "money back"]),  # needs an order id, see below
        ("order_status", ["where is my order", "track", "status", "delivered"]),
        ("shipping", ["delivery", "shipping", "ship "]),
        ("payment", ["pay", "upi", "card", "cod", "cash"]),
        ("contact", ["hours", "contact", "phone", "open"]),
    ]
    for intent, words in rules:
        if any(w in t for w in words):
            if intent == "refund_request" and "ord" not in t:
                return "returns_refunds"
            return intent
    return "other"


def get_llm():
    if config.BACKEND == "mock":
        return MockLLM()
    return GeminiLLM()
