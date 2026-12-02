"""Sanitize, normalize, and verify retained HarnessBench pilot evidence."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
from pathlib import Path
from typing import Any, Iterable

from .season import SeasonError, aggregate_season, leaderboard_markdown, load_jsonl
from .trial_health import CODEX_TOOL_ITEM_TYPES, assess_trial_health


class PilotEvidenceError(RuntimeError):
    """Pilot evidence cannot be exported without weakening its claims."""


_SECRET_PATTERNS = {
    "private_key": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "github_token": re.compile(rb"(?:github_pat_|gh[pousr]_)[A-Za-z0-9_]{20,}"),
    "openai_key": re.compile(rb"sk-[A-Za-z0-9_-]{20,}"),
    "bearer_token": re.compile(rb"Bearer\s+[A-Za-z0-9._~+/-]{20,}", re.I),
    "oauth_token": re.compile(
        rb'"(?:access_token|refresh_token|id_token)"\s*:\s*"[^"\\]{8,}"',
        re.I,
    ),
}
_PROVIDER_ENCRYPTED_FIELD = re.compile(
    r'(?P<prefix>\\*"(?:encrypted_content|encryptedContent)\\*"\s*:\s*\\*")'
    r'(?P<value>[^"\\]+)(?P<suffix>\\*")'
)
_PROVIDER_ENCRYPTED_REDACTION = "<PROVIDER_ENCRYPTED_PAYLOAD_REDACTED>"
_GENERATED_CACHE_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}


def export_pilot_bundle(
    source: str | Path,
    destination: str | Path,
    runner_repository: str | Path,
) -> dict[str, Any]:
    """Create a path-safe public copy while retaining native transcripts."""

    source_supplied = Path(source).expanduser().absolute()
    source_root = source_supplied.resolve()
    destination_root = Path(destination).expanduser().resolve()
    runner_supplied = Path(runner_repository).expanduser().absolute()
    runner_root = runner_supplied.resolve()
    if not source_root.is_dir():
        raise PilotEvidenceError(f"source pilot does not exist: {source_root}")
    if destination_root.exists():
        raise PilotEvidenceError(
            f"destination already exists; pilot exports are immutable: {destination_root}"
        )
    if destination_root == source_root or source_root in destination_root.parents:
        raise PilotEvidenceError("destination cannot be inside the private source")

    source_manifest_path = source_root / "artifact-manifest.json"
    source_manifest = _load_json(source_manifest_path, "source manifest")
    source_artifacts = _verify_private_manifest(source_root, source_manifest)
    protocol = _load_json(source_root / "protocol.json", "pilot protocol")
    first_summary = _load_json(source_root / "summary.json", "first-pass summary")
    runner = _runner_provenance(runner_root)
    replacements = _redaction_roots(
        source_supplied,
        source_root,
        runner_supplied,
        runner_root,
    )
    temporary = destination_root.with_name(destination_root.name + ".exporting")
    if temporary.exists():
        raise PilotEvidenceError(f"stale temporary export exists: {temporary}")
    temporary.mkdir(parents=True)
    counts = {placeholder: 0 for _, placeholder in replacements}
    counts[_PROVIDER_ENCRYPTED_REDACTION] = 0
    omitted_generated_cache_artifacts = 0
    omitted_worktree_vcs_artifacts = 0
    try:
        for relative in source_artifacts:
            if _is_generated_cache_artifact(relative):
                omitted_generated_cache_artifacts += 1
                continue
            if _is_worktree_vcs_artifact(relative):
                omitted_worktree_vcs_artifacts += 1
                continue
            source_path = source_root / relative
            destination_path = temporary / relative
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            sanitized, observed = _sanitize_bytes(source_path.read_bytes(), replacements)
            _reject_secret_material(relative, sanitized)
            destination_path.write_bytes(sanitized)
            for placeholder, count in observed.items():
                counts[placeholder] += count

        shutil.copy2(temporary / "summary.json", temporary / "summary.runner-first-pass.json")
        if (temporary / "report.md").is_file():
            shutil.copy2(temporary / "report.md", temporary / "report.runner-first-pass.md")

        rows: list[dict[str, Any]] = []
        for result_path in sorted((temporary / "trials").glob("*/result.json")):
            row = _load_json(result_path, "trial result")
            native_dir = result_path.parent / "native"
            process, ledger = _normalize_process(row["harness_id"], native_dir)
            usage = _normalize_usage(row["harness_id"], native_dir)
            row.pop("tool_event_count", None)
            row.pop("event_count", None)
            row.pop("usage", None)
            row["process_observations"] = process
            row["usage_normalized"] = usage
            _write_json(result_path, row)
            process_dir = result_path.parent / "process"
            process_dir.mkdir(exist_ok=True)
            _write_json(process_dir / "observations.json", process)
            with (process_dir / "tool-invocations.jsonl").open(
                "w", encoding="utf-8"
            ) as handle:
                for event in ledger:
                    handle.write(json.dumps(event, sort_keys=True) + "\n")
            _write_json(result_path.parent / "usage-normalized.json", usage)
            _write_public_manifest(result_path.parent)
            rows.append(row)

        represented = {str(row["harness_id"]) for row in rows}
        for row in first_summary.get("trial_rows", []):
            if (
                isinstance(row, dict)
                and row.get("qualification") == "unavailable"
                and str(row.get("harness_id")) not in represented
            ):
                rows.append(dict(row))
        summary = _aggregate(protocol, rows)
        summary.update(
            {
                "schema_version": 1,
                "protocol_id": protocol["protocol_id"],
                "protocol_sha256": first_summary.get("protocol_sha256"),
                "task_id": protocol["task"]["id"],
                "completed_at": first_summary.get("completed_at"),
                "exported_at": _utc_now(),
                "claim_boundary": protocol["claim_boundary"],
                "trial_rows": rows,
            }
        )
        _write_json(temporary / "summary.json", summary)
        with (temporary / "results.jsonl").open("w", encoding="utf-8") as handle:
            for row in sorted(summary["trial_rows"], key=lambda item: int(item["sequence"])):
                handle.write(
                    json.dumps(
                        {
                            "run_id": (
                                f"{protocol['protocol_id']}-{row['harness_id']}-"
                                f"{int(row['attempt']):03d}"
                            ),
                            "protocol_id": protocol["protocol_id"],
                            "task_id": row["task_id"],
                            "harness_id": row["harness_id"],
                            "attempt": row["attempt"],
                            "sequence": row["sequence"],
                            "qualification": row["qualification"],
                            "invalid_reason": row.get("invalid_reason"),
                            "outcome_score": row.get("outcome_score"),
                            "process_score": None,
                            "combined_score": None,
                            "elapsed_seconds": (
                                row.get("process_observations", {}).get(
                                    "elapsed_seconds"
                                )
                                if isinstance(row.get("process_observations"), dict)
                                else None
                            ),
                            "intervention_count": row.get(
                                "operator_interventions", 0
                            ),
                            "artifacts": row.get("artifacts"),
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )
        _write_json(
            temporary / "leaderboard.json",
            {
                "schema_version": 1,
                "protocol_id": protocol["protocol_id"],
                "task_id": protocol["task"]["id"],
                "claim_status": summary["claim_status"],
                "ranking_permitted": False,
                "winner": None,
                "process_score": None,
                "combined_score": None,
                "harnesses": summary["harnesses"],
            },
        )
        (temporary / "report.md").write_text(
            _report(protocol, summary), encoding="utf-8"
        )
        _write_json(
            temporary / "runner-provenance.json",
            {
                "schema_version": 1,
                "runner": runner,
                "protocol_id": protocol["protocol_id"],
                "protocol_sha256": first_summary.get("protocol_sha256"),
                "source_artifact_manifest_sha256": _sha256(
                    source_manifest_path.read_bytes()
                ),
                "normalization": {
                    "process_score": None,
                    "combined_score": None,
                    "tool_counts": "native invocation starts only",
                    "usage": "native harness reports; accounting is not cross-harness comparable",
                },
            },
        )
        _write_json(
            temporary / "redaction-report.json",
            {
                "schema_version": 1,
                "method": "exact-root replacement plus high-confidence secret scan",
                "replacements": [
                    {"placeholder": placeholder, "occurrences": counts[placeholder]}
                    for placeholder in dict.fromkeys(
                        placeholder for _, placeholder in replacements
                    )
                ],
                "secret_patterns_checked": sorted(_SECRET_PATTERNS),
                "native_transcripts_exported": True,
                "provider_encrypted_payloads_redacted": counts[
                    _PROVIDER_ENCRYPTED_REDACTION
                ],
                "generated_cache_artifacts_omitted": omitted_generated_cache_artifacts,
                "worktree_vcs_artifacts_omitted": omitted_worktree_vcs_artifacts,
                "credential_values_exported": False,
                "private_raw_source_retained": True,
            },
        )

        for path in _files_below(temporary):
            raw = path.read_bytes()
            _reject_secret_material(path.relative_to(temporary), raw)
            for root_value, _ in replacements:
                if _contains_path_root(raw, root_value):
                    raise PilotEvidenceError(
                        f"redaction root remains in {path.relative_to(temporary)}"
                    )
        _write_public_manifest(temporary)
        destination_root.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temporary, destination_root)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return verify_pilot_bundle(destination_root)


def verify_pilot_bundle(bundle: str | Path) -> dict[str, Any]:
    """Verify exact public membership, hashes, nested manifests, and claims."""

    root = Path(bundle).expanduser().resolve()
    manifest = _load_json(root / "artifact-manifest.json", "public manifest")
    artifacts = _verify_public_manifest(root, manifest)
    actual = {
        path.relative_to(root).as_posix()
        for path in _files_below(root)
        if path.name != "artifact-manifest.json"
    }
    expected = {path.as_posix() for path in artifacts}
    if actual != expected:
        raise PilotEvidenceError(
            f"public membership mismatch: extra={sorted(actual - expected)}, "
            f"missing={sorted(expected - actual)}"
        )
    for nested in (root / "trials").glob("*/artifact-manifest.json"):
        _verify_public_manifest(nested.parent, _load_json(nested, "trial manifest"))
    summary = _load_json(root / "summary.json", "pilot summary")
    if summary.get("winner") is not None or summary.get("ranking_permitted") is not False:
        raise PilotEvidenceError("underpowered pilot cannot contain a winner or ranking")
    if summary.get("process_score") is not None or summary.get("combined_score") is not None:
        raise PilotEvidenceError("unevaluated process/combined scores must remain null")
    return {
        "status": "verified",
        "bundle": str(root),
        "artifact_count": len(artifacts),
        "manifest_sha256": _sha256((root / "artifact-manifest.json").read_bytes()),
    }


def export_season_bundle(
    source: str | Path,
    destination: str | Path,
    runner_repository: str | Path,
    project_roots: Iterable[str | Path] = (),
) -> dict[str, Any]:
    """Create an immutable, path-redacted public copy of a scored season."""

    source_supplied = Path(source).expanduser().absolute()
    source_root = source_supplied.resolve()
    destination_root = Path(destination).expanduser().resolve()
    runner_supplied = Path(runner_repository).expanduser().absolute()
    runner_root = runner_supplied.resolve()
    if not source_root.is_dir():
        raise PilotEvidenceError(f"source season does not exist: {source_root}")
    if destination_root.exists():
        raise PilotEvidenceError(
            f"destination already exists; season exports are immutable: {destination_root}"
        )
    if destination_root == source_root or source_root in destination_root.parents:
        raise PilotEvidenceError("destination cannot be inside the private source")

    established_project_roots = _season_project_roots(
        source_supplied, source_root, project_roots
    )
    source_manifest_path = source_root / "artifact-manifest.json"
    source_artifacts = _verify_private_manifest(
        source_root, _load_json(source_manifest_path, "source manifest")
    )
    protocol = _load_json(source_root / "protocol.json", "season protocol")
    manifest = _load_json(source_root / "season-manifest.json", "season manifest")
    first_summary = _load_json(source_root / "summary.json", "first-pass summary")
    runner = _runner_provenance(runner_root)
    replacements = _redaction_roots(
        source_supplied,
        source_root,
        runner_supplied,
        runner_root,
        project_roots=established_project_roots,
    )
    temporary = destination_root.with_name(destination_root.name + ".exporting")
    if temporary.exists():
        raise PilotEvidenceError(f"stale temporary export exists: {temporary}")
    temporary.mkdir(parents=True)
    counts = {placeholder: 0 for _, placeholder in replacements}
    counts[_PROVIDER_ENCRYPTED_REDACTION] = 0
    omitted_generated_cache_artifacts = 0
    omitted_worktree_vcs_artifacts = 0
    try:
        for relative in source_artifacts:
            if _is_generated_cache_artifact(relative):
                omitted_generated_cache_artifacts += 1
                continue
            if _is_worktree_vcs_artifact(relative):
                omitted_worktree_vcs_artifacts += 1
                continue
            source_path = source_root / relative
            destination_path = temporary / relative
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            sanitized, observed = _sanitize_bytes(source_path.read_bytes(), replacements)
            _reject_secret_material(relative, sanitized)
            destination_path.write_bytes(sanitized)
            for placeholder, count in observed.items():
                counts[placeholder] += count

        shutil.copy2(temporary / "summary.json", temporary / "summary.runner-first-pass.json")
        if (temporary / "leaderboard.md").is_file():
            shutil.copy2(
                temporary / "leaderboard.md",
                temporary / "leaderboard.runner-first-pass.md",
            )
        rows: list[dict[str, Any]] = []
        for result_path in sorted((temporary / "trials").glob("*/result.json")):
            row = _load_json(result_path, "season trial result")
            native_dir = result_path.parent / "native"
            if (
                (native_dir / "stdout.raw").is_file()
                and (native_dir / "execution.json").is_file()
            ):
                process, ledger = _normalize_process(row["harness_id"], native_dir)
                usage = _normalize_usage(row["harness_id"], native_dir)
            else:
                process = {
                    "status": "unavailable",
                    "native_observability": "no_native_execution",
                    "native_event_count": None,
                    "tool_invocation_count": None,
                    "elapsed_seconds": row.get("elapsed_seconds"),
                    "operator_interventions": row.get("intervention_count", 0),
                    "process_score": None,
                    "combined_score": None,
                    "cross_harness_comparability": "not available",
                }
                usage = {
                    "available": False,
                    "source": None,
                    "cross_harness_comparability": "not available",
                }
                ledger = []
            row["process_observations"] = process
            row["usage_normalized"] = usage
            row["process_score"] = None
            row["combined_score"] = None
            _write_json(result_path, row)
            process_dir = result_path.parent / "process"
            process_dir.mkdir(exist_ok=True)
            _write_json(process_dir / "observations.json", process)
            with (process_dir / "tool-invocations.jsonl").open(
                "w", encoding="utf-8"
            ) as handle:
                for event in ledger:
                    handle.write(json.dumps(event, sort_keys=True) + "\n")
            _write_json(result_path.parent / "usage-normalized.json", usage)
            _write_public_manifest(result_path.parent)
            rows.append(row)

        summary = aggregate_season(manifest, rows)
        summary.update(
            {
                "protocol_id": protocol["protocol_id"],
                "protocol_sha256": first_summary.get("protocol_sha256"),
                "completed_at": first_summary.get("updated_at"),
                "exported_at": _utc_now(),
                "claim_boundary": protocol["claim_boundary"],
                "process_score": None,
                "combined_score": None,
                "trial_rows": rows,
            }
        )
        _write_json(temporary / "summary.json", summary)
        with (temporary / "results.jsonl").open("w", encoding="utf-8") as handle:
            for row in sorted(rows, key=lambda item: (int(item["sequence"]), int(item.get("retry", 1)))):
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        leaderboard = {key: value for key, value in summary.items() if key != "trial_rows"}
        _write_json(temporary / "leaderboard.json", leaderboard)
        (temporary / "leaderboard.md").write_text(
            leaderboard_markdown(summary), encoding="utf-8"
        )
        _write_json(
            temporary / "runner-provenance.json",
            {
                "schema_version": 1,
                "runner": runner,
                "protocol_id": protocol["protocol_id"],
                "protocol_sha256": first_summary.get("protocol_sha256"),
                "source_artifact_manifest_sha256": _sha256(
                    source_manifest_path.read_bytes()
                ),
                "normalization": {
                    "process_score": None,
                    "combined_score": None,
                    "tool_counts": "native invocation starts where observable",
                    "usage": "native reports; accounting is not cross-harness comparable",
                },
            },
        )
        _write_json(
            temporary / "redaction-report.json",
            {
                "schema_version": 1,
                "method": "exact-root replacement plus high-confidence secret scan",
                "replacements": [
                    {"placeholder": placeholder, "occurrences": counts[placeholder]}
                    for placeholder in dict.fromkeys(
                        placeholder for _, placeholder in replacements
                    )
                ],
                "secret_patterns_checked": sorted(_SECRET_PATTERNS),
                "native_transcripts_exported": True,
                "provider_encrypted_payloads_redacted": counts[
                    _PROVIDER_ENCRYPTED_REDACTION
                ],
                "generated_cache_artifacts_omitted": omitted_generated_cache_artifacts,
                "worktree_vcs_artifacts_omitted": omitted_worktree_vcs_artifacts,
                "credential_values_exported": False,
                "private_raw_source_retained": True,
            },
        )
        for path in _files_below(temporary):
            raw = path.read_bytes()
            _reject_secret_material(path.relative_to(temporary), raw)
            for root_value, placeholder in replacements:
                if _contains_path_root(raw, root_value):
                    raise PilotEvidenceError(
                        f"{placeholder} redaction remains in {path.relative_to(temporary)}"
                    )
        _write_public_manifest(temporary)
        destination_root.parent.mkdir(parents=True, exist_ok=True)
        os.replace(temporary, destination_root)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return verify_season_bundle(destination_root)


def reexport_public_season(
    source: str | Path, destination: str | Path, project_roots: Iterable[str] = ()
) -> dict[str, Any]:
    """Create a redacted sibling copy of an already-published season."""

    source_root = Path(source).expanduser().resolve()
    destination_root = Path(destination).expanduser().resolve()
    if destination_root.parent != source_root.parent:
        raise PilotEvidenceError("replacement season must sit beside its predecessor")
    if destination_root.exists():
        raise PilotEvidenceError(f"replacement season is immutable: {destination_root}")
    verify_season_bundle(source_root)
    source_manifest = _load_json(
        source_root / "artifact-manifest.json", "source season manifest"
    )
    source_artifacts = _verify_public_manifest(source_root, source_manifest)
    if any(path.name == "artifact-manifest.json" for path in source_artifacts):
        raise PilotEvidenceError("nested artifact manifests are not season members")
    trial_manifest_dirs = [
        path.parent.relative_to(source_root)
        for path in sorted((source_root / "trials").glob("*/artifact-manifest.json"))
    ]
    roots = list(project_roots)
    if not roots:
        raise PilotEvidenceError("at least one established project root is required")
    replacements = sorted(
        ((str(root), "<PROJECT_ROOT>") for root in roots),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    temporary = destination_root.with_name(destination_root.name + ".exporting")
    if temporary.exists():
        raise PilotEvidenceError(f"stale temporary export exists: {temporary}")
    project_root_count = 0
    try:
        temporary.mkdir(parents=True)
        for relative in source_artifacts:
            source_path = source_root / relative
            path = temporary / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            sanitized, counts = _sanitize_bytes(source_path.read_bytes(), replacements)
            project_root_count += counts.get("<PROJECT_ROOT>", 0)
            _reject_secret_material(relative, sanitized)
            if any(_contains_path_root(sanitized, root) for root in roots):
                raise PilotEvidenceError(
                    f"project root redaction remains in {relative}"
                )
            path.write_bytes(sanitized)
        redaction_path = temporary / "redaction-report.json"
        redaction_report = _load_json(redaction_path, "redaction report")
        replacement_counts: dict[str, int] = {}
        for row in redaction_report.get("replacements", []):
            placeholder = row.get("placeholder")
            replacement_counts[placeholder] = (
                replacement_counts.get(placeholder, 0) + row.get("occurrences", 0)
            )
        replacement_counts["<PROJECT_ROOT>"] = (
            replacement_counts.get("<PROJECT_ROOT>", 0) + project_root_count
        )
        redaction_report["replacements"] = [
            {"placeholder": placeholder, "occurrences": count}
            for placeholder, count in replacement_counts.items()
        ]
        _write_json(redaction_path, redaction_report)
        for relative in trial_manifest_dirs:
            _write_public_manifest(temporary / relative)
        manifest = _load_json(temporary / "season-manifest.json", "season manifest")
        manifest["publication"] = {
            "exporter": "highlander.hb_evidence.reexport_public_season",
            "exporter_version": 1,
            "predecessor_bundle": source_root.name,
            "predecessor_manifest_sha256": _sha256(
                (source_root / "artifact-manifest.json").read_bytes()
            ),
        }
        _write_json(temporary / "season-manifest.json", manifest)
        _assert_public_copy_redacted(temporary, roots)
        _write_sealed_manifest(temporary)
        os.replace(temporary, destination_root)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return verify_season_bundle(destination_root)


def _assert_public_copy_redacted(root: Path, project_roots: Iterable[str]) -> None:
    for path in _files_below(root):
        raw = path.read_bytes()
        relative = path.relative_to(root)
        _reject_secret_material(relative, raw)
        for project_root in project_roots:
            if _contains_path_root(raw, project_root):
                raise PilotEvidenceError(
                    f"project root redaction remains in {relative}"
                )


def verify_season_bundle(bundle: str | Path) -> dict[str, Any]:
    """Verify membership, hashes, deterministic aggregation, and score boundaries."""

    root = Path(bundle).expanduser().resolve()
    artifacts = _verify_public_manifest(
        root, _load_json(root / "artifact-manifest.json", "public manifest")
    )
    actual = {
        path.relative_to(root).as_posix()
        for path in _files_below(root)
        if path.name != "artifact-manifest.json"
    }
    expected = {path.as_posix() for path in artifacts}
    if actual != expected:
        raise PilotEvidenceError(
            f"public membership mismatch: extra={sorted(actual - expected)}, "
            f"missing={sorted(expected - actual)}"
        )
    for nested in (root / "trials").glob("*/artifact-manifest.json"):
        _verify_public_manifest(nested.parent, _load_json(nested, "trial manifest"))
    manifest = _load_json(root / "season-manifest.json", "season manifest")
    rows = [
        json.loads(line)
        for line in (root / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for row in rows:
        if row.get("process_score") is not None or row.get("combined_score") is not None:
            raise PilotEvidenceError("unevaluated process and combined scores must be null")
    observed = aggregate_season(manifest, rows)
    published = _load_json(root / "leaderboard.json", "season leaderboard")
    for key in ("season_id", "pack_id", "status", "ranking_contract", "contenders"):
        if published.get(key) != observed.get(key):
            raise PilotEvidenceError(f"published leaderboard drifted at {key}")
    return {
        "status": "verified",
        "bundle": str(root),
        "artifact_count": len(artifacts),
        "manifest_sha256": _sha256((root / "artifact-manifest.json").read_bytes()),
        "season_status": observed["status"],
    }


CORRECTION_MANIFEST = "correction-manifest.json"
RECLASSIFICATION_LEDGER = "reclassifications.jsonl"
_CORRECTION_LEADERBOARD_KEYS = (
    "season_id",
    "pack_id",
    "status",
    "ranking_contract",
    "contenders",
    "reclassifications",
)


def audit_season(bundle: str | Path) -> dict[str, Any]:
    """List every valid run in a verified season that the trial-health check demotes."""

    root = Path(bundle).expanduser().resolve()
    verified = verify_season_bundle(root)
    candidates = []
    for row in _json_lines(root / "results.jsonl"):
        if row.get("qualification") != "valid":
            continue
        artifact = str(row.get("artifact_path") or "")
        issue = assess_trial_health(str(row["harness_id"]), root / artifact / "native")
        if issue is None:
            continue
        candidates.append(
            {
                "run_id": row["run_id"],
                "harness_id": row["harness_id"],
                "task_id": row["task_id"],
                "attempt": row["attempt"],
                "outcome_score": row.get("outcome_score"),
                "invalid_reason": issue.reason,
                "detail": issue.detail,
                "evidence": {
                    "path": f"{artifact}/native/{issue.file}",
                    "line": issue.line,
                    "text": issue.text,
                },
            }
        )
    counts: dict[str, dict[str, int]] = {}
    for candidate in candidates:
        reasons = counts.setdefault(candidate["harness_id"], {})
        reasons[candidate["invalid_reason"]] = reasons.get(candidate["invalid_reason"], 0) + 1
    return {
        "season_id": _load_json(root / "season-manifest.json", "season manifest")["season_id"],
        "bundle": str(root),
        "manifest_sha256": verified["manifest_sha256"],
        "demoted_run_count": len(candidates),
        "counts": counts,
        "runs": candidates,
    }


def export_correction_bundle(season: str | Path, output: str | Path) -> dict[str, Any]:
    """Write a sibling correction bundle; the published season stays byte-identical."""

    source = Path(season).expanduser().resolve()
    destination = Path(output).expanduser().resolve()
    if destination.parent != source.parent:
        raise PilotEvidenceError("a correction bundle must sit beside its season bundle")
    if destination.exists():
        raise PilotEvidenceError(f"correction bundle is immutable: {destination}")
    audit = audit_season(source)
    if not audit["runs"]:
        raise PilotEvidenceError("the trial-health check demotes no run; nothing to correct")
    season_id = audit["season_id"]
    ledger = [
        {
            "schema_version": 1,
            "season_id": season_id,
            "run_id": run["run_id"],
            "harness_id": run["harness_id"],
            "task_id": run["task_id"],
            "attempt": run["attempt"],
            "from_qualification": "valid",
            "to_qualification": "invalid",
            "original_outcome_score": run["outcome_score"],
            "invalid_reason": run["invalid_reason"],
            "detail": run["detail"],
            "evidence": run["evidence"],
            "check": "highlander/trial_health.py",
        }
        for run in audit["runs"]
    ]
    correction = {
        "schema_version": 1,
        "correction_id": destination.name,
        "season_id": season_id,
        "original_bundle": source.name,
        "original_manifest_sha256": audit["manifest_sha256"],
        "reclassification_ledger": RECLASSIFICATION_LEDGER,
        "reclassified_run_count": len(ledger),
        "reason": (
            "These runs were published as valid because the harness exited 0 and "
            "the oracle scored the workspace, but the harness's own output shows it "
            "never got to work. The trial-health check names each reason; the "
            "original rows and bytes are unchanged."
        ),
    }
    destination.mkdir()
    try:
        (destination / RECLASSIFICATION_LEDGER).write_text(
            "".join(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n" for entry in ledger),
            encoding="utf-8",
        )
        _write_json(destination / CORRECTION_MANIFEST, correction)
        summary = _correction_summary(source, ledger)
        published = _load_json(source / "leaderboard.json", "season leaderboard")
        summary.update(
            {
                "protocol_id": published.get("protocol_id"),
                "protocol_sha256": published.get("protocol_sha256"),
                "claim_boundary": published.get("claim_boundary"),
                "process_score": None,
                "combined_score": None,
                "correction": {
                    "correction_id": correction["correction_id"],
                    "original_bundle": correction["original_bundle"],
                    "original_manifest_sha256": correction["original_manifest_sha256"],
                },
            }
        )
        _write_json(destination / "leaderboard.json", summary)
        (destination / "leaderboard.md").write_text(
            leaderboard_markdown(summary), encoding="utf-8"
        )
        _write_sealed_manifest(destination)
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return verify_correction_bundle(destination)


def reexport_correction_bundle(
    source_correction: str | Path,
    replacement_season: str | Path,
    destination: str | Path,
    project_roots: Iterable[str] = (),
) -> dict[str, Any]:
    """Copy a verified correction and bind it to its redacted replacement season."""

    source_root = Path(source_correction).expanduser().resolve()
    season_root = Path(replacement_season).expanduser().resolve()
    destination_root = Path(destination).expanduser().resolve()
    if destination_root.parent != season_root.parent:
        raise PilotEvidenceError("replacement correction must sit beside its season")
    if destination_root.exists():
        raise PilotEvidenceError(f"replacement correction is immutable: {destination_root}")
    verify_correction_bundle(source_root)
    verify_season_bundle(season_root)
    source_manifest = _load_json(
        source_root / "artifact-manifest.json", "source correction seal"
    )
    source_artifacts = _verify_public_manifest(source_root, source_manifest)
    if any(path.name == "artifact-manifest.json" for path in source_artifacts):
        raise PilotEvidenceError("nested artifact manifests are not correction members")
    roots = list(project_roots)
    if not roots:
        raise PilotEvidenceError("at least one established project root is required")
    replacements = sorted(
        ((str(root), "<PROJECT_ROOT>") for root in roots),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    predecessor_correction_manifest_sha256 = _sha256(
        (source_root / CORRECTION_MANIFEST).read_bytes()
    )
    temporary = destination_root.with_name(destination_root.name + ".exporting")
    if temporary.exists():
        raise PilotEvidenceError(f"stale temporary export exists: {temporary}")
    project_root_count = 0
    try:
        temporary.mkdir(parents=True)
        for relative in source_artifacts:
            source_path = source_root / relative
            path = temporary / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            sanitized, counts = _sanitize_bytes(source_path.read_bytes(), replacements)
            project_root_count += counts.get("<PROJECT_ROOT>", 0)
            _reject_secret_material(relative, sanitized)
            if any(_contains_path_root(sanitized, root) for root in roots):
                raise PilotEvidenceError(
                    f"project root redaction remains in {relative}"
                )
            path.write_bytes(sanitized)
        correction = _load_json(temporary / CORRECTION_MANIFEST, "correction manifest")
        correction.update(
            {
                "correction_id": destination_root.name,
                "exporter": "highlander.hb_evidence.reexport_correction_bundle",
                "exporter_version": 1,
                "original_bundle": season_root.name,
                "original_manifest_sha256": _sha256(
                    (season_root / "artifact-manifest.json").read_bytes()
                ),
                "predecessor_correction_bundle": source_root.name,
                "predecessor_correction_manifest_sha256": (
                    predecessor_correction_manifest_sha256
                ),
            }
        )
        correction["redaction_report"] = {
            "method": "verified public-copy root replacement",
            "replacements": [
                {"placeholder": "<PROJECT_ROOT>", "occurrences": project_root_count}
            ],
        }
        _write_json(temporary / CORRECTION_MANIFEST, correction)
        ledger = load_jsonl(temporary / RECLASSIFICATION_LEDGER)
        summary = _correction_summary(season_root, ledger)
        published = _load_json(season_root / "leaderboard.json", "season leaderboard")
        summary.update(
            {
                "protocol_id": published.get("protocol_id"),
                "protocol_sha256": published.get("protocol_sha256"),
                "claim_boundary": published.get("claim_boundary"),
                "process_score": None,
                "combined_score": None,
                "correction": {
                    "correction_id": correction["correction_id"],
                    "original_bundle": correction["original_bundle"],
                    "original_manifest_sha256": correction["original_manifest_sha256"],
                },
            }
        )
        _write_json(temporary / "leaderboard.json", summary)
        (temporary / "leaderboard.md").write_text(
            leaderboard_markdown(summary), encoding="utf-8"
        )
        _assert_public_copy_redacted(temporary, roots)
        _write_sealed_manifest(temporary)
        os.replace(temporary, destination_root)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return verify_correction_bundle(destination_root)


def verify_correction_bundle(bundle: str | Path) -> dict[str, Any]:
    """Verify a correction against its untouched original and its own seal."""

    root = Path(bundle).expanduser().resolve()
    artifacts = _verify_public_manifest(
        root, _load_json(root / "artifact-manifest.json", "correction manifest seal")
    )
    actual = {
        path.relative_to(root).as_posix()
        for path in _files_below(root)
        if path.name != "artifact-manifest.json"
    }
    if actual != {path.as_posix() for path in artifacts}:
        raise PilotEvidenceError("correction membership mismatch")
    correction = _load_json(root / CORRECTION_MANIFEST, "correction manifest")
    original_name = correction.get("original_bundle")
    if (
        correction.get("schema_version") != 1
        or not isinstance(original_name, str)
        or Path(original_name).name != original_name
        or original_name in {"", ".", ".."}
        or correction.get("reclassification_ledger") != RECLASSIFICATION_LEDGER
    ):
        raise PilotEvidenceError("correction manifest is invalid")
    source = root.parent / original_name
    original = verify_season_bundle(source)
    if original["manifest_sha256"] != correction.get("original_manifest_sha256"):
        raise PilotEvidenceError("original season bundle changed after its correction")
    try:
        ledger = load_jsonl(root / RECLASSIFICATION_LEDGER)
    except SeasonError as exc:
        raise PilotEvidenceError(f"reclassification ledger is unreadable: {exc}") from exc
    if correction.get("reclassified_run_count") != len(ledger):
        raise PilotEvidenceError("correction manifest miscounts its ledger")
    rows = {row["run_id"]: row for row in _json_lines(source / "results.jsonl")}
    for entry in ledger:
        row = rows.get(entry.get("run_id"))
        if row is None:
            raise PilotEvidenceError(f"ledger names an unknown run: {entry.get('run_id')}")
        for field in ("harness_id", "task_id", "attempt"):
            if entry.get(field) != row.get(field):
                raise PilotEvidenceError(f"ledger {field} disagrees with run {row['run_id']}")
        if entry.get("original_outcome_score") != row.get("outcome_score"):
            raise PilotEvidenceError(f"ledger score disagrees with run {row['run_id']}")
        _verify_ledger_evidence(source, entry, f"{row['artifact_path']}/native/")
    observed = _correction_summary(source, ledger)
    published = _load_json(root / "leaderboard.json", "corrected leaderboard")
    for key in _CORRECTION_LEADERBOARD_KEYS:
        if published.get(key) != observed.get(key):
            raise PilotEvidenceError(f"corrected leaderboard drifted at {key}")
    if (root / "leaderboard.md").read_text(encoding="utf-8") != leaderboard_markdown(observed):
        raise PilotEvidenceError("corrected leaderboard markdown drifted")
    return {
        "status": "verified",
        "bundle": str(root),
        "artifact_count": len(artifacts),
        "manifest_sha256": _sha256((root / "artifact-manifest.json").read_bytes()),
        "original_bundle": original_name,
        "original_manifest_sha256": original["manifest_sha256"],
        "reclassified_run_count": len(ledger),
        "season_status": observed["status"],
    }


def _correction_summary(source: Path, ledger: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = _load_json(source / "season-manifest.json", "season manifest")
    try:
        return aggregate_season(manifest, _json_lines(source / "results.jsonl"), ledger)
    except SeasonError as exc:
        raise PilotEvidenceError(f"reclassification ledger rejected: {exc}") from exc


def _verify_ledger_evidence(source: Path, entry: dict[str, Any], native_prefix: str) -> None:
    evidence = entry.get("evidence")
    if not isinstance(evidence, dict):
        raise PilotEvidenceError(f"ledger entry lacks evidence: {entry.get('run_id')}")
    relative = Path(str(evidence.get("path", "")))
    line = evidence.get("line")
    if relative.is_absolute() or ".." in relative.parts or not isinstance(line, int) or line < 1:
        raise PilotEvidenceError(f"ledger evidence path is unsafe: {entry.get('run_id')}")
    if not relative.as_posix().startswith(native_prefix):
        raise PilotEvidenceError(
            f"ledger evidence lies outside the run's own trial: {entry.get('run_id')}"
        )
    path = source / relative
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    text = str(evidence.get("text", ""))
    observed = lines[line - 1].strip() if line <= len(lines) else ""
    matches = (
        observed.startswith(text.removesuffix("…"))
        if text.endswith("…")
        else observed == text
    )
    if not text or not matches:
        raise PilotEvidenceError(f"ledger evidence line not found: {entry.get('run_id')}")


def _write_sealed_manifest(root: Path) -> None:
    artifacts = []
    for path in _files_below(root):
        if path.name == "artifact-manifest.json":
            continue
        raw = path.read_bytes()
        artifacts.append(
            {"path": path.relative_to(root).as_posix(), "sha256": _sha256(raw), "bytes": len(raw)}
        )
    _write_json(root / "artifact-manifest.json", {"schema_version": 1, "artifacts": artifacts})


def _normalize_process(
    harness_id: str, native_dir: Path
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stdout = (native_dir / "stdout.raw").read_text(
        encoding="utf-8", errors="replace"
    )
    execution = _load_json(native_dir / "execution.json", "native execution")
    event_count = 0
    ledger: list[dict[str, Any]] = []
    for line_number, line in enumerate(stdout.splitlines(), 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        event_count += 1
        event = _tool_invocation(harness_id, row, line_number)
        if event:
            ledger.append(event)
    observable = harness_id != "hermes"
    return (
        {
            "status": "observed_not_scored",
            "native_observability": "event_stream" if observable else "final_response_only",
            "native_event_count": event_count if observable else None,
            "tool_invocation_count": len(ledger) if observable else None,
            "elapsed_seconds": execution.get("elapsed_seconds"),
            "operator_interventions": execution.get("operator_interventions", 0),
            "process_score": None,
            "combined_score": None,
            "cross_harness_comparability": "limited by native event semantics",
        },
        ledger,
    )


def _tool_invocation(
    harness_id: str, row: dict[str, Any], line_number: int
) -> dict[str, Any] | None:
    event_type = str(row.get("type", ""))
    tool_kind: Any = None
    if harness_id in {"omp", "atomic"} and event_type == "tool_execution_start":
        tool_kind = row.get("toolName") or row.get("tool_name") or "tool"
    elif harness_id == "opencode" and event_type == "tool_use":
        part = row.get("part")
        tool_kind = (
            part.get("tool") or part.get("toolName") or part.get("type")
            if isinstance(part, dict)
            else row.get("tool") or "tool"
        )
    elif harness_id == "codex" and event_type == "item.started":
        item = row.get("item")
        if isinstance(item, dict) and item.get("type") in CODEX_TOOL_ITEM_TYPES:
            tool_kind = item.get("type")
    if tool_kind is None:
        return None
    return {"line": line_number, "event_type": event_type, "tool_kind": tool_kind}


def _normalize_usage(harness_id: str, native_dir: Path) -> dict[str, Any]:
    records = _json_lines(native_dir / "stdout.raw")
    base: dict[str, Any] = {
        "available": False,
        "source": None,
        "api_calls": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "reasoning_tokens": None,
        "total_tokens": None,
        "models": [],
        "providers": [],
        "cost_usd": None,
        "cost_status": "not_available",
        "cross_harness_comparability": "not comparable; native accounting semantics differ",
    }
    if harness_id == "hermes":
        usage_path = native_dir / "usage.json"
        if not usage_path.is_file():
            return base
        row = _load_json(usage_path, "Hermes usage")
        return {
            **base,
            "available": True,
            "source": "hermes_native_usage_file",
            "api_calls": row.get("api_calls"),
            "input_tokens": row.get("input_tokens"),
            "output_tokens": row.get("output_tokens"),
            "cache_read_tokens": row.get("cache_read_tokens"),
            "cache_write_tokens": row.get("cache_write_tokens"),
            "reasoning_tokens": row.get("reasoning_tokens"),
            "total_tokens": row.get("total_tokens"),
            "models": [row["model"]] if row.get("model") else [],
            "providers": [row["provider"]] if row.get("provider") else [],
            "cost_usd": row.get("estimated_cost_usd"),
            "cost_status": "native_report_says_no_cost_source",
        }
    if harness_id == "codex":
        usages = [row.get("usage") for row in records if row.get("type") == "turn.completed"]
        usage = next((row for row in reversed(usages) if isinstance(row, dict)), None)
        if not usage:
            return base
        return {
            **base,
            "available": True,
            "source": "codex_turn_completed",
            "api_calls": None,
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cache_read_tokens": usage.get("cached_input_tokens"),
            "cache_write_tokens": usage.get("cache_write_input_tokens"),
            "reasoning_tokens": usage.get("reasoning_output_tokens"),
            "total_tokens": _sum_optional(
                usage.get("input_tokens"), usage.get("output_tokens")
            ),
        }
    if harness_id == "opencode":
        token_rows = []
        costs = []
        for row in records:
            if row.get("type") != "step_finish" or not isinstance(row.get("part"), dict):
                continue
            part = row["part"]
            if isinstance(part.get("tokens"), dict):
                token_rows.append(part["tokens"])
            if isinstance(part.get("cost"), (int, float)):
                costs.append(float(part["cost"]))
        if not token_rows:
            return base
        return {
            **base,
            "available": True,
            "source": "opencode_step_finish",
            "api_calls": len(token_rows),
            "input_tokens": sum(int(row.get("input", 0) or 0) for row in token_rows),
            "output_tokens": sum(int(row.get("output", 0) or 0) for row in token_rows),
            "cache_read_tokens": sum(
                int((row.get("cache") or {}).get("read", 0) or 0)
                for row in token_rows
            ),
            "cache_write_tokens": sum(
                int((row.get("cache") or {}).get("write", 0) or 0)
                for row in token_rows
            ),
            "reasoning_tokens": sum(
                int(row.get("reasoning", 0) or 0) for row in token_rows
            ),
            "total_tokens": sum(int(row.get("total", 0) or 0) for row in token_rows),
            "cost_usd": round(sum(costs), 8) if costs else None,
            "cost_status": "native_value_not_subscription_comparable",
        }
    if harness_id not in {"omp", "atomic"}:
        return base
    usage_rows = []
    models: set[str] = set()
    providers: set[str] = set()
    for row in records:
        if row.get("type") != "message_end" or not isinstance(row.get("message"), dict):
            continue
        message = row["message"]
        usage = message.get("usage")
        if message.get("role") == "assistant" and isinstance(usage, dict):
            usage_rows.append(usage)
            if message.get("model"):
                models.add(str(message["model"]))
            if message.get("provider"):
                providers.add(str(message["provider"]))
    if not usage_rows:
        return base
    costs = [
        float((row.get("cost") or {}).get("total", 0) or 0) for row in usage_rows
    ]
    return {
        **base,
        "available": True,
        "source": "omp_assistant_message_end",
        "api_calls": len(usage_rows),
        "input_tokens": sum(int(row.get("input", 0) or 0) for row in usage_rows),
        "output_tokens": sum(int(row.get("output", 0) or 0) for row in usage_rows),
        "cache_read_tokens": sum(int(row.get("cacheRead", 0) or 0) for row in usage_rows),
        "cache_write_tokens": sum(int(row.get("cacheWrite", 0) or 0) for row in usage_rows),
        "reasoning_tokens": sum(int(row.get("reasoningTokens", 0) or 0) for row in usage_rows),
        "total_tokens": sum(int(row.get("totalTokens", 0) or 0) for row in usage_rows),
        "models": sorted(models),
        "providers": sorted(providers),
        "cost_usd": round(sum(costs), 8),
        "cost_status": "harness_estimate_not_subscription_comparable",
    }


def _aggregate(protocol: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    expected = int(protocol["attempts_per_harness_task"])
    harness_ids = {str(row["id"]) for row in protocol.get("harnesses", [])}
    harness_ids.update(str(row["harness_id"]) for row in rows)
    output = []
    for harness_id in sorted(harness_ids):
        lane = [row for row in rows if str(row["harness_id"]) == harness_id]
        valid = [row for row in lane if row.get("qualification") == "valid"]
        scores = [float(row["outcome_score"]) for row in valid]
        processes = [row.get("process_observations") for row in valid]
        processes = [row for row in processes if isinstance(row, dict)]
        elapsed = [
            float(row["elapsed_seconds"])
            for row in processes
            if isinstance(row.get("elapsed_seconds"), (int, float))
        ]
        tool_counts = [
            int(row["tool_invocation_count"])
            for row in processes
            if isinstance(row.get("tool_invocation_count"), int)
        ]
        output.append(
            {
                "harness_id": harness_id,
                "expected_trials": expected,
                "valid_trials": len(valid),
                "invalid_trials": sum(row.get("qualification") == "invalid" for row in lane),
                "unavailable_trials": sum(
                    row.get("qualification") == "unavailable" for row in lane
                ),
                "mean_outcome": round(statistics.fmean(scores), 4) if scores else None,
                "population_stddev": round(statistics.pstdev(scores), 4) if scores else None,
                "sample_stddev": round(statistics.stdev(scores), 4)
                if len(scores) > 1
                else None,
                "minimum_outcome": min(scores) if scores else None,
                "maximum_outcome": max(scores) if scores else None,
                "mean_elapsed_seconds": round(statistics.fmean(elapsed), 3)
                if elapsed
                else None,
                "tool_invocations_observed_total": sum(tool_counts)
                if tool_counts
                else None,
                "tool_observation_coverage": f"{len(tool_counts)}/{len(valid)}",
                "operator_interventions": sum(
                    int(row.get("operator_interventions", 0) or 0) for row in lane
                ),
            }
        )
    return {
        "claim_status": "underpowered_single_task_pilot",
        "winner": None,
        "ranking_permitted": False,
        "process_score": None,
        "combined_score": None,
        "harnesses": output,
    }


def _report(protocol: dict[str, Any], summary: dict[str, Any]) -> str:
    lines = [
        f"# {protocol['protocol_id']}",
        "",
        f"Protocol SHA-256: `{summary.get('protocol_sha256')}`",
        "",
        "> Claim boundary: one deterministic hard task with three repeats per available "
        "host-isolated harness. This pilot does not declare a winner or generalize across tasks.",
        "",
        "Process and combined scores were not evaluated. Native process and usage facts are retained separately and are not assumed cross-harness comparable.",
        "",
        "| Harness | Trials | Scores | Mean | Population σ | Mean seconds | Observed tool invocations |",
        "|---|---:|---|---:|---:|---:|---:|",
    ]
    trial_rows = summary["trial_rows"]
    for harness in summary["harnesses"]:
        scores = [
            row.get("outcome_score")
            for row in trial_rows
            if row.get("harness_id") == harness["harness_id"]
            and row.get("qualification") == "valid"
        ]
        lines.append(
            f"| {harness['harness_id']} | {harness['valid_trials']} valid / "
            f"{harness['invalid_trials']} invalid / {harness['unavailable_trials']} unavailable | "
            f"{', '.join(str(score) for score in scores) or '—'} | "
            f"{_cell(harness['mean_outcome'])} | {_cell(harness['population_stddev'])} | "
            f"{_cell(harness['mean_elapsed_seconds'])} | "
            f"{_cell(harness['tool_invocations_observed_total'])} "
            f"({harness['tool_observation_coverage']}) |"
        )
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "- OpenCode and Hermes were highly repeatable on this task; OMP was somewhat lower and more variable.",
            "- Codex completed two excellent solutions but one valid migration failed with a foreign-key error, producing high variance.",
            "- NanoBot was unavailable because no qualified dedicated host OAuth profile existed; it was not scored zero.",
            "- The next highest-evidence run is the same frozen four-harness control across the remaining 11 DevHard tasks, after a clean-room auth lane is requalified or explicitly retained as a separate host stratum.",
            "",
        ]
    )
    return "\n".join(lines)


def _verify_private_manifest(root: Path, manifest: dict[str, Any]) -> list[Path]:
    if manifest.get("schema_version") != 1 or not isinstance(manifest.get("files"), list):
        raise PilotEvidenceError("private pilot manifest is invalid")
    return _verify_records(root, manifest["files"])


def _verify_public_manifest(root: Path, manifest: dict[str, Any]) -> list[Path]:
    if manifest.get("schema_version") != 1 or not isinstance(
        manifest.get("artifacts"), list
    ):
        raise PilotEvidenceError("public pilot manifest is invalid")
    return _verify_records(root, manifest["artifacts"])


def _verify_records(root: Path, records: list[Any]) -> list[Path]:
    paths = []
    seen = set()
    for index, record in enumerate(records):
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            raise PilotEvidenceError(f"manifest entry {index} is invalid")
        relative = Path(record["path"])
        if relative.is_absolute() or ".." in relative.parts or relative.as_posix() in seen:
            raise PilotEvidenceError(f"unsafe or duplicate manifest path: {relative}")
        seen.add(relative.as_posix())
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise PilotEvidenceError(f"manifested artifact is missing: {relative}")
        raw = path.read_bytes()
        if record.get("sha256") != _sha256(raw) or record.get("bytes") != len(raw):
            raise PilotEvidenceError(f"manifested artifact changed: {relative}")
        paths.append(relative)
    return paths


def _write_public_manifest(root: Path) -> None:
    artifacts = []
    for path in _files_below(root):
        if path.name == "artifact-manifest.json":
            continue
        raw = path.read_bytes()
        artifacts.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": _sha256(raw),
                "bytes": len(raw),
            }
        )
    _write_json(
        root / "artifact-manifest.json",
        {"schema_version": 1, "generated_at": _utc_now(), "artifacts": artifacts},
    )


def _runner_provenance(root: Path) -> dict[str, Any]:
    if not (root / ".git").exists():
        raise PilotEvidenceError(f"runner is not a Git worktree: {root}")
    commit = _git(root, "rev-parse", "HEAD")
    status = _git(root, "status", "--porcelain", "--untracked-files=all")
    if status:
        raise PilotEvidenceError("runner must be clean for commit-bound export")
    return {"commit": commit, "worktree_clean": True, "repository": "<RUNNER_ROOT>"}


def _season_project_roots(
    source_supplied: Path,
    source_root: Path,
    explicit_roots: Iterable[str | Path],
) -> list[str]:
    roots: dict[str, None] = {}
    for source in (source_supplied, source_root):
        parts = source.parts
        for index in range(len(parts) - 2):
            if parts[index : index + 2] == (".highlander", "runs"):
                root = Path(*parts[:index])
                if root.is_absolute():
                    roots.setdefault(str(root), None)
    for explicit in explicit_roots:
        value = str(explicit)
        if "<HOME>" in value:
            normalized = value.rstrip("/")
            roots.setdefault(normalized, None)
            roots.setdefault(
                normalized.replace("<HOME>", str(Path.home()), 1), None
            )
            continue
        root = Path(explicit).expanduser().absolute()
        if not root.is_dir():
            raise PilotEvidenceError("explicit project root is not a directory")
        roots.setdefault(str(root), None)
        roots.setdefault(str(root.resolve()), None)
    if not roots:
        raise PilotEvidenceError(
            "cannot establish a project root; use --project-root for a nonstandard layout"
        )
    return sorted(roots, key=len, reverse=True)


def _redaction_roots(
    *paths: Path, project_roots: Iterable[str] = ()
) -> list[tuple[str, str]]:
    candidates = [
        (str(paths[0]), "<SOURCE_EVIDENCE_ROOT>"),
        (str(paths[1]), "<SOURCE_EVIDENCE_ROOT>"),
        (str(paths[2]), "<RUNNER_ROOT>"),
        (str(paths[3]), "<RUNNER_ROOT>"),
        *((root, "<PROJECT_ROOT>") for root in project_roots),
        (str(Path.home()), "<HOME>"),
    ]
    selected: dict[str, str] = {}
    for value, placeholder in candidates:
        selected.setdefault(value.rstrip("/") if value != "/" else value, placeholder)
        if str(Path.home()) in value:
            alias = value.replace(str(Path.home()), "<HOME>")
            if alias != placeholder:
                selected.setdefault(alias, placeholder)
    return sorted(selected.items(), key=lambda item: len(item[0]), reverse=True)


def _path_root_pattern(value: str | bytes) -> re.Pattern[str] | re.Pattern[bytes]:
    continuation = r"(?![\w-]|\.[\w-])"
    if isinstance(value, bytes):
        continuation = continuation.encode("ascii")
    return re.compile(re.escape(value) + continuation)


def _contains_path_root(raw: bytes, value: str) -> bool:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _path_root_pattern(value.encode("utf-8")).search(raw) is not None
    return _path_root_pattern(value).search(text) is not None


def _sanitize_bytes(
    raw: bytes, replacements: Iterable[tuple[str, str]]
) -> tuple[bytes, dict[str, int]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw, {}
    counts: dict[str, int] = {}
    for value, placeholder in replacements:
        pattern = _path_root_pattern(value)
        text, count = pattern.subn(lambda _: placeholder, text)
        counts[placeholder] = counts.get(placeholder, 0) + count
    text, encrypted_count = _PROVIDER_ENCRYPTED_FIELD.subn(
        lambda match: (
            match.group("prefix")
            + _PROVIDER_ENCRYPTED_REDACTION
            + match.group("suffix")
        ),
        text,
    )
    counts[_PROVIDER_ENCRYPTED_REDACTION] = encrypted_count
    return text.encode("utf-8"), counts


def _is_generated_cache_artifact(relative: Path) -> bool:
    return (
        relative.suffix == ".pyc"
        or bool(_GENERATED_CACHE_PARTS.intersection(relative.parts))
    )


def _is_worktree_vcs_artifact(relative: Path) -> bool:
    return ".git" in relative.parts


def _reject_secret_material(path: Path, raw: bytes) -> None:
    for name, pattern in _SECRET_PATTERNS.items():
        if pattern.search(raw):
            raise PilotEvidenceError(f"{name} pattern found in {path}")


def _json_lines(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _files_below(root: Path) -> list[Path]:
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise PilotEvidenceError(f"symbolic link is not publishable: {path}")
        if path.is_file():
            files.append(path)
    return files


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PilotEvidenceError(f"cannot read {label}: {path}") from exc
    if not isinstance(value, dict):
        raise PilotEvidenceError(f"{label} must be a JSON object")
    return value


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sum_optional(*values: Any) -> int | None:
    numbers = [int(value) for value in values if isinstance(value, (int, float))]
    return sum(numbers) if numbers else None


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _cell(value: object) -> str:
    return "—" if value is None else str(value)
