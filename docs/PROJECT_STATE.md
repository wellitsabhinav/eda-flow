# Project state

## Physical and functional results

| Design or flow | Measured outcome | Evidence and open gates |
| --- | --- | --- |
| Sky130HD GCD at 2.60 ns | Two fresh runs passed all 15 post-route gates. Setup +0.036175 ns and hold +0.560990 ns. A routed logic proof matched 35 flip-flops to the reference. | [Closure receipt](evidence/gcd-postroute-closure.json). Additional corners, power-grid integrity and chip-level signoff remain unverified. |
| Sky130HD GCD at 1.1 ns | Baseline setup −1.20488 ns and hold +0.429847 ns. A 46% utilization ECO passed routed equivalence and failed the setup regression gate. The separate repair trial still missed setup at −1.19847 ns. | [ECO receipt](evidence/gcd-eco-post-route.json) · [Repair and closure](tutorials/GCD_WALKTHROUGH.md#passing-post-route-timing-at-260-ns) |
| Sky130HD Ibex at 8 ns | The routed reference missed setup at −0.377013 ns. Hold, platform DRC, LVS and GDS reopening passed. | [Reference inventory](evidence/ibex-sky130hd-index.json) · [Timing diagnosis](TIMING_DIAGNOSIS.md#reference-setup-paths) |
| Pinned OpenTitan AES at 8.5 ns | 60,206 mapped cells through global route. The detailed-route trials timed out or hit Docker OOM. Native functional and translated-model checks passed on five bounded scenarios. The design remains at Level 2. | [Physical receipt](evidence/opentitan-aes/physical.json) · [Qualification](tutorials/OPENTITAN_AES.md#interface-and-functional-qualification). Production I/O budgets, CDC, full sequential equivalence and final physical gates are open. |
| Sky130HD ICeWall | Abstract pad placement passed. Full chip assembly reproduced a supply connectivity failure with upstream pad views. | [I/O integration and measured results](IO_PAD_RING.md). Chip-level acceptance remains blocked. |

## Verified workflows

- Checkpoint reuse, interruption recovery and finite retry budgets were exercised on native GCD runs. [Resource validation](RESOURCE_TELEMETRY.md#validation)
- Studio displayed retained GCD and AES checkpoints, native timing, resource receipts and independent gates. [Workspace and browser evidence](PHYSICAL_WORKSPACE.md)
- The bounded optimization campaign completed four GCD candidates and found no feasible candidate at 1.1 ns. [Campaign results](OPTIMIZATION.md#bounded-gcd-campaign)
- MCP read verified artifacts over local stdio. Retrieval and the read-only supervisor were evaluated on the GCD and Ibex archives. [MCP](MCP.md#validation) · [Retrieval](KNOWLEDGE.md#benchmark) · [Supervisor](AI_SUPERVISOR.md#validation)

The [evidence contract](EVIDENCE_CONTRACT.md) defines what a gate result proves. Detailed milestone reports are available at the [last revision before consolidation](https://github.com/wellitsabhinav/eda-flow/tree/e18b0b8d9e1531c6a44a4bb2bbac8f8ae771180c/docs). Future engineering work is listed in the [roadmap](ROADMAP.md).
