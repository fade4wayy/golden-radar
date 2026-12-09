"""Scoring core: one news item -> tone, five risk categories, impact, departments, explanation.

Pure function of the text and the knowledge base (config/*.yaml): no network, no database.

    reading: what kind of material it is, how long the event lasts, who confirms it (reading.py)
    level  = base + closeness + strength (+ shifts), clipped to the driver's ceiling
    value  = sign x level x scale x weight of the kind of material
    impact = value of the lead driver + others_share x values of the other fired drivers, within -5..+5
    effect on a department = impact x the share of the event that reaches it (effects.yaml)

The own trained model (model.py) is a second opinion: rules decide, the model lowers confidence when
it disagrees and lets a news item through (capped at +-2) when the rules found nothing but it is sure.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from . import kb as kb_module, reading as reading_module
from .kb import CATEGORIES, Driver, KnowledgeBase
from .reading import Reading
from .text import Hit, Lexicon, followed, negated, pending, said_after, said_before, normalize, round_half_away

LEAD_CHARS = 1200  # how much of the body is read for topics and geography
CUE_CHARS = 400    # how much of the body is read for direction and strength cues

CONTRAST = re.compile(r"(?<= )(?:но|однако|хотя|зато|а(?! также))(?= )")  # joins two parts of a mixed headline

TONES = {1: "положительная", 0: "нейтральная", -1: "отрицательная"}
TIER_LABEL = {"site": "площадка или компания", "region": "Таласская область и дорога к руднику",
              "country": "страна в целом", "world": "за рубежом"}

_QUAKE_NUMBER = re.compile(r"(?:магнитуд\w*|сил\w+)\s*(?:в|до|около)?\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*[-—]?\s*балл")


@dataclass
class Fired:
    id: str
    name: str
    category: str
    level: int
    sign: int
    scale: float
    value: float
    half_life: float
    base: int
    closeness: int
    strength: int
    shift: int
    topic: list[str]
    closeness_why: list[str]
    strength_why: list[str]
    shift_why: list[str]
    sign_why: list[str]
    sign_from: str  # cue | lifted | harm | default | denial | mixed | mitigation
    far_scale: float
    cats: dict[str, int]
    why: str
    action: str
    departments: list[int]
    chain: list[str]
    indicator: str | None
    clause: int | None = None  # the part of a mixed headline the factor belongs to
    focus: list[int] = field(default_factory=list)  # departments this very news is about: they get its full strength


@dataclass
class Score:
    impact_exact: float = 0.0
    impact: int = 0
    tone: str = TONES[0]
    categories: dict[str, int] = field(default_factory=lambda: dict.fromkeys(CATEGORIES, 0))
    departments: list[int] = field(default_factory=list)
    chain: list[str] = field(default_factory=list)
    lead_driver: str | None = None
    half_life: float | None = None
    confidence: float = 0.0
    by_model: bool = False
    explanation: str = ""  # how the score was built, step by step
    summary: str = ""      # one sentence for a manager: what it changes and for whom
    actions: list[str] = field(default_factory=list)
    trace: dict = field(default_factory=dict)
    kind: str = "event"
    confirmed: bool | None = None  # None: there was no article to check
    effects: list[dict] = field(default_factory=list)  # score and wording per department

    @property
    def relevant(self) -> bool:
        return self.lead_driver is not None or self.by_model


class _Doc:
    def __init__(self, title: str, text: str):
        self.title = normalize(title)
        self.body = self.title + " | " + normalize((text or "")[:LEAD_CHARS])
        self.cue_end = len(self.title) + 3 + len(normalize((text or "")[:CUE_CHARS]))
        self.raw = f"{title} {(text or '')[:CUE_CHARS]}".lower().replace("ё", "е")
        # «продлили лицензию, но повысили роялти»: two parts, each with its own direction
        cuts = [m.span() for m in CONTRAST.finditer(self.title)]
        edges = [0] + [edge for span in cuts for edge in span] + [len(self.title)]
        spans = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]
        self.clauses = spans if len(spans) > 1 and all(len(self.title[a:b].split()) >= 2 for a, b in spans) else []

    def clause_of(self, hits: list[Hit]) -> int | None:
        """The part of a mixed headline these hits belong to, when it is exactly one."""
        found = {i for h in hits if self.in_title(h) for i, (a, b) in enumerate(self.clauses) if a <= h.start < b}
        return found.pop() if len(found) == 1 else None

    def in_title(self, hit: Hit) -> bool:
        return hit.start < len(self.title)

    def in_cue_zone(self, hit: Hit) -> bool:
        return hit.start < self.cue_end


@dataclass
class _Context:
    tier: str
    geo_bonus: int
    geo_why: list[str]
    elsewhere: list[str]
    industry: list[str]
    home: bool = False  # any place in Kyrgyzstan is named


def is_confirmed(n_sources: int, official: list[str], has_article: bool) -> bool | None:
    """An official body is quoted or two outlets reported it. None: only a headline, nothing to check."""
    if official or n_sources > 1:
        return True
    return False if has_article else None


def confidence_for(base: KnowledgeBase, n_sources: int, model_disagrees: bool, by_model: bool,
                   official: list[str] | None = None, has_article: bool = False) -> float:
    cfg = base.index["confidence"]
    if by_model:
        return float(cfg["by_model"])
    value = cfg["single_source"] + cfg["per_extra_source"] * max(0, n_sources - 1)
    if official:
        value = max(value, cfg["official"])
    elif is_confirmed(n_sources, [], has_article) is False:
        value *= cfg["unconfirmed_scale"]
    if model_disagrees:
        value += cfg["model_disagrees"]
    return round(max(0.3, min(1.0, value)), 2)


_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def score_news(title: str, text: str = "", *, body: str = "", n_sources: int = 1,
               base: KnowledgeBase | None = None, model=None, _cap: float = 5.0) -> Score:
    """`text` is the lead from the feed, `body` the article itself.

    The topic must be named in the headline; the feed lead adds the place and the cue words. The article is not
    searched for topics: on the training labels every step deeper into it lowered precision (64 % with the
    headline, 49 % with 1 200 characters). The article gives the facts: how long it lasts and who confirms it.
    """
    base = base or kb_module.load()
    doc = _Doc(title, text)
    ctx = _context(doc, base)
    trace: dict = {"kb_version": base.version, "tier": ctx.tier, "tier_label": TIER_LABEL[ctx.tier],
                   "geo": ctx.geo_why, "industry": ctx.industry, "fired": [], "model": None}

    opinion = model.predict(title, text) if model is not None else None
    if opinion is not None:
        trace["model"] = opinion
    reading = reading_module.read(title, body or text, base, has_article=bool(body),
                                  model_kind=model.kind(title, body or text) if model is not None else None)
    confirmed = is_confirmed(n_sources, reading.official, reading.has_article)
    trace["reading"] = {**asdict(reading), "confirmed": confirmed, "n_sources": n_sources}

    noise = [h.text for h in base.noise.find(doc.title)]
    fired: list[Fired] = []
    if noise and ctx.tier != "site":
        trace["noise"] = noise
    elif reading.not_an_event and ctx.tier != "site":
        reason = f"Это {reading.kind_label} ({reading.kind_why}), а не событие: оценка не начисляется."
        return Score(explanation=reason, summary=reason,
                     kind=reading.kind, confirmed=confirmed, trace=trace)
    else:
        fired = [f for d in base.drivers if (f := _fire(d, doc, ctx, base, reading=reading)) is not None]
        if len(fired) == 1 and fired[0].clause is not None:  # the other part of the headline belongs to no other factor
            fired = [_fire(next(d for d in base.drivers if d.id == fired[0].id), doc, ctx, base, alone=True, reading=reading)]

    if not fired and not noise and _cap == 5.0:
        inner = _from_text(title, text, body, n_sources, base, model)
        if inner is not None:
            return inner
    if not fired:
        if opinion and not noise and opinion["p_relevant"] >= base.index["model_pass"]:
            return _by_model(opinion, base, trace, reading, confirmed)
        reason = ("Новость о спорте, культуре или досуге: компании не касается."
                  if noise else "Не касается компании: факторы влияния не найдены.")
        return Score(explanation=reason, summary=reason, kind=reading.kind, confirmed=confirmed, trace=trace)

    if reading.weight != 1:  # a plan or a statement: it has not happened yet
        for f in fired:
            f.value = round(f.value * reading.weight, 2)

    fired.sort(key=lambda f: (abs(f.value), f.level), reverse=True)
    lead = fired[0]
    share = float(base.index["others_share"])
    extra = share * sum(f.value for f in fired[1:])
    if extra * lead.value > 0:  # the same event seen by two factors is still one event
        cap = float(base.index["others_cap"])
        extra = max(-cap, min(cap, extra))
    exact = lead.value + extra
    # a mixed headline: the strongest factor of each part, summed with their own signs
    parts: dict[int, Fired] = {}
    for f in fired:
        if f.clause is not None and f.value and f.clause not in parts:
            parts[f.clause] = f
    mixed = list(parts.values()) if len({f.value > 0 for f in parts.values()}) > 1 else []
    if mixed:
        exact = sum(f.value for f in mixed)
    exact = round(max(-_cap, min(_cap, exact)), 2)
    impact = round_half_away(exact)

    categories = dict.fromkeys(CATEGORIES, 0)
    for f in fired:
        for cat, level in f.cats.items():
            categories[cat] = max(categories[cat], level)

    disagrees = bool(opinion) and (
        opinion["p_relevant"] <= base.index["model_doubt"]
        or (abs(opinion["impact"]) >= 1 and impact != 0 and (opinion["impact"] > 0) != (impact > 0))
    )
    trace["fired"] = [asdict(f) for f in fired]
    trace["model_disagrees"] = disagrees
    effects = _effects(fired, exact, bool(mixed), reading, base)
    floor = base.index["effects"]["listed_share"] * max((abs(e["exact"]) for e in effects), default=0)
    listed = [e["id"] for e in effects if e["exact"] and abs(e["exact"]) >= floor]
    return Score(
        impact_exact=exact,
        impact=impact,
        tone=TONES[(impact > 0) - (impact < 0)],
        categories=categories,
        departments=(listed or _unique(d for f in fired for d in f.departments))[:6],
        chain=_unique(c for f in fired for c in f.chain),
        lead_driver=lead.id,
        half_life=lead.half_life,
        confidence=confidence_for(base, n_sources, disagrees, False, reading.official, reading.has_article),
        explanation=_explain(fired, impact, disagrees, mixed, reading, confirmed, effects),
        summary=_summary(lead, impact, mixed, reading, effects),
        actions=_unique(f.action for f in fired[:2] if f.action),
        trace=trace,
        kind=reading.kind,
        confirmed=confirmed,
        effects=effects,
    )


def _from_text(title: str, text: str, body: str, n_sources: int, base: KnowledgeBase, model) -> Score | None:
    """The headline names no topic, but a sentence of the lead names the company and what happened to it.

    Only sentences that name the company or the deposit are read, each as if it were a headline; the score is capped.
    """
    rule = base.index["from_text"]
    best: Score | None = None
    for sentence in _SENTENCE.split((text or "")[:rule["chars"]]):
        words = len(sentence.split())
        if not rule["min_words"] <= words <= rule["max_words"] or not base.geo["site"].any(normalize(sentence)):
            continue
        score = score_news(sentence, "", body=body or text, n_sources=n_sources, base=base, model=model, _cap=float(rule["cap"]))
        if score.impact and not score.by_model and (best is None or abs(score.impact_exact) > abs(best.impact_exact)):
            best, quote = score, sentence.strip()
    if best is None:
        return None
    best.trace["from_text"] = quote
    note = f"Заголовок тему не называет, оценка взята из текста: «{quote}». Такая оценка не бывает сильнее ±{rule['cap']:g}."
    best.explanation = f"{note} {best.explanation}"
    best.summary = f"{best.summary} Суть — в тексте новости, а не в заголовке."
    return best


def _effects(fired: list[Fired], exact: float, mixed: bool, reading: Reading, base: KnowledgeBase) -> list[dict]:
    """What reaches each department: the event's value times the department's share of it.

    The lead factor's departments get the event's overall value, so the most affected department carries the
    overall score. A department that lives on a stock is not hit while the event is shorter than the stock.
    """
    cfg = base.index["effects"]
    out: dict[int, dict] = {}
    for f in fired:
        spec = base.effects.get(f.id, {}).get("departments", {})
        lead = f is fired[0]
        value = exact if lead and not mixed else f.value
        if not value:
            continue
        # a factor whose departments depend on what the news is about names them itself
        chosen = list(f.departments) if base.driver(f.id).cat_departments else _unique(list(f.departments) + list(spec))
        for dep in chosen:
            entry = {**spec.get(dep, {}), "share": 1.0} if dep in f.focus else spec.get(dep, {})
            if not (lead or mixed) and float(entry.get("share", 0)) < cfg["side_share"]:
                continue  # a side factor adds only the departments it hits in full
            reached = value * float(entry.get("share", cfg["default_share"]))
            note = ""
            stock = base.assumptions.get(entry.get("buffer") or "")
            if stock and reached < 0 and reading.duration_days is not None and reading.duration_days < stock["days"]:
                reached = 0.0
                note = f"Событие короче запаса: {stock['text']} (допущение)."
            text = entry.get("neg", f.why) if reached < 0 else entry.get("pos", f.why) if reached > 0 else ""
            effect = {"id": dep, "name": base.departments[dep], "score": round_half_away(reached),
                      "exact": round(reached, 2), "share": float(entry.get("share", cfg["default_share"])),
                      "text": text, "check": entry.get("check", "") if reached else "", "note": note, "driver": f.name}
            if dep not in out or abs(effect["exact"]) > abs(out[dep]["exact"]):
                out[dep] = effect
    return sorted(out.values(), key=lambda e: -abs(e["exact"]))


# ---------------------------------------------------------------------------------------------- steps

def _context(doc: _Doc, base: KnowledgeBase) -> _Context:
    site = base.geo["site"].find(doc.body)
    region = base.geo["region"].find(doc.body)
    elsewhere = base.geo["elsewhere"].find(doc.body)
    home = base.geo["home"].find(doc.body)
    foreign_in_title = [h for h in base.geo["foreign"].find(doc.body) if doc.in_title(h)]
    industry = _texts(base.industry.find(doc.body))
    if site:
        return _Context("site", 2, _texts(site), [], industry, True)
    if region:
        return _Context("region", 1, _texts(region), [], industry, True)
    if foreign_in_title and not home and not elsewhere:
        return _Context("world", 0, _texts(foreign_in_title), [], industry)
    return _Context("country", 0, [], _texts(elsewhere), industry, bool(home or elsewhere))


def _fire(driver: Driver, doc: _Doc, ctx: _Context, base: KnowledgeBase, alone: bool = False,
          reading: Reading | None = None) -> Fired | None:
    def named(lexicon: Lexicon) -> list[Hit]:  # «на фоне ограничений» is the background, not what the news is about
        return [h for h in lexicon.find(doc.body)
                if doc.in_title(h) and not said_before(doc.body, h.start, base.background)]

    topic = named(driver.topic)  # the headline names what the news is about
    if not topic and ctx.tier == "site":  # the company is named: a shorter word is enough to tell the channel
        topic = named(driver.topic_site)
    if not topic or driver.exclude.any(doc.body):
        return None
    if driver.require and not driver.require.any(doc.body):
        return None
    if driver.scope == "country" and ctx.tier == "world":
        return None
    if driver.needs_home and not ctx.home:
        return None

    closeness, closeness_why = ctx.geo_bonus, []
    if ctx.geo_bonus:
        closeness_why.append(f"{TIER_LABEL[ctx.tier]}: «{ctx.geo_why[0]}»")
    if ctx.industry and not driver.industry_inherent:
        closeness += 1
        closeness_why.append(f"горная отрасль: «{ctx.industry[0]}»")
    near = driver.near.find(doc.body)
    if near:
        closeness += 1
        closeness_why.append(f"«{near[0].text}»")
    closeness = min(2, closeness)
    if closeness < driver.min_closeness:
        return None

    shift, shift_why = 0, []
    if driver.local and ctx.elsewhere:
        shift -= 1
        shift_why.append(f"другой регион страны: «{ctx.elsewhere[0]}» (−1)")
    weak = driver.weaken.find(doc.body)
    if weak:
        shift -= 2
        shift_why.append(f"не про золото и не про компанию: «{weak[0].text}» (−2)")
    routine = [h.text for h in base.routine.find(doc.body) if doc.in_title(h)]
    if routine:
        shift -= 2
        shift_why.append(f"плановое, а не внезапное событие: «{routine[0]}» (−2)")
    if ctx.tier == "world" and driver.far:
        shift += driver.far
        shift_why.append(f"событие за рубежом ({_signed(driver.far)})")

    strength, strength_why = _strength(driver, doc, base)
    if strength > 0 and any(doc.in_title(h) for h in base.denial.find(doc.body)):
        strength, strength_why = 0, []
    half_life = driver.half_life
    postponed = any(doc.in_title(h) for h in base.denial.find(doc.body))  # «отложили на два года» is not a duration
    if reading and reading.duration_days is not None and not postponed:  # the article says how long it lasts
        facts = base.facts
        if reading.duration_days < facts["short_days"]:
            shift -= 1
            shift_why.append(f"кратковременно: «{reading.duration_text}» (−1)")
        elif reading.duration_days >= facts["long_days"]:
            shift += 1
            shift_why.append(f"надолго: «{reading.duration_text}» (+1)")
        half_life = min(float(facts["half_life_cap"]), max(half_life, reading.duration_days))
    if reading and driver.percent and (reading.percent or 0) >= base.facts["big_percent"] and strength < 2:
        strength += 1
        strength_why = strength_why + [reading.percent_text]
    small = base.facts["small_percent"]
    if reading and driver.percent and reading.percent is not None and reading.percent < small:
        shift -= 1
        shift_why.append(f"изменение меньше {small:g} %: «{reading.percent_text}» (−1)")
    near_site = ctx.tier in ("site", "region")
    cap = driver.max if near_site or driver.max_far is None else driver.max_far
    level = max(0, min(cap, driver.base + closeness + strength + shift))
    if level == 0:
        return None

    clause = doc.clause_of(topic)
    spread = sorted({i for h in topic if doc.in_title(h) for i, (a, b) in enumerate(doc.clauses) if a <= h.start < b})
    sign, sign_why, sign_from = _sign(driver, doc, base, clause, spread if len(spread) > 1 else None, alone)
    denied = [h.text for h in base.denial.find(doc.body) if doc.in_title(h)]
    if doc.title.endswith((" нет", " жок")):  # «угрозы прорыва нет»
        denied.append("нет")
    if denied and sign < 0:  # the bad thing was denied, called off or voted down: nothing is charged
        sign, sign_why, sign_from = 0, [denied[0]], "denial"
    elif denied and sign > 0 and sign_from == "cue":  # «проверка не выявила нарушений»: the good news is that nothing happened
        sign_from = "lifted"
    averted = [h.text for h in base.mitigation.find(doc.body) if doc.in_title(h)]
    if averted and sign < 0:  # «чтобы защитить банки от санкций»: the risk is being taken away
        sign, sign_why, sign_from = 0, [averted[0]], "mitigation"
    harm = _texts([h for lex in (base.harm, base.extreme, driver.extreme) for h in lex.find(doc.body)
                   if doc.in_cue_zone(h) and not negated(doc.body, h.start, base.negations)
                   and not negated(doc.body, h.start, base.removals) and not followed(doc.body, h.end, base.removals)
                   and not said_after(doc.body, h.end, base.absence) and not followed(doc.body, h.end, base.not_people, 2)])
    if sign == 0 and sign_from == "default" and strength > 0 and harm and ctx.tier == "site":  # «пострадали шесть человек»
        sign, sign_why, sign_from = -1, harm[:2], "harm"
    scale = driver.impact_scale * (driver.default_scale if sign_from == "default" else base.index["lifted_scale"] if sign_from == "lifted" else 1.0)
    far_scale = 1.0 if near_site else driver.far_scale  # the category shows the link, the impact what reaches the site
    scale *= far_scale

    category, departments, focus = driver.category, list(driver.departments), []
    if driver.cat_cues:  # the company by name: the category follows what the news is about
        counts = {cat: len(lex.find(doc.body)) for cat, lex in driver.cat_cues.items()}
        best = max(counts, key=counts.get)
        if counts[best]:
            category = best
        focus = list(driver.cat_departments.get(category, []))
        named = [dep for dep, lex in driver.dep_cues.items() if any(doc.in_title(h) for h in lex.find(doc.body))]
        if named:  # the headline names the unit itself: «на ЗИФ», «малая ГЭС», «хвостохранилище»
            focus = named
        departments = focus + [d for d in departments if d not in focus]
    cats = {category: level}
    for cat, lex in driver.side.items():
        if cat != category and lex.any(doc.body):
            cats[cat] = max(1, level - 1)

    return Fired(
        id=driver.id, name=driver.name, category=category, level=level, sign=sign, scale=scale,
        value=round(sign * level * scale, 2), half_life=half_life,
        base=driver.base, closeness=closeness, strength=strength, shift=shift,
        topic=_texts(topic)[:4], closeness_why=closeness_why, strength_why=strength_why, shift_why=shift_why,
        sign_why=sign_why, sign_from=sign_from, far_scale=far_scale, cats=cats, why=driver.why.get(sign) or driver.why.get(0, ""),
        action=driver.action, departments=departments, chain=list(driver.chain), indicator=driver.indicator,
        clause=clause, focus=focus,
    )


def _strength(driver: Driver, doc: _Doc, base: KnowledgeBase) -> tuple[int, list[str]]:
    def cues(*lexicons: Lexicon, people: bool = False) -> list[str]:
        hits = [h for lex in lexicons for h in lex.find(doc.body)
                if doc.in_cue_zone(h) and not negated(doc.body, h.start, base.negations)
                and not said_after(doc.body, h.end, base.absence)  # «пострадавших нет»
                and not (people and followed(doc.body, h.end, base.not_people, 2))]  # «гибель рыбы»
        return _texts(hits)

    extreme = cues(base.extreme, driver.extreme, people=True)
    if extreme:
        return 2, extreme[:3]
    strong = cues(base.strong, driver.strong)
    if driver.id == "earthquake":  # a number in the text is the best measure of an earthquake
        numbers = [float((a or b).replace(",", ".")) for a, b in _QUAKE_NUMBER.findall(doc.raw)]
        if numbers and max(numbers) >= 7:
            return 2, [f"{max(numbers):g} баллов"]
        if numbers and max(numbers) >= 5:
            return 1, [f"{max(numbers):g} баллов"]
        if numbers and max(numbers) < 4:
            return -1, [f"слабый толчок, {max(numbers):g}"]
    if strong:
        return 1, strong[:3]
    return 0, []


def _sign(driver: Driver, doc: _Doc, base: KnowledgeBase, clause: int | None = None,
          spread: list[int] | None = None, alone: bool = False) -> tuple[int, list[str], str]:
    """Direction cues: the headline first, then the lead. A negation right before a cue flips it.

    In a mixed headline only the cues of the factor's own part count. When the factor is named in several parts
    and they point in opposite directions, the directions cancel out.
    """
    good_hits, bad_hits = driver.good.find(doc.body), driver.bad.find(doc.body)

    def outside(hits: list[Hit], longer: list[Hit]) -> list[Hit]:  # «отменил льготы» outweighs «льготы»
        return [h for h in hits if not any(o.start <= h.start and h.end <= o.end and o.end - o.start > h.end - h.start
                                           for o in longer)]

    good_hits, bad_hits = outside(good_hits, bad_hits), outside(bad_hits, good_hits)

    def tally(zone) -> tuple[int, list[str], str] | None:
        plus, minus, words, cancelled, lifted = 0, 0, [], [], 0
        for hits, direction in ((good_hits, 1), (bad_hits, -1)):
            for hit in hits:
                if not zone(hit):
                    continue
                if direction > 0 and pending(doc.body, hit.start, base.pending):
                    continue  # «когда снимут ограничения»: the good thing has not happened yet
                denied = negated(doc.body, hit.start, base.negations)
                removed = (direction < 0 and (negated(doc.body, hit.start, base.removals)
                                              or negated(doc.body, hit.start, base.stopped)
                                              or followed(doc.body, hit.end, base.removals))
                           and not pending(doc.body, hit.start, base.pending))
                if denied and direction < 0:  # «не закрыт»: the bad thing did not happen
                    cancelled.append("не " + hit.text)
                    continue
                effective = -direction if denied or removed else direction
                lifted += removed
                plus += effective > 0
                minus += effective < 0
                words.append(("не " if denied else "сняли: " if removed else "") + hit.text)
        if plus != minus:
            only_lifted = plus > minus and plus == lifted  # back to normal, nothing gained
            return (1 if plus > minus else -1), _unique(words)[:4], "lifted" if only_lifted else "cue"
        if cancelled and not plus:
            return 0, _unique(cancelled)[:2], "denial"
        return None

    def part(index: int):
        a, b = doc.clauses[index]
        return lambda hit: a <= hit.start < b

    def relief(a: int, b: int) -> tuple[int, list[str], str] | None:
        """The headline names the burden itself (a tax, a tariff, a fire) and says it is over, smaller or bigger."""
        hits = [h for h in driver.burden.find(doc.body) if a <= h.start < b]
        for hit in hits:
            if pending(doc.body, hit.start, base.pending):
                return None
            if (negated(doc.body, hit.start, base.removals) or negated(doc.body, hit.start, base.stopped)
                    or followed(doc.body, hit.end, base.removals)):
                return 1, [f"сняли: {hit.text}"], "lifted"
        words = doc.title[a:b].split()
        said = [w for i, w in enumerate(words) if not (i and words[i - 1] in base.negations)]
        down, up = [w for w in said if w in base.decrease], [w for w in said if w in base.increase]
        if hits and bool(down) != bool(up):
            return (1 if down else -1), [hits[0].text, (down or up)[0]], "cue"
        return None

    if clause is not None:
        own = tally(part(clause))
        rest = [r for i in range(len(doc.clauses)) if alone and i != clause for r in [tally(part(i))] if r and r[0]]
        if alone and own and own[0] and any(r[0] == -own[0] for r in rest):  # «открыли, однако пропускают только днём»
            return 0, _unique(own[1] + [w for r in rest for w in r[1]])[:4], "mixed"
        return own or relief(*doc.clauses[clause]) or (driver.default_sign, [], "default")
    found = [r for r in (tally(part(i)) for i in spread or []) if r and r[0]]
    if len({r[0] for r in found}) > 1:
        return 0, _unique(w for r in found for w in r[1])[:4], "mixed"
    result = tally(doc.in_title) or relief(0, len(doc.title)) or tally(doc.in_cue_zone)
    return result or (driver.default_sign, [], "default")


def _by_model(opinion: dict, base: KnowledgeBase, trace: dict, reading: Reading, confirmed: bool | None) -> Score:
    cap = base.index["model_cap"]
    exact = round(max(-cap, min(cap, opinion["impact"])), 2)
    impact = round_half_away(exact)
    categories = {cat: min(base.index["model_cap_categories"], max(0, int(round(opinion["categories"].get(cat, 0))))) for cat in CATEGORIES}
    top = max(categories, key=categories.get)
    categories[top] = max(1, categories[top])
    terms = ", ".join(f"«{t}»" for t in opinion.get("terms", [])[:5])
    explanation = (
        f"Оценка по модели: {_signed(impact)}. Правила не нашли фактор влияния, но собственная модель считает новость "
        f"значимой (уверенность {opinion['p_relevant']:.0%}). Оценка ограничена ±{cap}."
        + (f" Слова с наибольшим весом: {terms}." if terms else "")
    )
    departments = list(base.index["model_departments"][top])
    effects = [{"id": dep, "name": base.departments[dep], "score": impact, "exact": exact, "share": 1.0,
                "text": "Правила не нашли канал влияния: оценка по собственной модели, механизм не назван.",
                "check": "", "note": "", "driver": None} for dep in departments]
    return Score(
        impact_exact=exact, impact=impact, tone=TONES[(impact > 0) - (impact < 0)], categories=categories,
        departments=departments, chain=[], lead_driver=None, half_life=7.0,
        confidence=confidence_for(base, 1, False, True), by_model=True, explanation=explanation,
        summary="Правила не нашли канал влияния, но собственная модель считает новость значимой для компании: оценка слабая.",
        trace=trace,
        kind=reading.kind, confirmed=confirmed, effects=effects,
    )


def _summary(lead: Fired, impact: int, mixed: list[Fired], reading: Reading, effects: list[dict]) -> str:
    """One sentence: what the event changes for the company and which department it reaches first."""
    if mixed:
        text = "в новости две части с разным знаком: " + " и ".join(f"{f.why} ({_signed(f.value)})" for f in mixed)
    elif not impact and lead.sign_from == "denial":
        text = "плохое событие опровергнуто или отменено, влияние не начисляется"
    elif not impact and lead.sign_from == "mitigation":
        text = "речь о попытке снять риск, влияние не начисляется"
    elif not impact and lead.sign_from == "mixed":
        text = "хорошая и плохая части новости уравновешивают друг друга, влияние не начисляется"
    else:
        text = lead.why
    hit = next((e for e in effects if e["score"]), None)
    if impact and hit:
        text += f"; сильнее всего затронуто подразделение «{hit['name']}»"
    if impact and lead.sign_from == "lifted":
        text += ". Плохое снято или не подтвердилось: это возврат к норме, оценка вдвое слабее"
    elif impact and reading.weight != 1:
        text += f". Тип материала — {reading.kind_label}: оценка снижена"
    return text[:1].upper() + text[1:] + "."


def _explain(fired: list[Fired], impact: int, disagrees: bool, mixed: list[Fired] | None, reading: Reading,
             confirmed: bool | None, effects: list[dict]) -> str:
    lead = fired[0]
    head = {1: "Положительно для компании", -1: "Отрицательно для компании",
            0: "Касается компании, направление влияния не определено"}[(impact > 0) - (impact < 0)]
    parts = [f"{head}: {_signed(impact)}." if impact else f"{head}: 0.",
             f"Ведущий фактор — «{lead.name}»: {lead.why}."]

    level = [f"база {lead.base}"]
    if lead.closeness:
        level.append(f"близость +{lead.closeness} ({'; '.join(lead.closeness_why)})")
    if lead.strength < 0:
        level.append(f"сила события {_signed(lead.strength)} ({', '.join(lead.strength_why)})")
    if lead.strength > 0:
        level.append(f"сила события +{lead.strength} ({', '.join(f'«{w}»' for w in lead.strength_why)})")
    level.extend(lead.shift_why)
    parts.append(f"Уровень {lead.level} из 5: {', '.join(level)}.")

    if lead.sign_from == "harm":
        words = ", ".join(f"«{w}»" for w in lead.sign_why)
        parts.append(f"Знак минус: в новости названы потери ({words}).")
    elif lead.sign_from in ("cue", "lifted"):
        words = ", ".join(f"«{w}»" for w in lead.sign_why)
        parts.append(f"Знак {'плюс' if lead.sign > 0 else 'минус'} по словам {words}.")
        if lead.sign_from == "lifted":
            parts.append("Плохое снято или не подтвердилось: это возврат к норме, поэтому оценка вдвое слабее.")
    elif lead.sign:
        note = " Направление в новости не названо, поэтому оценка слабее." if lead.scale < 1 else ""
        parts.append(f"Знак {'плюс' if lead.sign > 0 else 'минус'} — обычное направление для этого фактора.{note}")
    elif lead.sign_from == "mixed":
        parts.append("Две части заголовка об одном факторе тянут в разные стороны: влияние не начисляется.")
    elif lead.sign_from == "denial":
        parts.append(f"В новости опровержение или отмена («{lead.sign_why[0]}»): влияние не начисляется.")
    elif lead.sign_from == "mitigation":
        parts.append(f"Речь о попытке снять риск («{lead.sign_why[0]}»): влияние не начисляется.")
    else:
        parts.append("Направление в новости не названо.")
    if lead.sign and lead.far_scale < 1:
        parts.append(f"Событие не у площадки: до компании доходит {_signed(lead.far_scale).lstrip('+')} от его силы.")
    elif lead.sign and lead.scale < 1 and lead.sign_from == "cue" and not lead.far_scale < 1:
        parts.append("Для этого фактора влияние учитывается с пониженным весом.")

    if mixed:
        both = " и ".join(f"«{f.name}» ({_signed(f.value)})" for f in mixed)
        parts.append(f"В заголовке две части с разным знаком: {both}. Оценки сложены.")
    elif len(fired) > 1:
        others = ", ".join(f"«{f.name}» ({_signed(f.value)})" for f in fired[1:4])
        parts.append(f"Также сработали: {others}.")
    if reading.weight != 1 and lead.sign:
        parts.append(f"Тип материала — {reading.kind_label} ({reading.kind_why}): "
                     f"учитывается {_signed(reading.weight).lstrip('+')} от силы события.")
    hit = [e for e in effects if e["score"]][:3]
    if hit:
        parts.append("Сильнее всего затронуты: " + ", ".join(f"{e['name']} ({_signed(e['score'])})" for e in hit) + ".")
    if confirmed and reading.official:
        parts.append(f"Подтверждение: названо ведомство («{reading.official[0]}»).")
    elif confirmed:
        parts.append("Подтверждение: о событии сообщили несколько изданий.")
    elif confirmed is False:
        parts.append("Статья прочитана: ведомство не названо, издание одно. Вес в индексе вдвое ниже.")
    if disagrees:
        parts.append("Собственная модель оценивает новость иначе, уверенность снижена.")
    return " ".join(parts)


def _signed(value: float) -> str:
    """+3, −2, 0 with a real minus sign and a decimal comma."""
    if not value:
        return "0"
    return f"{value:+g}".replace("-", "−").replace(".", ",")


def _texts(hits: list[Hit]) -> list[str]:
    return _unique(h.text for h in hits)


def _unique(items) -> list:
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
