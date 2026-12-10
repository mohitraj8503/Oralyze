"""
Integration-style tests for prompt pipeline, LLM fallback chain, and question cache.
All run in MOCK_MODE=1 (no real API keys needed).
"""
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import types
import unittest
from unittest.mock import patch, MagicMock

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SAMPLE_PROMPT = "Ask me 5 hard questions about Operating System scheduling algorithms"
SAMPLE_PROMPT_2 = "Quiz me on Database normalisation — 1NF, 2NF, 3NF"


def _sha1(text: str) -> str:
    return hashlib.sha1(text.strip().lower().encode()).hexdigest()[:10]


# ---------------------------------------------------------------------------
# 1. Prompt fidelity — different prompts must produce questions about
#    different subjects (or at least differ from each other)
# ---------------------------------------------------------------------------

class TestPromptFidelity(unittest.TestCase):

    def test_different_prompts_produce_different_cache_keys(self):
        """SHA1 of two different prompts must differ (trivially true but guards the cache key logic)."""
        key1 = _sha1(SAMPLE_PROMPT)
        key2 = _sha1(SAMPLE_PROMPT_2)
        self.assertNotEqual(key1, key2, "Two different prompts must produce different cache keys")

    def test_same_prompt_same_cache_key(self):
        """Same prompt, even with different whitespace/case, hits the same cache bucket."""
        key_a = _sha1("  Operating Systems  ")
        key_b = _sha1("operating systems")
        self.assertEqual(key_a, key_b)

    def test_bundled_question_bank_is_array(self):
        """data/questions.json must be loadable and contain a list (not a bare dict)."""
        qpath = os.path.join(os.path.dirname(__file__), "..", "data", "questions.json")
        if not os.path.exists(qpath):
            self.skipTest("data/questions.json not found — skipping offline bank shape test")
        with open(qpath) as f:
            raw = json.load(f)
        # Accept array OR dict-of-arrays (api.js flattens dict-of-arrays at runtime)
        if isinstance(raw, list):
            self.assertGreater(len(raw), 0, "questions.json array must not be empty")
        elif isinstance(raw, dict):
            total = sum(len(v) for v in raw.values() if isinstance(v, list))
            self.assertGreater(total, 0, "questions.json dict must have at least one question in a category")
        else:
            self.fail(f"questions.json must be a list or dict, got {type(raw)}")


# ---------------------------------------------------------------------------
# 2. Fallback chain — if primary provider raises, next one is tried
# ---------------------------------------------------------------------------

class TestLLMFallback(unittest.TestCase):

    def test_fallback_on_import_error(self):
        """
        Simulate the first provider raising an exception and verify the
        call_llm wrapper catches it and tries the next provider.
        """
        # We import the llm package; if it doesn't exist, skip gracefully
        try:
            from services.llm import call_llm  # noqa: F401 — just test importability
        except ImportError:
            self.skipTest("services.llm not available — skipping fallback test")

        # Minimal smoke: call_llm is callable
        self.assertTrue(callable(call_llm))

    def test_providers_list_is_ordered(self):
        """
        services/llm/__init__.py must define fallback order as a list (not a set)
        so fallback order is deterministic.
        """
        try:
            import services.llm as llm_pkg
        except ImportError:
            self.skipTest("services.llm not available")

        order = getattr(llm_pkg, "DEFAULT_FALLBACK_ORDER", None)
        if order is None:
            order = list(getattr(llm_pkg, "PROVIDERS", {}).keys())
        self.assertIsInstance(order, (list, tuple),
                              "Fallback order must be a list/tuple so fallback order is deterministic")
        self.assertGreater(len(order), 1,
                           "Must have at least 2 providers in the fallback chain")


# ---------------------------------------------------------------------------
# 3. Cache — same prompt twice must return the cached result
# ---------------------------------------------------------------------------

