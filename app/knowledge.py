"""Knowledge base, company rules and brand-voice samples, loaded from files.

data/knowledge/*.md|*.txt   product and policy documents, split into sections
data/knowledge/rules.md     hard rules every reply must follow (always in context)
data/brand_voice/*.txt|*.md approved sample emails that define the brand voice

Search is BM25 over sections: no embedding service needed. Swap in a vector
store behind the same `search()` signature when the knowledge base gets large.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set(
    "a an and are as at be but by for from has have i if in is it its me my of on or our so "
    "that the their them this to was we were will with you your".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.tokens = [tokenize(d) for d in docs]
        self.lengths = [len(t) for t in self.tokens]
        self.avg = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        df: Counter[str] = Counter()
        for toks in self.tokens:
            df.update(set(toks))
        n = len(docs)
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}
        self.tf = [Counter(t) for t in self.tokens]

    def scores(self, query: str) -> list[float]:
        terms = tokenize(query)
        out = []
        for tf, length in zip(self.tf, self.lengths):
            s = 0.0
            for term in terms:
                if term not in tf:
                    continue
                freq = tf[term]
                norm = freq + self.k1 * (1 - self.b + self.b * length / (self.avg or 1))
                s += self.idf.get(term, 0.0) * freq * (self.k1 + 1) / norm
            out.append(s)
        return out

    def top(self, query: str, k: int) -> list[tuple[int, float]]:
        ranked = sorted(enumerate(self.scores(query)), key=lambda x: x[1], reverse=True)
        return [(i, s) for i, s in ranked[:k] if s > 0]


@dataclass(frozen=True)
class Section:
    source: str
    title: str
    text: str

    def render(self) -> str:
        return f"[{self.source} > {self.title}]\n{self.text}"


def _split_sections(path: Path) -> list[Section]:
    """Split a markdown/text file on headings (#, ##, ###)."""
    text = path.read_text(encoding="utf-8")
    sections: list[Section] = []
    title, buf = path.stem, []
    for line in text.splitlines():
        heading = re.match(r"^#{1,3}\s+(.*)", line)
        if heading:
            if "".join(buf).strip():
                sections.append(Section(path.name, title, "\n".join(buf).strip()))
            title, buf = heading.group(1).strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append(Section(path.name, title, "\n".join(buf).strip()))
    return sections


class KnowledgeBase:
    RULES_FILE = "rules.md"

    def __init__(self, knowledge_dir: Path, brand_voice_dir: Path) -> None:
        self.knowledge_dir = knowledge_dir
        self.brand_voice_dir = brand_voice_dir
        self.reload()

    def reload(self) -> None:
        self.sections: list[Section] = []
        self.rules = ""
        if self.knowledge_dir.exists():
            for path in sorted(self.knowledge_dir.glob("*")):
                if path.suffix.lower() not in {".md", ".txt"}:
                    continue
                if path.name == self.RULES_FILE:
                    self.rules = path.read_text(encoding="utf-8").strip()
                    continue
                self.sections.extend(_split_sections(path))
        self.index = BM25([f"{s.title}\n{s.text}" for s in self.sections])

        self.voice_samples: list[str] = []
        if self.brand_voice_dir.exists():
            for path in sorted(self.brand_voice_dir.glob("*")):
                if path.suffix.lower() in {".md", ".txt"}:
                    self.voice_samples.append(path.read_text(encoding="utf-8").strip())

    def search(self, query: str, k: int = 5) -> list[Section]:
        return [self.sections[i] for i, _ in self.index.top(query, k)]

    def voice_block(self, max_chars: int = 30000) -> str:
        """All brand-voice samples (they are stable, so they sit in the cached prompt)."""
        out, used = [], 0
        for i, sample in enumerate(self.voice_samples, 1):
            if used + len(sample) > max_chars:
                break
            out.append(f"<sample_{i}>\n{sample}\n</sample_{i}>")
            used += len(sample)
        return "\n".join(out)

    def stats(self) -> dict:
        return {
            "sections": len(self.sections),
            "files": sorted({s.source for s in self.sections}),
            "has_rules": bool(self.rules),
            "voice_samples": len(self.voice_samples),
        }
