"""Opt-in internet citations for quiz feedback.

Runs after grading and never changes a score: each question's points and feedback come only
from the approved course evidence. This adds one Wikipedia "further reading" link per question.

What leaves the machine, per question: a curated article title from the course profile, or
up to 6 keywords from the quiz question's text (see tutorAgent.web_lookup.search_terms).
The student's answers, lecture text, answer keys, and the course ID are never sent.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Callable

from tutorAgent import web_lookup
from tutorAgent.web_lookup import WebLookupFailed, WebLookupUnavailable

MAX_LOOKUPS = 12  # a quiz has at most 12 questions (quizAgent.schemas)


def _as_quiz_citation(ref: dict) -> dict:
    # Same shape as course citations, so the Quiz page renders both the same way.
    return {"chunk_id": ref["id"], "document_id": ref["url"], "document_version": None,
            "title": ref["source"], "page": None, "source_type": "web", "source_url": ref["url"],
            "search_query": ref.get("search_query")}


def add_web_citations(result: dict, questions: list[dict], course_id: str,
                      lookup: Callable[[str, str], dict] | None = None) -> tuple[dict, int]:
    """A copy of the graded result with a web citation added where an article matched.

    Returns (result, number of questions that got a link). If Wikipedia can't be reached,
    the remaining lookups are skipped; links found so far are kept and nothing else changes.
    """
    lookup = lookup or web_lookup.lookup_reference
    result = deepcopy(result)
    texts = {q["question_id"]: q["text"] for q in questions
             if isinstance(q.get("question_id"), str) and isinstance(q.get("text"), str)}
    found: dict[str, dict | None] = {}  # one lookup per distinct question text
    added = 0
    for item in result.get("results", [])[:MAX_LOOKUPS]:
        text = texts.get(item.get("question_id"))
        if not text:
            continue
        if text not in found:
            try:
                found[text] = _as_quiz_citation(lookup(text, course_id))
            except WebLookupFailed:
                break  # offline or blocked: don't wait on a timeout for every question
            except WebLookupUnavailable:
                found[text] = None  # no relevant article for this question
        citation = found[text]
        if citation and all(c.get("chunk_id") != citation["chunk_id"] for c in item["citations"]):
            item["citations"].append(citation)
            added += 1
    return result, added
