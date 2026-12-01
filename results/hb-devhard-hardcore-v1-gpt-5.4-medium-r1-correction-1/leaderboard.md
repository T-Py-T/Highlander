# hb-devhard-hardcore-v1-gpt-5.4-medium-r1

Status: **provisional**

| Rank | Harness | Overall | Best/task | Mean | Median | Worst/task | Zero | Stddev | Invalid | Valid |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | codex | 0.9299 | 0.9352 | 0.9299 | 0.9889 | 0.9250 | 0.0000 | 0.0880 | 8 | 27/27 |
| 2 | opencode | 0.9244 | 0.9295 | 0.9244 | 0.9875 | 0.9178 | 0.0000 | 0.0896 | 8 | 27/27 |
| 3 | omp | 0.8968 | 0.9293 | 0.8968 | 0.9834 | 0.8361 | 0.0000 | 0.1528 | 12 | 27/27 |
| — | atomic | 0.9158 | 0.9320 | 0.9168 | 0.9785 | 0.8893 | 0.0000 | 0.0985 | 11 | 26/27 |
| — | hermes | 0.9236 | 0.9312 | 0.9198 | 0.9838 | 0.9155 | 0.0000 | 0.0973 | 7 | 20/27 |
| — | nanobot | 0.2084 | 0.2084 | 0.2196 | 0.2069 | 0.2084 | 0.0000 | 0.0652 | 21 | 6/27 |

Overall follows the frozen primary rule `mean_of_per_task_mean_valid_outcome`. Incomplete contenders are shown but never ranked.

## Reclassified runs

These runs were published as valid and are counted as invalid by a later correction ledger. Their original rows are unchanged.

| Harness | Invalid reason | Runs |
|---|---|---:|
| hermes | `authentication_unavailable` | 7 |
| nanobot | `workspace_refused_by_harness_sandbox` | 21 |

## Per-task outcome scores

Each cell is the task mean followed by the worst–best attempt range. A single value means all valid attempts matched.

| Task | codex | opencode | omp | atomic | hermes | nanobot |
|---|---:|---:|---:|---:|---:|---:|
| 039-repo-architecture-map | 0.9301 (0.9152–0.9488) | 0.9080 (0.8818–0.9368) | 0.8946 (0.8744–0.9208) | 0.9238 (0.9100–0.9405) | 0.9141 (0.8780–0.9461) | 0.1200 |
| 042-api-schema-migration | 0.7400 | 0.7400 | 0.7400 | 0.7400 | 0.7400 | — |
| 043-db-migration-safety | 0.9940 (0.9870–1.0000) | 0.9950 | 0.7480 (0.2620–0.9950) | 0.9923 (0.9870–0.9950) | 0.9950 | — |
| 064-service-dependency-triage | 0.8322 (0.8222–0.8372) | 0.8222 | 0.8272 (0.8072–0.8372) | 0.8222 (0.8072–0.8372) | 0.8272 (0.8222–0.8372) | — |
| 086-sql-migration-preflight-rollback | 0.9926 (0.9889–0.9944) | 0.9847 (0.9761–0.9890) | 0.9870 (0.9834–0.9889) | 0.8856 (0.7000–0.9785) | 0.9892 (0.9730–1.0000) | — |
| 083-monorepo-interface-repair | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.2300 |
| 085-flaky-test-root-cause | 1.0000 | 0.9958 (0.9875–1.0000) | 1.0000 | 0.9958 (0.9875–1.0000) | 1.0000 | 0.1837 |
| 082-compose-config-repair | 0.9933 (0.9900–1.0000) | 0.9967 (0.9900–1.0000) | 0.9967 (0.9900–1.0000) | 0.9933 (0.9900–1.0000) | — | 0.3000 |
| 087-cli-parser-bug-tests | 0.8869 (0.8821–0.8964) | 0.8774 (0.8679–0.8821) | 0.8774 (0.8679–0.8821) | 0.8892 (0.8821–0.8964) | — | — |
