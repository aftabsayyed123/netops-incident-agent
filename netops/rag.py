"""Runbook retrieval: split runbooks into sections, rank them by keyword overlap (IDF-weighted)."""
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

RUNBOOK_DIR = Path(__file__).resolve().parent.parent / "runbooks"
STOP = set("the a an and or to of in on is are be it this that with as at by from for if then all any its".split())


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2]


@lru_cache(maxsize=1)
def load_sections() -> tuple:
    sections = []
    for path in sorted(RUNBOOK_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        title = text.splitlines()[0].lstrip("# ").strip()
        for part in re.split(r"\n(?=## )", text):
            heading = part.splitlines()[0].lstrip("# ").strip()
            sections.append({"runbook": path.stem, "title": title, "section": heading, "text": part.strip()})
    return tuple(sections)


def search_runbooks(query: str, limit: int = 3) -> list[dict]:
    sections = load_sections()
    docs = [Counter(tokens(s["title"] * 2 + " " + s["text"])) for s in sections]
    df = Counter(w for d in docs for w in d)
    words = set(tokens(query))
    scored = []
    for section, doc in zip(sections, docs):
        score = sum(math.log(1 + len(docs) / df[w]) * (1 + math.log(doc[w])) for w in words if w in doc)
        if score > 0:
            scored.append((round(score, 3), section))
    scored.sort(key=lambda p: p[0], reverse=True)
    return [s | {"score": score} for score, s in scored[:limit]]
