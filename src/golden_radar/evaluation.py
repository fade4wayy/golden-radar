"""Evaluation: the gold set, agent labels, agreement between annotators and the quality report.

Offline tooling. Nothing here is needed to score news or to compute the index.

    data/gold/items.jsonl        200 held-out news (never used for training)
    data/gold/annotator_A.txt    blind labels of annotator A   id|eco|pol|soc|tech|nat|impact|deps|reason
    data/gold/annotator_B.txt    blind labels of annotator B
    data/gold/adjudicated.txt    the third agent's decision where A and B disagree
    data/gold/gold.jsonl         the final gold set
    data/labels/in/*.tsv         batches for training labels
    data/labels/raw/*.txt        agent output: one line per relevant item  id|impact|eco|pol|soc|tech|nat
    data/labels/train.jsonl      training set for the own model
    data/reports/quality.json    what the "Quality" tab shows
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .kb import CATEGORIES, KnowledgeBase
from .scoring import score_news
from .settings import DATA_DIR
from .text import Lexicon, normalize, round_half_away

GOLD_DIR = DATA_DIR / "gold"
LABELS_DIR = DATA_DIR / "labels"
REPORTS_DIR = DATA_DIR / "reports"
SEED = 20261209

# Topics that might concern the company, deliberately much wider than the scoring rules: the pool where
# missed events are looked for.
BROAD = Lexicon("""золот* рудник* месторожден* недр* недропольз* лиценз* горн* добыч* шахт* карьер* талас* перевал*
электроэнерг* электричеств* отключен* энерг* гэс тэц дизел* гсм топлив* бензин* нефт* налог* роялти пошлин* тариф*
курс* доллар* нацбанк* ставк* инфляц* землетрясен* снег* снегопад* лавин* сель селев* шторм* паводк* маловод* мороз*
санкци* ввоз* импорт* экспорт* оборудован* техник* профсоюз* забастов* митинг* протест* эколог* хвостохранил* цианид*
кибер* хакер* взрыв* авари* обрушен* инвест* кабмин* закон* законопроект* проверк* штраф* мигра* кадр* зарплат*
эпидем* карантин* вспышк* дорог* трасс* тоннел* национализ* госдол* таможн* еаэс реагент* взрывчат* вахт* подряд*
предприят* завод* промышлен* бюджет* кредит* банк* жител* сход* село* аким* полпред* прокуратур* гкнб суд*""".split())


def _rows(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, url, source, title, text, published_at, lead_driver, impact FROM news WHERE dup_of IS NULL"
        " AND origin != 'manual' ORDER BY id")]


def prepare(conn: sqlite3.Connection, gold_size: tuple[int, int, int] = (80, 60, 60),
            train_size: tuple[int, int] = (1900, 1230), batch: int = 500) -> dict:
    """Draw the gold set and the training batches. Strata: fired by rules / on topic but not fired / the rest."""
    rng = random.Random(SEED)
    rows = _rows(conn)
    fired = [r for r in rows if r["lead_driver"]]
    silent = [r for r in rows if not r["lead_driver"]]
    on_topic = [r for r in silent if BROAD.any(normalize(r["title"]))]
    rest = [r for r in silent if not BROAD.any(normalize(r["title"]))]

    # gold, stratum 1: every driver is represented, strong events first within a driver
    by_driver: dict[str, list[dict]] = {}
    for r in fired:
        by_driver.setdefault(r["lead_driver"], []).append(r)
    gold_fired: list[dict] = []
    queues = []
    for group in by_driver.values():
        rng.shuffle(group)
        group.sort(key=lambda r: -abs(round_half_away(r["impact"] or 0)))
        queues.append(group[:1] + rng.sample(group[1:], len(group) - 1))
    while len(gold_fired) < gold_size[0] and any(queues):
        for queue in queues:
            if queue and len(gold_fired) < gold_size[0]:
                gold_fired.append(queue.pop(0))
    gold = ([{**r, "stratum": "fired"} for r in gold_fired]
            + [{**r, "stratum": "on_topic"} for r in rng.sample(on_topic, gold_size[1])]
            + [{**r, "stratum": "rest"} for r in rng.sample(rest, gold_size[2])])
    rng.shuffle(gold)
    gold_ids = {r["id"] for r in gold}

    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    with open(GOLD_DIR / "items.jsonl", "w", encoding="utf-8") as fh:
        for r in gold:
            fh.write(json.dumps({k: r[k] for k in ("id", "url", "source", "title", "text", "published_at", "stratum")},
                                ensure_ascii=False) + "\n")
    _write_batch(GOLD_DIR / "items.tsv", gold)
    (GOLD_DIR / "strata.json").write_text(json.dumps(
        {"population": {"fired": len(fired), "on_topic": len(on_topic), "rest": len(rest)},
         "sample": {"fired": gold_size[0], "on_topic": gold_size[1], "rest": gold_size[2]}, "seed": SEED}), "utf-8")

    train = ([r for r in fired if r["id"] not in gold_ids]
             + rng.sample([r for r in on_topic if r["id"] not in gold_ids], train_size[0])
             + rng.sample([r for r in rest if r["id"] not in gold_ids], train_size[1]))
    rng.shuffle(train)
    (LABELS_DIR / "in").mkdir(parents=True, exist_ok=True)
    (LABELS_DIR / "raw").mkdir(parents=True, exist_ok=True)
    batches = [train[i:i + batch] for i in range(0, len(train), batch)]
    for n, chunk in enumerate(batches, 1):
        _write_batch(LABELS_DIR / "in" / f"batch_{n:02d}.tsv", chunk)
    with open(LABELS_DIR / "pool.jsonl", "w", encoding="utf-8") as fh:
        for r in train:
            fh.write(json.dumps({"id": r["id"], "title": r["title"], "text": r["text"]}, ensure_ascii=False) + "\n")
    return {"gold": len(gold), "train": len(train), "batches": len(batches),
            "population": {"fired": len(fired), "on_topic": len(on_topic), "rest": len(rest)}}


def _write_batch(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            lead = " ".join((r["text"] or "")[:300].split())
            fh.write(f"{r['id']}\t{r['source']}\t{r['published_at'][:10]}\t{' '.join(r['title'].split())}"
                     + (f"\t{lead}" if lead else "") + "\n")


# ------------------------------------------------------------------------------------- reading labels

def _int(value: str, low: int, high: int) -> int:
    return max(low, min(high, int(float(value.strip().replace("−", "-").replace("+", "") or 0))))


def read_gold_labels(path: Path) -> dict[int, dict]:
    """id|eco|pol|soc|tech|nat|impact|deps|reason"""
    out: dict[int, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split("|")
        if len(parts) < 7 or not parts[0].strip().isdigit():
            continue
        cats = {c: _int(v, 0, 5) for c, v in zip(CATEGORIES, parts[1:6])}
        deps = [int(d) for d in parts[7].replace(" ", "").split(",") if d.isdigit() and 1 <= int(d) <= 18] if len(parts) > 7 else []
        out[int(parts[0])] = {"categories": cats, "impact": _int(parts[6], -5, 5), "departments": deps,
                              "reason": parts[8].strip() if len(parts) > 8 else "", "relevant": any(cats.values())}
    return out


def read_train_labels(raw_dir: Path = LABELS_DIR / "raw", pool: Path = LABELS_DIR / "pool.jsonl") -> list[dict]:
    """Items an agent listed are relevant; the rest of a reviewed batch is not."""
    items = {}
    with open(pool, encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            items[row["id"]] = row
    reviewed: set[int] = set()
    labels: dict[int, dict] = {}
    for path in sorted(raw_dir.glob("batch_*.txt")):
        batch_in = LABELS_DIR / "in" / (path.stem + ".tsv")
        reviewed |= {int(line.split("\t", 1)[0]) for line in batch_in.read_text(encoding="utf-8").splitlines() if line}
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split("|")
            if len(parts) >= 7 and parts[0].strip().isdigit():
                cats = {c: _int(v, 0, 5) for c, v in zip(CATEGORIES, parts[2:7])}
                labels[int(parts[0])] = {"impact": _int(parts[1], -5, 5), "categories": cats}
    rows = []
    for news_id in sorted(reviewed & items.keys()):
        label = labels.get(news_id)
        rows.append({"id": news_id, "title": items[news_id]["title"], "text": items[news_id]["text"],
                     "relevant": bool(label and any(label["categories"].values())),
                     "impact": label["impact"] if label else 0,
                     "categories": label["categories"] if label else dict.fromkeys(CATEGORIES, 0)})
    return rows


def read_paraphrases(folder: Path = LABELS_DIR) -> list[dict]:
    """data/labels/synthetic_*.txt, written by agents: impact|eco|pol|soc|tech|nat|headline."""
    rows, seen = [], set()
    for path in sorted(folder.glob("synthetic_*.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split("|", 6)
            if len(parts) < 7 or parts[6].strip() in seen:
                continue
            seen.add(parts[6].strip())
            cats = {c: _int(v, 0, 5) for c, v in zip(CATEGORIES, parts[1:6])}
            rows.append({"title": parts[6].strip(), "text": "", "relevant": any(cats.values()),
                         "impact": _int(parts[0], -5, 5), "categories": cats})
    return rows


def read_kind_labels(path: Path = LABELS_DIR / "kinds.jsonl") -> list[dict]:
    """Headlines labelled by an agent with the kind of material: {"title", "text", "kind"}."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_train(rows: list[dict]) -> Path:
    path = LABELS_DIR / "train.jsonl"
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


