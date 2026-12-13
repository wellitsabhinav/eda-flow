# CLI reference

Run `eda-flow COMMAND --help` for arguments and defaults. `python -m autonomous_eda` and `autonomous-eda` use the same entry point.

## Commands

| Command | Example | Guide |
| --- | --- | --- |
| `doctor` | `doctor --engine docker --workspace .` | [Environment Doctor](ENVIRONMENT_DOCTOR.md) |
| `inspect` | `inspect examples/counter.toml` | [Evidence contract](EVIDENCE_CONTRACT.md) |
| `ingest` | `ingest edam.json design.toml --revision REVISION` | [AES source export](tutorials/OPENTITAN_AES.md#reproduce-the-ordered-manifest) |
| `plan` | `plan configs/gcd-sky130hd-closure.toml` | [GCD walkthrough](tutorials/GCD_WALKTHROUGH.md#plan-the-implementation) |
| `run` | `run configs/gcd-sky130hd-closure.toml experiments/gcd --memory-mib 1200` | [GCD walkthrough](tutorials/GCD_WALKTHROUGH.md#run-and-resume) |
| `resume` | `resume experiments/gcd --max-retries 0` | [Recovery](RESOURCE_TELEMETRY.md#interruption-and-recovery) |
| `report` | `report experiments/gcd --profile post-route --markdown` | [Evidence and verification](VERIFICATION_AND_ACCEPTANCE.md) |
| `verify` | `verify experiments/gcd --profile post-route --markdown` | [Post-route checks](VERIFICATION_AND_ACCEPTANCE.md#strict-post-route-checks) |
| `eco` | `eco verify experiments/baseline experiments/candidate` | [Physical ECO](VERIFICATION_AND_ACCEPTANCE.md#physical-eco-checks) |
| `diagnose` | `diagnose experiments/gcd --check hold --json` | [Timing diagnosis](TIMING_DIAGNOSIS.md) |
| `readiness` | `readiness qualification experiments/gcd` | [OpenTitan readiness](OPENTITAN_READINESS.md) |
| `resources` | `resources history experiments/gcd --samples 2` | [Telemetry and retry](RESOURCE_TELEMETRY.md) |
| `experiments` | `experiments list experiments` | [Evidence contract](EVIDENCE_CONTRACT.md) |
| `benchmark` | `benchmark build experiments/bench --case gcd=experiments/gcd` | [Benchmark reporting](BENCHMARK_REPORTING.md) |
| `artifacts` | `artifacts snapshots experiments/gcd experiments/gcd-snapshots` | [Studio and exports](PHYSICAL_WORKSPACE.md) |
| `io` | `io plan examples/io/placement.toml experiments/icewall` | [I/O integration](IO_PAD_RING.md) |
| `optimize` | `optimize status experiments/gcd-search` | [Optimization](OPTIMIZATION.md) |
| `knowledge` | `knowledge --index .local/knowledge.sqlite3 status --verify` | [Knowledge index](KNOWLEDGE.md) |
| `ai` | `ai --config .local/ai.toml --journal .local/ai.sqlite3 observe --experiment gcd` | [Supervisor](AI_SUPERVISOR.md) |
| `mcp` | `mcp smoke --config .local/runs.toml gcd` | [Local MCP](MCP.md) |

## Execution and report options

| Option | Commands | Effect |
| --- | --- | --- |
| `--memory-mib` | `run`, `resources plan`, `resources retry`, `optimize plan` | Container memory in MiB |
| `--wall-clock-seconds` | `run`, `resume` | Implementation invocation deadline |
| `--max-artifact-mib` | `run`, `resume` | Sampled retained size limit |
| `--max-tool-processes` | `run`, `resume` | Container process limit |
| `--max-retries` | `run`, `resume` | Extra attempts per stage |
| `--profile` | `verify`, `report`, `resume`, `optimize frontier` | Select evidence requirements. Frontier supports `physical` and `full`. |
| `--coverage` | `verify` | Run pinned OpenSTA coverage |
| `--decks` | `verify` | Rerun platform DRC and LVS |
| `--render` | `verify`, `optimize run`, `optimize resume` | Produce figures with the visuals extra |
| `--markdown` | `verify`, `report`, `resume` | Print an acceptance matrix |
| `--engineering` | `report` | Print native attempts, metrics and independent gates |

Implementation completion uses codes 0 and 1 for success and failure. Profiled `verify` and `eco` return 1 when acceptance fails or is blocked. `report` and `diagnose` can successfully read a failed run. Invalid inputs return 2 and interruption returns 130. Doctor has its own [readiness exit codes](ENVIRONMENT_DOCTOR.md).
