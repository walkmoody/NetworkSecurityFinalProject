"""Optional per-course settings, so a new class works by dropping its folder into data/.

A course needs no profile: its subject is taken from the folder name (data/OperatingSystems/
-> "operating systems") and the Wikipedia lookup uses keyword search. A profile in
course_profiles/<course folder name>.json can add:

    subject      wording used in the Tutor prompt and to judge which search hit is relevant
    topics       [{"pattern": regex, "article": exact Wikipedia title}] for terms a plain
                 search gets wrong (acronyms such as DES); first match wins
    suggestions  up to 5 example questions shown on the Tutor page

Profiles are tracked in Git and reviewed like code. They live outside data/ on purpose:
files in data/ are course documents, and only PDFs and text files there are hash-checked.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parent.parent / "course_profiles"
COURSE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,127}$")
MAX_TOPICS, MAX_SUGGESTIONS = 200, 5
DEFAULT_SUGGESTIONS = (
    "What are the main topics of this course?",
    "Explain the most important concept from the first lecture.",
    "What terms should I know for the exam?",
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CourseProfile:
    course_id: str
    subject: str
    topics: tuple[tuple[re.Pattern, str], ...] = ()
    suggestions: tuple[str, ...] = DEFAULT_SUGGESTIONS
    from_file: bool = field(default=False, compare=False)

    def curated_article(self, text: str) -> str | None:
        return next((article for pattern, article in self.topics if pattern.search(text)), None)


def subject_from_course_id(course_id: str) -> str:
    """'NetworkSecurity' -> 'network security', 'operating_systems' -> 'operating systems'."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[_.-]+", " ", course_id).split()
    return " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in words) or "this course"


def _text(value, limit: int) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() and len(value) <= limit else None


@lru_cache(maxsize=64)
def get_profile(course_id: str | None) -> CourseProfile:
    """The course's profile. A missing or invalid file falls back to the defaults, never fails."""
    if not isinstance(course_id, str) or not COURSE_ID_RE.fullmatch(course_id):
        return CourseProfile(course_id or "", "this course")
    default = CourseProfile(course_id, subject_from_course_id(course_id))
    path = PROFILE_DIR / f"{course_id}.json"
    if path.resolve().parent != PROFILE_DIR.resolve() or not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("profile must be a JSON object")
        topics = []
        for item in (data.get("topics") or [])[:MAX_TOPICS]:
            pattern, article = _text(item.get("pattern"), 300), _text(item.get("article"), 200)
            if not pattern or not article:
                raise ValueError(f"invalid topic entry: {item!r}")
            topics.append((re.compile(pattern, re.IGNORECASE), article))
        suggestions = tuple(s for s in (_text(s, 200) for s in (data.get("suggestions") or [])) if s)
        return CourseProfile(
            course_id,
            _text(data.get("subject"), 100) or default.subject,
            tuple(topics),
            suggestions[:MAX_SUGGESTIONS] or DEFAULT_SUGGESTIONS,
            from_file=True,
        )
    except (OSError, ValueError, TypeError, AttributeError, re.error) as exc:
        log.warning("Ignoring invalid course profile %s: %s", path.name, exc)
        return default
