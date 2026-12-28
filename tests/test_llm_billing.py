"""Offline regression checks for the advisory client. No live API or database."""

import json
import unittest
from unittest.mock import patch

import httpx

from app.llm import LLMAdvisor, settings


class BillingDiagnostics(unittest.TestCase):
    def setUp(self):
        config = patch.multiple(
            settings,
            llm_api_key="test-credential",
            llm_model="test-model",
            llm_provider="openai",
            llm_base_url="https://api.openai.com/v1",
            anthropic_api_key="",
            gemini_api_key="",
            llm_council_enabled=True,
            llm_council_max_members=3,
            llm_council_min_members=2,
        )
        config.start()
        self.addCleanup(config.stop)
        self.router = LLMAdvisor()
        client = patch("app.llm.httpx.Client.post")
        self.post = client.start()
        self.addCleanup(client.stop)

    def simulate(self, status, data):
        self.post.return_value = httpx.Response(
            status,
            request=httpx.Request("POST", "https://example.invalid/?secret=test-credential"),
            content=data if isinstance(data, bytes) else json.dumps(data).encode(),
        )

    def test_explicit_limit_codes_and_rate_limit_are_distinct(self):
        for code in (
            "credit_balance_exhausted",
            "organization_usage_limit_exceeded",
            "project_spend_limit_exceeded",
            "api_key_spend_limit_exceeded",
            "organization_spend_limit_exceeded",
            "rate_limit_exceeded",
            "insufficient_quota",
        ):
            with self.subTest(code=code):
                self.simulate(429, {"error": {"code": code, "type": "insufficient_quota", "message": "PRIVATE"}})
                for result in (self.router.review({}), self.router.analyze_request("demo", {}, {})):
                    self.assertEqual(result["status"], "unavailable")
                    self.assertEqual(result["error_code"], code)
                    self.assertNotIn("PRIVATE", json.dumps(result))
                    self.assertNotIn("test-credential", json.dumps(result))

    def test_missing_code_is_not_a_balance_diagnosis(self):
        for data in (
            b"<html>429</html>",
            b"\xff",
            [],
            {"error": "PRIVATE"},
            {"error": {"code": ["bad"]}},
            {"error": {"code": "PRIVATE"}},
        ):
            with self.subTest(data=data):
                self.simulate(429, data)
                result = self.router.review({})
                self.assertEqual(result["error_code"], "http_429")
                self.assertNotIn("PRIVATE", json.dumps(result))

    def test_type_only_is_ambiguous(self):
        self.simulate(429, {"error": {"type": "insufficient_quota"}})
        self.assertEqual(self.router.review({})["error_code"], "insufficient_quota")

    def test_council_preserves_diagnostics_without_granting_quorum(self):
        self.simulate(429, {"error": {"code": "credit_balance_exhausted"}})
        result = self.router.council_analyze_request("test", {"kind": "task"}, {})
        self.assertEqual(result["members"][0]["error_code"], "credit_balance_exhausted")
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(result["quorum_reached"])
        self.assertEqual(result["execution_brief"]["council_mode"], "deterministic_fallback")
        self.post.assert_called_once()

    def test_http_and_connection_errors(self):
        for status in (401, 403, 404, 500, 503):
            with self.subTest(status=status):
                self.simulate(status, {})
                self.assertEqual(self.router.review({})["error_code"], f"http_{status}")
        self.post.side_effect = httpx.ReadTimeout("PRIVATE")
        self.assertEqual(self.router.review({})["error_code"], "timeout")
        self.post.side_effect = httpx.ConnectError("PRIVATE")
        result = self.router.review({})
        self.assertEqual(result["error_code"], "transport_error")
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_missing_credentials_do_not_send_requests(self):
        with patch.object(settings, "llm_api_key", ""):
            result = self.router.review({})
            self.assertEqual(result["status"], "credentials_required")
            self.assertNotIn("error_code", result)
            self.post.assert_not_called()

    def test_success_unchanged(self):
        self.simulate(200, {"output_text": json.dumps({"summary": "ok", "recommendations": []})})
        result = self.router.review({})
        self.assertEqual(result["status"], "succeeded")
        self.assertNotIn("error_code", result)

    def test_working_fallback_retains_first_failure(self):
        self.simulate(429, {"error": {"code": "project_spend_limit_exceeded"}})
        fallback = {"status": "succeeded", "provider": "google_gemini", "capability_score": 0.6}
        with (
            patch.object(settings, "llm_provider", "auto"),
            patch.object(settings, "gemini_api_key", "test"),
            patch.object(self.router.gemini, "analyze_request", return_value=fallback),
        ):
            result = self.router.analyze_request("test", {}, {})
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["attempted_providers"], ["openai_responses", "google_gemini"])
            self.assertEqual(result["provider_failures"], {"openai_responses": "project_spend_limit_exceeded"})
            self.assertNotIn("error_code", result)

    def test_bad_success_body_and_oversized_failure_are_safe(self):
        self.simulate(200, [])
        self.assertEqual(self.router.review({})["error_code"], "invalid_response_or_configuration")
        self.simulate(429, {"error": {"code": "credit_balance_exhausted", "message": "a" * 70000}})
        self.assertEqual(self.router.review({})["error_code"], "http_429")
        self.simulate(503, {"error": {"code": "credit_balance_exhausted"}})
        self.assertEqual(self.router.review({})["error_code"], "http_503")

    def test_disabled_council_keeps_diagnostics_on_success(self):
        self.simulate(429, {"error": {"code": "api_key_spend_limit_exceeded"}})
        fallback = {"status": "succeeded", "provider": "google_gemini", "capability_score": 0.6}
        with (
            patch.multiple(settings, llm_council_enabled=False, llm_provider="auto", gemini_api_key="test"),
            patch.object(self.router.gemini, "analyze_request", return_value=fallback),
        ):
            result = self.router.council_analyze_request("demo", {}, {})
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["provider_failures"], {"openai_responses": "api_key_spend_limit_exceeded"})
        self.assertNotIn("error_code", result["members"][0])
        self.assertFalse(result["council_enabled"])


if __name__ == "__main__":
    unittest.main()