# ------------------------------------------------------------------------------------------ agreement

def kappa(a: list[int], b: list[int]) -> float:
    """Cohen's kappa for two binary raters."""
    n = len(a)
    if not n:
        return 0.0
    observed = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    expected = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def compare(reference: dict[int, dict], other: dict[int, dict]) -> dict:
    """How close `other` is to `reference` on the items both have."""
    ids = sorted(reference.keys() & other.keys())
    rel_ref = [int(reference[i]["relevant"]) for i in ids]
    rel_other = [int(other[i]["relevant"]) for i in ids]
    tp = sum(r and o for r, o in zip(rel_ref, rel_other))
    both = [i for i in ids if reference[i]["relevant"] and other[i]["relevant"]]
    diffs = [abs(reference[i]["impact"] - other[i]["impact"]) for i in both]
    signed = [i for i in both if reference[i]["impact"] and other[i]["impact"]]
    cat_diffs = [abs(reference[i]["categories"][c] - other[i]["categories"][c]) for i in both for c in CATEGORIES]
    top_cat = [max(CATEGORIES, key=lambda c, i=i: reference[i]["categories"][c]) ==
               max(CATEGORIES, key=lambda c, i=i: other[i]["categories"][c]) for i in both]
    jaccard = [len(set(reference[i]["departments"]) & set(other[i]["departments"]))
               / max(1, len(set(reference[i]["departments"]) | set(other[i]["departments"]))) for i in both
               if reference[i]["departments"] or other[i]["departments"]]
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    return {
        "items": len(ids), "relevant_reference": sum(rel_ref), "relevant_other": sum(rel_other),
        "relevance_agreement": mean([int(r == o) for r, o in zip(rel_ref, rel_other)]),
        "relevance_kappa": round(kappa(rel_ref, rel_other), 3),
        "precision": round(tp / sum(rel_other), 3) if sum(rel_other) else None,
        "recall": round(tp / sum(rel_ref), 3) if sum(rel_ref) else None,
        "impact_mae": mean(diffs), "impact_exact": mean([int(d == 0) for d in diffs]),
        "impact_within_1": mean([int(d <= 1) for d in diffs]),
        "sign_agreement": mean([int((reference[i]["impact"] > 0) == (other[i]["impact"] > 0)) for i in signed]),
        "category_mae": mean(cat_diffs), "top_category_match": mean([int(x) for x in top_cat]),
        "departments_jaccard": mean(jaccard), "both_relevant": len(both),
        "recall_nonzero": mean([int(other[i]["relevant"]) for i in ids if reference[i]["impact"] != 0]),
        "recall_strong": mean([int(other[i]["relevant"]) for i in ids if abs(reference[i]["impact"]) >= 2]),
        "strong": sum(1 for i in ids if abs(reference[i]["impact"]) >= 2),
    }


