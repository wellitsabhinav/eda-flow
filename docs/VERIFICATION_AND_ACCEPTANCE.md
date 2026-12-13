# Verification and acceptance

The optional [IO placement workflow](IO_PAD_RING.md) reports independent chip-assembly gates from its own checkpoint. A core-only run carries no chip-level qualification.

The acceptance matrix is a separate schema 1 report derived from controller evidence and verification attempts. Existing experiment JSON, deck commands, checkpoints and optimization campaign records remain compatible.

~~~sh
cp -R examples/verification experiments/logic-verification
eda-flow verify experiments/logic-verification --profile rtl-formal
eda-flow report experiments/logic-verification --markdown
eda-flow resume experiments/logic-verification
eda-flow report .local/diagnosis-reference/ibex --profile full
eda-flow verify experiments/gcd-run --profile physical --coverage
eda-flow optimize report experiments/gcd-search --json
~~~

An RTL directory contains an authoritative `manifest.toml`, sources and optional `verification.toml`. A physical directory is a completed controller run or a historical archive with an audited `reference.json`. On Linux, `--coverage` runs OpenSTA inside the cached ORFS image. `--decks` reruns the controller's existing DRC and LVS targets. The standalone `verify RUN` command still runs those targets and reports their independent outcomes. Profiled verification returns 0 for acceptance, 1 for failed or blocked, 2 for invalid input, and 130 for interruption.

The physical profile can also evaluate a retained failed run. The pinned AES routing attempt preserves independently verified mapped synthesis and input integrity. Its absent finish artifacts block the final setup, hold, coverage, GDS reopening, DRC and LVS checks. [AES terminal run and gate matrix](evidence/opentitan-aes/physical.json)

| Profile | Required evidence |
| --- | --- |
| `rtl` | Structural elaboration, explicit regression and artifact integrity |
| `rtl-formal` | RTL profile plus exact-port combinational equivalence |
| `physical` | Synthesis, setup, hold, coverage, routing, DRC, LVS, GDS creation, independent reopening and artifact integrity |
| `post-route` | Physical profile plus current route and finish checkpoints, native connectivity, verified extraction, independent timing replay and electrical rules |
| `full` | Physical profile plus elaboration, regression, equivalence and independent connectivity |

The [example policy](../examples/verification/verification.toml) configures an explicit testbench, two oracle markers, a reference source list and port correspondence. A policy can add required gates and objective bounds. The built-in requirements are mandatory. To declare a sequential proof or property obligation, add `sequential_equivalence` or `formal_properties` to `require`. Those obligations stay blocked until a suitable backend and proof setup exist.

`[timing]` accepts `corner`, `sdc_sha256` for the final SDC, and an exact `clocks` list. By default the evaluator checks the recorded final and synthesis SDCs, the pinned Liberty and corner, the original clock period, and the clock inventories. A coverage pass requires a complete OpenSTA probe for missing clocks, multiple clocks, unconstrained endpoints, missing I/O delays, generated clock sources and loops. Unsupported exceptions block coverage. Setup and hold use independent verified finish metrics.

`[objectives]` accepts upper bounds on `standard_cell_area_um2`, `estimated_power_w`, and `routed_wirelength_um`, and lower bounds on `setup_worst_slack_ns` and `hold_worst_slack_ns`. A missing measurement blocks the objective. Campaigns continue to use their approved profile and compatible-run comparisons.

| State | Meaning |
| --- | --- |
| `PASSED` | An applicable check completed with passing, hash-bound evidence. |
| `FAILED` | Verified evidence demonstrates a check or hard objective violation. |
| `BLOCKED` | A required check cannot be resolved from compatible, intact evidence. |
| `UNKNOWN` | An optional applicable check has no observation. |
| `NOT_APPLICABLE` | A check is outside the run scope, such as a layout check for standalone RTL. |

