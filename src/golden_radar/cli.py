"""Command line: golden-radar serve | collect | backfill | rescore | train | check | digest."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import evaluation, jobs, kb as kb_module, model as model_module, views
from .db import connect
from .indicator_scores import ru
from .scoring import score_news
from .settings import DATA_DIR


TITLE_COLUMNS = ("title", "headline", "заголовок", "новость", "текст новости")
TEXT_COLUMNS = ("text", "summary", "текст", "анонс", "описание")


def read_news_file(path: Path) -> list[dict]:
    """txt: a headline per line. jsonl: {"title", "text"}. csv/tsv: a title column (or the first one), optional text."""
    raw = path.read_text(encoding="utf-8-sig")
    kind = path.suffix.lower()
    if kind in (".jsonl", ".ndjson"):
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        return [{"title": str(r.get("title") or "").strip(), "text": str(r.get("text") or "")} for r in rows]
    if kind in (".csv", ".tsv"):
        first = raw.split("\n", 1)[0]
        delimiter = "\t" if kind == ".tsv" else ";" if first.count(";") > first.count(",") else ","
        table = [r for r in csv.reader(raw.splitlines(), delimiter=delimiter) if r]
        head = [c.strip().lower() for c in table[0]]
        title = next((head.index(c) for c in TITLE_COLUMNS if c in head), None)
        text = next((head.index(c) for c in TEXT_COLUMNS if c in head and head.index(c) != title), None)
        column = title or 0
        return [{"title": r[column].strip(), "text": r[text].strip() if text is not None and len(r) > text else ""}
                for r in (table[1:] if title is not None else table) if len(r) > column]
    return [{"title": line.strip(), "text": ""} for line in raw.splitlines()]


def _score_file(source: str, target: str, base) -> int:
    path = Path(source)
    rows = [r for r in read_news_file(path) if len(r["title"]) >= 3]
    result = views.batch(rows, base, model_module.load())
    out = Path(target) if target else path.with_name(path.stem + "_scored.csv")
    with out.open("w", encoding="utf-8-sig", newline="") as fh:  # the BOM and ";" open cleanly in Excel with Russian settings
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(views.BATCH_COLUMNS)
        writer.writerows(views.batch_rows(result))
    counts = result["counts"]
    print(f"Новостей: {counts['total']}, значимых: {counts['relevant']} (с минусом {counts['negative']}, "
          f"с плюсом {counts['positive']}, критических {counts['critical']}).")
    print(f"Индекс по этому набору: {ru(result['index'], 2, True)} — {result['status']['label'].lower()}.")
    print(f"Таблица: {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="golden-radar", description="Index of external impact on the company")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="start the API and the manager's screen")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("init", help="first start: load the archive, then one round of feeds and indicators")
    sub.add_parser("collect", help="one round of news feeds and indicators")
    backfill = sub.add_parser("backfill", help="load archive news from data/archive/backfill.jsonl")
    backfill.add_argument("--file", default=str(DATA_DIR / "archive" / "backfill.jsonl"))
    sub.add_parser("rescore", help="apply the current knowledge base and model to all stored news")
    sub.add_parser("fetch-articles", help="fetch the full text of the news worth reading into the database and the archive")
    sub.add_parser("train", help="train the own model on agent labels (data/labels/raw -> train.jsonl -> model)")
    sub.add_parser("eval-prepare", help="draw the gold set and the batches for training labels")
    sub.add_parser("eval-disputed", help="list the gold items where the two annotators disagree")
    sub.add_parser("eval-report", help="build data/reports/quality.json")
    check = sub.add_parser("check", help="score one news item and print the result")
    check.add_argument("title")
    check.add_argument("--text", default="")
    score_file = sub.add_parser("score-file", help="score a file of news (txt, csv, tsv, jsonl) and write a csv table")
    score_file.add_argument("file")
    score_file.add_argument("--out", default="")
    sub.add_parser("digest", help="print the picture of the day for the corporate digest")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.command == "serve":
        import uvicorn

        uvicorn.run("golden_radar.api:app", host=args.host, port=args.port, log_level="info")
        return 0

    base = kb_module.load()
    if args.command == "check":
        score = score_news(args.title, args.text, base=base, model=model_module.load())
        public = views.score_public(score, base)
        public.pop("trace")
        print(json.dumps(public, ensure_ascii=False, indent=2))
        return 0
    if args.command == "score-file":
        return _score_file(args.file, args.out, base)
    if args.command == "train":
        return _train()
    if args.command == "eval-disputed":
        print(f"disputed: {evaluation.write_disputed()}")
        return 0
    if args.command == "eval-report":
        print(evaluation.build_report(base, model_module.load())["summary"])
        return 0

    conn = connect()
    try:
        if args.command == "init":
            print(json.dumps(jobs.init(conn, base, model_module.load()), ensure_ascii=False, indent=2))
        elif args.command == "collect":
            print(json.dumps(jobs.collect_once(conn, base, model_module.load()), ensure_ascii=False, indent=2))
        elif args.command == "backfill":
            with open(args.file, encoding="utf-8") as fh:
                items = [json.loads(line) for line in fh if line.strip()]
            print(json.dumps(jobs.ingest(conn, items, base, model_module.load(), origin="archive"), ensure_ascii=False))
        elif args.command == "eval-prepare":
            print(json.dumps(evaluation.prepare(conn), ensure_ascii=False))
        elif args.command == "fetch-articles":
            print(json.dumps(jobs.fetch_articles(conn, base, model_module.load()), ensure_ascii=False))
        elif args.command == "rescore":
            print(f"rescored {jobs.rescore_all(conn, base, model_module.load())} news")
        elif args.command == "digest":
            print(views.digest(conn, base, datetime.now(timezone.utc))["text"])
    finally:
        conn.close()
    return 0


def _train() -> int:
    rows = evaluation.read_train_labels()
    if len(rows) < 100:
        print(f"not enough labelled news: {len(rows)}", file=sys.stderr)
        return 1
    evaluation.write_train(rows)
    print(json.dumps(model_module.train(rows, evaluation.read_paraphrases(), kinds=evaluation.read_kind_labels()), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