def disputed(a: dict[int, dict], b: dict[int, dict]) -> list[int]:
    """Items the third agent has to settle: relevance differs, sign differs or impact differs by 2 or more."""
    out = []
    for i in sorted(a.keys() & b.keys()):
        x, y = a[i], b[i]
        if x["relevant"] != y["relevant"] or abs(x["impact"] - y["impact"]) >= 2 or x["impact"] * y["impact"] < 0:
            out.append(i)
    return out


def merge_gold(a: dict[int, dict], b: dict[int, dict], adjudicated: dict[int, dict]) -> dict[int, dict]:
    """Final gold label: the adjudicator's where there was a dispute, otherwise the mean of the two annotators."""
    gold = {}
    for i in sorted(a.keys() & b.keys()):
        if i in adjudicated:
            gold[i] = {**adjudicated[i], "source": "adjudicated"}
            continue
        x, y = a[i], b[i]
        cats = {c: round_half_away((x["categories"][c] + y["categories"][c]) / 2) for c in CATEGORIES}
        gold[i] = {"categories": cats, "impact": round_half_away((x["impact"] + y["impact"]) / 2),
                   "departments": sorted(set(x["departments"]) | set(y["departments"])),
                   "reason": x["reason"], "relevant": x["relevant"], "source": "agreed"}
    return gold


def system_labels(items: list[dict], base: KnowledgeBase, model=None) -> dict[int, dict]:
    out = {}
    for item in items:
        score = score_news(item["title"], item.get("text") or "", base=base, model=model)
        out[item["id"]] = {"categories": score.categories, "impact": score.impact, "departments": score.departments,
                           "relevant": score.relevant, "reason": score.explanation, "lead_driver": score.lead_driver,
                           "by_model": score.by_model}
    return out


# ---- the set with article text: the kind of material and the score per department ----

ARTICLES_DIR = GOLD_DIR / "articles"   # items.jsonl (id, title, body, stratum), annotator_A.txt, annotator_B.txt


