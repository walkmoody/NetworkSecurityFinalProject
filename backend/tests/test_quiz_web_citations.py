"""Opt-in internet citations on quiz feedback: what is sent, what is added, and failures."""

import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QUIZ_LLM", "mock")

from fastapi.testclient import TestClient  # noqa: E402

import backend.app as app_module  # noqa: E402
from quizAgent.web_citations import add_web_citations  # noqa: E402
from tutorAgent.web_lookup import WebLookupFailed, WebLookupUnavailable, search_terms  # noqa: E402
from .helpers import CHUNKS, LOCAL_URL, answers_for, auth_sandbox, final, knowledge_base, signed_in_client  # noqa: E402

COUNTS = {"multiple_choice": 3, "true_false": 2, "open_ended": 1}
ARTICLE = {"query": {"pages": {"1": {"title": "Firewall (computing)", "extract": "A firewall filters traffic."}}}}


class QuizWebCitationApiTests(unittest.TestCase):
    def setUp(self):
        for ctx in (knowledge_base(), auth_sandbox()):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)
        # The relevance check uses the local embedding model; these tests stub it out.
        best = patch("tutorAgent.web_lookup._best_match", side_effect=lambda q, pages, subject="": pages[0])
        best.start()
        self.addCleanup(best.stop)
        self.client = signed_in_client()

    def create_quiz(self):
        event = final(self.client.post("/api/quiz", json={
            "course_id": "CS5342", "mode": "random", "topic_id": None, "question_counts": COUNTS}))
        self.assertEqual(event["type"], "result", event)
        return event["data"]

    def submit(self, quiz, internet_assisted, fetch):
        with patch("tutorAgent.web_lookup._fetch", side_effect=fetch) as fetched:
            event = final(self.client.post(f"/api/quiz/{quiz['attempt_id']}/submit", json={
                "answers": answers_for(quiz), "internet_assisted": internet_assisted}))
        self.assertEqual(event["type"], "result", event)
        return event["data"], fetched

    def test_off_by_default_and_never_contacts_wikipedia(self):
        quiz = self.create_quiz()
        result, fetched = self.submit(quiz, False, lambda r: ARTICLE)
        fetched.assert_not_called()
        for item in result["results"]:
            self.assertTrue(all(c["source_type"] == "course" for c in item["citations"]))

    def test_adds_one_web_link_per_question_without_changing_scores(self):
        quiz = self.create_quiz()
        result, fetched = self.submit(quiz, True, lambda r: ARTICLE)
        stored = app_module.sessions.get(self.client.cookies.get("tutor_session")).state["quiz"]
        graded = stored._attempts[quiz["attempt_id"]].result  # what grading produced, before links
        # Mock questions name files ("CS5342/firewalls.pdf"); those words are scrubbed, so a
        # question with no other keywords gets no lookup and no link.
        searchable = {q["question_id"]: bool(search_terms(q["text"], "CS5342")) for q in quiz["questions"]}
        self.assertTrue(any(searchable.values()))
        self.assertEqual(fetched.call_count, len({q["text"] for q in quiz["questions"] if searchable[q["question_id"]]}))
        texts = {q["question_id"]: q["text"] for q in quiz["questions"]}
        for item, original in zip(result["results"], graded["results"]):
            web = [c for c in item["citations"] if c["source_type"] == "web"]
            course = [c for c in item["citations"] if c["source_type"] == "course"]
            self.assertEqual(course, original["citations"])  # course citations untouched
            self.assertEqual((item["points_awarded"], item["feedback"]),
                             (original["points_awarded"], original["feedback"]))
            if not searchable[item["question_id"]]:
                self.assertEqual(web, [])
                continue
            self.assertEqual(web, [{"chunk_id": "web:wikipedia:Firewall_(computing)",
                                    "document_id": "https://en.wikipedia.org/wiki/Firewall_(computing)",
                                    "document_version": None, "title": "Wikipedia: Firewall (computing)",
                                    "page": None, "source_type": "web",
                                    "source_url": "https://en.wikipedia.org/wiki/Firewall_(computing)",
                                    # Exactly the keywords sent to Wikipedia, shown to the student.
                                    "search_query": search_terms(texts[item["question_id"]], "CS5342")}])
            self.assertEqual(course, original["citations"])  # course citations untouched
            self.assertEqual((item["points_awarded"], item["feedback"]),
                             (original["points_awarded"], original["feedback"]))
        self.assertEqual(result["points_awarded"], graded["points_awarded"])

    def test_only_question_keywords_leave_the_machine(self):
        quiz = self.create_quiz()
        urls = []
        self.submit(quiz, True, lambda r: urls.append(r.full_url) or ARTICLE)
        self.assertTrue(urls)
        answers = [a for a in answers_for(quiz).values() if isinstance(a, str) and len(a) > 1]
        for url in urls:
            parts = urlsplit(url)
            self.assertEqual((parts.scheme, parts.netloc, parts.path), ("https", "en.wikipedia.org", "/w/api.php"))
            query = parse_qs(parts.query)
            sent = query.get("gsrsearch", query.get("titles"))[0]
            self.assertLessEqual(len(sent.split()), 6)
            self.assertLessEqual(len(sent), 80)
            decoded = " ".join(v for vs in query.values() for v in vs)
            for private in answers + [text for text, _ in CHUNKS.values()] + ["CS5342", quiz["attempt_id"]]:
                self.assertNotIn(private, decoded)

    def test_offline_wikipedia_keeps_the_graded_result_and_stops_early(self):
        quiz = self.create_quiz()
        result, fetched = self.submit(quiz, True, OSError("network unreachable"))
        self.assertEqual(fetched.call_count, 1)  # no timeout per question
        self.assertEqual(result["status"], "graded")
        self.assertTrue(all(c["source_type"] == "course" for i in result["results"] for c in i["citations"]))

    def test_unexpected_lookup_error_never_hides_the_grade(self):
        quiz = self.create_quiz()
        with patch("backend.app.add_web_citations", side_effect=RuntimeError("model crashed")):
            event = final(self.client.post(f"/api/quiz/{quiz['attempt_id']}/submit", json={
                "answers": answers_for(quiz), "internet_assisted": True}))
        self.assertEqual(event["type"], "result")
        self.assertEqual(event["data"]["status"], "graded")

    def test_retry_accepts_the_option(self):
        quiz = self.create_quiz()
        response = self.client.post(f"/api/quiz/{quiz['attempt_id']}/retry", json={"internet_assisted": True})
        self.assertEqual(final(response)["status"], 409)  # nothing failed, so no retry; body is accepted

    def test_course_profile_endpoint(self):
        anonymous = TestClient(app_module.app, base_url=LOCAL_URL)
        self.assertEqual(anonymous.get("/api/courses/CS5342/profile").status_code, 401)
        self.assertEqual(self.client.get("/api/courses/Other/profile").status_code, 403)
        profile = self.client.get("/api/courses/CS5342/profile").json()
        self.assertEqual(profile["course_id"], "CS5342")
        self.assertEqual(len(profile["suggestions"]), 3)


