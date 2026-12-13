"""Parse data/master_cv.md into structured data used by prompts, the validator and rendering."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SECTIONS = ["contact", "summary", "education", "experience", "projects", "skills",
            "certifications", "achievements"]
PLACEHOLDER_RE = re.compile(r"<[^<>\n]{2,80}>")


@dataclass
class Entry:
    """A '## a | b | c' heading with its bullets."""
    fields: list[str]
    bullets: list[str] = field(default_factory=list)

    def get(self, i: int) -> str:
        return self.fields[i] if i < len(self.fields) else ""


@dataclass
class MasterCV:
    raw: str
    contact: dict[str, str] = field(default_factory=dict)
    summary: str = ""
    education: list[Entry] = field(default_factory=list)
    experience: list[Entry] = field(default_factory=list)   # title | company | dates | location
    projects: list[Entry] = field(default_factory=list)     # name | year | link
    skills: dict[str, list[str]] = field(default_factory=dict)
    certifications: list[str] = field(default_factory=list)  # full lines
    achievements: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.contact.get("name", "")

    @property
    def email(self) -> str:
        return self.contact.get("email", "")

    @property
    def all_skills(self) -> list[str]:
        return [s for group in self.skills.values() for s in group]

    @property
    def employers(self) -> list[str]:
        return [e.get(1) for e in self.experience]

    @property
    def certification_names(self) -> list[str]:
        return [c.split("|")[0].strip() for c in self.certifications]

    def placeholders(self) -> list[str]:
        """Unfilled <placeholders> left in the file (HTML comments ignored)."""
        body = re.sub(r"<!--.*?-->", "", self.raw, flags=re.S)
        return PLACEHOLDER_RE.findall(body)

    def is_filled(self) -> bool:
        return bool(self.name) and not self.placeholders()


def _strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def _split_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        m = re.match(r"^#\s+(.+?)\s*$", line)
        if m and not line.startswith("##"):
            key = m.group(1).strip().lower()
            current = key if key in SECTIONS else None
            if current:
                sections.setdefault(current, [])
            continue
        if current:
            sections[current].append(line)
    return sections


def _bullet(line: str) -> str | None:
    m = re.match(r"^\s*[-*]\s+(.*\S)\s*$", line)
    return m.group(1) if m else None


def _entries(lines: list[str]) -> list[Entry]:
    out: list[Entry] = []
    for line in lines:
        if line.startswith("## "):
            out.append(Entry(fields=[f.strip() for f in line[3:].split("|")]))
        elif (b := _bullet(line)) and out:
            out[-1].bullets.append(b)
    return out


def _split_skill_list(text: str) -> list[str]:
    """Split on commas/semicolons, but not inside parentheses: 'English (fluent, written)'."""
    parts, depth, buf = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch in ",;" and depth == 0:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    return [p.strip() for p in parts if p.strip()]


def parse_master_cv(text: str) -> MasterCV:
    cv = MasterCV(raw=text)
    sections = _split_sections(_strip_comments(text))

    for line in sections.get("contact", []):
        if (b := _bullet(line)) and ":" in b:
            k, v = b.split(":", 1)
            cv.contact[k.strip().lower()] = v.strip()

    cv.summary = " ".join(l.strip() for l in sections.get("summary", []) if l.strip())
    cv.education = _entries(sections.get("education", []))
    cv.experience = _entries(sections.get("experience", []))
    cv.projects = _entries(sections.get("projects", []))

    for line in sections.get("skills", []):
        if b := _bullet(line):
            if ":" in b:
                cat, items = b.split(":", 1)
                cv.skills[cat.strip()] = _split_skill_list(items)
            else:
                cv.skills.setdefault("Other", []).extend(_split_skill_list(b))

    cv.certifications = [b for l in sections.get("certifications", []) if (b := _bullet(l))]
    cv.achievements = [b for l in sections.get("achievements", []) if (b := _bullet(l))]
    return cv


def load_master_cv(path: Path) -> MasterCV:
    if not path.exists():
        raise FileNotFoundError(
            f"Master CV not found at {path}. Run `python -m jobpilot init` and fill it in."
        )
    return parse_master_cv(path.read_text(encoding="utf-8"))