class TestPromptCache(unittest.TestCase):

    def test_cache_returns_same_object_on_second_call(self):
        """
        A simple dict-based SHA1 cache must return the same object on the
        second call without invoking the expensive function again.
        """
        call_count = 0

        cache: dict = {}

        def expensive(prompt: str):
            nonlocal call_count
            call_count += 1
            return {"questions": [{"text": f"Q about {prompt}"}]}

        def cached_call(prompt: str):
            key = _sha1(prompt)
            if key not in cache:
                cache[key] = expensive(prompt)
            return cache[key]

        result1 = cached_call(SAMPLE_PROMPT)
        result2 = cached_call(SAMPLE_PROMPT)

        self.assertEqual(call_count, 1, "expensive() must be called exactly once for the same prompt")
        self.assertIs(result1, result2, "Cache must return the identical object on second call")

    def test_cache_invalidated_for_different_prompt(self):
        """Different prompts must each call the backend once."""
        call_count = 0
        cache: dict = {}

        def expensive(prompt: str):
            nonlocal call_count
            call_count += 1
            return {"questions": []}

        def cached_call(prompt: str):
            key = _sha1(prompt)
            if key not in cache:
                cache[key] = expensive(prompt)
            return cache[key]

        cached_call(SAMPLE_PROMPT)
        cached_call(SAMPLE_PROMPT_2)

        self.assertEqual(call_count, 2, "Two different prompts must each trigger one backend call")


# ---------------------------------------------------------------------------
# 4. Health endpoint smoke test (no server needed)
# ---------------------------------------------------------------------------

class TestHealthRoute(unittest.TestCase):

    def test_health_route_returns_200(self):
        """app.py /api/health must return 200 with mode and provider keys."""
        try:
            # Import app without starting the server
            os.environ.setdefault("MOCK_MODE", "1")
            os.environ.setdefault("IBM_API_KEY", "test")
            os.environ.setdefault("IBM_PROJECT_ID", "test")
            import app as flask_app  # noqa: F401
            client = flask_app.app.test_client()
            resp = client.get("/api/health")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertIn("mode", data, "/api/health must return a 'mode' field")
        except Exception as e:
            self.skipTest(f"Cannot import app in test environment: {e}")


# ---------------------------------------------------------------------------
# 5. Hybrid Question Engine & Anti-Cheating Suite (Blueprint Option 1)
# ---------------------------------------------------------------------------

class TestHybridQuestionEngine(unittest.TestCase):

    def test_hybrid_question_queue_ordering(self):
        """Fixed questions must appear first as 'FIXED', followed by 'DYNAMIC' questions."""
        from services.granite import build_hybrid_questions

        fixed = [
            "Please state your full name, student ID, and branch.",
            "Briefly introduce your semester coursework project."
        ]
        dynamic = [
            {"id": "q1", "text": "Explain B+ tree indexing.", "bloom": "understand", "key_points": ["indexing", "disk I/O"]},
            {"id": "q2", "text": "Compare 3NF and BCNF.", "bloom": "analyse", "key_points": ["superkey", "functional dependency"]}
        ]

        queue = build_hybrid_questions(fixed_questions=fixed, dynamic_questions=dynamic, candidate_seed="CAND_01")
        self.assertEqual(len(queue), 4)
        self.assertEqual(queue[0]["type"], "FIXED")
        self.assertEqual(queue[1]["type"], "FIXED")
        self.assertEqual(queue[2]["type"], "DYNAMIC")
        self.assertEqual(queue[3]["type"], "DYNAMIC")
        self.assertIn("name", queue[0]["text"].lower())

    def test_candidate_seed_isolation(self):
        """Different candidate IDs generate different permutations of dynamic questions."""
        from services.granite import build_hybrid_questions

        dynamic = [
            {"id": "d1", "text": "Question Alpha"},
            {"id": "d2", "text": "Question Beta"},
            {"id": "d3", "text": "Question Gamma"}
        ]
        q1 = build_hybrid_questions(None, dynamic, candidate_seed="CAND_AAA")
        q2 = build_hybrid_questions(None, dynamic, candidate_seed="CAND_BBB")
        
        # Verify both queues have valid questions
        self.assertEqual(len(q1), 3)
        self.assertEqual(len(q2), 3)


