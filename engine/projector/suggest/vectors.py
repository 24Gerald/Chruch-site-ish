"""Meaning vectors for every verse, for finding scripture by what it says.

* ``Embedder`` wraps a small sentence-embedding model (fastembed + onnxruntime, ~65 MB,
  BAAI/bge-small-en-v1.5). It runs offline once downloaded into ``data/models/embeddings``.
* ``VerseVectors`` holds one vector per verse of one translation (BSB by default: modern
  English matches how preachers paraphrase), saved in ``data/embeddings/`` (not committed;
  rebuild with ``python -m projector.suggest build``). Passages of 2-4 verses are searched too,
  using the average of their verses' vectors, so stories that span verses are found.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[3]
MODEL_DIR = REPO / "data" / "models" / "embeddings"
INDEX_DIR = REPO / "data" / "embeddings"
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_TRANSLATION = "BSB"
WINDOWS = (2, 3, 4)  # passage lengths searched besides single verses


def _slug(model: str) -> str:
    return model.replace("/", "__")


class Embedder:
    def __init__(self, model: str = DEFAULT_MODEL, threads: int | None = None) -> None:
        from fastembed import TextEmbedding

        self.model = model
        try:
            self._m = TextEmbedding(model, cache_dir=str(MODEL_DIR), threads=threads, local_files_only=True)
        except Exception:
            self._m = TextEmbedding(model, cache_dir=str(MODEL_DIR), threads=threads)

    def passages(self, texts: list[str], batch_size: int = 64) -> np.ndarray:
        return _norm(np.array(list(self._m.embed(texts, batch_size=batch_size)), dtype=np.float32))

    def query(self, text: str) -> np.ndarray:
        return _norm(np.array(list(self._m.query_embed([text])), dtype=np.float32))[0]


def _norm(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-9)


class VerseVectors:
    def __init__(self, refs: list[tuple[str, int, int]], vectors: np.ndarray, model: str, translation: str) -> None:
        self.refs = refs  # (book, chapter, verse) per row
        self.vectors = vectors.astype(np.float32)
        self.model = model
        self.translation = translation
        self.row = {tuple(r): i for i, r in enumerate(refs)}
        self._build_windows()

    # ------------------------------------------------------------ passages
    def _build_windows(self) -> None:
        """Rows for passages of 2-4 consecutive verses in the same chapter (mean of the verses)."""
        spans, vecs = [], []
        n = len(self.refs)
        for w in WINDOWS:
            for i in range(n - w + 1):
                b, c, _ = self.refs[i]
                if self.refs[i + w - 1][0] != b or self.refs[i + w - 1][1] != c:
                    continue
                spans.append((i, i + w - 1))
            # vectorised mean per window length
        if spans:
            cs = np.cumsum(np.vstack([np.zeros((1, self.vectors.shape[1]), np.float32), self.vectors]), axis=0)
            idx = np.array(spans)
            sums = cs[idx[:, 1] + 1] - cs[idx[:, 0]]
            vecs = _norm(sums / (idx[:, 1] - idx[:, 0] + 1)[:, None])
        self.spans = [(i, i) for i in range(n)] + spans
        self.all = np.vstack([self.vectors, vecs]) if spans else self.vectors

    def ref_of(self, span: tuple[int, int]) -> str:
        (b, c, v1), (_, _, v2) = self.refs[span[0]], self.refs[span[1]]
        return f"{b}.{c}.{v1}" if v1 == v2 else f"{b}.{c}.{v1}-{v2}"

    def similarity(self, q: np.ndarray, keys: list[tuple[str, int, int]]) -> float:
        """Meaning similarity of the query with these verses taken together."""
        rows = [self.row[k] for k in keys if k in self.row]
        if not rows:
            return 0.0
        v = self.vectors[rows].mean(axis=0)
        return float(v @ q / max(np.linalg.norm(v), 1e-9))

    def search(self, q: np.ndarray, k: int = 20) -> list[tuple[str, float, tuple[int, int]]]:
        sims = self.all @ q
        top = np.argpartition(-sims, min(k, len(sims) - 1))[:k]
        top = top[np.argsort(-sims[top])]
        return [(self.ref_of(self.spans[i]), float(sims[i]), self.spans[i]) for i in top]

    # ------------------------------------------------------------ io
    @staticmethod
    def path(model: str = DEFAULT_MODEL, translation: str = DEFAULT_TRANSLATION) -> Path:
        return INDEX_DIR / _slug(model) / translation

    def save(self) -> Path:
        d = self.path(self.model, self.translation)
        d.mkdir(parents=True, exist_ok=True)
        np.save(d / "vectors.npy", self.vectors.astype(np.float16))
        (d / "refs.json").write_text(json.dumps(self.refs), encoding="utf-8")
        return d

    @classmethod
    def load(cls, model: str = DEFAULT_MODEL, translation: str = DEFAULT_TRANSLATION) -> "VerseVectors | None":
        d = cls.path(model, translation)
        if not (d / "vectors.npy").exists():
            return None
        refs = [tuple(r) for r in json.loads((d / "refs.json").read_text(encoding="utf-8"))]
        return cls(refs, np.load(d / "vectors.npy").astype(np.float32), model, translation)  # type: ignore[arg-type]

    @classmethod
    def build(cls, store, embedder: Embedder, translation: str = DEFAULT_TRANSLATION, progress=print, batch: int = 256) -> "VerseVectors":
        from projector.bible.books import BOOKS

        tr = store._tr(translation)
        refs, texts = [], []
        for b in BOOKS:
            for c, verses in enumerate(tr.books[b.index], start=1):
                for v, text in enumerate(verses, start=1):
                    if text:
                        refs.append((b.code, c, v))
                        texts.append(text)
        out = []
        t0 = time.time()
        for i in range(0, len(texts), batch):
            out.append(embedder.passages(texts[i : i + batch]))
            done = min(i + batch, len(texts))
            rate = done / max(time.time() - t0, 1e-6)
            progress(f"  {done}/{len(texts)} verses, about {int((len(texts) - done) / rate)} s left")
        return cls(refs, np.vstack(out), embedder.model, translation)
