# Architecture

~~~mermaid
flowchart LR
    RTL["Pinned RTL, constraints and platform views"] --> Inputs["Manifest and stage plan"]
    Inputs --> Controller["Controller and native EDA tools"]
    Controller --> Evidence["SQLite attempts and hashed artifacts"]
    Evidence --> Verification["Independent verification"]
    Evidence --> Readers["Reports, Studio and read-only MCP"]
    Evidence --> Supervisor["Supervisor and bounded optimizer"]
    Supervisor --> Approval["Operator approval"]
    Approval --> Controller
~~~

## Execution and evidence

The controller resolves an ordered manifest, dispatches fixed tool arguments, and validates each checkpoint before reuse. FuseSoC EDAM records generated RTL and dependencies. ORFS owns the physical algorithms. Yosys, OpenROAD, OpenRCX, OpenSTA and KLayout produce the native artifacts. [Evidence contract](EVIDENCE_CONTRACT.md)

Verification combines those artifacts with independent native attempts. Setup, hold, coverage, DRC, LVS and logic proof carry separate results. Physical ECO comparisons require an explicit, compatible baseline. [Verification](VERIFICATION_AND_ACCEPTANCE.md)

## Read access and approved changes

MCP uses local stdio, an explicit run allowlist and a process-isolated read worker that can be terminated on timeout. The supervisor's finite state machine uses a separate SQLite journal for replay. It validates provider selections against facts derived from the evidence and requires configured opt-in and per-request consent for hosted inference. [MCP](MCP.md) · [Supervisor](AI_SUPERVISOR.md)

The optimizer uses typed parameters, an approved plan digest, finite candidate and tool budgets and separate run directories. The controller still owns execution and recovery. [Optimization](OPTIMIZATION.md)

## Hierarchy and collateral

Pinned native exports supply source order and hierarchy for larger designs. Qualify timing libraries, LEF, GDS, power and LVS collateral at each macro or pad boundary. [OpenTitan readiness](OPENTITAN_READINESS.md) · [I/O integration](IO_PAD_RING.md)