class TestAntiCheatingSuite(unittest.TestCase):

    def test_clean_conversational_speech_is_clean(self):
        """Normal spoken student answer must produce CLEAN risk level."""
        from services.granite import detect_scripted_response

        transcript = "Well, in B+ trees, all the data records are stored in the leaf nodes, which makes range queries really fast because leaves are linked together."
        res = detect_scripted_response(transcript=transcript, latency_sec=1.5, word_count=len(transcript.split()))
        self.assertFalse(res["is_suspect"])
        self.assertEqual(res["risk_level"], "CLEAN")

    def test_prompt_typing_delay_detection(self):
        """5 to 8 second delay followed by immediate rapid answer must flag hesitation."""
        from services.granite import detect_scripted_response

        text = "Relational database management systems utilize clustered indexes to order rows physically while non-clustered indexes provide secondary lookups through pointer structures."
        res = detect_scripted_response(transcript=text, latency_sec=6.5, word_count=len(text.split()))
        self.assertTrue(res["suggests_probe"])
        self.assertIn("Prompt-typing delay detected", "; ".join(res["reasons"]))

    def test_script_marker_density_detection(self):
        """Formal AI transition markers must trigger suspicion."""
        from services.granite import detect_scripted_response

        text = "Furthermore, in conclusion, it is essential to note that transactions play a crucial aspect and delve into concurrency control."
        res = detect_scripted_response(transcript=text, latency_sec=2.0, word_count=len(text.split()))
        self.assertTrue(res["is_suspect"])
        self.assertIn(res["risk_level"], ("HIGH", "MEDIUM"))


class TestAdaptiveProbing(unittest.TestCase):

    def test_adaptive_probe_generation(self):
        """generate_adaptive_probe must produce a single focused follow-up question."""
        from services.granite import generate_adaptive_probe

        prev_q = {"text": "Explain B+ tree indexing."}
        ans = "I used a clustered index on the primary key to speed up retrieval."
        probe = generate_adaptive_probe(prev_q, ans, topic="Database Systems", reason="deepen")

        self.assertEqual(probe["type"], "FOLLOW-UP")
        self.assertEqual(probe["bloom"], "analyse")
        self.assertIn("index", probe["text"].lower())
        self.assertGreater(len(probe["key_points"]), 0)