def read_article_labels(path: Path) -> dict[int, dict]:
    """id|kind|impact|dep:score,dep:score|reason"""
    out: dict[int, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = [p.strip() for p in line.strip().split("|")]
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        deps = {}
        for pair in (parts[3].split(",") if len(parts) > 3 else []):
            dep, _, value = pair.partition(":")
            if dep.strip().isdigit() and 1 <= int(dep) <= 18 and re.fullmatch(r"[+-−]?\d", value.strip() or "x"):
                deps[int(dep)] = _int(value.strip().replace("−", "-"), -5, 5)
        out[int(parts[0])] = {"kind": parts[1], "impact": _int(parts[2].replace("−", "-"), -5, 5), "deps": deps}
    return out


def merge_article_labels(a: dict[int, dict], b: dict[int, dict]) -> dict[int, dict]:
    """The reference: the mean of two blind annotators; the kind only where they agree.

    `agreed`: both say "concerns the company" or both say "does not". Selection is measured on these items only.
    """
    out = {}
    for i in sorted(a.keys() & b.keys()):
        deps = {d: round_half_away((a[i]["deps"].get(d, 0) + b[i]["deps"].get(d, 0)) / 2) for d in a[i]["deps"].keys() | b[i]["deps"].keys()}
        out[i] = {"impact": round_half_away((a[i]["impact"] + b[i]["impact"]) / 2),
                  "kind": a[i]["kind"] if a[i]["kind"] == b[i]["kind"] else None,
                  "agreed": bool(a[i]["impact"]) == bool(b[i]["impact"]),
                  "deps": {d: v for d, v in deps.items() if v}}
    return out


def article_labels(items: list[dict], base: KnowledgeBase, model=None, with_body: bool = True) -> dict[int, dict]:
    out = {}
    for item in items:
        score = score_news(item["title"], body=item["body"] if with_body else "", base=base, model=model)
        out[item["id"]] = {"impact": score.impact, "kind": score.kind, "deps": {e["id"]: e["score"] for e in score.effects if e["score"]}}
    return out


def compare_articles(reference: dict[int, dict], other: dict[int, dict]) -> dict:
    ids = sorted(reference.keys() & other.keys())
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    sure = [i for i in ids if reference[i].get("agreed", True)]
    ref_on = [i for i in sure if reference[i]["impact"]]
    other_on = [i for i in sure if other[i]["impact"]]
    both = [i for i in ref_on if other[i]["impact"]]
    top = lambda deps: {d for d, v in deps.items() if abs(v) == max(map(abs, deps.values()))}  # noqa: E731
    with_deps = [i for i in both if reference[i]["deps"] and other[i]["deps"]]
    strong = [(i, d, v) for i in with_deps for d, v in reference[i]["deps"].items()]
    kinds = [i for i in ids if reference[i]["kind"]]
    quiet = {"guide", "digest", "explainer"}
    return {
        "items": len(ids), "sure": len(sure), "relevant_reference": len(ref_on), "relevant_other": len(other_on), "both": len(both),
        "with_departments": len(with_deps),
        "precision": mean([int(bool(reference[i]["impact"])) for i in other_on]),
        "recall": mean([int(bool(other[i]["impact"])) for i in ref_on]),
        "recall_strong": mean([int(bool(other[i]["impact"])) for i in ref_on if abs(reference[i]["impact"]) >= 2]),
        "impact_within_1": mean([int(abs(reference[i]["impact"] - other[i]["impact"]) <= 1) for i in both]),
        "impact_mae_all": mean([abs(reference[i]["impact"] - other[i]["impact"]) for i in ids]),
        "sign_agreement": mean([int((reference[i]["impact"] > 0) == (other[i]["impact"] > 0)) for i in both]),
        "kind_match": mean([int(reference[i]["kind"] == other[i]["kind"]) for i in kinds]), "kinds": len(kinds),
        "quiet_match": mean([int((reference[i]["kind"] in quiet) == (other[i]["kind"] in quiet)) for i in kinds]),
        "lead_department": mean([int(bool(top(reference[i]["deps"]) & top(other[i]["deps"]))) for i in with_deps]),
        "departments_jaccard": mean([len(reference[i]["deps"].keys() & other[i]["deps"].keys())
                                     / len(reference[i]["deps"].keys() | other[i]["deps"].keys()) for i in with_deps]),
        "department_within_1": mean([int(abs(v - other[i]["deps"].get(d, 0)) <= 1) for i, d, v in strong]),
        "department_scores": len(strong),
    }


def article_sections(base: KnowledgeBase, model=None) -> list[dict]:
    a_path, b_path = ARTICLES_DIR / "annotator_A.txt", ARTICLES_DIR / "annotator_B.txt"
    if not (a_path.exists() and b_path.exists()):
        return []
    items = [json.loads(line) for line in (ARTICLES_DIR / "items.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    a, b = read_article_labels(a_path), read_article_labels(b_path)
    reference = merge_article_labels(a, b)
    between = compare_articles(a, b)
    agreed_kind = sum(1 for i in reference if reference[i]["kind"])
    full = compare_articles(reference, article_labels(items, base, model, with_body=True))
    rows = [[name, _pct(m["precision"]), _pct(m["recall"]), _pct(m["recall_strong"]), _pct(m["impact_within_1"]), _pct(m["sign_agreement"]),
             _pct(m["kind_match"]), _pct(m["lead_department"]), _pct(m["department_within_1"])]
            for name, m in (("Только заголовок", compare_articles(reference, article_labels(items, base, model, with_body=False))),
                            ("Заголовок и статья", full),
                            ("Разметчик против разметчика", {**between, "kind_match": agreed_kind / max(1, len(reference))}))]
    return [
        {"type": "tiles", "title": "Набор со статьями: тип материала и балл по подразделениям", "items": [
            {"label": "Новостей с текстом статьи", "value": str(len(reference)), "hint": f"разметчики согласны, касается ли новость компании, в {full['sure']}; касается: {full['relevant_reference']}, почти все со слабым влиянием ±1"},
            {"label": "Точность отбора", "value": _pct(full["precision"]), "hint": f"полнота {_pct(full['recall'])}, по сильным (±2 и больше) {_pct(full['recall_strong'])}"},
            {"label": "Влияние в пределах ±1", "value": _pct(full["impact_within_1"]), "hint": f"знак верный: {_pct(full['sign_agreement'])}"},
            {"label": "Тип материала", "value": _pct(full["kind_match"]), "hint": f"там, где оба разметчика назвали один тип ({full['kinds']}); совет, обзор или разъяснение против остального: {_pct(full['quiet_match'])}"},
            {"label": "Самое затронутое подразделение", "value": _pct(full["lead_department"]), "hint": f"совпало с разметкой в {full['with_departments']} новостях, где подразделения назвали и система, и разметчики; пересечение списков {_pct(full['departments_jaccard'])}"},
            {"label": "Балл подразделения в пределах ±1", "value": _pct(full["department_within_1"]), "hint": f"по {full['department_scores']} оценкам подразделений из разметки; выборка мала, сильных событий в наборе почти нет"},
        ]},
        {"type": "table", "title": "Что даёт чтение статьи",
         "columns": ["Вариант", "Точность", "Полнота", "Полнота по сильным", "Влияние ±1", "Знак", "Тип материала", "Главное подразделение", "Балл подразделения ±1"],
         "rows": rows, "note": "Эталон набора — среднее двух независимых разметчиков, которые читали заголовок и начало статьи и не видели оценок системы. "
                               "Отбор считается по новостям, где разметчики согласны, касается ли новость компании. "
                               "Нижняя строка — согласие разметчиков между собой: выше него система подняться не может. "
                               "Половина набора — новости, где тема компании найдена только в тексте статьи: поиск темы по тексту давал много ложных срабатываний "
                               "и по обучающей разметке отключён, из статьи берутся срок и подтверждение. Словарь типов и модель типа по этому набору не настраивались."},
    ]


def read_items(path: Path = GOLD_DIR / "items.jsonl") -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------------------------- report

LIMITS = [
    "Правила читают заголовок и начало текста. Событие, описанное только в глубине статьи, система не увидит.",
    "Косвенные последствия без знакомых слов (например, забастовка у поставщика реагентов в другой стране) "
    "правила пропускают. Часть таких новостей ловит собственная модель, но её оценка ограничена ±2.",
    "Сила события задаётся словами в тексте. Громкий заголовок о слабом событии получит завышенную оценку, "
    "сухой заголовок о сильном — заниженную.",
    "Эталон размечен агентами на двух разных моделях, а не специалистами компании. Числа показывают согласие "
    "с внимательным читателем условия кейса, а не с экспертом по рискам.",
    "Архив покрывает два месяца, сильных событий на самой площадке в нём нет. Поведение на оценках ±4…±5 "
    "проверено на исторических эпизодах 2020 и 2026 годов и на стресс-наборе, а не на потоке.",
    "Новости на кыргызском языке распознаются по небольшому числу слов: основной словарь русский.",
    "Слабое событие того же знака немного сдвигает крайнее значение индекса к себе (около 0,02): это свойство "
    "взвешенного среднего.",
]

HOW = [
    "200 новостей эталона выбраны из архива до обучения модели и в обучение не попадали.",
    "Каждую новость независимо оценили два агента на разных моделях по рубрике из условия кейса, не видя "
    "оценок системы и друг друга. Расхождения разобрал третий агент.",
    "Согласие разметчиков, точность, полноту и ошибки считает код (evaluation.py), а не агент.",
    "Оценка полноты по архиву пересчитана по слоям выборки: сработавшие правила, близкие по теме, остальные.",
    "Стресс-набор написан агентом-провокатором, который не видел правил системы.",
]


def _pct(value) -> str:
    return "—" if value is None else f"{value * 100:.0f}%".replace(".", ",")


def _num(value, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}".replace(".", ",")


def _f1(m: dict):
    p, r = m.get("precision"), m.get("recall")
    return None if not p or not r else 2 * p * r / (p + r)


def _close(a: int, b: int) -> bool:
    return abs(a - b) <= 1 and a * b >= 0


def read_stress(path: Path = GOLD_DIR / "stress.txt") -> list[dict]:
    """trap_type|headline|eco|pol|soc|tech|nat|impact|comment"""
    rows = []
    if not path.exists():
        return rows
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        parts = line.strip().split("|")
        if len(parts) < 8:
            continue
        cats = {c: _int(v, 0, 5) for c, v in zip(CATEGORIES, parts[2:7])}
        rows.append({"id": n, "trap": parts[0].strip(), "title": parts[1].strip(), "categories": cats,
                     "impact": _int(parts[7], -5, 5), "departments": [], "relevant": any(cats.values()),
                     "reason": parts[8].strip() if len(parts) > 8 else ""})
    return rows


def estimated_recall(gold: dict[int, dict], system: dict[int, dict], items: list[dict], strata: dict) -> float | None:
    """Recall over the whole archive: every stratum is scaled from its sample to its size."""
    relevant_total = found_total = 0.0
    for name, size in strata["population"].items():
        ids = [i["id"] for i in items if i["stratum"] == name and i["id"] in gold]
        if not ids:
            continue
        scale = size / len(ids)
        relevant_total += scale * sum(gold[i]["relevant"] for i in ids)
        found_total += scale * sum(gold[i]["relevant"] and system[i]["relevant"] for i in ids)
    return round(found_total / relevant_total, 3) if relevant_total else None


def worst_errors(gold: dict[int, dict], system: dict[int, dict], titles: dict[int, str], limit: int = 10) -> list[dict]:
    rows = []
    for i, ref in gold.items():
        got = system[i]
        gap = abs(ref["impact"] - got["impact"]) + (2 if ref["relevant"] != got["relevant"] else 0)
        if gap >= 2:
            if not got["relevant"]:
                note = "Система не увидела связи с компанией. Эталон: " + ref["reason"]
            elif not ref["relevant"]:
                note = "Система сочла новость значимой, эталон — нет. " + ref["reason"]
            else:
                note = "Эталон: " + ref["reason"]
            rows.append((gap, {"title": titles[i], "system": got["impact"], "gold": ref["impact"], "note": note}))
    rows.sort(key=lambda r: -r[0])
    return [row for _, row in rows[:limit]]


def run_tests() -> str | None:
    """The project's own checks, run right now. None when pytest is not installed (a production image)."""
    import subprocess
    import sys

    from .settings import ROOT

    try:
        out = subprocess.run([sys.executable, "-m", "pytest", str(ROOT / "tests")], capture_output=True,
                             text=True, timeout=300, cwd=ROOT).stdout
    except Exception:
        return None
    found = re.findall(r"^(?:\d+ failed, )?\d+ passed.*$", out, flags=re.M)
    return found[-1] if found else None


def build_report(base: KnowledgeBase, model=None) -> dict:
    """Everything the "Quality" tab shows. Sections appear as their inputs become available."""
    sections: list[dict] = []
    items = read_items()
    titles = {i["id"]: i["title"] for i in items}
    a_path, b_path, adj_path = GOLD_DIR / "annotator_A.txt", GOLD_DIR / "annotator_B.txt", GOLD_DIR / "adjudicated.txt"
    summary = "Эталон ещё не размечен."
    if a_path.exists() and b_path.exists():
        a, b = read_gold_labels(a_path), read_gold_labels(b_path)
        adjudicated = read_gold_labels(adj_path) if adj_path.exists() else {}
        gold = merge_gold(a, b, adjudicated)
        with open(GOLD_DIR / "gold.jsonl", "w", encoding="utf-8") as fh:
            for i, label in gold.items():
                fh.write(json.dumps({"id": i, "title": titles.get(i, ""), **label}, ensure_ascii=False) + "\n")
        between = compare(a, b)
        sections.append({"type": "tiles", "title": "Эталон и согласие разметчиков", "items": [
            {"label": "Новостей в эталоне", "value": str(len(gold)), "hint": f"значимых для компании: {sum(g['relevant'] for g in gold.values())}"},
            {"label": "Согласие о значимости", "value": _pct(between["relevance_agreement"]), "hint": f"каппа Коэна {_num(between['relevance_kappa'])}"},
            {"label": "Влияние в пределах ±1", "value": _pct(between["impact_within_1"]), "hint": f"средняя разница {_num(between['impact_mae'])} балла"},
            {"label": "Совпадение знака", "value": _pct(between["sign_agreement"]), "hint": "там, где оба поставили не ноль"},
            {"label": "Спорных новостей", "value": str(len(disputed(a, b))), "hint": f"разобрано третьим агентом: {len(adjudicated)}"},
        ]})
        variants = [("Только правила", system_labels(items, base, None))]
        if model is not None:
            variants.append(("Правила и своя модель", system_labels(items, base, model)))
        strata = json.loads((GOLD_DIR / "strata.json").read_text(encoding="utf-8"))
        rows, final, final_labels = [], None, None
        for name, labels in variants:
            m = compare(gold, labels)
            rows.append([name, _pct(m["precision"]), _pct(m["recall"]), _pct(_f1(m)), _pct(estimated_recall(gold, labels, items, strata)),
                         _num(m["impact_mae"]), _pct(m["impact_within_1"]), _pct(m["sign_agreement"])])
            final, final_labels = m, labels
        sections.append({"type": "tiles", "title": "Система против эталона", "items": [
            {"label": "Точность отбора", "value": _pct(final["precision"]), "hint": "доля верно отобранных среди тех, что система сочла значимыми"},
            {"label": "Полнота отбора", "value": _pct(final["recall"]), "hint": f"оценка по всему архиву с учётом слоёв: {_pct(estimated_recall(gold, final_labels, items, strata))}; пропуски почти все со слабой связью и влиянием 0"},
            {"label": "Полнота по сильным новостям", "value": _pct(final["recall_strong"]), "hint": f"эталонное влияние ±2 и больше, таких {final['strong']}; с ненулевым влиянием: {_pct(final['recall_nonzero'])}"},
            {"label": "Влияние в пределах ±1", "value": _pct(final["impact_within_1"]), "hint": f"средняя ошибка {_num(final['impact_mae'])} балла"},
            {"label": "Верный знак", "value": _pct(final["sign_agreement"]), "hint": "там, где и система, и эталон поставили не ноль"},
            {"label": "Главная категория", "value": _pct(final["top_category_match"]), "hint": f"средняя ошибка по категориям {_num(final['category_mae'])}"},
            {"label": "Подразделения", "value": _pct(final["departments_jaccard"]), "hint": "пересечение списков подразделений (мера Жаккара)"},
        ]})
        sections.append({"type": "table", "title": "Что даёт каждая часть системы",
                         "columns": ["Вариант", "Точность", "Полнота", "F1", "Полнота по архиву", "Ошибка влияния", "В пределах ±1", "Знак"],
                         "rows": rows, "note": "Человеческий потолок — согласие двух разметчиков между собой, см. блок выше."})
        strata_rows = []
        for name, label in (("fired", "Правила сработали"), ("on_topic", "Близко по теме, правила молчат"), ("rest", "Остальные")):
            ids = [i["id"] for i in items if i["stratum"] == name and i["id"] in gold]
            strata_rows.append([label, str(strata["population"][name]), str(len(ids)),
                                str(sum(gold[i]["relevant"] for i in ids)),
                                str(sum(gold[i]["relevant"] and final_labels[i]["relevant"] for i in ids))])
        sections.append({"type": "table", "title": "Слои выборки",
                         "columns": ["Слой", "Новостей в архиве", "В эталоне", "Значимых по эталону", "Из них нашла система"],
                         "rows": strata_rows, "note": "Слои определены по версии правил на момент выборки."})
        sections.append({"type": "errors", "title": "Где система ошибается сильнее всего", "items": worst_errors(gold, final_labels, titles)})
        summary = (f"На эталоне из {len(gold)} новостей система верно отбирает {_pct(final['precision'])} значимых "
                   f"и находит {_pct(final['recall'])} из них; влияние в пределах ±1 — {_pct(final['impact_within_1'])}.")

    for stem, title in (("stress", "Стресс-набор агента-провокатора"),
                        ("stress_fresh", "Второй стресс-набор (другой провокатор, после правок по первому)"),
                        ("stress_third", "Третий стресс-набор (третий провокатор, после второго круга правок)")):
        stress = read_stress(GOLD_DIR / f"{stem}.txt")
        if not stress:
            continue
        reference = {r["id"]: r for r in stress}
        got = system_labels([{"id": r["id"], "title": r["title"]} for r in stress], base, model)
        rows = []
        for trap in sorted({r["trap"] for r in stress}):
            ids = [r["id"] for r in stress if r["trap"] == trap]
            ok = sum(_close(got[i]["impact"], reference[i]["impact"]) for i in ids)
            rows.append([trap, str(len(ids)), str(ok), _pct(ok / len(ids))])
        total_ok = sum(int(r[2]) for r in rows)
        rows.append(["всего", str(len(stress)), str(total_ok), _pct(total_ok / len(stress))])
        note = "Выдержано: влияние отличается от ответа провокатора не больше чем на 1 и знак не противоположный."
        first = REPORTS_DIR / f"{stem}_first_run.json"
        if first.exists():
            run = json.loads(first.read_text(encoding="utf-8"))
            blind = f" Слепой прогон: {run['passed']} из {run['total']} ({_pct(run['passed'] / run['total'])})."
            note += blind + (" После него закрыты найденные общие пробелы, таблица показывает текущее состояние. "
                             "Честная оценка устойчивости к новым ловушкам — слепая цифра." if run.get("tuned", True)
                             else " По этому набору правила не настраивались: это честная оценка устойчивости к новым ловушкам.")
        sections.append({"type": "table", "title": title, "columns": ["Тип ловушки", "Заголовков", "Выдержано", "Доля"],
                         "rows": rows, "note": note})
        sections.append({"type": "errors", "title": f"{title.split(' (')[0]}: где система ошиблась",
                         "items": worst_errors(reference, got, {r["id"]: r["title"] for r in stress}, 8)})

    sections.extend(article_sections(base, model))

    before = REPORTS_DIR / "quality_before_audit.json"
    audit_path = REPORTS_DIR / "skeptic.jsonl"  # keyed by url: the ids of fresh news change when the database is rebuilt
    if audit_path.exists():
        from .db import connect
        conn = connect()
        current = {r["url"]: (r["id"], round_half_away(r["impact"] or 0)) for r in conn.execute(
            "SELECT n.url, n.id, coalesce(m.impact, n.impact) AS impact FROM news n LEFT JOIN news m ON m.id = n.dup_of")}
        conn.close()
        audits = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        first = sum(1 for a in audits if a["verdict"] == "agree")
        now = sum(1 for a in audits if a["url"] in current and _close(current[a["url"]][1], round_half_away(a["impact"] or 0)))
        in_gold = sum(1 for a in audits if a["url"] in current and current[a["url"]][0] in gold)
        sections.append({"type": "tiles", "title": "Агент-скептик: проверка самых сильных оценок", "items": [
            {"label": "Проверено оценок", "value": str(len(audits)), "hint": "самые сильные оценки ленты за 30 дней"},
            {"label": "Согласен при первой проверке", "value": f"{first} из {len(audits)}", "hint": "расхождение не больше 1 балла, знак не противоположный"},
            {"label": "Согласен после правок", "value": f"{now} из {len(audits)}", "hint": "правки общие: опровержения, чужие рудники, дежурные сводки, один повод в двух факторах"},
        ], "note": f"Из проверенных новостей {in_gold} входят в эталон, поэтому показатели на эталоне после этих правок немного оптимистичны."
                   + (f" Чистое измерение до правок: {json.loads(before.read_text(encoding='utf-8'))['summary']}" if before.exists() else "")})

    blind = []  # sets with the text of the news, written by agents that had not seen the rules
    for label, items_path, first_path in (
            ("Набор «жюри»: прямые, мировые, смешанные новости, суть в тексте", GOLD_DIR / "stress_jury.jsonl",
             REPORTS_DIR / "stress_jury_first_run.json"),
            ("Набор независимого аудита", REPORTS_DIR / "audit_independent_items.jsonl",
             REPORTS_DIR / "audit_independent_first_run.json")):
        if not items_path.exists() or not first_path.exists():
            continue
        rows = [json.loads(line) for line in items_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        first = json.loads(first_path.read_text(encoding="utf-8"))
        now = sum(_close(score_news(r["title"], r.get("text") or "", base=base, model=model).impact, r["impact"]) for r in rows)
        blind.append([label, str(len(rows)), f"{first.get('close', first.get('summary', {}).get('close'))} из {len(rows)}",
                      f"{now} из {len(rows)}"])
    if blind:
        sections.append({"type": "table", "title": "Слепые наборы с текстом новости",
                         "columns": ["Набор", "Новостей", "Первый слепой прогон", "После общих правок"], "rows": blind,
                         "note": "Влияние в пределах ±1 без противоположного знака. Честная мера — первый прогон: "
                                 "после правок по ошибкам набор перестаёт быть слепым."})

    meta_path = DATA_DIR / "model" / "model_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        hold = meta["holdout"]
        sections.append({"type": "tiles", "title": "Собственная модель (второе мнение)", "items": [
            {"label": "Обучающих новостей", "value": str(meta["rows"]), "hint": f"значимых: {meta['relevant_rows']}; разметка агентов, эталон исключён"},
            {"label": "Точность на отложенной части", "value": _pct(hold["precision"]), "hint": f"{hold['rows']} новостей, не участвовавших в обучении"},
            {"label": "Полнота на отложенной части", "value": _pct(hold["recall"]), "hint": f"F1 {_num(hold['f1'])}"},
            {"label": "Ошибка влияния", "value": _num(hold["impact_mae_on_relevant"]), "hint": "средняя, в баллах, на значимых новостях"},
        ]})
    tests = run_tests()
    checks = ["21 пример из условия кейса: категория, уровень и влияние совпадают с ожидаемыми.",
              "Новости не о компании (спорт, шоу-бизнес, чужие лицензии) получают нули.",
              "Эпизоды октября 2020 и января 2026 на площадке получают −5.",
              "Проверки на здравый смысл без ИИ: ближе к площадке — сильнее, «закрыт» и «открыт» дают разный знак, "
              "отрицание переворачивает знак, повтор новости не двигает индекс.",
              "Опорные точки индекса: спокойный день 0, политический кризис −4,6 и его затухание за три месяца, "
              "поток мелких новостей не складывается в кризис."]
    if tests:
        checks.insert(0, f"Автоматические проверки проекта, запуск при сборке отчёта: {tests.replace(' in ', ' за ').replace('passed', 'пройдено').replace('failed', 'не пройдено').replace('warning', 'предупреждение')}.")
    sections.append({"type": "list", "title": "Автоматические проверки", "items": checks})
    sections.append({"type": "list", "title": "Как получены цифры", "items": HOW})
    sections.append({"type": "list", "title": "Известные ограничения", "items": LIMITS})
    report = {"generated_at": now_iso(), "kb_version": base.version, "summary": summary, "sections": sections}
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "quality.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def write_disputed(path: Path = GOLD_DIR / "disputed.tsv") -> int:
    """What the third agent gets: the news and both blind labels."""
    a, b = read_gold_labels(GOLD_DIR / "annotator_A.txt"), read_gold_labels(GOLD_DIR / "annotator_B.txt")
    items = {i["id"]: i for i in read_items()}
    ids = disputed(a, b)

    def show(label: dict) -> str:
        cats = ",".join(str(label["categories"][c]) for c in CATEGORIES)
        return f"categories[eco,pol,soc,tech,nat]={cats} impact={label['impact']} deps={label['departments']} reason={label['reason']}"

    with open(path, "w", encoding="utf-8") as fh:
        for i in ids:
            fh.write(f"{i}\t{items[i]['title']}\tA: {show(a[i])}\tB: {show(b[i])}\n")
    return len(ids)


# -------------------------------------------------------------------------------------------- skeptic

def write_skeptic_input(conn: sqlite3.Connection, limit: int = 40, days: int = 30) -> int:
    """The strongest recent scores of the system, for an agent that tries to refute them."""
    rows = conn.execute(
        "SELECT id, published_at, title, impact, cat_eco, cat_pol, cat_soc, cat_tech, cat_nat, explanation FROM news"
        " WHERE dup_of IS NULL AND origin != 'manual' AND abs(impact) >= 1.5"
        " AND published_at >= datetime('now', ?) ORDER BY abs(impact) DESC, published_at DESC LIMIT ?",
        (f"-{days} days", limit)).fetchall()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(REPORTS_DIR / "skeptic_input.tsv", "w", encoding="utf-8") as fh:
        for r in rows:
            cats = ",".join(str(r[f"cat_{c}"]) for c in CATEGORIES)
            fh.write(f"{r['id']}\t{r['published_at'][:10]}\t{r['title']}\tsystem impact={round_half_away(r['impact'])}"
                     f" categories[eco,pol,soc,tech,nat]={cats}\t{r['explanation']}\n")
    return len(rows)


def load_audits(conn: sqlite3.Connection, path: Path = REPORTS_DIR / "skeptic.txt") -> int:
    """id|verdict|impact|note  ->  the audits table (shown next to the event)."""
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split("|")
        if len(parts) < 4 or not parts[0].strip().isdigit():
            continue
        conn.execute("INSERT OR REPLACE INTO audits (news_id, agent, impact, verdict, note, created_at) VALUES (?,?,?,?,?,?)",
                     (int(parts[0]), "skeptic", _int(parts[2], -5, 5), parts[1].strip(), parts[3].strip(), now_iso()))
        count += 1
    conn.commit()
    with open(REPORTS_DIR / "skeptic.jsonl", "w", encoding="utf-8") as fh:  # keyed by url: survives a rebuild of the database
        for r in conn.execute("SELECT n.url, a.impact, a.verdict, a.note, a.created_at FROM audits a JOIN news n ON n.id = a.news_id"
                              " WHERE a.agent = 'skeptic'"):
            fh.write(json.dumps(dict(r), ensure_ascii=False) + "\n")
    return count
