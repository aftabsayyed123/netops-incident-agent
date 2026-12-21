import os
from functools import lru_cache


def llm_mode() -> str:
    mode = os.getenv("LLM_MODE", "").strip().lower()
    if mode in ("openai", "fake"):
        return mode
    return "openai" if os.getenv("OPENAI_API_KEY") else "fake"


@lru_cache(maxsize=1)
def get_client():
    from openai import OpenAI
    return OpenAI(timeout=60, max_retries=2)