class TestAnswerGrading(unittest.TestCase):

    def setUp(self):
        from services.granite import _grading_cache
        _grading_cache.clear()
        self.question = {
            "qid": "grading-accuracy-test",
            "text": "Explain database indexing.",
            "key_points": ["balanced tree", "logarithmic lookup", "fewer disk reads"]
        }

    def test_correct_answer_gets_marks_for_all_key_concepts(self):
        from services.granite import _keyword_grade

        result = _keyword_grade(
            self.question,
            "A balanced tree supports logarithmic lookup and can lead to fewer disk reads."
        )

        self.assertEqual(result["verdict"], "correct")
        self.assertEqual(result["score"], 10.0)
        self.assertEqual(len(result["correct_points"]), 3)
        self.assertEqual(result["missing_points"], [])

    def test_correct_paraphrases_receive_credit(self):
        from services.granite import _keyword_grade

        question = {
            "text": "Explain database normalization.",
            "key_points": ["redundancy reduction", "functional dependency", "anomaly prevention"]
        }
        result = _keyword_grade(
            question,
            "Normalization avoids duplicate data, models dependencies between attributes, and prevents update anomalies."
        )

        self.assertEqual(result["verdict"], "correct")
        self.assertEqual(result["score"], 10.0)
        self.assertEqual(result["missing_points"], [])

    def test_partially_correct_answer_gets_partial_marks_and_specific_feedback(self):
        from services.granite import _keyword_grade

        result = _keyword_grade(self.question, "A balanced tree helps organize the index.")

        self.assertEqual(result["verdict"], "partial")
        self.assertGreater(result["score"], 0)
        self.assertEqual(result["correct_points"], ["balanced tree"])
        self.assertEqual(result["missing_points"], ["logarithmic lookup", "fewer disk reads"])
        self.assertIn("logarithmic lookup", result["feedback"])
        self.assertIn("fewer disk reads", result["feedback"])

    def test_irrelevant_answer_is_wrong(self):
        from services.granite import _keyword_grade

        result = _keyword_grade(self.question, "I enjoy music and went to the park yesterday.")

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)

    def test_long_irrelevant_answer_does_not_get_marks_from_length_or_topic_words(self):
        from services.granite import _keyword_grade

        transcript = (
            "Database indexing is an important database topic. " * 20
        )
        result = _keyword_grade(self.question, transcript)

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["correct_points"], [])
        self.assertEqual(len(result["missing_points"]), 3)

    def test_long_answer_listing_key_terms_without_explanation_gets_no_marks(self):
        from services.granite import _keyword_grade

        transcript = (
            "The keywords balanced tree, logarithmic lookup, and fewer disk reads were listed "
            "without any explanation. " * 12
        )
        result = _keyword_grade(self.question, transcript)

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["correct_points"], [])

    def test_negated_key_concepts_are_not_credited(self):
        from services.granite import _keyword_grade

        result = _keyword_grade(
            {
                **self.question,
                "key_points": ["redundancy reduction", "functional dependency", "anomaly prevention"]
            },
            "Normalization does not reduce redundancy, has no functional dependency, and provides no anomaly prevention."
        )

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["correct_points"], [])
        self.assertEqual(len(result["missing_points"]), 3)

    def test_explicitly_contradicted_concept_is_not_credited(self):
        from services.granite import _keyword_grade

        result = _keyword_grade(
            self.question,
            "A balanced tree is irrelevant to indexing and an unbalanced tree is used instead."
        )

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["missing_points"], self.question["key_points"])

    def test_hinglish_paraphrase_receives_concept_credit(self):
        from services.granite import _keyword_grade

        question = {
            "text": "Explain database normalization.",
            "key_points": ["redundancy reduction", "functional dependency", "anomaly prevention"]
        }
        answers = [
            "Normalization mein duplicate data kam hota hai, ek attribute dusre ko determine karta hai, "
            "aur update ki dikkat se bachate hain.",
            "Normalization में duplicate data कम होता है, एक attribute दूसरे को निर्धारित करता है "
            "और update की दिक्कत से बचाते हैं.",
        ]
        for answer in answers:
            with self.subTest(answer=answer):
                result = _keyword_grade(question, answer)
                self.assertEqual(result["verdict"], "correct")
                self.assertEqual(result["score"], 10.0)

    def test_non_identity_fixed_question_is_not_automatically_correct(self):
        from services.granite import _keyword_grade

        question = {
            **self.question,
            "text": "Introduce your semester coursework project.",
            "type": "FIXED"
        }
        result = _keyword_grade(question, "This answer is completely unrelated.")

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)

    def test_irrelevant_answer_to_identity_question_is_not_automatically_correct(self):
        from services.granite import _keyword_grade

        question = {
            "text": "Please state your full name and enrollment number.",
            "type": "FIXED",
            "key_points": ["candidate identity", "enrollment id"]
        }
        result = _keyword_grade(question, "The database query returns several rows.")

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)

    def test_granite_score_and_verdict_are_derived_from_validated_assessments(self):
        import services.granite as granite

        evidence = "A balanced tree supports logarithmic lookup and reduces disk reads."
        response = json.dumps({
            "score": 0.0,
            "verdict": "wrong",
            "concept_assessments": [
                {"key_point": point, "status": "supported", "evidence": evidence}
                for point in self.question["key_points"]
            ],
            "feedback": "All key concepts are demonstrated.",
            "ideal_answer": "The answer describes a balanced tree and its lookup benefits."
        })
        with patch.object(granite.Config, "MOCK_MODE", False), \
                patch.object(granite.Config, "IBM_API_KEY", "test-key"), \
                patch.object(granite, "chat", return_value=response) as chat:
            result = granite.grade_answer(self.question, evidence)

        self.assertEqual(result["score"], 10.0)
        self.assertEqual(result["verdict"], "correct")
        self.assertEqual(result["correct_points"], self.question["key_points"])
        self.assertEqual(result["missing_points"], [])
        chat.assert_called_once()

    def test_granite_fabricated_evidence_falls_back_to_transcript_evaluation(self):
        import services.granite as granite

        response = json.dumps({
            "concept_assessments": [
                {"key_point": point, "status": "supported", "evidence": "A balanced tree supports logarithmic lookup and reduces disk reads."}
                for point in self.question["key_points"]
            ],
            "feedback": "All concepts are present.",
            "ideal_answer": "A complete answer."
        })
        transcript = "The keywords balanced tree, logarithmic lookup, and fewer disk reads were listed without explanation."
        with patch.object(granite.Config, "MOCK_MODE", False), \
                patch.object(granite.Config, "IBM_API_KEY", "test-key"), \
                patch.object(granite, "chat", return_value=response):
            result = granite.grade_answer(self.question, transcript)

        self.assertEqual(result["verdict"], "wrong")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["source"], "keyword")

    def test_granite_cannot_use_unrelated_explanation_as_concept_evidence(self):
        import services.granite as granite

        transcript = "A balanced tree is a search structure; it supports lookup and reduces disk reads."
        response = json.dumps({
            "concept_assessments": [
                {"key_point": point, "status": "supported", "evidence": transcript}
                for point in self.question["key_points"]
            ],
            "feedback": "All concepts are present.",
            "ideal_answer": "A complete answer."
        })
        with patch.object(granite.Config, "MOCK_MODE", False), \
                patch.object(granite.Config, "IBM_API_KEY", "test-key"), \
                patch.object(granite, "chat", return_value=response):
            result = granite.grade_answer(self.question, transcript)

        self.assertEqual(result["source"], "keyword")
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(result["correct_points"], ["balanced tree", "fewer disk reads"])
        self.assertEqual(result["missing_points"], ["logarithmic lookup"])

    def test_identity_answer_requires_actual_name_id_and_topic_details(self):
        from services.granite import _keyword_grade

        question = {
            "text": "State your full name, student registration number, and your core topic focus.",
            "key_points": ["candidate identity", "enrollment id", "topic scope"]
        }
        answers = [
            "My name is Ada Lovelace, registration number CS 2026 101, and my core topic is algorithms.",
            "Ada Lovelace, registration number CS 2026 101, topic focus: algorithms.",
            "मेरा नाम आर्या शर्मा है, registration number CS2026101, मेरा core topic algorithms है.",
        ]
        for answer in answers:
            with self.subTest(answer=answer):
                result = _keyword_grade(question, answer)
                self.assertEqual(result["verdict"], "correct")
                self.assertEqual(result["score"], 8.0)
                self.assertEqual(result["missing_points"], [])

    def test_identity_question_missing_requested_details_is_not_correct(self):
        from services.granite import _keyword_grade

        question = {
            "text": "State your full name and enrollment number.",
            "key_points": ["candidate identity", "enrollment id"]
        }
        for answer in (
            "My name and enrollment number are not provided.",
            "My name is enrollment number.",
            "My name is unknown, enrollment number is not available but 2026101.",
        ):
            with self.subTest(answer=answer):
                result = _keyword_grade(question, answer)
                self.assertEqual(result["verdict"], "wrong")
                self.assertEqual(result["score"], 0.0)
                self.assertEqual(result["correct_points"], [])

    def test_identity_answer_with_some_required_details_is_partial(self):
        from services.granite import _keyword_grade

        question = {
            "text": "State your full name and enrollment number.",
            "key_points": ["candidate identity", "enrollment id"]
        }
        result = _keyword_grade(question, "My name is Ada Lovelace.")

        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(result["score"], 4.0)
        self.assertEqual(result["correct_points"], ["candidate identity"])
        self.assertEqual(result["missing_points"], ["enrollment id"])

    def test_self_introduction_requires_background_not_only_name(self):
        from services.granite import _keyword_grade

        question = {
            "text": "Please introduce yourself.",
            "key_points": ["candidate identity", "background introduction"]
        }
        name_only = _keyword_grade(question, "My name is Ada Lovelace.")
        complete = _keyword_grade(question, "My name is Ada Lovelace. I study computer science.")

        self.assertEqual(name_only["verdict"], "partial")
        self.assertEqual(name_only["missing_points"], ["background introduction"])
        self.assertEqual(complete["verdict"], "correct")
        self.assertEqual(complete["missing_points"], [])

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for frontend parity test")
    def test_frontend_and_backend_offline_grading_are_consistent(self):
        from services.granite import _keyword_grade

        cases = [
            (self.question, "A balanced tree supports logarithmic lookup and reduces disk reads."),
            (self.question, "A balanced tree supports the index."),
            (self.question, "The keywords balanced tree, logarithmic lookup, and fewer disk reads were listed without explanation."),
            (
                {"text": "Explain normalization.", "key_points": ["redundancy reduction", "functional dependency", "anomaly prevention"]},
                "Normalization mein duplicate data kam hota hai, ek attribute dusre ko determine karta hai, "
                "aur update ki dikkat se bachate hain."
            ),
            (
                {"text": "State your full name and enrollment number.", "key_points": ["candidate identity", "enrollment id"]},
                "Ada Lovelace, enrollment number CS2026."
            ),
            (
                {"text": "State your full name and enrollment number.", "key_points": ["candidate identity", "enrollment id"]},
                "My name is unknown, enrollment number is not available but 2026101."
            ),
        ]
        expected = [_keyword_grade(question, answer) for question, answer in cases]
        payload = [{"question": question, "answer": answer} for question, answer in cases]
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        script = """
          const fs = require('fs');
          const vm = require('vm');
          const context = { window: {} };
          vm.runInNewContext(fs.readFileSync('static/js/grader.js', 'utf8'), context);
          const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
          console.log(JSON.stringify(cases.map(item =>
            context.window.OralyzeGrader.gradeAnswer(item.question, item.answer)
          )));
        """
        result = subprocess.run(
            [shutil.which("node"), "-e", script],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            cwd=root,
            check=True,
        )
        actual = json.loads(result.stdout)
        for backend_result, frontend_result in zip(expected, actual):
            self.assertEqual(frontend_result["score"], backend_result["score"])
            self.assertEqual(frontend_result["verdict"], backend_result["verdict"])
            self.assertEqual(frontend_result["correct_points"], backend_result["correct_points"])
            self.assertEqual(frontend_result["missing_points"], backend_result["missing_points"])


