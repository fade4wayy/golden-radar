"""What the core reads in a news item before scoring it: the kind of material, the facts, who confirms it.

    kind      event | decision | report | forecast | plan | statement | explainer | guide | digest   (company.yaml, `material`)
    duration  how long the event lasts, in days, when the text says so          (company.yaml, `facts`)
    percent   the size of a change in percent, when the headline names it
    official  official bodies quoted in the headline or the lead                (company.yaml, `official`)

Pure functions of the text and the knowledge base. The trained model may name the kind when no cue word is found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .kb import KnowledgeBase
from .text import normalize

_HOW_TO = re.compile(r"(?:^| )как (?:не )?[а-я]+(?:ть|ться|чь|ти)(?: |$)")  # «как обогревать дом»
_UNITS = {"час": 1 / 24, "сут": 1.0, "ден": 1.0, "дн": 1.0, "недел": 7.0, "месяц": 30.0, "год": 365.0, "лет": 365.0}
_WORD_NUMBERS = {"один": 1, "одни": 1, "одну": 1, "два": 2, "две": 2, "двое": 2, "три": 3, "трое": 3, "четыре": 4,
                 "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "полтора": 1.5,
                 "несколько": 3, "пару": 2}
_NUMBER = r"(\d+(?:[.,]\d+)?|" + "|".join(_WORD_NUMBERS) + r")"
_DURATION = re.compile(r"(?:на|в течение|сроком на|сроком до|продлится|продлятся|займет|займут) (?:ближайш\w+ )?"
                       + _NUMBER + r" (час|сут|ден|дн|недел|месяц|год|лет)[а-я]*")
_ONE_UNIT = re.compile(r"(?:^| )на (час|сутки|день|неделю|месяц|год)(?: |$)")  # «закрыт на сутки»
_MAX_COUNT = 100  # «на 2027 год» is a date, not a duration
_PERCENT = re.compile(r"(?:на|до|в) " + r"(\d+(?:[.,]\d+)?)" + r" ?(?:%|процент)|(вдвое|в два раза|втрое|в три раза|в 2 раза|в 3 раза)")


@dataclass
class Reading:
    kind: str = "event"
    kind_label: str = "событие"
    kind_why: str = ""
    weight: float = 1.0
    duration_days: float | None = None
    duration_text: str = ""
    percent: float | None = None
    percent_text: str = ""
    official: list[str] = field(default_factory=list)
    has_article: bool = False

    @property
    def not_an_event(self) -> bool:
        return self.weight == 0


def read(title: str, lead: str, base: KnowledgeBase, *, has_article: bool = False, model_kind: dict | None = None) -> Reading:
    cfg = base.material
    head = normalize(title)
    kind, why = _kind(title, head, base)
    # A tip and a round-up are named by their own words only. Between the other kinds the own model decides
    # when it is sure enough: cue words alone name the kind right in 47 % of headlines, the model in 65 %.
    # Weakening an event costs more than misnaming it: a kind with a lower weight needs a surer model.
    if (model_kind and cfg["weights"][kind] and cfg["weights"].get(model_kind["kind"]) and model_kind["kind"] != kind
            and model_kind["p"] >= (cfg["model_min_weaker"] if cfg["weights"][model_kind["kind"]] < cfg["weights"][kind]
                                    else cfg["model_min"])):
        kind, why = model_kind["kind"], f"по своей модели, уверенность {model_kind['p']:.0%}".replace("%", " %")
    out = Reading(kind=kind, kind_label=cfg["labels"][kind], kind_why=why, weight=float(cfg["weights"][kind]),
                  has_article=has_article)

    raw_title = title.lower().replace("ё", "е")
    raw_lead = (lead or "").lower().replace("ё", "е")
    out.duration_days, out.duration_text = _duration(raw_title, base) or _duration(raw_lead[: base.facts["duration_chars"]], base) or (None, "")
    match = _PERCENT.search(raw_title)
    if match:
        out.percent = float(match.group(1).replace(",", ".")) if match.group(1) else (100.0 if "дв" in match.group(2) or "2" in match.group(2) else 200.0)
        out.percent_text = match.group(0)
    zone = head + " | " + normalize((lead or "")[: base.facts["official_chars"]])
    out.official = _unique(h.text for h in sorted(base.official.find(zone), key=lambda h: h.start))[:3]
    return out


def _kind(title: str, head: str, base: KnowledgeBase) -> tuple[str, str]:
    cfg = base.material
    first = head.split(" ", 2)
    question = title.strip().endswith("?") or " ".join(first[:2]) in cfg["question_starts"] or (first and first[0] in cfg["question_starts"])
    for kind in cfg["order"]:
        hits = base.material_cues[kind].find(head)
        if hits:
            return kind, f"«{min(hits, key=lambda h: h.start).text}»"
        if kind == "guide":
            how = _HOW_TO.search(head)
            if how:
                return kind, f"«{how.group(0).strip()}»"
        if kind == "explainer" and question:
            return kind, "заголовок-вопрос"
    return "event", ""


def _duration(text: str, base: KnowledgeBase) -> tuple[float, str] | None:
    facts = base.facts
    flat = normalize(text)
    long_hit = base.long_words.find(flat)
    if long_hit:
        return float(facts["long_days"]), long_hit[0].text
    short_hit = base.short_words.find(flat)
    if short_hit:
        return facts["short_days"] / 2, short_hit[0].text
    match = _DURATION.search(flat)
    if match:
        number = match.group(1)
        count = _WORD_NUMBERS[number] if number in _WORD_NUMBERS else float(number.replace(",", "."))
        if count <= _MAX_COUNT:
            return count * _UNITS[match.group(2)], match.group(0)
    one = _ONE_UNIT.search(flat)
    if one:
        return _UNITS[one.group(1)[:3] if one.group(1)[:3] in _UNITS else "недел" if one.group(1).startswith("нед") else "месяц" if one.group(1).startswith("мес") else "ден"], one.group(0).strip()
    return None


def _unique(items) -> list:
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
