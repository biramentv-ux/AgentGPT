"""Privacy, clustering, fixture-promotion, and localhost service safety tests."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gate
import emit
import events
import manage


class RegressionHarnessTests(unittest.TestCase):
    def test_curated_cases_are_short_and_synthetic(self):
        suite = gate.load_suite()
        self.assertEqual(len(suite), 2)
        self.assertEqual(sum(len(x["checks"]) for x in suite), 8)
        self.assertEqual({x["language"] for x in suite}, {"rust", "cpp"})

    def test_rejects_source_traversal_and_private_text(self):
        original = gate.load_suite()[0]
        with self.assertRaises(ValueError):
            gate.validate_case({**original, "source": "../../private/id_rsa"})
        with self.assertRaises(ValueError):
            gate.validate_case({**original, "checks": [{**original["checks"][0],
                "stdin": "alice@example.com"}]})
        with self.assertRaises(ValueError):
            gate.validate_case({**original, "checks": [{**original["checks"][0],
                "stdout": "api_key=SECRET"}]})

    def test_bounded_schema_and_no_duplicate_check_ids(self):
        case = gate.load_suite()[0]
        with self.assertRaises(ValueError):
            gate.validate_case({**case, "id": "token@private"})
        with self.assertRaises(ValueError):
            gate.validate_case({**case, "checks": [case["checks"][0]] * 2})

    def test_compiler_subprocess_never_inherits_api_secrets(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "exposed-value",
            "TELEGRAM_SESSION": "private", "TRACELY_INGEST_KEY": "private",
            "PATH": "/bin"}, clear=False):
            env = gate.subprocess_env()
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("TELEGRAM_SESSION", env)
        self.assertNotIn("TRACELY_INGEST_KEY", env)
        self.assertEqual(env["PATH"], "/bin")

    def test_repeated_failures_cluster_deterministically_without_stderr(self):
        a = gate.event("rust-fixture", "rust", "alpha", False, "exit_mismatch")
        b = gate.event("rust-fixture", "rust", "beta", False, "exit_mismatch")
        c = gate.event("cpp-fixture", "cpp", "gamma", False, "compile_error")
        clusters = gate.cluster_failures([a, b, c,
            gate.event("rust-fixture", "rust", "delta", True, "ok")])
        self.assertEqual(sorted(x["occurrences"] for x in clusters), [1, 2])
        self.assertEqual(sum(x["occurrences"] for x in clusters), 3)
        self.assertEqual(a["signature"], b["signature"])
        self.assertNotEqual(a["signature"], c["signature"])

    def test_candidate_creation_from_known_synthetic_failure(self):
        cases = gate.load_suite()
        results = [gate.event("cpp-i64-sum", "cpp", "overflow",
                              False, "stdout_mismatch")]
        candidates = gate.candidates_from_failures(cases, results)
        self.assertEqual([x["id"] for x in candidates], ["cpp-i64-sum-overflow"])
        self.assertEqual(candidates[0]["checks"][0]["stdout"], "")
        self.assertEqual(candidates[0]["checks"][0]["exit"], 3)
        self.assertEqual(gate.candidates_from_failures(cases, [
            gate.event("cpp-i64-sum", "cpp", "positive", True, "ok")]), [])

    def test_json_report_contains_metadata_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            row = gate.event("rust-test", "rust", "negative", False, "exit_mismatch")
            report = gate.write_report([row], path)
            self.assertEqual(report["failed"], 1)
            raw = path.read_text()
            for item in ("stdin", "stdout", "source", "api_key", "prompt", "token"):
                self.assertNotIn(f'"{item}"', raw)

    def test_tracely_emitter_strips_untrusted_extra_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            row = gate.event("rust-test", "rust", "negative", False, "exit_mismatch")
            row.update({"source": "PRIVATE_CODE", "prompt": "MY_SECRET",
                        "api_key": "KEY123456", "stdout": "MY_SECRET"})
            path.write_text(json.dumps({"schema": 1, "results": [row]}))
            clean = emit.sanitize_report(path)
        self.assertEqual(len(clean), 1)
        self.assertNotIn("source", clean[0])
        self.assertNotIn("prompt", clean[0])
        self.assertNotIn("api_key", clean[0])
        self.assertNotIn("stdout", clean[0])

    def test_local_agent_outcomes_cluster_repeated_failures_across_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            a = events.make_event("qwen3-coder", "synthetic-task-1", "rust", "compile_error")
            b = events.make_event("qwen3-coder", "synthetic-task-2", "rust", "compile_error")
            c = events.make_event("qwen3-coder", "synthetic-task-3", "cpp", "ok")
            for item in (a, b, c):
                events.append_event(item, path)
            rows = events.load_events(path)
        report = events.cluster_events(rows)
        self.assertEqual(report["recorded"], 3)
        self.assertEqual(report["failed"], 2)
        self.assertEqual(len(report["repeated_clusters"]), 1)
        self.assertEqual(report["repeated_clusters"][0]["occurrences"], 2)
        self.assertNotIn("prompt", str(report))
        with self.assertRaises(ValueError):
            events.make_event("qwen3-coder", "private@example.com", "rust", "ok")

    def test_tracely_refuses_remote_endpoints_or_url_credentials(self):
        self.assertEqual(emit.localhost_endpoint("http://localhost:8000"),
                         "http://127.0.0.1:8000")
        for value in ("https://localhost:8000", "http://example.org:8000",
                      "http://127.0.0.1:8000/v1/traces",
                      "http://secret@localhost:8000",
                      "http://127.0.0.1", "http://localhost:8000/?x=1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                emit.localhost_endpoint(value)


class ComposeSafetyTests(unittest.TestCase):
    def compose_sample(self):
        return "services:\n  mock:\n    ports:\n" + "\n".join(
            '      - "' + port + '"' for port in manage.BINDINGS) + "\n"

    def test_all_eight_services_are_loopback_bound(self):
        result = manage.safe_compose(self.compose_sample())
        for binding in manage.BINDINGS:
            self.assertIn('127.0.0.1:' + binding, result)
        self.assertEqual(result.count("127.0.0.1:"), 8)

    def test_unknown_published_port_fails_closed(self):
        sample = self.compose_sample() + '      - "9292:9292"\n'
        with self.assertRaises(RuntimeError):
            manage.safe_compose(sample)

    def test_changed_upstream_port_fails_closed(self):
        sample = self.compose_sample().replace('"8123:8123"', '"9999:9999"')
        with self.assertRaises(RuntimeError):
            manage.safe_compose(sample)

    def test_env_refuses_dev_auth_and_weak_secrets(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ".env"
            with patch.object(manage, "ENVFILE", path):
                manage.ensure_env()
                source = path.read_text()
                self.assertIn("AUTH_MODE=local", source)
                path.write_text(source.replace("AUTH_MODE=local", "AUTH_MODE=dev"))
                with self.assertRaises(RuntimeError):
                    manage.ensure_env()
                path.write_text("AUTH_MODE=local\nSESSION_SECRET=123\nSECRETS_ENCRYPTION_KEY=123\n")
                with self.assertRaises(RuntimeError):
                    manage.ensure_env()


if __name__ == "__main__":
    unittest.main()
