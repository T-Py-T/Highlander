#!/usr/bin/env python3
"""Export or verify sanitized HarnessBench pilot and season evidence."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from highlander.hb_evidence import (  # noqa: E402
    PilotEvidenceError,
    audit_season,
    export_correction_bundle,
    export_pilot_bundle,
    export_season_bundle,
    reexport_correction_bundle,
    reexport_public_season,
    verify_correction_bundle,
    verify_pilot_bundle,
    verify_season_bundle,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export")
    export.add_argument("--source", required=True)
    export.add_argument("--output", required=True)
    export.add_argument("--runner-repository", default=str(ROOT))
    verify = sub.add_parser("verify")
    verify.add_argument("bundle")
    export_season = sub.add_parser("export-season")
    export_season.add_argument("--source", required=True)
    export_season.add_argument("--output", required=True)
    export_season.add_argument("--runner-repository", default=str(ROOT))
    export_season.add_argument("--project-root", action="append", default=[])
    reexport_season = sub.add_parser("reexport-season")
    reexport_season.add_argument("--source", required=True)
    reexport_season.add_argument("--output", required=True)
    reexport_season.add_argument("--project-root", action="append", required=True)
    reexport_correction = sub.add_parser("reexport-correction")
    reexport_correction.add_argument("--source-correction", required=True)
    reexport_correction.add_argument("--replacement-season", required=True)
    reexport_correction.add_argument("--output", required=True)
    reexport_correction.add_argument("--project-root", action="append", required=True)
    verify_season = sub.add_parser("verify-season")
    verify_season.add_argument("bundle")
    audit = sub.add_parser(
        "audit-season",
        help="list valid runs the trial-health check would mark invalid",
    )
    audit.add_argument("bundle")
    export_correction = sub.add_parser(
        "export-correction",
        help="write a sibling correction bundle without touching the season",
    )
    export_correction.add_argument("--season", required=True)
    export_correction.add_argument("--output", required=True)
    verify_correction = sub.add_parser("verify-correction")
    verify_correction.add_argument("bundle")
    args = parser.parse_args()
    try:
        if args.command == "export":
            result = export_pilot_bundle(
                args.source, args.output, args.runner_repository
            )
        elif args.command == "verify":
            result = verify_pilot_bundle(args.bundle)
        elif args.command == "export-season":
            result = export_season_bundle(
                args.source,
                args.output,
                args.runner_repository,
                project_roots=args.project_root,
            )
        elif args.command == "reexport-season":
            result = reexport_public_season(
                args.source, args.output, args.project_root
            )
        elif args.command == "reexport-correction":
            result = reexport_correction_bundle(
                args.source_correction,
                args.replacement_season,
                args.output,
                args.project_root,
            )
        elif args.command == "verify-season":
            result = verify_season_bundle(args.bundle)
        elif args.command == "audit-season":
            result = audit_season(args.bundle)
        elif args.command == "export-correction":
            result = export_correction_bundle(args.season, args.output)
        else:
            result = verify_correction_bundle(args.bundle)
    except PilotEvidenceError as exc:
        print(f"HarnessBench pilot evidence: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
