"""Knowledge base: company profile, drivers and index settings loaded from config/*.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from .settings import CONFIG_DIR
from .text import Lexicon, Words

CATEGORIES = ("eco", "pol", "soc", "tech", "nat")


@dataclass
class Driver:
    id: str
    name: str
    category: str
    scope: str
    base: int
    max: int
    half_life: float
    topic: Lexicon
    topic_site: Lexicon
    require: Lexicon
    exclude: Lexicon
    near: Lexicon
    good: Lexicon
    bad: Lexicon
    strong: Lexicon
    extreme: Lexicon
    burden: Lexicon
    weaken: Lexicon
    side: dict[str, Lexicon]
    cat_cues: dict[str, Lexicon]
    cat_departments: dict[str, list[int]]
    dep_cues: dict[int, Lexicon]
    departments: list[int]
    chain: list[str]
    max_far: int | None = None
    far: int = 0
    local: bool = False
    min_closeness: int = 0
    needs_home: bool = False
    industry_inherent: bool = False
    default_sign: int = 0
    default_scale: float = 1.0
    impact_scale: float = 1.0
    far_scale: float = 1.0
    indicator: str | None = None
    percent: bool = False
    why: dict[int, str] = field(default_factory=dict)
    action: str = ""


@dataclass
class KnowledgeBase:
    version: str
    company: dict
    departments: dict[int, str]
    chain: dict[str, str]
    categories: dict[str, str]
    geo: dict[str, Lexicon]
    industry: Lexicon
    strong: Lexicon
    extreme: Lexicon
    noise: Lexicon
    denial: Lexicon
    harm: Lexicon
    not_people: Words
    absence: list[str]
    background: list[str]
    negations: frozenset[str]
    removals: Words
    stopped: Words
    decrease: Words
    increase: Words
    pending: frozenset[str]
    routine: Lexicon
    drivers: list[Driver]
    index: dict
    material: dict                      # kinds of material: order, labels, weights
    material_cues: dict[str, Lexicon]
    facts: dict
    long_words: Lexicon
    short_words: Lexicon
    official: Lexicon
    mitigation: Lexicon
    effects: dict[str, dict]            # driver id -> mechanism and per-department wording (effects.yaml)
    assumptions: dict[str, dict]

    def driver(self, driver_id: str) -> Driver | None:
        return next((d for d in self.drivers if d.id == driver_id), None)


def _read(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _driver(raw: dict) -> Driver:
    if raw["category"] not in CATEGORIES:
        raise ValueError(f"driver {raw['id']}: unknown category {raw['category']}")
    return Driver(
        id=raw["id"],
        name=raw["name"],
        category=raw["category"],
        scope=raw.get("scope", "country"),
        base=int(raw["base"]),
        max=int(raw["max"]),
        max_far=raw.get("max_far"),
        far=int(raw.get("far", 0)),
        local=bool(raw.get("local", False)),
        min_closeness=int(raw.get("min_closeness", 0)),
        needs_home=bool(raw.get("needs_home", False)),
        industry_inherent=bool(raw.get("industry_inherent", False)),
        half_life=float(raw["half_life"]),
        default_sign=int(raw.get("default_sign", 0)),
        default_scale=float(raw.get("default_scale", 1.0)),
        impact_scale=float(raw.get("impact_scale", 1.0)),
        far_scale=float(raw.get("far_scale", 1.0)),
        indicator=raw.get("indicator"),
        percent=bool(raw.get("percent", False)),
        topic=Lexicon(raw["topic"]),
        topic_site=Lexicon(raw.get("topic_site")),
        require=Lexicon(raw.get("require")),
        exclude=Lexicon(raw.get("exclude")),
        near=Lexicon(raw.get("near")),
        good=Lexicon(raw.get("good")),
        bad=Lexicon(raw.get("bad")),
        strong=Lexicon(raw.get("strong")),
        extreme=Lexicon(raw.get("extreme")),
        burden=Lexicon(raw.get("burden")),
        weaken=Lexicon(raw.get("weaken")),
        side={cat: Lexicon(cues) for cat, cues in (raw.get("side") or {}).items()},
        cat_cues={cat: Lexicon(cues) for cat, cues in (raw.get("cat_cues") or {}).items()},
        cat_departments={cat: list(ids) for cat, ids in (raw.get("cat_departments") or {}).items()},
        dep_cues={int(dep): Lexicon(cues) for dep, cues in (raw.get("dep_cues") or {}).items()},
        departments=list(raw.get("departments", [])),
        chain=list(raw.get("chain", [])),
        why={1: raw.get("why_pos", ""), -1: raw.get("why_neg", ""), 0: raw.get("why_neutral", "")},
        action=raw.get("action", ""),
    )


@lru_cache(maxsize=4)
def load(config_dir: str | None = None) -> KnowledgeBase:
    root = Path(config_dir) if config_dir else CONFIG_DIR
    company = _read(root / "company.yaml")
    drivers = _read(root / "drivers.yaml")
    index = _read(root / "index.yaml")
    geo = {tier: Lexicon(patterns) for tier, patterns in company["geo"].items()}
    effects = _read(root / "effects.yaml") if (root / "effects.yaml").exists() else {}
    return KnowledgeBase(
        version=str(drivers["version"]),
        company=company["company"],
        departments={int(k): v for k, v in company["departments"].items()},
        chain=company["chain"],
        categories=company["categories"],
        geo=geo,
        industry=Lexicon(company["industry"]),
        strong=Lexicon(company["magnitude"]["strong"]),
        extreme=Lexicon(company["magnitude"]["extreme"]),
        routine=Lexicon(company["magnitude"]["routine"]),
        noise=Lexicon(company["noise"]),
        denial=Lexicon(company["denial"]),
        harm=Lexicon(company["magnitude"]["harm"]),
        not_people=Words(company["magnitude"]["not_people"]),
        absence=list(company["absence"]),
        background=list(company["background"]),
        negations=frozenset(company["negation"]),
        removals=Words(company["removal"]),
        stopped=Words(company["removal_before"]),
        decrease=Words(company["decrease"]),
        increase=Words(company["increase"]),
        pending=frozenset(company["pending"]),
        drivers=[_driver(d) for d in drivers["drivers"]],
        index=index,
        material=company["material"],
        material_cues={kind: Lexicon(cues) for kind, cues in company["material"]["cues"].items()},
        facts=company["facts"],
        long_words=Lexicon(company["facts"]["long_words"]),
        short_words=Lexicon(company["facts"]["short_words"]),
        official=Lexicon(company["official"]),
        mitigation=Lexicon(company["mitigation"]),
        effects=effects.get("effects", {}),
        assumptions=effects.get("assumptions", {}),
    )
