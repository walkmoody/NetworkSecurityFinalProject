"""Public lookup privacy checks; offline, no actual network requests."""
import unittest
from unittest.mock import patch
from tutorAgent.web_lookup import lookup_public_sources, WebLookupUnavailable

class WebLookupTests(unittest.TestCase):
    def test_only_fixed_public_topic_transmitted(self):
        seen = []
        def fake_fetch(request):
            seen.append(request.full_url)
            return {"query": {"pages": {"123": {"title": "Advanced Encryption Standard",
                                                 "extract": "AES is a block cipher."}}}}
        with patch("tutorAgent.web_lookup._fetch", side_effect=fake_fetch):
            refs = lookup_public_sources("Explain AES. PRIVATE_COURSE_SECRET_8729", "NetworkSecurity")
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["source_type"], "web")
        self.assertNotIn("PRIVATE_COURSE_SECRET_8729", seen[0])
        self.assertIn("Advanced+Encryption+Standard", seen[0])

    def test_question_without_keywords_never_contacts_network(self):
        with patch("tutorAgent.web_lookup._fetch") as fetch:
            with self.assertRaises(WebLookupUnavailable):
                lookup_public_sources("What is the difference between them?")
            fetch.assert_not_called()

    def test_search_sends_only_question_keywords(self):
        seen = []
        def fake_fetch(request):
            seen.append(request.full_url)
            return {"query": {"pages": {"1": {"title": "Cryptographic nonce",
                                               "extract": "A nonce is an arbitrary number used once."}}}}
        with patch("tutorAgent.web_lookup._fetch", side_effect=fake_fetch), \
             patch("tutorAgent.web_lookup._best_match", side_effect=lambda q, pages, subject="": pages[0]):
            refs = lookup_public_sources("What is a nonce, and why do we use one?")
        self.assertEqual(refs[0]["source"], "Wikipedia: Cryptographic nonce")
        self.assertIn("gsrsearch=nonce+one", seen[0])
        self.assertNotIn("what", seen[0].lower().split("gsrsearch=")[1])

    def test_irrelevant_search_hit_is_discarded(self):
        with patch("tutorAgent.web_lookup._fetch", return_value={"query": {"pages": {
                "1": {"title": "Capital (French magazine)", "extract": "A French magazine."}}}}), \
             patch("tutorAgent.web_lookup._best_match", return_value=None):
            with self.assertRaisesRegex(WebLookupUnavailable, "relevant"):
                lookup_public_sources("What is the capital of France?")

    def test_course_topics_map_to_fixed_articles(self):
        cases = {
            "What is the difference between a block cipher and a stream cipher?": "Block+cipher",
            "Explain the Feistel cipher structure.": "Feistel+cipher",
            "Is Triple DES safer than DES?": "Triple+DES",
            "What does confidentiality mean?": "Information+security",
        }
        for question, title in cases.items():
            seen = []
            def fake_fetch(request):
                seen.append(request.full_url)
                return {"query": {"pages": {"1": {"title": title, "extract": "text"}}}}
            with patch("tutorAgent.web_lookup._fetch", side_effect=fake_fetch):
                lookup_public_sources(question, "NetworkSecurity")
            self.assertIn("titles=" + title, seen[0], question)

    def test_mac_address_is_not_a_crypto_topic(self):
        seen = []
        def fake_fetch(request):
            seen.append(request.full_url)
            return {"query": {"pages": {"1": {"title": "MAC address", "extract": "A hardware address."}}}}
        with patch("tutorAgent.web_lookup._fetch", side_effect=fake_fetch), \
             patch("tutorAgent.web_lookup._best_match", side_effect=lambda q, pages, subject="": pages[0]):
            lookup_public_sources("What is a MAC address?", "NetworkSecurity")
        self.assertNotIn("Message+authentication+code", seen[0])
        self.assertIn("gsrsearch=mac+address", seen[0])

    def test_provider_error_reports_failure(self):
        with patch("tutorAgent.web_lookup._fetch", side_effect=OSError("offline")):
            with self.assertRaisesRegex(WebLookupUnavailable, "failed"):
                lookup_public_sources("Explain AES")


