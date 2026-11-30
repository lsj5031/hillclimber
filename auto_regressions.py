"""Automatic decisions through the CLI. Run: python3 auto_regressions.py"""
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import unittest

import integration


class AutoRegressions(unittest.TestCase):
    setUp = integration.Integration.setUp
    git = integration.Integration.git
    cli = integration.Integration.cli
    crash = integration.Integration.crash

    def baseline(self, tolerance="0", budget=12, benchmark=None, checks=None, direction="lower"):
        if benchmark is not None or checks is not None:
            if benchmark is not None:
                (self.repo / "bench.sh").write_text(benchmark)
            if checks is not None:
                (self.repo / "checks.sh").write_text(checks)
            self.git("commit", "-qam", "Set up evaluator")
        self.cli("init", "--name", "Auto", "--metric", "elapsed_ms",
                 "--direction", direction, "--scope", "src", "--benchmark", "bench.sh",
                 "--check", "checks.sh", "--tolerance", tolerance, "--max-runs", str(budget))
        self.cli("run", "--baseline")
        return self.git("rev-parse", "HEAD")

    def edit(self, value):
        self.cli("begin", "--hypothesis", "Try new value")
        (self.repo / "src/value").write_text(value + "\n")

    def events(self):
        journal = self.repo / ".auto/events.jsonl"
        return [json.loads(line) for line in journal.read_text().splitlines()]

    def assert_resolved(self, result, action, score, executions, best):
        status = self.cli("status", "--history", "1")
        self.assertEqual((result["decision"], result["score"]), (action, score))
        self.assertEqual((status["candidate"], status["executions"], status["best"]),
                         (None, executions, best))
        self.assertEqual(status["accepted"], result["head"])
        self.assertEqual(status["history"][0]["action"], action)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_keep_uses_aggregate_and_updates_accepted_head(self):
        base = self.baseline(tolerance="4", direction="higher", benchmark=(
            'if ! grep -q fast src/value; then echo METRIC elapsed_ms=10\n'
            'elif test -e .auto/first; then echo METRIC elapsed_ms=15\n'
            'else touch .auto/first; echo METRIC elapsed_ms=8; fi\n'))
        self.edit("fast")
        result = self.cli("run", "--auto", "--repeat", "3")
        self.assert_resolved(result, "keep", 15, 4, 15)
        self.assertIsNone(result["recovery"])
        self.assertEqual(self.git("rev-parse", "HEAD^"), base)
        self.assertEqual(self.git("diff", "--name-only", base, "HEAD"), "src/value")
        self.assertEqual(self.git("show", "HEAD:src/value"), "fast")

    def test_discard_at_tolerance_tie_and_regression(self):
        base = self.baseline(tolerance="5", benchmark=(
            'case "$(cat src/value)" in\n'
            '  fast) echo METRIC elapsed_ms=5 ;;\n'
            '  worse) echo METRIC elapsed_ms=11 ;;\n'
            '  *) echo METRIC elapsed_ms=10 ;;\n'
            'esac\n'))
        for executions, (value, score) in enumerate(
                (("fast", 5), ("tie", 10), ("worse", 11)), start=2):
            with self.subTest(value=value):
                self.edit(value)
                new = self.repo / "src/new"
                new.write_bytes(b"untracked evidence\n")
                result = self.cli("run", "--auto")
                self.assert_resolved(result, "discard", score, executions, 10)
                self.assertEqual(self.git("rev-parse", "HEAD"), base)
                self.assertEqual((self.repo / "src/value").read_text(), "slow\n")
                self.assertFalse(new.exists())
                self.assertEqual((Path(result["recovery"]) / "src/new").read_bytes(),
                                 b"untracked evidence\n")

    def test_discard_without_changes_despite_improved_score(self):
        base = self.baseline(benchmark=(
            'if test -e .auto/measured; then echo METRIC elapsed_ms=5\n'
            'else touch .auto/measured; echo METRIC elapsed_ms=10; fi\n'))
        self.cli("begin", "--hypothesis", "Measure unchanged source")
        self.assert_resolved(self.cli("run", "--auto"), "discard", 5, 2, 10)
        self.assertEqual(self.git("rev-parse", "HEAD"), base)

    def test_ordinary_benchmark_failures_discard(self):
        base = self.baseline(benchmark=(
            'case "$(cat src/value)" in\n'
            '  nonzero) echo METRIC elapsed_ms=5; exit 1 ;;\n'
            '  missing) echo "no metric" ;;\n'
            '  timeout) exec sleep 60 ;;\n'
            '  *) echo METRIC elapsed_ms=10 ;;\n'
            'esac\n'))
        for executions, value in enumerate(("nonzero", "missing", "timeout"), start=2):
            with self.subTest(value=value):
                self.edit(value)
                result = self.cli("run", "--auto", "--timeout", "1")
                self.assert_resolved(result, "discard", None, executions, 10)
                self.assertEqual(self.git("rev-parse", "HEAD"), base)
                self.assertEqual((self.repo / "src/value").read_text(), "slow\n")

    def test_failed_check_discards_even_after_a_passing_sample(self):
        base = self.baseline(checks=(
            'if grep -q fast src/value; then\n'
            '  if test -e .auto/checked; then exit 1; fi\n'
            '  touch .auto/checked\n'
            'fi\n'))
        self.edit("fast")
        result = self.cli("run", "--auto", "--repeat", "3")
        self.assert_resolved(result, "discard", None, 3, 10)
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        attempts = [event for event in self.events() if event["type"] == "attempt"]
        self.assertEqual([event["score"] for event in attempts], [10, 5, None])
        self.assertEqual(attempts[-1]["checks"]["exit"], 1)
        self.assertEqual((self.repo / "src/value").read_text(), "slow\n")

    def test_cancellation_preserves_edits_and_consumed_budget(self):
        base = self.baseline(budget=3, checks=(
            'if grep -q fast src/value; then\n'
            '  touch .auto/check-started\n'
            '  exec sleep 60\n'
            'fi\n'))
        self.edit("fast")
        marker = self.repo / ".auto/check-started"
        for executions, (cancelled, expected, code) in enumerate(
                ((signal.SIGINT, 130, "interrupted"), (signal.SIGTERM, 143, "terminated")),
                start=2):
            with self.subTest(signal=cancelled):
                with subprocess.Popen(
                        [str(integration.BIN), "--project", str(self.repo), "run", "--auto", "--json"],
                        cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
                    try:
                        deadline = time.monotonic() + 5
                        while not marker.exists():
                            self.assertLess(time.monotonic(), deadline)
                            time.sleep(.01)
                        self.assertEqual(self.cli("recover", expected=3)["code"], "locked")
                        os.kill(proc.pid, cancelled)
                        out, err = proc.communicate(timeout=5)
                        self.assertEqual(proc.returncode, expected, (out, err))
                        self.assertEqual(json.loads(out)["data"]["code"], code)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
                self.assertEqual(self.cli("run", "--auto", expected=3)["code"], "run-pending")
                self.cli("recover")
                status = self.cli("status")
                self.assertEqual((status["executions"], status["remaining"]),
                                 (executions, 3 - executions))
                self.assertIsNotNone(status["candidate"])
                self.assertEqual(self.git("rev-parse", "HEAD"), base)
                self.assertEqual((self.repo / "src/value").read_text(), "fast\n")
                self.assertFalse(any(event["type"] == "intent" for event in self.events()))
                marker.unlink()

    def test_existing_intents_recover_at_exhausted_budget(self):
        self.baseline(budget=3)
        self.edit("fast")
        self.crash("after-git", "run", "--auto")
        kept_head = self.git("rev-parse", "HEAD")
        kept = self.cli("run", "--auto", "--repeat", "12")
        self.assert_resolved(kept, "keep", 5, 2, 5)
        self.assertEqual(kept["head"], kept_head)
        self.edit("slow")
        (self.repo / "src/new").write_bytes(b"recover me\n")
        self.crash("after-discard-move", "run", "--auto")
        discarded = self.cli("run", "--auto")
        self.assert_resolved(discarded, "discard", 10, 3, 5)
        self.assertEqual(self.git("rev-parse", "HEAD"), kept_head)
        self.assertEqual((self.repo / ".auto/recovery/c-000002/src/new").read_bytes(),
                         b"recover me\n")
        self.assertEqual(self.cli("run", "--auto", expected=3)["code"], "no-candidate")
        self.assertEqual(self.cli("recover")["recovered"], "nothing pending")
        decisions = [event["type"] for event in self.events()
                     if event["type"] in {"intent", "applied", "resolved"}]
        self.assertEqual(decisions, ["intent", "applied", "resolved"] * 2)

    def test_evaluator_drift_with_failed_check_preserves_edits(self):
        base = self.baseline(checks=(
            'if grep -q fast src/value; then\n'
            '  echo "# changed" >> .auto/measure.sh\n'
            '  exit 1\n'
            'fi\n'))
        self.edit("fast")
        self.assertEqual(self.cli("run", "--auto", expected=3)["code"], "evaluator-drift")
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        self.assertEqual((self.repo / "src/value").read_text(), "fast\n")
        self.assertIsNotNone(self.cli("status")["candidate"])
        self.assertFalse(any(event["type"] == "intent" for event in self.events()))

    def test_execution_error_preserves_edits(self):
        base = self.baseline(checks=(
            'if grep -q fast src/value; then hillclimber-missing-test-command; fi\n'))
        self.edit("fast")
        self.assertEqual(self.cli("run", "--auto", expected=5)["code"], "execution-error")
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        self.assertEqual((self.repo / "src/value").read_text(), "fast\n")
        status = self.cli("status")
        self.assertIsNotNone(status["candidate"])
        self.assertEqual(status["last_attempt"]["checks"]["exit"], 127)
        self.assertFalse(any(event["type"] == "intent" for event in self.events()))

    def test_source_drift_stops_the_batch_and_preserves_edits(self):
        base = self.baseline(checks=(
            'if grep -q fast src/value; then echo changed > src/value; fi\n'))
        self.edit("fast")
        self.assertEqual(self.cli("run", "--auto", "--repeat", "3", expected=3)["code"],
                         "source-drift")
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        self.assertEqual((self.repo / "src/value").read_text(), "changed\n")
        status = self.cli("status")
        self.assertIsNotNone(status["candidate"])
        self.assertEqual(status["executions"], 2)
        self.assertFalse(any(event["type"] == "intent" for event in self.events()))

    def test_baseline_auto_rejected_before_project_lookup_or_measurement(self):
        self.assertEqual(
            self.cli("run", "--auto", "--baseline", "--project", str(self.repo / "missing"),
                     expected=2)["code"], "arguments")
        self.baseline()
        self.edit("fast")
        history = self.events()
        self.assertEqual(self.cli("run", "--baseline", "--auto", expected=2)["code"],
                         "arguments")
        self.assertEqual(self.events(), history)
        self.assertEqual((self.repo / "src/value").read_text(), "fast\n")


if __name__ == "__main__":
    unittest.main()
