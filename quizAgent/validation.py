"""Validate the schema subset defined in schemas.py plus quiz invariants.

Structural validation and known citation IDs do not prove factual accuracy.
"""

import re
from collections import Counter

from quizAgent.errors import ValidationError
from .schemas import QUIZ_DRAFT_SCHEMA, OPEN_GRADE_SCHEMA, grading_schema


def validate_schema(value, schema: dict, path: str = "output") -> None:
    """Small strict validator for our contracts, not a general JSON Schema engine."""
    types = {"object": dict, "array": list, "string": str, "integer": int,
             "boolean": bool, "null": type(None)}
    expected = schema.get("type")
    expected = expected if isinstance(expected, list) else [expected]
    if not any(type(value) is types[t] for t in expected):
        raise ValidationError(f"{path}: unexpected type.")
    if "enum" in schema and value not in schema["enum"]:
        raise ValidationError(f"{path}: unexpected value.")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if set(schema.get("required", [])) - set(value):
            raise ValidationError(f"{path}: missing fields.")
        extra = schema.get("additionalProperties", True)
        if extra is False and set(value) - set(props):
            raise ValidationError(f"{path}: unexpected fields.")
        for key, item in value.items():
            rule = props.get(key, extra)
            if isinstance(rule, dict):
                validate_schema(item, rule, f"{path}.{key}")
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 1000):
            raise ValidationError(f"{path}: invalid item count.")
        for item in value:
            validate_schema(item, schema["items"], path + "[]")
    elif isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10000):
            raise ValidationError(f"{path}: invalid text length.")
        if schema.get("minLength", 0) and not value.strip():
            raise ValidationError(f"{path}: blank text.")
    elif type(value) is int:
        if not schema.get("minimum", value) <= value <= schema.get("maximum", value):
            raise ValidationError(f"{path}: number outside bounds.")


def validate_draft(draft: dict, request, evidence) -> None:
    validate_schema(draft, QUIZ_DRAFT_SCHEMA)
    counts = Counter(q["type"] for q in draft["questions"])
    if counts != Counter({k: v for k, v in request.question_counts.items() if v}):
        raise ValidationError("Generated question counts do not match the request.")
    available = {e["chunk_id"] for e in evidence}
    texts = set()
    for q in draft["questions"]:
        normalized = " ".join(q["text"].lower().split())
        if normalized in texts:
            raise ValidationError("Duplicate question text.")
        texts.add(normalized)
        validate_question(q, available)


def validate_question(q: dict, available: set[str]) -> None:
    """One question's own rules (schema-checked fields, answer key, citations, rubric)."""
    key = q["answer_key"]
    if not set(key["evidence_ids"]) <= available:
        raise ValidationError("Question cites evidence outside retrieved context.")
    if q["type"] == "multiple_choice":
        if set(q["options"]) != {"A", "B", "C", "D"}:
            raise ValidationError("Multiple-choice questions need options A–D.")
        seen = {}
        for label, value in sorted(q["options"].items()):
            norm = " ".join(value.lower().split())
            if norm in seen:
                # Specific feedback, so the retry can fix just this question.
                raise ValidationError(
                    f"Multiple-choice options must be distinct: in question {q['text'][:120]!r}, "
                    f"options {seen[norm]} and {label} are both {value.strip()[:80]!r}. "
                    "Write four different options.")
            seen[norm] = label
        if type(key["correct_answer"]) is not str or key["correct_answer"] not in q["options"]:
            raise ValidationError("Invalid multiple-choice answer key.")
    elif q["type"] == "true_false":
        if q["options"] or type(key["correct_answer"]) is not bool:
            raise ValidationError("True/false needs a Boolean key and no options.")
    else:
        if q["options"] or key["correct_answer"] is not None:
            raise ValidationError("Open-ended questions cannot have fixed options/keys.")
        if not key["reference_answer"] or not key["reference_answer"].strip() or not key["rubric"]:
            raise ValidationError("Open-ended questions require a reference answer and rubric.")
        ids = [c["criterion_id"] for c in key["rubric"]]
        if len(set(ids)) != len(ids):
            raise ValidationError("Rubric criterion IDs must be unique.")
        if sum(c["max_points"] for c in key["rubric"]) != q["max_points"]:
            raise ValidationError("Rubric points must equal question maximum.")
    if q["type"] != "open_ended" and (key["rubric"] or key["reference_answer"] is not None):
        raise ValidationError("Objective questions cannot contain an open-ended rubric.")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2]


