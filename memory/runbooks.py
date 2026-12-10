"""Runbook search: BM25 over the sections of the markdown files in runbooks/."""

import math
import re
from collections import Counter
from pathlib import Path

from pydantic import BaseModel

from memory.embed import tokens

RUNBOOK_DIR = Path(__file__).resolve().parent.parent / "runbooks"


class RunbookSection(BaseModel):
    runbook: str
    heading: str
    text: str


class RunbookHit(BaseModel):
    section: RunbookSection
    score: float


def split_sections(name: str, markdown: str) -> list[RunbookSection]:
    """One section per '## ' heading; the title line is kept with each section."""
    title_match = re.search(r"^# (.+)$", markdown, re.M)
    title = title_match.group(1).strip() if title_match else name
    parts = re.split(r"^## ", markdown, flags=re.M)
    sections = []
    for part in parts[1:]:
        heading, _, body = part.partition("\n")
        sections.append(RunbookSection(runbook=title, heading=heading.strip(), text=body.strip()))
    return sections


class RunbookIndex:
    K1 = 1.4
    B = 0.75

    def __init__(self, sections: list[RunbookSection]) -> None:
        self.sections = sections
        self.docs = [Counter(tokens(f"{s.runbook} {s.heading} {s.text}")) for s in sections]
        self.avg_len = sum(sum(d.values()) for d in self.docs) / max(len(self.docs), 1)
        df: Counter[str] = Counter()
        for doc in self.docs:
            df.update(doc.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    @classmethod
    def load(cls, directory: Path = RUNBOOK_DIR) -> "RunbookIndex":
        sections: list[RunbookSection] = []
        for path in sorted(directory.glob("*.md")):
            sections += split_sections(path.stem, path.read_text(encoding="utf-8"))
        return cls(sections)

    def search(self, query: str, k: int = 3) -> list[RunbookHit]:
        terms = tokens(query)
        hits = []
        for section, doc in zip(self.sections, self.docs, strict=True):
            length = sum(doc.values())
            score = 0.0
            for t in terms:
                f = doc.get(t, 0)
                if f:
                    norm = f + self.K1 * (1 - self.B + self.B * length / self.avg_len)
                    score += self.idf[t] * f * (self.K1 + 1) / norm
            if score > 0:
                hits.append(RunbookHit(section=section, score=round(score, 3)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]
