"""Versioned, local-only playbooks. The model never chooses a file or a write tool."""

import hashlib
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "intelligent_skills"
SKILLS = {
    "bibliographic-curation": ("书目与版本", "edition catalog work bibliography file intake"),
    "scholar-disambiguation": ("学者辨认", "scholar identity contributors person"),
    "theory-taxonomy": ("理论分类", "topic taxonomy classification discipline subdiscipline"),
    "intellectual-genealogy": ("学术关系", "relation timeline"),
    "concept-mapping": ("概念辨析", "node knowledge"),
    "reading-path": ("阅读路径", "reading reading_path"),
    "evidence-verification": ("原文核对", "attribution issue reader outline ocr curation"),
    "collection-audit": ("馆藏覆盖", "materials"),
    "batch-curation": ("批量整理", "batch"),
    "publication-audit": ("发布检查", "publication consistency candidate"),
}
INTENTS = [
    ("collection-audit", "缺漏|覆盖|遗漏|查漏|馆藏审查|查缺"),
    ("theory-taxonomy", "分类|归类|流派|区分"),
    ("intellectual-genealogy", "引证|继承|影响|批评|关系|谱系|师承"),
    ("concept-mapping", "概念|辨析|定义"),
    ("scholar-disambiguation", "同名|署名|学者身份"),
    ("reading-path", "路径|对读|选读"),
    ("evidence-verification", "原文|出处|引文|转引"),
    ("batch-curation", "批量|所有文献"),
    ("publication-audit", "上架|发布"),
]


@lru_cache(maxsize=10)
def load(name):
    if name not in SKILLS:
        raise ValueError("unknown skill")
    guide = (ROOT / name / "SKILL.md").read_text(encoding="utf-8")
    rules = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    return {
        "id": name,
        "label": SKILLS[name][0],
        "rule": guide.splitlines()[2],
        "steps": guide.splitlines()[4:],
        "version": hashlib.sha256((rules + guide).encode()).hexdigest()[:16],
    }


def select(section, task, goal):
    names = [name for name, pattern in INTENTS if re.search(pattern, goal)]
    for token in [task, section]:
        names.extend(k for k, (_, scopes) in SKILLS.items() if token in scopes.split())
    return [load(name) for name in list(dict.fromkeys(names or ["bibliographic-curation"]))[:3]]