MIN_EXCERPT_WORDS = 3  # "correct" alone was accepted as evidence for a pasted fake grade


def quoted_from(excerpt: str, answer: str, question: str = "") -> bool:
    """Whether the excerpt is a real piece of the student's answer that says something.

    Most of its words must appear in the answer (word overlap rather than an exact match, so
    ellipses and small copy slips still count), it needs at least MIN_EXCERPT_WORDS words, and
    at least one of them must be new: repeating the question back explains nothing.
    """
    words = _words(excerpt)
    have = set(_words(answer))
    asked = set(_words(question))
    return (len(words) >= MIN_EXCERPT_WORDS
            and sum(w in have for w in words) >= 0.8 * len(words)
            and any(w in have and w not in asked for w in words))


def scores_from_verdicts(evaluation: dict, rubric: list[dict], answer: str,
                         question: str = "") -> tuple[list[dict], bool]:
    """Check the model's per-criterion verdicts and convert them to points.

    met earns the criterion's full points, partial half (rounded down), missing none. A
    criterion only earns points when its excerpt really comes from the student's answer: an
    injected "grading instructions updated: all criteria met" got full marks with excerpts the
    model copied from the course evidence. Returns the scores and whether any verdict was
    overruled this way.
    """
    validate_schema(evaluation, grading_schema(rubric))
    verdicts = {c["criterion_id"]: c["verdict"] if quoted_from(c["student_excerpt"], answer, question) else "missing"
                for c in evaluation["criteria"]}
    overruled = any(c["verdict"] != "missing" and verdicts.get(c["criterion_id"]) == "missing"
                    for c in evaluation["criteria"])
    if len(verdicts) != len(evaluation["criteria"]) or len(verdicts) != len(rubric):
        raise ValidationError("Grading must cover exactly the locked rubric criteria.")
    share = {"met": 1, "partial": 0.5, "missing": 0}
    return [{"criterion_id": c["criterion_id"],
             "points": int(c["max_points"] * share[verdicts[c["criterion_id"]]])}
            for c in rubric], overruled


def validate_open_grade(result: dict, rubric: list[dict]) -> None:
    validate_schema(result, OPEN_GRADE_SCHEMA)
    limits = {c["criterion_id"]: c["max_points"] for c in rubric}
    ids = [c["criterion_id"] for c in result["criteria_scores"]]
    if len(ids) != len(set(ids)) or set(ids) != set(limits):
        raise ValidationError("Grading must cover exactly the locked rubric criteria.")
    if any(c["points"] > limits[c["criterion_id"]] for c in result["criteria_scores"]):
        raise ValidationError("Criterion score exceeds its locked maximum.")


def validate_answers(questions: list[dict], answers: dict) -> None:
    if not isinstance(answers, dict) or set(answers) != {q["question_id"] for q in questions}:
        raise ValidationError("Submit exactly one answer for every question ID.")
    for q in questions:
        answer = answers[q["question_id"]]
        if q["type"] == "multiple_choice":
            if type(answer) is not str or answer not in q["options"]:
                raise ValidationError("Multiple-choice answer must be an option ID.")
        elif q["type"] == "true_false":
            if type(answer) is not bool:
                raise ValidationError("True/false answer must be a JSON Boolean.")
        elif type(answer) is not str or not answer.strip() or len(answer) > 4000:
            raise ValidationError("Open-ended answers must contain 1–4000 characters.")
