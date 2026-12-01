"""Clean-exit setup failures are found from the harness's own output.

Source: the approved plan to correct the published seasons. Hermes, Codex and
NanoBot runs exited 0 after never getting to work and were scored at the
untouched-repository floor. Fixtures are the real retained trials.
"""

import unittest
from pathlib import Path

from highlander.hb_season_run import qualify_trial
from highlander.trial_health import assess_trial_health

ROOT = Path(__file__).resolve().parents[1]
GPT54 = ROOT / "results" / "hb-devhard-hardcore-v1-gpt-5.4-medium-r1" / "trials"
GPT56 = ROOT / "results" / "hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4" / "trials"

HERMES_EXPIRED = GPT54 / "130-082-compose-config-repair-hermes-a01-r01"
CODEX_NO_RUNNER = GPT56 / "001-039-repo-architecture-map-codex-a01-r01"
NANOBOT_REFUSED = GPT56 / "022-042-api-schema-migration-nanobot-a01-r01"
OMP_QUOTES_401 = GPT56 / "058-064-service-dependency-triage-omp-a01-r01"
NANOBOT_WORKED = GPT56 / "005-039-repo-architecture-map-nanobot-a01-r01"
NANOBOT_ASKED = GPT54 / "005-039-repo-architecture-map-nanobot-a01-r01"


def clean_exit_valid(score):
    return {
        "qualification": "valid",
        "invalid_reason": None,
        "outcome_score": score,
        "process_status": "not_evaluated",
        "process_score": None,
        "combined_score": None,
    }


class TrialHealthTests(unittest.TestCase):
    def test_expired_sign_in_is_named_from_the_harness_line(self):
        issue = assess_trial_health("hermes", HERMES_EXPIRED / "native")

        self.assertIsNotNone(issue)
        self.assertEqual(issue.reason, "authentication_unavailable")
        self.assertEqual((issue.file, issue.line), ("stdout.raw", 1))
        self.assertEqual(
            issue.text,
            "HTTP 401: Provided authentication token is expired. Please try signing in again.",
        )

    def test_codex_without_its_command_runner_is_named(self):
        issue = assess_trial_health("codex", CODEX_NO_RUNNER / "native")

        self.assertIsNotNone(issue)
        self.assertEqual(issue.reason, "harness_tool_runner_unavailable")
        self.assertEqual((issue.file, issue.line), ("stdout.raw", 3))

    def test_nanobot_refusal_before_any_write_is_named(self):
        issue = assess_trial_health("nanobot", NANOBOT_REFUSED / "native")

        self.assertIsNotNone(issue)
        self.assertEqual(issue.reason, "workspace_refused_by_harness_sandbox")
        self.assertEqual((issue.file, issue.line), ("stdout.raw", 11))

    def test_real_work_that_quotes_or_meets_the_same_words_stays_healthy(self):
        # Task 064's data contains "HTTP 401"; NanoBot's task-039 run wrote its
        # five deliverables before the refusal; the GPT-5.4 run stopped to ask.
        for harness_id, trial in (
            ("omp", OMP_QUOTES_401),
            ("nanobot", NANOBOT_WORKED),
            ("nanobot", NANOBOT_ASKED),
        ):
            with self.subTest(trial=trial.name):
                self.assertIsNone(assess_trial_health(harness_id, trial / "native"))


class RunnerQualificationTests(unittest.TestCase):
    def test_runner_demotes_a_clean_exit_that_never_worked(self):
        result = qualify_trial(
            clean_exit_valid(0.25),
            harness_id="hermes",
            native_dir=HERMES_EXPIRED / "native",
            control_proof={"runtime_conflict": False},
            controller_output=b"",
        )

        self.assertEqual(result["qualification"], "invalid")
        self.assertEqual(result["invalid_reason"], "authentication_unavailable")
        self.assertIsNone(result["outcome_score"])
        self.assertEqual(result["trial_health"]["file"], "native/stdout.raw")

    def test_runner_keeps_real_work_valid(self):
        result = qualify_trial(
            clean_exit_valid(0.93),
            harness_id="omp",
            native_dir=OMP_QUOTES_401 / "native",
            control_proof={"runtime_conflict": False},
            controller_output=b"",
        )

        self.assertEqual(result["qualification"], "valid")
        self.assertEqual(result["outcome_score"], 0.93)

    def test_expired_token_wording_relabels_an_invalid_run(self):
        failed = {**clean_exit_valid(None), "qualification": "invalid", "invalid_reason": "harness_nonzero_exit"}
        result = qualify_trial(
            failed,
            harness_id="hermes",
            native_dir=HERMES_EXPIRED / "native",
            control_proof=None,
            controller_output=(HERMES_EXPIRED / "native" / "stdout.raw").read_bytes(),
        )

        self.assertEqual(result["invalid_reason"], "authentication_unavailable")


if __name__ == "__main__":
    unittest.main()
