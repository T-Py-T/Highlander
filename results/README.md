# Public result contract

Highlander results are evidence packages, not just leaderboard numbers. The purpose of publishing them is to show how the same model behaved when the harness changed.

To fetch only one bundle instead of the full tree, use the sparse-checkout recipes in [docs/QUICKSTART.md](../docs/QUICKSTART.md#pick-a-checkout).

## Default evidence links

Use these path-redacted replacement bundles as the default evidence links:

- [GPT-5.4 season](hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted/) and its [correction](hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted-correction-1/).
- [GPT-5.6 Luna season](hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-redacted/) and its [correction](hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-redacted-correction-1/).
- [Protocol example](fake-t002-protocol-r1-redacted/).

The original [GPT-5.4 season](hb-devhard-hardcore-v1-gpt-5.4-medium-r1/), its [correction](hb-devhard-hardcore-v1-gpt-5.4-medium-r1-correction-1/), the original [GPT-5.6 Luna season](hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4/), its [correction](hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-correction-1/), and [protocol example](fake-t002-protocol-r1/) remain unchanged for provenance. These original public bundles may retain project-folder names in their files. Replacement manifests record predecessor names and digests; replacement corrections bind to the replacement season manifests.

## Experimental rule

For a primary comparison, every result in a match must use the same exact model, provider route, model parameters, context/turn limits, task version, repository base SHA, and acceptance tests. The harness may change. Record the harness's tools, MCP servers, memory, permissions, subagents, prompt handling, and recovery behavior.

If a harness cannot use the fixed model because of subscription or provider restrictions, keep it in a separate subscription-realism match. Never combine those results with the same-model ranking.

## Directory layout

Create one immutable directory per Match and one Trial directory per Contender and attempt:

```text
results/
  MATCH-ID/
    match-spec.json
    execution-plan.json
    control-profile.json
    match-result.json
    artifact-manifest.json
    task/
    journal/
    session/
    trials/
      omp/attempt-001/
      opencode/attempt-001/
    evaluation/
    report/
```

`execution-plan.json` freezes the task hash, base SHA, exact model route, controls, adapters, worktrees, and lane. Each `capability.json` records what that harness exposed before release. Native and ATIF evidence record what it actually used, including failed or denied calls. See `docs/EVIDENCE.md` for the complete contract.

## Redaction before publication

- Remove credentials, tokens, private repository URLs, personal paths, subscription identifiers, and proprietary source.
- Replace secrets with stable placeholders so the transcript remains understandable.
- Keep hidden evaluator tests and gold patches private until the benchmark is intentionally released.
- Do not publish a score without its supporting transcript, tool ledger, diff, tests, review, CI, and operator log.
- Mark missing or redacted evidence explicitly; never imply that an unrecorded capability was absent or unused.

## Comparison report

`comparison.md` should include a compact table with the fixed model and a row per harness, followed by:

- capability differences before the run;
- actual tool and memory usage;
- operator interventions and recovery events;
- correctness and maintainability findings;
- hard gates and invalidating factors;
- weighted score and correct maintainable draft PRs per active operator hour;
- limitations, repeat count, and whether the result is stable enough to influence the stack.

The first real-harness result is
`hb-devhard-043-gpt54-medium-host4-r1/`. It is a repeated, identical-model
host-isolated subscription-realism pilot, not a clean-room season or a winner
claim. Its private byte-retained source remains outside Git; the checked-in
copy retains path-redacted native transcripts, tool ledgers, diffs, final
workspaces, deterministic oracle output, usage observations, cleanup proof,
and self-verifying manifests.

Verify it with:

```text
python3 tools/hb-evidence.py verify \
  results/hb-devhard-043-gpt54-medium-host4-r1
```

The bundle's `results.jsonl`, `leaderboard.json`, `summary.json`, and
`report.md` are canonical views of the same 12 valid Trials. Process and
combined scores are null because no process judge ran. NanoBot is explicitly
unavailable, not scored zero.

## Retained hard coding and DevOps seasons

The original season and correction bundles remain unchanged for provenance. Their public paths may include project-folder names; use the redacted replacement links above by default.

The default path-redacted same-model baseline is
`hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted/`: nine unchanged HarnessBench tasks,
six harnesses, and three attempts per harness/task. Its public bundle contains
6,090 manifest-verified artifacts and retains every original and replacement
result row. As published it ranked five harnesses with 27/27 valid slots; the
correction below leaves three ranked.

The default path-redacted successor model stratum is
`hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-redacted/`. It uses the same task matrix
but is not pooled with GPT-5.4. Both seasons keep process and combined scores
null because no process judge ran, and both expose native usage with explicit
coverage rather than inventing missing tokens or subscription costs.

Verify both default replacement bundles:

```text
python3 tools/hb-evidence.py verify-season \
  results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted
python3 tools/hb-evidence.py verify-season \
  results/hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-redacted
```

### Season corrections

The season runner marked a run invalid only when the harness exited nonzero.
Some harnesses failed to start work, exited 0, and the oracle scored the
untouched repository as their result. The trial-health check
(`highlander/trial_health.py`) now reads each trial's native output and names
three such failures from the harness's own error line:

| Reason | What the harness reported |
|---|---|
| `authentication_unavailable` | Its sign-in token had expired (`HTTP 401 ... token is expired`). |
| `harness_tool_runner_unavailable` | Codex could not start its command runner and made no tool call. |
| `workspace_refused_by_harness_sandbox` | NanoBot's sandbox refused the task folder named in the prompt and ended the turn before NanoBot wrote any file. |

The published bundles are not edited. Each season has a sibling
`-correction-1` bundle holding an append-only `reclassifications.jsonl`, the
regenerated `leaderboard.json` and `leaderboard.md`, and a sealed
`correction-manifest.json` naming the original bundle's manifest SHA-256.

| Season | Reclassified runs | Ranked after correction | Unranked after correction |
|---|---|---|---|
| GPT-5.4 | Hermes 7 (expired sign-in), NanoBot 21 (sandbox refused folder) | 1 Codex, 2 OpenCode, 3 OMP | Atomic 26/27, Hermes 20/27, NanoBot 6/27 |
| GPT-5.6 Luna | Codex 27 (no command runner), NanoBot 24 (sandbox refused folder) | 1 OMP, 2 Hermes, 3 OpenCode | Atomic 13/27, Codex 0/27, NanoBot 3/27 |

NanoBot's folder refusals are counted as Highlander's setup fault: every
harness received a prompt naming a host folder that does not exist inside its
container. NanoBot's six GPT-5.4 runs that stopped to ask for approval stay
valid, because an unattended run allows no operator input. A rerun of the
invalid slots would need paid model calls and is not part of the correction.

```text
python3 tools/hb-evidence.py audit-season \
  results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted
python3 tools/hb-evidence.py verify-correction \
  results/hb-devhard-hardcore-v1-gpt-5.4-medium-r1-redacted-correction-1
python3 tools/hb-evidence.py verify-correction \
  results/hb-devhard-hardcore-v1-gpt-5.6-luna-medium-r4-redacted-correction-1
```

Both seasons stay provisional: a season is complete only when every harness
has a valid run in every slot.

## Retained protocol qualification

`fake-t002-protocol-r1-redacted/` is the default path-redacted protocol bundle. The original `fake-t002-protocol-r1/` remains available for provenance and may retain project-folder names. It contains 48 manifest-verified artifacts from two deterministic fake Contenders and is tied to the exact clean MatchRunner and Arena commit. It is deliberately labeled as protocol evidence rather than a real-harness comparison: no model was called, T002 was not solved, and no performance rank can be inferred.

Verify its integrity from the repository root:

```text
python3 tools/evidence-bundle.py verify results/fake-t002-protocol-r1-redacted
```

Public export verifies the sealed source manifest, copies only manifested artifacts, excludes raw worktrees/workspaces, replaces machine-local roots, scans for high-confidence credential material, records clean runner provenance, and generates a fresh public manifest. Export fails if the source is tampered with or the runner worktree is not tied to one clean commit.
