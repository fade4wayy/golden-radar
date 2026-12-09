"""The team's own model: a second opinion next to the rules.

A linear model on word and character n-grams (TF-IDF). It trains in seconds on a laptop CPU, answers in
milliseconds and needs no network. It predicts three things: whether a news item concerns the company,
the signed impact, and the five category levels. Rules decide; the model only lowers confidence when it
disagrees, or lets an item through (capped at +-2) when the rules found nothing but it is sure.

Training data: news labelled offline by agents with the rubric of the case (data/labels/*.jsonl).
The gold set (data/gold/) is never used for training.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from .kb import CATEGORIES
from .settings import DATA_DIR
from .text import normalize

MODEL_PATH = DATA_DIR / "model" / "model.joblib"
BODY_CHARS = 300


def _document(title: str, text: str = "") -> str:
    return normalize(title) + " . " + normalize((text or "")[:BODY_CHARS])


class Model:
    def __init__(self, bundle: dict):
        self.bundle = bundle
        self.meta = bundle["meta"]

    def _features(self, docs: list[str]):
        from scipy.sparse import hstack

        return hstack([self.bundle["words"].transform(docs), self.bundle["chars"].transform(docs)]).tocsr()

    def predict(self, title: str, text: str = "") -> dict:
        doc = _document(title, text)
        x = self._features([doc])
        p = float(self.bundle["relevance"].predict_proba(x)[0, 1])
        impact = float(self.bundle["impact"].predict(x)[0])
        cats = self.bundle["categories"].predict(x)[0]
        return {
            "p_relevant": round(p, 3),
            "impact": round(max(-5.0, min(5.0, impact)), 2),
            "categories": {c: round(max(0.0, min(5.0, float(v))), 2) for c, v in zip(CATEGORIES, cats)},
            "terms": self._terms(doc),
        }

    def kind(self, title: str, text: str = "") -> dict | None:
        """The kind of material (event, decision, plan, statement...) and how sure the model is."""
        pipeline = self.bundle.get("kind")
        if pipeline is None:
            return None
        proba = pipeline.predict_proba([_document(title, text)])[0]
        best = int(proba.argmax())
        return {"kind": str(pipeline.classes_[best]), "p": round(float(proba[best]), 3)}

    def _terms(self, doc: str, top: int = 5) -> list[str]:
        """Words that pushed the relevance decision most: the explanation of a "by model" score."""
        words = self.bundle["words"]
        row = words.transform([doc])
        coef = self.bundle["relevance"].coef_[0][: row.shape[1]]
        names = words.get_feature_names_out()
        scored = sorted(((row[0, j] * coef[j], names[j]) for j in row.indices), reverse=True)
        return [name for weight, name in scored[:top] if weight > 0]


def train(rows: list[dict], extra: list[dict] | None = None, path: Path = MODEL_PATH, kinds: list[dict] | None = None) -> dict:
    """rows: {"title", "text", "relevant": bool, "impact": int, "categories": {eco, pol, soc, tech, nat}}.

    `extra` are written paraphrases: they teach the model new wording, but never get into the held-out fifth
    and never teach direction or strength. `kinds` are {"title", "text", "kind"}: the kind of material.
    """
    real = len(rows)
    rows = rows + (extra or [])
    import joblib
    import numpy as np
    from scipy.sparse import hstack
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.metrics import f1_score, precision_score, recall_score
    from sklearn.model_selection import train_test_split

    docs = [_document(r["title"], r.get("text", "")) for r in rows]
    relevant = np.array([1 if r["relevant"] else 0 for r in rows])
    impact = np.array([float(r.get("impact") or 0) for r in rows])
    cats = np.array([[float((r.get("categories") or {}).get(c, 0)) for c in CATEGORIES] for r in rows])

    def fit(train_idx):
        words = TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, sublinear_tf=True)
        chars = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True, max_features=200_000)
        train_docs = [docs[i] for i in train_idx]
        x = hstack([words.fit_transform(train_docs), chars.fit_transform(train_docs)]).tocsr()
        relevance = LogisticRegression(C=6.0, class_weight="balanced", max_iter=2000).fit(x, relevant[train_idx])
        # paraphrases teach which wording matters; direction and strength are learnt from real news only
        rel_rows = np.flatnonzero((relevant[train_idx] == 1) & (np.asarray(train_idx) < real))
        impact_model = Ridge(alpha=1.0).fit(x[rel_rows], impact[train_idx][rel_rows])
        cats_model = Ridge(alpha=1.0).fit(x[rel_rows], cats[train_idx][rel_rows])
        return {"words": words, "chars": chars, "relevance": relevance, "impact": impact_model, "categories": cats_model}

    # honest estimate on a held-out fifth, then the final model on everything
    idx = np.arange(len(rows))
    train_idx, test_idx = train_test_split(idx[:real], test_size=0.2, random_state=7, stratify=relevant[:real])
    probe = Model({**fit(np.concatenate([train_idx, idx[real:]])), "meta": {}})
    x_test = probe._features([docs[i] for i in test_idx])
    predicted = (probe.bundle["relevance"].predict_proba(x_test)[:, 1] >= 0.5).astype(int)
    rel_test = np.flatnonzero(relevant[test_idx] == 1)
    impact_mae = float(np.abs(probe.bundle["impact"].predict(x_test[rel_test]) - impact[test_idx][rel_test]).mean()) if len(rel_test) else None
    meta = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "rows": real,
        "relevant_rows": int(relevant[:real].sum()),
        "paraphrase_rows": len(rows) - real,
        "holdout": {
            "rows": len(test_idx),
            "precision": round(float(precision_score(relevant[test_idx], predicted, zero_division=0)), 3),
            "recall": round(float(recall_score(relevant[test_idx], predicted, zero_division=0)), 3),
            "f1": round(float(f1_score(relevant[test_idx], predicted, zero_division=0)), 3),
            "impact_mae_on_relevant": round(impact_mae, 2) if impact_mae is not None else None,
        },
    }
    bundle = {**fit(idx), "meta": meta}
    if kinds:
        from sklearn.model_selection import cross_val_predict
        from sklearn.pipeline import make_pipeline, make_union

        kind_docs = [_document(k["title"], k.get("text", "")) for k in kinds]
        kind_labels = [k["kind"] for k in kinds]
        pipeline = make_pipeline(
            make_union(TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, sublinear_tf=True),
                       TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True)),
            LogisticRegression(C=6.0, class_weight="balanced", max_iter=3000))
        guessed = cross_val_predict(pipeline, kind_docs, kind_labels, cv=5)
        meta["kind"] = {"rows": len(kinds), "accuracy": round(float(np.mean(guessed == np.array(kind_labels))), 3)}
        bundle["kind"] = pipeline.fit(kind_docs, kind_labels)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, path, compress=3)
    (path.parent / "model_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    load.cache_clear()
    return meta


@lru_cache(maxsize=1)
def load(path: str | None = None) -> Model | None:
    """The trained model, or None when it has not been trained yet: the rules work without it."""
    target = Path(path) if path else MODEL_PATH
    if not target.exists():
        return None
    import joblib

    try:
        return Model(joblib.load(target))
    except Exception as exc:  # another library version on the server: the rules still work, the model is retrained by `train`
        print(f"model not loaded ({type(exc).__name__}): the rules work without it")
        return None