class AddWebCitationsTests(unittest.TestCase):
    QUESTIONS = [{"question_id": "q1", "text": "What does a firewall do?"},
                 {"question_id": "q2", "text": "What does a firewall do?"},
                 {"question_id": "q3", "text": "Explain quantum tunneling"}]

    def result(self):
        return {"results": [{"question_id": q["question_id"], "citations": [{"chunk_id": "c1"}]}
                            for q in self.QUESTIONS]}

    def test_same_question_text_is_looked_up_once_and_misses_are_skipped(self):
        calls = []
        def lookup(text, course):
            calls.append((text, course))
            if "quantum" in text:
                raise WebLookupUnavailable("no relevant article")
            return {"id": "web:x", "source": "Wikipedia: X", "url": "https://en.wikipedia.org/wiki/X"}
        original = self.result()
        linked, added = add_web_citations(original, self.QUESTIONS, "NetworkSecurity", lookup)
        self.assertEqual(calls, [("What does a firewall do?", "NetworkSecurity"),
                                 ("Explain quantum tunneling", "NetworkSecurity")])
        self.assertEqual(added, 2)
        self.assertEqual([len(i["citations"]) for i in linked["results"]], [2, 2, 1])
        self.assertEqual(original, self.result())  # input is not modified

    def test_network_failure_stops_further_lookups(self):
        calls = []
        def lookup(text, course):
            calls.append(text)
            raise WebLookupFailed("offline")
        linked, added = add_web_citations(self.result(), self.QUESTIONS, "X", lookup)
        self.assertEqual((len(calls), added), (1, 0))
        self.assertEqual(linked, self.result())


if __name__ == "__main__":
    unittest.main()
