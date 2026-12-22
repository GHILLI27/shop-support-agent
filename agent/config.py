"""Tiny .env loader and shared settings (no extra packages needed)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_env():
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


load_env()

SHOP_NAME = os.environ.get("SHOP_NAME", "Demo Shop")
BACKEND = os.environ.get("LLM_BACKEND", "gemini")  # "gemini" or "mock"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# Tried in this order. The first one that works is remembered.
MODEL_CANDIDATES = [
    m.strip()
    for m in os.environ.get(
        "GEMINI_MODEL", "gemini-3.5-flash-lite,gemini-3.5-flash,gemini-flash-latest,gemini-flash-lite-latest"
    ).split(",")
    if m.strip()
]
