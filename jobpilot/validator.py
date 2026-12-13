"""No-fabrication validator: every claim in a tailored CV or cover letter must trace to the master CV.

Each check returns a list of human-readable problems. An empty list means the output passed.
The problems are sent back to Claude for one corrective retry; a second failure marks the job failed.
"""
from __future__ import annotations

import re
from functools import cached_property

from .cv_parser import MasterCV
from .models import CoverLetter, Job, TailoredCV
from .vocab import ALIASES, AMBIGUOUS, TERMS

NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
NUMBER_RE = re.compile(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?%?")
STOPWORDS = set("""a an the and or but for nor with without from into onto over under about above
below to of in on at by as is are was were be been being have has had do does did this that these
those it its their there here which who whom whose what when where while than then also very more
most such each every other some any all both via per using used use within across through during
including include includes able well like just only own same so too can will would should could may
might must shall our your my his her they them we you me i new""".split())
CLICHES = [
    "i am writing to express my interest", "i am writing to apply", "team player", "go-getter",
    "think outside the box", "hit the ground running", "synergy", "fast-paced environment",
    "perfect fit", "dream job", "hard-working individual", "self-starter", "results-driven",
    "detail-oriented professional", "passionate about", "i believe i would be a great asset",
    "to whom it may concern", "rockstar", "ninja", "guru", "wear many hats", "proven track record",
]
GENERIC_SALUTATION_WORDS = {"dear", "hiring", "team", "manager", "managers", "recruiter", "recruiting",
                            "recruitment", "committee", "sir", "madam", "talent", "acquisition", "at",
                            "the", "people", "hr", "human", "resources", "or", "and", "to", "hello", "hi"}
BULLET_OVERLAP_MIN = 0.5
WORDS_PER_PAGE = 475


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+#./% ]", " ", text.lower())).strip()


def _base_skill(skill: str) -> str:
    """'English (fluent)' -> 'english'."""
    return _norm(re.sub(r"\(.*?\)", "", skill))


def _stem(word: str) -> str:
    for suf in ("ing", "ed", "es", "s", "ly"):
        if len(word) > len(suf) + 3 and word.endswith(suf):
            return word[: -len(suf)]
    return word


def _content_words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z][a-z0-9+#]*", text.lower())
            if len(w) >= 4 and w not in STOPWORDS]


def _contains_term(text: str, term: str) -> bool:
    if term.lower() in AMBIGUOUS:
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", text) is not None
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(term.lower())}(?![A-Za-z0-9])", text.lower()) is not None