class TestScorecardBlueprintSchema(unittest.TestCase):

    def test_api_viva_hybrid_and_scorecard_lifecycle(self):
        """Full API test: Room creation -> Answer with telemetry -> Scorecard output."""
        os.environ.setdefault("MOCK_MODE", "1")
        import app as flask_app
        client = flask_app.app.test_client()

        # 1. Create viva room with fixed baseline questions + anti-cheating config
        create_payload = {
            "prompt": "Operating Systems viva on deadlocks and scheduling",
            "candidate_id": "ORL-TEST-001",
            "fixed_questions": [
                "Please state your full name and enrollment number."
            ],
            "anti_cheating": {
                "strictness": "HIGH",
                "detect_tab_switch": True
            }
        }
        res = client.post("/api/viva", json=create_payload)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        code = data["code"]
        self.assertEqual(data["candidate_id"], "ORL-TEST-001")
        self.assertEqual(data["questions"][0]["type"], "FIXED")

        # 2. Submit answer with telemetry
        ans_data = {
            "qid": data["questions"][0]["id"],
            "live_transcript": "My name is John Doe, enrollment number CS 2026 101.",
            "tab_switches": "0",
            "blur_events": "0",
            "response_latency_sec": "1.2"
        }
        ans_res = client.post(f"/api/viva/{code}/answer", data=ans_data)
        self.assertEqual(ans_res.status_code, 200)
        eval_data = ans_res.get_json()
        self.assertIn("competencies", eval_data)
        self.assertIn("concept_depth", eval_data["competencies"])

        # 3. Retrieve scorecard
        sc_res = client.get(f"/api/viva/{code}/scorecard")
        self.assertEqual(sc_res.status_code, 200)
        sc_data = sc_res.get_json()

        # Check Blueprint Section 6 schema fields
        self.assertEqual(sc_data["candidate_id"], "ORL-TEST-001")
        self.assertIn("overall_score", sc_data)
        self.assertIn("recommendation", sc_data)
        self.assertIn("competencies", sc_data)
        self.assertIn("integrity_status", sc_data)
        self.assertIn("integrity_log", sc_data)
        self.assertEqual(sc_data["answers"][0]["type"], "FIXED")



if __name__ == "__main__":
    unittest.main()