class CourseProfileLookupTests(unittest.TestCase):
    """Any course folder works without code changes; profiles only refine the lookup."""

    def capture(self, question, course_id, best_match=None):
        seen = []
        def fake_fetch(request):
            seen.append(request.full_url)
            return {"query": {"pages": {"1": {"title": "Some article", "extract": "text"}}}}
        with patch("tutorAgent.web_lookup._fetch", side_effect=fake_fetch), \
             patch("tutorAgent.web_lookup._best_match", side_effect=best_match or (lambda q, p, s="": p[0])):
            lookup_public_sources(question, course_id)
        return seen

    def test_course_without_a_profile_uses_keyword_search(self):
        seen = self.capture("Explain AES key schedules", "OperatingSystems")
        self.assertIn("gsrsearch=aes+key+schedules", seen[0])
        self.assertNotIn("titles=", seen[0])

    def test_course_id_and_subject_are_never_sent(self):
        subjects = []
        seen = self.capture("Explain AES", "NetworkSecurity")
        seen += self.capture("What is a page table?", "OperatingSystems",
                             best_match=lambda q, pages, subject="": subjects.append(subject) or pages[0])
        for url in seen:
            for private in ("NetworkSecurity", "OperatingSystems", "operating+systems", "network+security"):
                self.assertNotIn(private.lower(), url.lower())
        self.assertEqual(subjects, ["operating systems"])  # used locally to rank search hits

    def test_profile_subject_is_used_for_relevance(self):
        subjects = []
        self.capture("What is a nonce?", "NetworkSecurity",
                     best_match=lambda q, pages, subject="": subjects.append(subject) or pages[0])
        self.assertEqual(subjects, ["network security and cryptography"])

    def test_disambiguation_pages_are_skipped(self):
        from tutorAgent.web_lookup import _query
        pages = {"query": {"pages": {
            "1": {"title": "RSA", "extract": "RSA may refer to:", "pageprops": {"disambiguation": ""}},
            "2": {"title": "RSA cryptosystem", "extract": "A public-key cryptosystem."}}}}
        with patch("tutorAgent.web_lookup._fetch", return_value=pages):
            self.assertEqual([p["title"] for p in _query({}, allow_empty=True)], ["RSA cryptosystem"])

    def test_search_reports_the_keywords_it_sent(self):
        from tutorAgent.web_lookup import lookup_reference
        with patch("tutorAgent.web_lookup._fetch", return_value={"query": {"pages": {"1": {
                "title": "Reinforcement learning", "extract": "An area of machine learning."}}}}), \
             patch("tutorAgent.web_lookup._best_match", lambda q, pages, subject="": pages[0]):
            ref = lookup_reference("Can you explain reinforcement learning to me?", "IntelligentSystems")
        self.assertEqual(ref["search_query"], "reinforcement learning")

    def test_reference_lookup_makes_one_request_and_returns_a_link(self):
        from tutorAgent.web_lookup import lookup_reference
        with patch("tutorAgent.web_lookup._fetch", return_value={"query": {"pages": {"1": {
                "title": "Triple DES", "extract": "A block cipher."}}}}) as fetch:
            ref = lookup_reference("Is Triple DES still considered secure?", "NetworkSecurity")
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(ref, {"id": "web:wikipedia:Triple_DES", "source": "Wikipedia: Triple DES",
                               "source_type": "web", "url": "https://en.wikipedia.org/wiki/Triple_DES",
                               "search_query": "Triple DES"})  # the curated title sent


    def test_irrelevant_long_search_retries_with_or_then_two_keywords(self):
        seen = []
        def fake_fetch(request):
            seen.append(request.full_url)
            return {"query": {"pages": {"1": {"title": f"Hit {len(seen)}", "extract": "text"}}}}
        relevant = lambda q, pages, subject="": pages[0] if pages[0]["title"] == "Hit 3" else None
        with patch("tutorAgent.web_lookup._fetch", side_effect=fake_fetch), \
             patch("tutorAgent.web_lookup._best_match", side_effect=relevant):
            ref = lookup_public_sources("How does a stateful firewall handle return traffic?", "OperatingSystems")
        searches = [u.split("gsrsearch=")[1].split("&")[0] for u in seen if "gsrsearch=" in u]
        self.assertEqual(searches, ["stateful+firewall+handle+return+traffic",
                                    "stateful+OR+firewall+OR+handle+OR+return+OR+traffic",
                                    "stateful+firewall"])
        self.assertEqual(ref[0]["source"], "Wikipedia: Hit 3")
        self.assertEqual(ref[0]["search_query"], "stateful firewall")

    def test_no_relevant_hit_after_fallback_gives_no_link(self):
        with patch("tutorAgent.web_lookup._fetch", return_value={"query": {"pages": {
                "1": {"title": "X", "extract": "text"}}}}) as fetch, \
             patch("tutorAgent.web_lookup._best_match", return_value=None):
            with self.assertRaisesRegex(WebLookupUnavailable, "relevant"):
                lookup_public_sources("How does a stateful firewall handle return traffic?")
        self.assertEqual(fetch.call_count, 3)  # all keywords, OR, first two; nothing else

    def test_course_ids_and_file_names_in_a_question_are_not_sent(self):
        from tutorAgent.web_lookup import search_terms
        cases = {
            ("Which statement about NetworkSecurity/Lecture 1_slides.pdf (sample section 1) is supported?",
             "NetworkSecurity"): "",
            ("In CS5342, what do the notes.txt and week3_notes say about Kerberos tickets?", "CS5342"): "kerberos tickets",
            ("According to Lecture 9 slides, how does IPsec ESP protect payloads?", "NetworkSecurity"): "ipsec esp protect payloads",
            ("How does WPA2 differ from 802.11 WEP?", "NetworkSecurity"): "wpa2 differ 802.11 wep",
        }
        for (question, course), expected in cases.items():
            self.assertEqual(search_terms(question, course), expected, question)

    def test_question_left_with_no_keywords_sends_nothing(self):
        with patch("tutorAgent.web_lookup._fetch") as fetch:
            with self.assertRaises(WebLookupUnavailable):
                lookup_public_sources("Which statement about NetworkSecurity/Lecture 1_slides.pdf is supported?",
                                      "NetworkSecurity")
        fetch.assert_not_called()

