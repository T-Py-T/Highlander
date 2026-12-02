# Quickstart

Clone, preflight the fake match, and verify one published season. Nothing here calls a paid model, needs an account, or starts a real harness. The real-harness path is a separate, paid path: see [CLEAN-ROOM.md](CLEAN-ROOM.md) and [SEASON-RUNBOOK.md](SEASON-RUNBOOK.md).

## Prerequisites

- Python 3.11 or newer and Git. No install step.
- Disk: a full clone is about 261 MB across 11,652 files from a 16 MB download. The two recipes below fetch much less.

## Pick a checkout

A full clone works. To fetch less, use a partial clone with sparse checkout. Both recipes were run in a fresh clone and measured on disk, `.git` included.

**A. Fake match only (about 5 MB, about 120 files).** Tools, code, the fixture, and tests; no `results/`.

```sh
git clone --filter=blob:none --sparse https://github.com/T-Py-T/Highlander.git
cd Highlander
git sparse-checkout set --cone tools highlander examples tests fixtures schemas protocols evaluators tasks benchmark-packs containers
```

**B. A, plus one season (about 160 MB, about 6,400 files).** Adds the GPT-5.4 season so you can verify it.

```sh
git sparse-checkout add results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted
```

The other default season is `results/hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-redacted` (about 110 MB); swap its name in. The originals remain available for provenance and may retain project-folder names.

## Run it

```sh
python3 tools/highlander.py doctor examples/matches/fake-t001.json
python3 tools/highlander.py run examples/matches/fake-t001.json --save-plan /tmp/fake-t001-plan.json
python3 tools/highlander.py run examples/matches/fake-t001.json --execute --plan /tmp/fake-t001-plan.json
```

`doctor` is read-only. The run executes two deterministic doubles, not coding agents, and records `model_calls: 0`. The [README](../README.md#worked-example) explains each step.

## Verify one season (recipe B)

```sh
python3 tools/hb-evidence.py verify-season results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted
```

Expected: `status: verified`, `season_status: provisional`, 6,090 artifacts. `results/` also explains what each bundle does and does not establish: [results/README.md](../results/README.md).

## Local gate and CI

`pre-commit run --all-files` is the authoritative gate; see [CONTRIBUTING.md](../CONTRIBUTING.md#local-setup-and-gate). It verifies retained seasons whenever their paths are present, so under recipe A it needs the `results/` paths its hooks name (recipe B plus the pilot and fake bundles), or a full clone.

GitHub Actions runs the same checks on pull requests. If an organization's billing ever stops Actions from running, the run shows as blocked rather than failed: that says nothing about the code, so rely on the local gate.