class Validator:
    def __init__(self, cv: MasterCV, job: Job | None = None, max_pages: int = 2):
        self.cv = cv
        self.job = job
        self.max_pages = max_pages

    # ---------- facts derived from the master CV ----------
    @cached_property
    def cv_text(self) -> str:
        return re.sub(r"<!--.*?-->", "", self.cv.raw, flags=re.S)

    @cached_property
    def cv_numbers(self) -> set[str]:
        nums = {n.replace(",", "") for n in NUMBER_RE.findall(self.cv_text)}
        nums |= {n.rstrip("%") for n in nums}
        for word, digit in NUMBER_WORDS.items():
            if re.search(rf"\b{word}\b", self.cv_text, re.I):
                nums.add(digit)
        return nums

    @cached_property
    def cv_words(self) -> set[str]:
        return set(_content_words(self.cv_text))

    @cached_property
    def skill_index(self) -> dict[str, str]:
        """Every accepted spelling (lowercase) -> the master CV skill it stands for."""
        idx: dict[str, str] = {}
        for s in self.cv.all_skills:
            for form in {_norm(s), _base_skill(s)}:
                idx[form] = s
            base = _base_skill(s)
            for canon, alts in ALIASES.items():
                if base == canon or base in alts:
                    for form in [canon, *alts]:
                        idx.setdefault(form, s)
        return idx

    def _allowed_context(self) -> str:
        """Text that may be mentioned even if not in the CV: the job's title and company."""
        return f"{self.job.title} {self.job.company}" if self.job else ""

    # ---------- generic text checks ----------
    def check_numbers(self, text: str, where: str) -> list[str]:
        problems = []
        context_nums = set(NUMBER_RE.findall(self._allowed_context()))
        for raw in NUMBER_RE.findall(text):
            n = raw.replace(",", "").rstrip(".")
            if n in self.cv_numbers or n.rstrip("%") in self.cv_numbers or raw in context_nums:
                continue
            spelled = [w for w, d in NUMBER_WORDS.items() if d == n.rstrip("%")]
            problems.append(f"{where}: the number '{raw}' does not appear in the master CV"
                            + (f" (nor as '{spelled[0]}')" if spelled else ""))
        for word, digit in NUMBER_WORDS.items():
            if digit in ("0", "1"):
                continue
            if re.search(rf"\b{word}\b", text, re.I) and digit not in self.cv_numbers:
                problems.append(f"{where}: the number '{word}' does not appear in the master CV")
        return problems

    def check_terms(self, text: str, where: str) -> list[str]:
        """Known tools/skills/certifications mentioned in `text` must be in the master CV."""
        scrubbed = text
        for allowed in (self.job.title, self.job.company) if self.job else ():
            scrubbed = re.sub(re.escape(allowed), " ", scrubbed, flags=re.I)
        problems = []
        for term in TERMS:
            if term.lower() in {"r", "go", "next", "ad", "ts"}:
                continue
            if _contains_term(scrubbed, term) and not self._cv_has_term(term):
                problems.append(f"{where}: mentions '{term}', which is not in the master CV")
        return problems

    def _cv_has_term(self, term: str) -> bool:
        if _contains_term(self.cv_text, term):
            return True
        t = term.lower()
        for canon, alts in ALIASES.items():
            forms = [canon, *alts]
            if t in forms and any(_contains_term(self.cv_text, f) for f in forms if f not in AMBIGUOUS):
                return True
        return False

    @cached_property
    def places_of_work(self) -> list[str]:
        """Employers, schools and locations from the CV: what may follow 'at' / 'joined'."""
        names = [e.get(1) for e in self.cv.experience] + [e.get(3) for e in self.cv.experience]
        names += [f for e in self.cv.education for f in e.fields[1:2]]
        names += [self.cv.contact.get("location", "")]
        names += [p.strip() for n in list(names) for p in n.split(",")]
        return [n.lower() for n in names if n]

    def check_orgs(self, text: str, where: str) -> list[str]:
        """Capitalized names after 'at'/'joined' must be a CV employer, school or place.
        After 'for'/'with'/'from' they must at least appear in the CV."""
        problems = []
        cv_lower = self.cv_text.lower()
        allowed = self._allowed_context().lower()
        for m in re.finditer(r"\b(at|for|with|from|joined)\s+((?:[A-Z][\w&.-]*\s?){1,5})", text):
            prep = m.group(1)
            name = re.split(r"[.!?,;:]\s", m.group(2) + " ")[0].strip(" .")
            if len(name) < 3 or name.split()[0] in {"The", "This", "Our", "Your", "My", "A", "An", "I"}:
                continue
            low = name.lower()
            if allowed and low in allowed:
                continue
            if prep in ("at", "joined"):
                if not any(low == p or low.startswith(p) or p.startswith(low) for p in self.places_of_work):
                    problems.append(f"{where}: says '{prep} {name}', but '{name}' is not an employer, "
                                    "school or location in the master CV")
                continue
            if low in cv_lower:
                continue
            # Accept if every word of it is a known term or appears in the CV (e.g. "Windows and Microsoft 365").
            if all(w.lower() in cv_lower or w.lower() in allowed for w in re.findall(r"[A-Za-z0-9&.+-]+", name)):
                continue
            problems.append(f"{where}: names '{name}', which is not an organization in the master CV")
        return problems

    def check_overlap(self, text: str, where: str) -> list[str]:
        words = _content_words(text)
        if len(words) < 3:
            return []
        known = [w for w in words if w in self.cv_words]
        if len(known) / len(words) < BULLET_OVERLAP_MIN:
            unknown = sorted({w for w in words if w not in self.cv_words})
            return [f"{where}: '{text}' is not traceable to the master CV (unsupported words: "
                    f"{', '.join(unknown[:8])})"]
        return []

    def check_text(self, text: str, where: str, overlap: bool = True) -> list[str]:
        out = self.check_numbers(text, where) + self.check_terms(text, where) + self.check_orgs(text, where)
        if overlap:
            out += self.check_overlap(text, where)
        return out

    # ---------- tailored CV ----------
    def validate_cv(self, t: TailoredCV) -> list[str]:
        problems: list[str] = []
        problems += self.check_text(t.summary, "summary", overlap=False)

        seen_skills = set()
        for s in t.skills:
            key = _norm(s)
            match = self.skill_index.get(key) or self.skill_index.get(_base_skill(s))
            if not match:
                problems.append(f"skills: '{s}' is not in the master CV Skills section")
            elif match in seen_skills:
                problems.append(f"skills: '{s}' is listed twice")
            else:
                seen_skills.add(match)

        master_exp = {(_norm(e.get(1)), _norm(e.get(0)), _norm(e.get(2))): e for e in self.cv.experience}
        employers = {_norm(e.get(1)) for e in self.cv.experience}
        used = set()
        for i, e in enumerate(t.experience, 1):
            key = (_norm(e.company), _norm(e.title), _norm(e.dates))
            where = f"experience #{i} ({e.title} at {e.company})"
            if _norm(e.company) not in employers:
                problems.append(f"{where}: employer '{e.company}' is not in the master CV")
                continue
            if key not in master_exp:
                problems.append(f"{where}: title and dates must match the master CV exactly "
                                f"(title, company and dates as written there)")
                continue
            if key in used:
                problems.append(f"{where}: listed twice")
            used.add(key)
            for j, b in enumerate(e.bullets, 1):
                problems += self.check_text(b, f"{where} bullet {j}")

        project_names = {_norm(p.get(0)) for p in self.cv.projects}
        for p in t.projects:
            if _norm(p.name) not in project_names:
                problems.append(f"projects: '{p.name}' is not a project in the master CV")
                continue
            for j, b in enumerate(p.bullets, 1):
                problems += self.check_text(b, f"project '{p.name}' bullet {j}")

        cert_names = {_norm(c) for c in self.cv.certification_names}
        for c in t.certifications:
            if _norm(c.split("|")[0]) not in cert_names:
                problems.append(f"certifications: '{c}' is not in the master CV")

        for a in t.achievements:
            problems += self.check_text(a, "achievements")

        words = len(" ".join([t.summary, *t.skills, *(b for e in t.experience for b in e.bullets),
                              *(b for p in t.projects for b in p.bullets), *t.achievements]).split())
        limit = WORDS_PER_PAGE * self.max_pages
        if words > limit:
            problems.append(f"length: about {words} words; trim to under {limit} to fit {self.max_pages} page(s)")
        return problems

    # ---------- cover letter ----------
    def validate_letter(self, letter: CoverLetter, max_words: int) -> list[str]:
        problems: list[str] = []
        body = "\n".join(letter.paragraphs)
        for i, p in enumerate(letter.paragraphs, 1):
            problems += self.check_text(p, f"paragraph {i}", overlap=False)
        if letter.word_count() > max_words:
            problems.append(f"length: {letter.word_count()} words; the limit is {max_words}")
        low = body.lower()
        for c in CLICHES:
            if c in low or c in letter.salutation.lower():
                problems.append(f"cliché: remove '{c}'")
        problems += self._check_salutation(letter.salutation)
        return problems

    def _check_salutation(self, salutation: str) -> list[str]:
        words = re.findall(r"[A-Za-z][A-Za-z.'-]*", salutation)
        company_words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z.'-]*", self.job.company)} if self.job else set()
        name_words = [w for w in words if w.lower() not in GENERIC_SALUTATION_WORDS | company_words
                      and w.lower().rstrip(".") not in {"mr", "ms", "mrs", "dr"}]
        if not name_words:
            return []
        desc = self.job.description if self.job else ""
        missing = [w for w in name_words if w.lower() not in desc.lower()]
        if missing:
            return [f"salutation: '{' '.join(name_words)}' does not appear in the job posting; "
                    "use a generic greeting such as 'Dear Hiring Team at <Company>,'"]
        return []
