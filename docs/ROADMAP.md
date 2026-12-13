# Roadmap

The [project state](PROJECT_STATE.md) records demonstrated results. Use one reviewable PR from validated `main` at a time, with an issue and measurable acceptance criteria.

| Area | Remaining evidence |
| --- | --- |
| GCD and Ibex timing | Resolve setup violations at the original targets. Compare alternatives under matched RTL, SDC, toolchain and budgets. Extend qualification to additional corners when views are available. [Timing diagnosis](TIMING_DIAGNOSIS.md) · [Optimization](OPTIMIZATION.md) |
| OpenTitan AES | Establish production I/O timing budgets and clock/reset behavior, expand CDC and equivalence coverage, and admit a bounded route retry using measured host headroom. [Readiness](OPENTITAN_READINESS.md) · [AES walkthrough](tutorials/OPENTITAN_AES.md) |
| Full-chip integration | Qualify pad and macro Liberty, LEF and GDS, then close supply connectivity, hierarchical timing and chip-level decks. [Chip signoff issue #24](https://github.com/wellitsabhinav/eda-flow/issues/24) |
| Evaluation and presentation | Keep comparison reports, Studio and published figures tied to verified inputs and tool receipts. [Evidence contract](EVIDENCE_CONTRACT.md) · [Benchmark reporting](BENCHMARK_REPORTING.md) |

The delivered foundations cover [controller evidence #4](https://github.com/wellitsabhinav/eda-flow/issues/4), [read-only MCP #5](https://github.com/wellitsabhinav/eda-flow/issues/5), [retrieval #6](https://github.com/wellitsabhinav/eda-flow/issues/6), [supervisor #7](https://github.com/wellitsabhinav/eda-flow/issues/7), [diagnosis #8](https://github.com/wellitsabhinav/eda-flow/issues/8), [optimization #9](https://github.com/wellitsabhinav/eda-flow/issues/9), [acceptance #10](https://github.com/wellitsabhinav/eda-flow/issues/10) and [post-route and ECO checks #49](https://github.com/wellitsabhinav/eda-flow/issues/49).