class CourseProfileTests(unittest.TestCase):
    def setUp(self):
        from tutorAgent import course_profile
        self.module = course_profile
        course_profile.get_profile.cache_clear()
        self.addCleanup(course_profile.get_profile.cache_clear)

    def test_subject_from_folder_name(self):
        f = self.module.subject_from_course_id
        self.assertEqual(f("NetworkSecurity"), "network security")
        self.assertEqual(f("operating_systems"), "operating systems")
        self.assertEqual(f("CS5342"), "CS5342")
        self.assertEqual(f("Intro-To-AI"), "intro to AI")

    def test_shipped_network_security_profile_loads(self):
        profile = self.module.get_profile("NetworkSecurity")
        self.assertTrue(profile.from_file)
        self.assertEqual(profile.curated_article("Is Triple DES safer than DES?"), "Triple DES")
        self.assertEqual(len(profile.suggestions), 3)

    def test_unsafe_course_ids_never_touch_the_filesystem(self):
        for course_id in ("../backend/auth", "..", "/etc/passwd", "a/b", "", None, "x" * 200):
            with self.subTest(course_id=course_id):
                profile = self.module.get_profile(course_id)
                self.assertFalse(profile.from_file)
                self.assertEqual(profile.topics, ())

    def test_invalid_profile_falls_back_to_defaults(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.module, "PROFILE_DIR", Path(tmp)):
            for name, content in (("BadJson", "{not json"), ("BadRegex", '{"topics": [{"pattern": "(", "article": "X"}]}'),
                                  ("BadShape", '["subject"]')):
                (Path(tmp) / f"{name}.json").write_text(content)
                profile = self.module.get_profile(name)
                self.assertFalse(profile.from_file, name)
                self.assertEqual(profile.suggestions, self.module.DEFAULT_SUGGESTIONS)


if __name__ == "__main__":
    unittest.main()
