# EDA Flow

EDA Flow runs operator-controlled RTL-to-GDSII experiments with a pinned OpenROAD Flow Scripts image. It records native tool output, resumes from verified checkpoints, and evaluates independent physical and functional gates. Operators set constraints, budgets and approval for candidate runs.

<img src="docs/images/gcd-stage-snapshots/gds.png" alt="Sky130HD GCD core layout with routed layers and perimeter terminals" width="480">

*Routed GCD reference at 1.1 ns. The GDS reopened independently and setup failed.* [Layout provenance](docs/images/gcd-stage-snapshots/provenance.json)

## Installation and quickstart

Install Git and Python 3.11 or newer. Physical execution uses Linux or WSL2 with a Linux/amd64 Docker daemon. Windows PowerShell supports planning, saved evidence and Studio readback.

~~~sh
git clone https://github.com/wellitsabhinav/eda-flow.git
cd eda-flow
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .

image=openroad/orfs@sha256:8eff077230b86729f6248b34eeab370e486fa4052d34c60d9067e3e4aa720987
docker image inspect "$image" >/dev/null 2>&1 ||
  docker pull --platform linux/amd64 "$image"
eda-flow doctor --engine docker --workspace .
eda-flow plan configs/gcd-sky130hd-closure.toml
eda-flow run configs/gcd-sky130hd-closure.toml experiments/gcd-closure \
  --memory-mib 1200 --max-retries 0 --wall-clock-seconds 600
eda-flow verify experiments/gcd-closure --profile post-route --markdown
~~~

This manifest uses the characterized 2.60 ns GCD target. Two fresh Sky130HD typical builds passed all 15 post-route gates with +0.036175 ns setup and +0.560990 ns hold worst slack. The original 1.1 ns reference failed setup. [Reproduction](docs/tutorials/GCD_WALKTHROUGH.md) · [Native receipt](docs/evidence/gcd-postroute-closure.json)

## Guides

| Task | Start here |
| --- | --- |
| Install tools, plan, run or resume | [Environment Doctor](docs/ENVIRONMENT_DOCTOR.md) · [GCD walkthrough](docs/tutorials/GCD_WALKTHROUGH.md) · [CLI reference](docs/CLI_REFERENCE.md) |
| Qualify routed layouts and changes | [Verification and ECO](docs/VERIFICATION_AND_ACCEPTANCE.md) · [Timing diagnosis](docs/TIMING_DIAGNOSIS.md) |
| Explore physical results and run comparisons | [Studio](docs/PHYSICAL_WORKSPACE.md) · [Gallery](docs/EXAMPLE_GALLERY.md) · [Benchmarks](docs/BENCHMARK_REPORTING.md) |
| Tune or recover a run | [Optimization](docs/OPTIMIZATION.md) · [Resource telemetry](docs/RESOURCE_TELEMETRY.md) |
| Work with OpenTitan or chip I/O | [AES walkthrough](docs/tutorials/OPENTITAN_AES.md) · [OpenTitan readiness](docs/OPENTITAN_READINESS.md) · [I/O integration](docs/IO_PAD_RING.md) |
| Query or explain recorded evidence | [MCP](docs/MCP.md) · [Knowledge index](docs/KNOWLEDGE.md) · [AI supervisor](docs/AI_SUPERVISOR.md) |
| Develop EDA Flow | [Project state](docs/PROJECT_STATE.md) · [Roadmap](docs/ROADMAP.md) · [Contributing](CONTRIBUTING.md) |
