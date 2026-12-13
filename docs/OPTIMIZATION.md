# Budgeted physical optimization

The campaign evaluates isolated candidates through the pinned ORFS controller. Its typed `CORE_UTILIZATION` control accepts integers from 20 to 65. GCD uses 38 by default. Ibex has a 50% reference and is available for planning and retained-evidence comparison. Physical candidate dispatch is qualified for GCD.

## Run a campaign

Use Linux or WSL2 with the cached image and a [verified GCD baseline copy](TIMING_DIAGNOSIS.md#reproduce-the-reference-runs).

~~~sh
eda-flow optimize plan experiments/gcd-search \
  --baseline .local/diagnosis-reference/gcd --utilization 30 46 24 34 42 52 \
  --strategy grid --max-candidates 4 --seconds 3600 --candidate-seconds 900 \
  --memory-mib 1200
eda-flow optimize approve experiments/gcd-search --digest PLAN_DIGEST
eda-flow optimize run experiments/gcd-search --no-render
eda-flow optimize report experiments/gcd-search --json
eda-flow optimize frontier experiments/gcd-search --profile physical
~~~

`grid` uses the supplied order. `random` shuffles with the recorded seed. `guided` uses a local model and `paired` starts with grid candidates. A rejected selection falls back to the next legal value. Inspect the plan and constraints before approving. Use `resume` to continue a reservation, `cancel` to revoke it, and `compare` to inspect measured deltas. Read a WSL journal from the mount recorded by the campaign.

## Approval and acceptance

Approval binds the full plan, baseline digest, root and budgets for up to 24 hours. The plan permits up to four reservations, one active implementation, 900 s per candidate and 3,600 s per campaign. Each candidate uses a fresh run directory and can reuse its own verified checkpoints. The controller checks pinned collateral and keeps the original synthesis SDC. A campaign model uses loopback with zero paid cost.

The physical profile requires verified inputs, completed checkpoints, synthesis, GDS generation and reopening, setup, hold, router checks, DRC and LVS. Full acceptance requires the remaining schema 1 gates. Only comparable candidates with passing gates and measured objectives enter a feasible frontier. Use [strict post-route verification](VERIFICATION_AND_ACCEPTANCE.md#strict-post-route-checks) for independent extraction and timing replay.

The schema 1 report contains the plan, approval, typed candidate changes, recorded stage and gate outcomes, metric deltas, events, budget consumption and stop reason. Missing metrics are null. Timing deltas are signed differences in ns. Image manifests bind the run or campaign, source and PNG hashes, and renderer settings. [Evidence contract](EVIDENCE_CONTRACT.md) · [Gallery](EXAMPLE_GALLERY.md)

## Bounded GCD campaign

All four candidates ran at the original 1.1 ns Sky130HD typical clock. Each passed hold, router checks, DRC, LVS and GDS reopening. The campaign stopped at its candidate limit with both feasibility frontiers empty.

| Core utilization | Setup worst slack | Hold worst slack | Cell area |
| --- | ---: | ---: | ---: |
| 38% reference | −1.20488 ns | +0.429847 ns | 4,414.23 µm² |
| 30% grid | −1.17831 ns | +0.431021 ns | 4,463.03 µm² |
| 46% grid | −1.33046 ns | +0.453976 ns | 4,309.13 µm² |
| 24% fallback | −1.20969 ns | +0.432164 ns | 4,239.07 µm² |
| 42% local model | −1.22107 ns | +0.421083 ns | 4,376.70 µm² |

The 42% selection took 11.36 s with 1,300 input and nine output tokens. This was a single guided observation. See the [campaign figures and receipts](EXAMPLE_GALLERY.md#optimization) and [full historical comparison](https://github.com/wellitsabhinav/eda-flow/blob/e18b0b8d9e1531c6a44a4bb2bbac8f8ae771180c/docs/OPTIMIZATION_EVALUATION.md).
