"""Published seasons are corrected by sibling bundles, never by edits.

The audit must find exactly the clean-exit failures counted in the retained
transcripts, the correction ledger can only demote, and a correction must not
verify once its ledger or its original changes. Fixtures are the real retained bundles.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from highlander.hb_evidence import (
    PilotEvidenceError,
    _write_sealed_manifest,
    audit_season,
    verify_correction_bundle,
)
from highlander.season import SeasonError, aggregate_season, load_jsonl, load_manifest

RESULTS = Path(__file__).resolve().parents[1] / "results"
GPT54 = "hb-devhard-hardcore-v1-gpt-5.4-medium-r1"
GPT56 = "hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4"


def correction(season):
    return RESULTS / f"{season}-correction-1"


class SeasonAuditTests(unittest.TestCase):
    def test_audit_finds_exactly_the_counted_failures_and_the_ledgers_match(self):
        expected = {
            GPT54: {
                "hermes": {"authentication_unavailable": 7},
                "nanobot": {"workspace_refused_by_harness_sandbox": 21},
            },
            GPT56: {
                "codex": {"harness_tool_runner_unavailable": 27},
                "nanobot": {"workspace_refused_by_harness_sandbox": 24},
            },
        }
        for season, counts in expected.items():
            with self.subTest(season=season):
                audit = audit_season(RESULTS / season)
                self.assertEqual(audit["counts"], counts)
                ledger = load_jsonl(correction(season) / "reclassifications.jsonl")
                self.assertEqual(
                    [entry["run_id"] for entry in ledger],
                    [run["run_id"] for run in audit["runs"]],
                )

    def test_hermes_expired_sign_ins_are_the_seven_named_slots(self):
        audit = audit_season(RESULTS / GPT54)
        hermes = sorted(
            (run["task_id"][:3], run["attempt"])
            for run in audit["runs"]
            if run["harness_id"] == "hermes"
        )
        self.assertEqual(
            hermes,
            [("082", 1), ("082", 2), ("082", 3), ("085", 3), ("087", 1), ("087", 2), ("087", 3)],
        )


class ReclassificationLedgerTests(unittest.TestCase):
    def setUp(self):
        self.manifest = load_manifest(RESULTS / GPT54 / "season-manifest.json")
        self.rows = load_jsonl(RESULTS / GPT54 / "results.jsonl")
        self.ledger = load_jsonl(correction(GPT54) / "reclassifications.jsonl")

    def test_reclassified_runs_count_as_invalid_and_unrank_their_harness(self):
        summary = aggregate_season(self.manifest, self.rows, self.ledger)
        by_harness = {row["harness_id"]: row for row in summary["contenders"]}

        self.assertEqual(
            [row["harness_id"] for row in summary["contenders"] if row["rank"]],
            ["codex", "opencode", "omp"],
        )
        self.assertIsNone(by_harness["hermes"]["rank"])
        self.assertEqual(by_harness["hermes"]["valid_result_count"], 20)
        self.assertEqual(by_harness["hermes"]["invalid_attempt_count"], 7)
        self.assertIsNone(by_harness["nanobot"]["rank"])
        self.assertEqual(by_harness["nanobot"]["valid_result_count"], 6)
        named = {entry["run_id"] for entry in self.ledger}
        original = load_jsonl(RESULTS / GPT54 / "results.jsonl")
        self.assertEqual(
            [(row["qualification"], row["outcome_score"]) for row in self.rows if row["run_id"] in named],
            [(row["qualification"], row["outcome_score"]) for row in original if row["run_id"] in named],
        )
        self.assertTrue(all(row["qualification"] == "valid" for row in self.rows if row["run_id"] in named))

    def test_ledger_cannot_name_a_missing_or_invalid_run_or_promote(self):
        invalid_run = next(row for row in self.rows if row["qualification"] == "invalid")
        cases = {
            "unknown run_id": {**self.ledger[0], "run_id": "no-such-run"},
            "not valid": {**self.ledger[0], "run_id": invalid_run["run_id"]},
            "valid to invalid": {**self.ledger[0], "to_qualification": "valid"},
        }
        for message, entry in cases.items():
            with self.subTest(case=message):
                with self.assertRaisesRegex(SeasonError, message):
                    aggregate_season(self.manifest, self.rows, [entry])
        with self.assertRaisesRegex(SeasonError, "duplicate reclassification"):
            aggregate_season(self.manifest, self.rows, [self.ledger[0], self.ledger[0]])


class CorrectionVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        (root / GPT54).symlink_to(RESULTS / GPT54, target_is_directory=True)
        self.bundle = root / correction(GPT54).name
        shutil.copytree(correction(GPT54), self.bundle)

    def tearDown(self):
        self.temporary.cleanup()

    def rewrite_ledger(self, change):
        path = self.bundle / "reclassifications.jsonl"
        entries = load_jsonl(path)
        change(entries)
        path.write_text(
            "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in entries),
            encoding="utf-8",
        )

    def test_untouched_copy_verifies(self):
        result = verify_correction_bundle(self.bundle)
        self.assertEqual(result["reclassified_run_count"], 28)

    def test_an_unsealed_ledger_edit_is_rejected(self):
        self.rewrite_ledger(lambda entries: entries.pop())
        with self.assertRaisesRegex(PilotEvidenceError, "manifested artifact changed"):
            verify_correction_bundle(self.bundle)

    def test_a_resealed_ledger_must_still_match_the_original_evidence(self):
        omp_run = next(
            row["run_id"]
            for row in load_jsonl(RESULTS / GPT54 / "results.jsonl")
            if row["harness_id"] == "omp" and row["qualification"] == "valid"
        )

        def point_at_other_run(entries):
            entries[0]["run_id"] = omp_run

        def change_quoted_line(entries):
            entries[0]["evidence"]["line"] += 1

        def cite_another_trial(entries):
            entries[0]["evidence"] = dict(entries[1]["evidence"])

        for change, message in (
            (point_at_other_run, "disagrees"),
            (change_quoted_line, "evidence line not found"),
            (cite_another_trial, "outside the run's own trial"),
        ):
            with self.subTest(change=change.__name__):
                shutil.rmtree(self.bundle)
                shutil.copytree(correction(GPT54), self.bundle)
                self.rewrite_ledger(change)
                _write_sealed_manifest(self.bundle)
                with self.assertRaisesRegex(PilotEvidenceError, message):
                    verify_correction_bundle(self.bundle)


if __name__ == "__main__":
    unittest.main()
