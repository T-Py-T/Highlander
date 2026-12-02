import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from highlander.hb_evidence import (
    PilotEvidenceError,
    export_correction_bundle,
    export_pilot_bundle,
    export_season_bundle,
    reexport_correction_bundle,
    reexport_public_season,
    verify_correction_bundle,
    verify_pilot_bundle,
    verify_season_bundle,
)


class HarnessBenchEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.previous_home = os.environ.get("HOME")
        self.runner = self.root / "runner"
        self.runner.mkdir()
        subprocess.run(
            ["git", "init", "-b", "main"],
            cwd=self.runner,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Highlander Tests"],
            cwd=self.runner,
            check=True,
        )
        subprocess.run(
            ["git", "config", "user.email", "highlander@example.invalid"],
            cwd=self.runner,
            check=True,
        )
        (self.runner / "README.md").write_text("runner\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.runner, check=True)
        subprocess.run(
            ["git", "commit", "-m", "base"],
            cwd=self.runner,
            check=True,
            capture_output=True,
        )
        self.home = self.root / "home"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        self.source = self.root / "private" / "pilot-r1"
        self._write_source()

    def tearDown(self):
        if self.previous_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.previous_home
        self.temporary.cleanup()

    @staticmethod
    def _write_json(path: Path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _manifest(root: Path):
        files = []
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            if path.name == "artifact-manifest.json":
                continue
            raw = path.read_bytes()
            files.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
        HarnessBenchEvidenceTests._write_json(
            root / "artifact-manifest.json",
            {"schema_version": 1, "generated_at": "2026-08-21T00:00:00Z", "files": files},
        )

    def _write_source(self):
        trial = self.source / "trials" / "001-omp-attempt-001"
        native = trial / "native"
        native.mkdir(parents=True)
        stdout = [
            {"type": "tool_execution_start", "toolName": "read"},
            {"type": "tool_execution_update", "toolName": "read"},
            {"type": "tool_execution_end", "toolName": "read"},
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "model": "gpt-5.4",
                    "provider": "openai-codex",
                    "usage": {
                        "input": 100,
                        "output": 20,
                        "cacheRead": 5,
                        "cacheWrite": 0,
                        "totalTokens": 125,
                        "reasoningTokens": 3,
                        "cost": {"total": 0.01},
                    },
                },
            },
        ]
        (native / "stdout.raw").write_text(
            "\n".join(json.dumps(row) for row in stdout)
            + f"\nworkspace={Path.home()}/private/workspace\n",
            encoding="utf-8",
        )
        (native / "stderr.raw").write_text("", encoding="utf-8")
        self._write_json(
            native / "execution.json",
            {
                "returncode": 0,
                "timed_out": False,
                "elapsed_seconds": 12.5,
                "operator_interventions": 0,
            },
        )
        self._write_json(
            trial / "result.json",
            {
                "protocol_id": "pilot-r1",
                "task_id": "043-db-migration-safety",
                "harness_id": "omp",
                "attempt": 1,
                "sequence": 1,
                "qualification": "valid",
                "outcome_score": 0.9,
                "process_score": None,
                "combined_score": None,
                "elapsed_seconds": 12.5,
                "tool_event_count": 3,
                "operator_interventions": 0,
            },
        )
        self._manifest(trial)
        self._write_json(
            self.source / "protocol.json",
            {
                "protocol_id": "pilot-r1",
                "attempts_per_harness_task": 1,
                "task": {"id": "043-db-migration-safety"},
                "claim_boundary": "single-task pilot",
                "harnesses": [{"id": "omp", "configured_model_id": "openai-codex/gpt-5.4"}],
            },
        )
        (self.source / "protocol.json.sha256").write_text("fixture\n", encoding="utf-8")
        self._write_json(
            self.source / "summary.json",
            {
                "protocol_id": "pilot-r1",
                "trial_rows": [json.loads((trial / "result.json").read_text())],
            },
        )
        (self.source / "report.md").write_text("first pass\n", encoding="utf-8")
        self._manifest(self.source)

    def test_export_redacts_paths_and_normalizes_process_and_usage(self):
        generated = (
            self.source
            / "trials/001-omp-attempt-001/workspace-final/__pycache__/client.cpython-314.pyc"
        )
        generated.parent.mkdir(parents=True)
        generated.write_bytes(b"compiled-path=" + str(Path.home()).encode("utf-8"))
        worktree_git = (
            self.source
            / "trials/001-omp-attempt-001/workspace-final/.git/config"
        )
        worktree_git.parent.mkdir(parents=True)
        worktree_git.write_text("[core]\nrepositoryformatversion = 0\n", encoding="utf-8")
        self._manifest(self.source / "trials/001-omp-attempt-001")
        self._manifest(self.source)
        output = self.root / "public" / "pilot-r1"
        verified = export_pilot_bundle(self.source, output, self.runner)
        self.assertEqual(verified["status"], "verified")
        result = json.loads(
            (output / "trials/001-omp-attempt-001/result.json").read_text()
        )
        self.assertEqual(result["process_observations"]["tool_invocation_count"], 1)
        self.assertEqual(result["usage_normalized"]["total_tokens"], 125)
        self.assertNotIn("tool_event_count", result)
        all_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in output.rglob("*")
            if path.is_file()
        )
        self.assertNotIn(str(Path.home()), all_text)
        self.assertIn("<HOME>", all_text)
        self.assertFalse(
            (
                output
                / "trials/001-omp-attempt-001/workspace-final/__pycache__/client.cpython-314.pyc"
            ).exists()
        )
        redaction = json.loads((output / "redaction-report.json").read_text())
        self.assertEqual(redaction["generated_cache_artifacts_omitted"], 1)
        self.assertEqual(redaction["worktree_vcs_artifacts_omitted"], 1)
        self.assertFalse(
            (
                output / "trials/001-omp-attempt-001/workspace-final/.git"
            ).exists()
        )
        self.assertTrue((output / "results.jsonl").is_file())
        leaderboard = json.loads((output / "leaderboard.json").read_text())
        self.assertFalse(leaderboard["ranking_permitted"])
        self.assertIsNone(leaderboard["winner"])
        verify_pilot_bundle(output)

    def test_export_rejects_oauth_json_values(self):
        leaked = self.source / "trials/001-omp-attempt-001/native/stderr.raw"
        leaked.write_text('{"access_token":"definitely-secret-value"}\n')
        self._manifest(leaked.parent.parent)
        self._manifest(self.source)
        with self.assertRaisesRegex(PilotEvidenceError, "oauth_token"):
            export_pilot_bundle(self.source, self.root / "public" / "leaked", self.runner)

    def test_export_redacts_provider_encrypted_payload_before_secret_scan(self):
        stdout = self.source / "trials/001-omp-attempt-001/native/stdout.raw"
        rows = stdout.read_text(encoding="utf-8")
        opaque = "psk-" + "A" * 80
        nested_opaque = "psk-" + "B" * 80
        stdout.write_text(
            rows
            + json.dumps(
                {
                    "type": "response_metadata",
                    "encrypted_content": opaque,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        with stdout.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "type": "nested_response_metadata",
                        "payload": json.dumps(
                            {
                                "nested": json.dumps(
                                    {"encrypted_content": nested_opaque}
                                )
                            }
                        ),
                    }
                )
                + "\n"
            )
        self._manifest(stdout.parent.parent)
        self._manifest(self.source)

        output = self.root / "public" / "provider-redacted"
        export_pilot_bundle(self.source, output, self.runner)

        exported = (
            output / "trials/001-omp-attempt-001/native/stdout.raw"
        ).read_text(encoding="utf-8")
        self.assertNotIn(opaque, exported)
        self.assertNotIn(nested_opaque, exported)
        self.assertIn("<PROVIDER_ENCRYPTED_PAYLOAD_REDACTED>", exported)
        report = json.loads((output / "redaction-report.json").read_text())
        self.assertEqual(report["provider_encrypted_payloads_redacted"], 2)
        placeholders = [row["placeholder"] for row in report["replacements"]]
        self.assertEqual(len(placeholders), len(set(placeholders)))

    def test_season_export_rebuilds_ranked_leaderboard(self):
        project = self.home / "project"
        source = project / ".highlander" / "runs" / "season-r1"
        trial = source / "trials" / "001-task-a-omp-a01-r01"
        native = trial / "native"
        native.mkdir(parents=True)
        (native / "stdout.raw").write_text(
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "model": "gpt-5.6-luna",
                        "provider": "openai-codex",
                        "usage": {"input": 10, "output": 5, "totalTokens": 15},
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        (native / "stderr.raw").write_text("", encoding="utf-8")
        home_redacted_project = str(project).replace(str(Path.home()), "<HOME>")
        extra_project = self.root / "explicit-project"
        extra_project.mkdir()
        extra_project_alias = self.root / "explicit-project-alias"
        extra_project_alias.symlink_to(extra_project, target_is_directory=True)
        retained_fixture = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "results/hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4"
                / "trials/001-039-repo-architecture-map-codex-a01-r01/control/app.json"
            ).read_text(encoding="utf-8")
        )

        def strings(value):
            if isinstance(value, dict):
                for child in value.values():
                    yield from strings(child)
            elif isinstance(value, list):
                for child in value:
                    yield from strings(child)
            elif isinstance(value, str):
                yield value

        retained_path = next(
            value
            for value in strings(retained_fixture)
            if value.startswith("<HOME>/Documents/")
            and "/.highlander/upstream/" in value
        )
        retained_project = retained_path.split("/.highlander/upstream/", 1)[0]
        correction_fixture = (
            Path(__file__).resolve().parents[1]
            / "results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-correction-1"
        )
        correction_records = [
            json.loads(line)
            for line in (correction_fixture / "reclassifications.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        expired_token_record = next(
            record
            for record in correction_records
            if record["invalid_reason"] == "authentication_unavailable"
        )
        original_season = correction_fixture.parent / json.loads(
            (correction_fixture / "correction-manifest.json").read_text(
                encoding="utf-8"
            )
        )["original_bundle"]
        expired_token_line = (
            original_season / expired_token_record["evidence"]["path"]
        ).read_text(encoding="utf-8").splitlines()[
            expired_token_record["evidence"]["line"] - 1
        ]
        (native / "stdout.raw").write_text(
            (native / "stdout.raw").read_text(encoding="utf-8")
            + "\nproject=" + str(project) + "/.highlander/runs/related-run"
            + "\nalias=" + home_redacted_project + "/.highlander/runs/related-run"
            + "\nsibling=" + str(project) + "-sibling/private.txt"
            + "\nupstream=" + str(project) + "/.highlander/upstream/private.txt"
            + "\nsourceEvidence=" + str(source) + "/trials/record.json"
            + "\nrunner=" + str(self.runner) + "/README.md"
            + "\npunctuation=repo at `" + str(project) + "`."
            + "\nhomePunctuation=" + str(Path.home()) + ").\n"
            + "publicRoot=" + retained_path + "\n"
            + expired_token_line + "\n",
            encoding="utf-8",
        )
        self._write_json(
            native / "execution.json",
            {"returncode": 0, "timed_out": False, "elapsed_seconds": 7.5},
        )
        row = {
            "schema_version": 1,
            "run_id": "season-r1-task-a-omp-a01-r01",
            "season_id": "season-r1",
            "task_id": "task-a",
            "harness_id": "omp",
            "artifact_path": "trials/001-task-a-omp-a01-r01",
            "attempt": 1,
            "retry": 1,
            "sequence": 1,
            "qualification": "valid",
            "outcome_score": 0.75,
            "elapsed_seconds": 7.5,
            "intervention_count": 0,
            "process_score": None,
            "combined_score": None,
        }
        self._write_json(trial / "result.json", row)
        self._manifest(trial)
        season_manifest = {
            "schema_version": 1,
            "season_id": "season-r1",
            "pack_id": "pack-r1",
            "attempts_per_task": 1,
            "tasks": [{"id": "task-a"}],
            "contenders": [{"id": "omp"}],
            "scoring": {"primary": "mean_of_per_task_mean_valid_outcome"},
        }
        self._write_json(source / "season-manifest.json", season_manifest)
        self._write_json(
            source / "protocol.json",
            {"protocol_id": "season-r1", "claim_boundary": "one frozen fixture"},
        )
        (source / "protocol.json.sha256").write_text("fixture\n", encoding="utf-8")
        self._write_json(
            source / "summary.json",
            {
                "protocol_id": "season-r1",
                "protocol_sha256": "fixture",
                "updated_at": "2026-08-30T00:00:00Z",
                "trial_rows": [row],
            },
        )
        (source / "leaderboard.md").write_text("first pass\n", encoding="utf-8")
        (source / "results.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        self._manifest(source)

        output = self.root / "public" / "season-r1"
        verified = export_season_bundle(source, output, self.runner)

        self.assertEqual(verified["season_status"], "complete")
        leaderboard = json.loads((output / "leaderboard.json").read_text())
        self.assertEqual(leaderboard["contenders"][0]["rank"], 1)
        self.assertEqual(leaderboard["contenders"][0]["metrics"]["overall_outcome"], 0.75)
        exported_transcript = (
            output / "trials/001-task-a-omp-a01-r01/native/stdout.raw"
        ).read_text()
        self.assertIn("project=<PROJECT_ROOT>/.highlander/runs/related-run", exported_transcript)
        self.assertNotIn("<PROJECT_ROOT>-sibling/private.txt", exported_transcript)
        self.assertIn("<PROJECT_ROOT>/.highlander/upstream/private.txt", exported_transcript)
        self.assertIn("<SOURCE_EVIDENCE_ROOT>/trials/record.json", exported_transcript)
        self.assertIn("<RUNNER_ROOT>/README.md", exported_transcript)
        self.assertIn("punctuation=repo at `<PROJECT_ROOT>`.", exported_transcript)
        self.assertIn("homePunctuation=<HOME>).", exported_transcript)
        self.assertNotIn("alias=" + home_redacted_project, exported_transcript)
        report = json.loads((output / "redaction-report.json").read_text())
        placeholders = [item["placeholder"] for item in report["replacements"]]
        self.assertEqual(len(placeholders), len(set(placeholders)))
        self.assertEqual(placeholders.count("<PROJECT_ROOT>"), 1)
        self.assertNotIn(str(project), json.dumps(report))
        exported_result = json.loads(
            (output / "trials/001-task-a-omp-a01-r01/result.json").read_text()
        )
        self.assertEqual(exported_result["outcome_score"], 0.75)
        verify_season_bundle(output)
        unverified_manifest = output / "notes" / "artifact-manifest.json"
        unverified_manifest.parent.mkdir()
        unverified_manifest.write_text(
            json.dumps({"path": retained_project + "/unverified"}) + "\n",
            encoding="utf-8",
        )
        verify_season_bundle(output)
        original_manifest_digest = hashlib.sha256(
            (output / "artifact-manifest.json").read_bytes()
        ).hexdigest()
        reexported = reexport_public_season(
            output, output.parent / "season-r1-redacted", [retained_project]
        )
        self.assertEqual(reexported["status"], "verified")
        replacement_season = output.parent / "season-r1-redacted"
        self.assertFalse(
            (replacement_season / "notes" / "artifact-manifest.json").exists()
        )
        replacement_transcript = (
            replacement_season / "trials/001-task-a-omp-a01-r01/native/stdout.raw"
        ).read_text()
        self.assertIn(
            "publicRoot=<PROJECT_ROOT>" + retained_path.removeprefix(retained_project),
            replacement_transcript,
        )
        self.assertNotIn(retained_project, replacement_transcript)
        self.assertEqual(
            json.loads((output.parent / "season-r1-redacted" / "leaderboard.json").read_text())
            ["contenders"][0]["metrics"]["overall_outcome"],
            0.75,
        )
        self.assertEqual(
            hashlib.sha256((output / "artifact-manifest.json").read_bytes()).hexdigest(),
            original_manifest_digest,
        )
        replacement_manifest = json.loads(
            (output.parent / "season-r1-redacted" / "season-manifest.json").read_text()
        )
        self.assertEqual(replacement_manifest["publication"]["exporter_version"], 1)
        self.assertEqual(
            replacement_manifest["publication"]["predecessor_bundle"], output.name
        )
        redaction = json.loads(
            (output.parent / "season-r1-redacted" / "redaction-report.json").read_text()
        )
        placeholders = [row["placeholder"] for row in redaction["replacements"]]
        self.assertEqual(len(placeholders), len(set(placeholders)))
        correction_source = output.parent / "season-r1-correction-1"
        export_correction_bundle(output, correction_source)
        correction_path = correction_source / "correction-manifest.json"
        correction = json.loads(correction_path.read_text(encoding="utf-8"))
        correction["reason"] += " Private path: " + retained_project + "/notes."
        correction_path.write_text(
            json.dumps(correction, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        correction_seal_path = correction_source / "artifact-manifest.json"
        correction_seal = json.loads(correction_seal_path.read_text(encoding="utf-8"))
        correction_bytes = correction_path.read_bytes()
        for record in correction_seal["artifacts"]:
            if record["path"] == "correction-manifest.json":
                record["sha256"] = hashlib.sha256(correction_bytes).hexdigest()
                record["bytes"] = len(correction_bytes)
        correction_seal_path.write_text(
            json.dumps(correction_seal, indent=2, ensure_ascii=False, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        unverified_correction_manifest = (
            correction_source / "notes" / "artifact-manifest.json"
        )
        unverified_correction_manifest.parent.mkdir()
        unverified_correction_manifest.write_text(
            json.dumps({"path": retained_project + "/unverified"}) + "\n",
            encoding="utf-8",
        )
        verify_correction_bundle(correction_source)
        original_ledger = (correction_source / "reclassifications.jsonl").read_bytes()
        correction_destination = output.parent / "season-r1-redacted-correction-1"
        correction_result = reexport_correction_bundle(
            correction_source,
            replacement_season,
            correction_destination,
            [retained_project],
        )
        self.assertEqual(correction_result["reclassified_run_count"], 1)
        self.assertEqual(
            (correction_destination / "reclassifications.jsonl").read_bytes(),
            original_ledger,
        )
        redacted_correction = json.loads(
            (correction_destination / "correction-manifest.json").read_text()
        )
        self.assertIn("Private path: <PROJECT_ROOT>/notes", redacted_correction["reason"])
        self.assertNotIn(retained_project, redacted_correction["reason"])
        self.assertFalse(
            (correction_destination / "notes" / "artifact-manifest.json").exists()
        )
        with self.assertRaisesRegex(PilotEvidenceError, "immutable"):
            reexport_public_season(
                output,
                output.parent / "season-r1-redacted",
                [retained_project],
            )
        tampered_season = output.parent / "season-r1-tampered"
        shutil.copytree(output, tampered_season)
        (tampered_season / "results.jsonl").write_text("tampered\\n")
        with self.assertRaisesRegex(PilotEvidenceError, "changed"):
            reexport_public_season(
                tampered_season,
                output.parent / "season-r1-rejected",
                [retained_project],
            )
        with (native / "stdout.raw").open("a", encoding="utf-8") as handle:
            handle.write(
                "explicit=" + str(extra_project) + "/workspace/file"
                + "\\nexplicitAlias=" + str(extra_project_alias) + "/workspace/file"
                + "\\nhistorical=<HOME>/Documents/historical-project/workspace/file"
                + "\\nretained=" + retained_path
                + "\\nretainedAbsolute="
                + retained_path.replace("<HOME>", str(Path.home()), 1)
                + "\\n"
            )
        self._manifest(trial)
        self._manifest(source)
        explicit_output = self.root / "public" / "season-explicit"
        command = [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "tools" / "hb-evidence.py"),
            "export-season",
            "--source",
            str(source),
            "--output",
            str(explicit_output),
            "--runner-repository",
            str(self.runner),
            "--project-root",
            str(extra_project),
            "--project-root",
            str(extra_project_alias),
            "--project-root",
            "<HOME>/Documents/historical-project",
            "--project-root",
            retained_project,
        ]
        result = subprocess.run(
            command,
            cwd=Path(__file__).resolve().parents[1],
            env=os.environ.copy(),
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(json.loads(result.stdout)["season_status"], "complete")
        explicit_transcript = (
            explicit_output / "trials/001-task-a-omp-a01-r01/native/stdout.raw"
        ).read_text()
        self.assertIn("explicit=<PROJECT_ROOT>/workspace/file", explicit_transcript)
        self.assertIn("explicitAlias=<PROJECT_ROOT>/workspace/file", explicit_transcript)
        self.assertIn("historical=<PROJECT_ROOT>/workspace/file", explicit_transcript)
        self.assertIn("retained=<PROJECT_ROOT>/.highlander/upstream/", explicit_transcript)
        self.assertIn(
            "retainedAbsolute=<PROJECT_ROOT>/.highlander/upstream/",
            explicit_transcript,
        )
        explicit_report = json.loads(
            (explicit_output / "redaction-report.json").read_text()
        )
        explicit_placeholders = [
            item["placeholder"] for item in explicit_report["replacements"]
        ]
        self.assertEqual(len(explicit_placeholders), len(set(explicit_placeholders)))
        self.assertEqual(explicit_placeholders.count("<PROJECT_ROOT>"), 1)

        opaque_path = trial / "native" / "opaque.bin"
        opaque_path.write_bytes(str(project).encode() + b"/workspace/file" + bytes([255]))
        self._manifest(trial)
        self._manifest(source)
        rejected_output = self.root / "public" / "opaque-rejected"
        with self.assertRaisesRegex(
            PilotEvidenceError, "<PROJECT_ROOT> redaction remains"
        ):
            export_season_bundle(
                source, rejected_output, self.runner, project_roots=[project]
            )
        self.assertFalse(rejected_output.exists())
        self.assertFalse(rejected_output.with_name(rejected_output.name + ".exporting").exists())
        sealed_manifest = (output / "artifact-manifest.json").read_bytes()
        with self.assertRaisesRegex(PilotEvidenceError, "immutable"):
            export_season_bundle(source, output, self.runner)
        self.assertEqual((output / "artifact-manifest.json").read_bytes(), sealed_manifest)

    def test_season_export_fails_closed_without_a_project_root(self):
        source = self.root / "nonstandard" / "season"
        source.mkdir(parents=True)
        output = self.root / "public" / "missing-project-root"
        with self.assertRaisesRegex(PilotEvidenceError, "project root"):
            export_season_bundle(source, output, self.runner)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_name(output.name + ".exporting").exists())

    def test_gpt54_reexport_preserves_non_root_transcript_bytes(self):
        repository = Path(__file__).resolve().parents[1]
        source = (
            repository / "results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1"
        )
        replacement = (
            repository / "results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted"
        )
        project_prefix = re.compile(
            re.escape(b"<HOME>/Documents/Home") + rb"(?![\w-]|\.[\w-])"
        )
        trials = (
            "trials/063-064-service-dependency-triage-hermes-a02-r01",
            "trials/007-039-repo-architecture-map-nanobot-a02-r01",
            "trials/014-039-repo-architecture-map-nanobot-a03-r01",
            "trials/057-064-service-dependency-triage-hermes-a01-r01",
            "trials/070-064-service-dependency-triage-hermes-a03-r01",
        )
        mismatches = []
        for trial in trials:
            original = (source / trial / "upstream-result.json").read_bytes()
            expected = project_prefix.sub(b"<PROJECT_ROOT>", original)
            actual = (replacement / trial / "upstream-result.json").read_bytes()
            if actual != expected:
                mismatches.append(trial)
        if mismatches:
            self.fail(
                "upstream-result transcripts changed outside the established "
                "project prefix: " + ", ".join(mismatches)
            )


if __name__ == "__main__":
    unittest.main()