The matrix gives independent implementation, verification, physical feasibility, objective and acceptance verdicts. A mandatory failure takes precedence over gaps. Physical profiles require implementation evidence. A historical GDS and independent reopen demonstrate terminal output. Individual checkpoints require a controller record. Pad-ring integration is tracked in [Patch 09A](https://github.com/wellitsabhinav/eda-flow/issues/20).

Each native verification or coverage dispatch creates an attempt and atomically advances `verification/latest.json`. An interrupted attempt cannot fall back to an older pass. Reports rehash inputs and outputs, validate the selected policy, check native tool executable identities and interpret the retained logs. Failed attempts stay in place. ORFS resume uses the controller's verified checkpoints. The matrix decision digest covers all fields except the digest itself.

Icarus runs trusted operator HDL. A pass requires one exact success marker with a zero exit status. An exact failure marker fails regression. Yosys compares distinct reference and candidate source sets with matching ports and supported combinational cells. SAT checks the output mismatch trigger for every defined two-state input. Sequential behavior, X/Z behavior and property checking require separate obligations. Native dispatch uses separate logs, a timeout and process cleanup. The pinned coverage container also has CPU, memory and PID limits.

The AES-specific Verilator profile records five bounded schedules and compares
trusted known answers, protocol handshakes and edge traces. The Yosys partition
proof applies to the key and IV `aes_reg_status` instances at depth 8 under a
shared reset and abstract clock. Full peripheral equivalence and CDC qualification
retain independent blocked gates. [Measured results](tutorials/OPENTITAN_AES.md#interface-and-functional-qualification)

MCP's `get_acceptance_summary` reads the full profile from an allowlisted schema 1 snapshot. It uses the read-only worker. The AI supervisor consumes recorded facts, while the deterministic evaluator owns acceptance.

Use `verify RUN --profile PROFILE --render` to export `acceptance.json`, `acceptance.md` and PNGs. `artifacts gallery RUN` revalidates the matrix and figure provenance. See the [evaluation](#reproduce-an-rtl-regression) and [gallery](EXAMPLE_GALLERY.md).

Larger designs require authoritative generated inputs, macro timing and physical views, clock-domain coverage, and proof correspondence at IP boundaries. See the [OpenSTA check definitions](https://github.com/The-OpenROAD-Project/OpenSTA/blob/master/search/Search.tcl) and the [Yosys command manual](https://yosyshq.readthedocs.io/_/downloads/yosys/en/0.33/pdf/).

## Strict post-route checks

~~~sh
eda-flow verify experiments/gcd-eco --profile post-route --markdown
eda-flow report experiments/gcd-eco --profile post-route --markdown
~~~

The profile dispatches the pinned OpenROAD probe and both platform decks from Linux or WSL with the cached Sky130HD image. Readback requires a current controller route and finish chain. Historical archives can still be inspected using the recorded physical profile.

| Gate | Evidence checked |
| --- | --- |
| `routed_checkpoint` | Route and finish attempt order and verified ODB, SDC, gate netlist, SPEF, stream-out and tool reports |
| `route_connectivity` | OpenROAD checks that the reopened final ODB has routed connections |
| `parasitic_extraction` | Positive OpenRCX completion count, matching SPEF top and matching number of extracted nets |
| `extracted_timing_replay` | Independent OpenSTA setup and hold worst slack and total negative slack agree with the finish report at the pinned typical corner. Setup and hold retain their own outcomes. |
| `electrical_limits` | Explicit zero violation counts for slew, capacitance and fanout under the configured rules |
| `platform_drc` and `lvs` | Deck outcomes tied to the current finish and GDS. LVS regenerates and hashes the CDL and concatenated platform reference used by KLayout. |

Missing evidence blocks its gate. Independently verified violations fail their gates even when another check is blocked. Additional corners, power-grid checks and chip-level signoff require separate evidence.

## Physical ECO checks

Run in two distinct controller directories at the same RTL revision, platform, tool image, library, corner and clock target. EDA Flow checks the original and final SDC SHA-256 digests on both runs. Changes to RTL, constraints or the proof correspondence require a separate qualification.

~~~sh
eda-flow verify experiments/gcd-baseline --profile post-route
eda-flow verify experiments/gcd-eco --profile post-route
eda-flow eco verify experiments/gcd-baseline experiments/gcd-eco --timeout 120
eda-flow eco report experiments/gcd-baseline experiments/gcd-eco
~~~

Each preflight verification prints its gate outcomes. The baseline may have measured timing or deck violations. The candidate must pass the strict post-route profile. ECO also rejects a regression greater than 0.000001 ns in any extracted setup or hold worst slack or total negative slack.

The proof uses the pinned Sky130HD Liberty logic and a Yosys SAT miter on the two prior routed netlists. It compares the top outputs and the data, clock and asynchronous reset of each matched flip-flop for all defined inputs and shared current states. Storage correspondence uses preserved instance names and matching flip-flop behaviors. Unsupported cells, explicit initialization, changed register correspondence, solver timeouts and incomplete logs block the proof.

The candidate's `eco/attempts/` directory retains stages of the proof, solver logs and receipts. `eco report` rehashes both current runs and the attempt artifacts before deriving its verdict. `eco verify` and `eco report` return 0 for acceptance, 1 for failed or blocked checks, 2 for invalid input and 130 on interruption.

## Native GCD validation

The strict profile replayed a retained controller run and a fresh 46% core-utilization run. Both used the pinned Sky130HD typical library and the original 1.1 ns constraint. The new candidate completed seven stages in 160.75 s of summed stage time at two threads and a 1,200 MiB container cap.

| Independent measurement | Baseline | 46% candidate |
| --- | ---: | ---: |
| OpenRCX and SPEF net count | 482 | 474 |
| Setup worst slack (ns) | −1.20488 | −1.33046 |
| Setup total negative slack (ns) | −54.44917 | −59.19214 |
| Hold worst slack (ns) | +0.42985 | +0.45398 |
| Hold total negative slack (ns) | 0 | 0 |

Routing connectivity, hold, electrical counts, coverage, router DRC, platform DRC, LVS and GDS reopening passed on both runs. Yosys proved output and state-input correspondence across 35 matched flip-flops. The candidate failed strict post-route and ECO acceptance because setup missed the target and regressed against the baseline. A separate copy with one flip-flop data input driven to constant zero produced a native SAT counterexample. Editing the saved proof log or SPEF in separate copies blocked the dependent check. Re-reading the original results reproduced all three decision digests. [Compact native receipt](evidence/gcd-eco-post-route.json)

Reproduce with a fresh run from `configs/gcd-sky130hd.toml` and a second run from a copied manifest with `core_utilization = 46` appended. Use the commands above to evaluate both. Native databases, netlists and logs belong in their experiment directories.

The [separate 2.60 ns GCD characterization](tutorials/GCD_WALKTHROUGH.md#passing-post-route-timing-at-260-ns)
passed all strict post-route gates. Its changed clock target is a separate
timing context from the 1.1 ns ECO comparison.

## Reproduce an RTL regression

Run with native Yosys and Icarus on Linux or WSL2. The checked-in XOR fixture compares an exhaustive simulation oracle and a separate combinational reference.

~~~sh
cp -R examples/verification experiments/logic-negative
sed -i 's/a \^ b/a | b/' experiments/logic-negative/logic.sv
eda-flow verify experiments/logic-negative --profile rtl-formal --markdown
cp examples/verification/logic.sv experiments/logic-negative/logic.sv
eda-flow resume experiments/logic-negative
~~~

The modified RTL elaborates and fails with `a=1 b=1 expected=0 observed=1` in Icarus and a matching Yosys SAT counterexample. Restoring XOR passes both checks while preserving the failed attempts. [Regression matrix and hashes](images/examples/verification-regression/acceptance.json)
