"""Find the right guide note.

The assistant searches by meaning (vectors). Keyword search (BM25) and a mix of both are here for comparison:
eval/run_eval.py scores all three, and searching by meaning did best.

The notes in data/guides.json are written in our own words. Each one names the HPE guide it is based on.
"""
import json
import math
import re
from collections import Counter
from dataclasses import dataclass

from nltk.stem import PorterStemmer

from . import config

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # the embedding model expects this
# Both limits were tuned on the dev questions.
MIN_SIMILARITY = 0.64  # below this, the notes don't cover the question
SURE_SIMILARITY = 0.77  # from here on, they do; in between, the language model decides

_stemmer = PorterStemmer()
_STOPWORDS = frozenset(
    "a an and any are as at be been but by can do does for from had has have how i if in is it its me my of on or "
    "our shall should so than that the their them there they this to was we were what when which who will with you "
    "your server".split()
)


@dataclass(frozen=True)
class Note:
    id: str
    title: str
    asks: tuple[str, ...]  # how people might ask for this note; used only for searching
    summary: str
    steps: tuple[str, ...]
    caution: str
    sources: tuple[dict, ...]

    @property
    def text(self) -> str:
        return "\n".join([self.title, self.summary, *self.steps])


def load_notes() -> dict[str, Note]:
    data = json.loads(config.GUIDES_JSON.read_text(encoding="utf-8"))
    notes = {}
    for item in data["notes"]:
        sources = tuple(
            {**data["documents"][s["document"]], "section": s["section"], "pages": s["pages"]} for s in item["sources"]
        )
        notes[item["id"]] = Note(
            item["id"], item["title"], tuple(item["asks"]), item["summary"], tuple(item["steps"]), item["caution"], sources
        )
    return notes


def tokenize(text: str) -> list[str]:
    return [_stemmer.stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOPWORDS]


class BM25:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [Counter(tokenize(t)) for t in texts]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.average = sum(self.lengths) / len(self.lengths)
        self.k1, self.b = k1, b
        counts = Counter(term for d in self.docs for term in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in counts.items()}

    def rank(self, query: str) -> list[int]:
        """Indexes of matching documents, best first."""
        terms, scores = tokenize(query), {}
        for i, doc in enumerate(self.docs):
            norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.average)
            score = sum(self.idf[t] * doc[t] * (self.k1 + 1) / (doc[t] + norm) for t in terms if t in doc)
            if score > 0:
                scores[i] = score
        return sorted(scores, key=scores.get, reverse=True)


def fuse(rankings: list[list[str]], k: int = 60) -> list[str]:
    """Reciprocal rank fusion: notes ranked well by both searches come first."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)


class GuideSearch:
    def __init__(self):
        from sentence_transformers import SentenceTransformer

        self.notes = load_notes()
        self._ids = list(self.notes)
        # Each note gets several vectors: one for its text and one for each way people might ask for it.
        entries = [(n.id, t) for n in self.notes.values() for t in (n.text, n.title, *n.asks)]
        self._owners = [note_id for note_id, _ in entries]
        self._bm25 = BM25(["\n".join([n.text, *n.asks]) for n in self.notes.values()])
        self._model = SentenceTransformer(str(config.EMBED_MODEL), device="cpu")
        # With only 130 vectors, comparing against all of them is instant, so no vector database is needed.
        self._vectors = self._model.encode([t for _, t in entries], normalize_embeddings=True)

    def similarities(self, query: str) -> dict[str, float]:
        """How close the question is to each note, using the note's best matching vector."""
        vector = self._model.encode(QUERY_PREFIX + query, normalize_embeddings=True)
        scores = dict.fromkeys(self._ids, -1.0)
        for note_id, score in zip(self._owners, (self._vectors @ vector).tolist()):
            scores[note_id] = max(scores[note_id], score)
        return scores

    def rank(self, query: str, mode: str = "vector", scores: dict[str, float] | None = None) -> list[str]:
        if mode not in ("vector", "keyword", "hybrid"):
            raise ValueError(f"Unknown search mode: {mode}")
        rankings = []
        if mode in ("vector", "hybrid"):
            scores = scores or self.similarities(query)
            rankings.append(sorted(scores, key=scores.get, reverse=True))
        if mode in ("keyword", "hybrid"):
            rankings.append([self._ids[i] for i in self._bm25.rank(query)])
        return rankings[0] if len(rankings) == 1 else fuse(rankings)

    def search(self, query: str, top_k: int = 3) -> tuple[list[Note], bool]:
        """The best notes, and whether the match is clear. The list is empty if nothing is close."""
        scores = self.similarities(query)
        closest = max(scores.values())
        if closest < MIN_SIMILARITY:
            return [], True
        return [self.notes[i] for i in self.rank(query, scores=scores)[:top_k]], closest >= SURE_SIMILARITY
