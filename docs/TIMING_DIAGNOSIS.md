# Timing diagnosis

Diagnose a completed controller run or hash-bound reference archive. The command reads a bounded snapshot of recorded reports and constraints.

~~~sh
eda-flow diagnose .local/diagnosis-reference/gcd
eda-flow diagnose .local/diagnosis-reference/ibex --check hold --json
eda-flow diagnose .local/diagnosis-reference/ibex --stage-trends
eda-flow diagnose .local/diagnosis-reference/ibex --path PATH_ID --json
~~~

The Python entry points are `diagnose_timing` and `diagnose_path`. Path IDs are bound to the report and run identity.

## Reproduce the reference runs

Copy each artifact named in `sha256` to its original relative path in a disposable directory. Save the corresponding index as `reference.json`. GCD and Ibex use the pinned ORFS build and the Sky130HD `tt_025C_1v80` corner. [GCD index](evidence/gcd-sky130hd-index.json) · [Ibex index](evidence/ibex-sky130hd-index.json)

## Report formats and arithmetic

The parser accepts full OpenSTA `report_checks` tables and compact delay tables. For max checks it computes required minus arrival. For min checks it computes arrival minus required. Register data delay includes clock-to-Q. The parser retains signed timing terms, units, original precision and report lines. Compact tables merge cell and net increments. Unconstrained paths remain outside timing ranking, and recovery, removal and gating retain separate check types.

Each printed value contributes half its last digit to the rounding bound. A two-decimal slack comparison can differ by up to 0.015 ns. A displayed 0.00 ns net sum can hide multiple smaller increments. Unsupported units and malformed paths produce gaps. Each report is bounded to 4 MiB, 128 paths and 1,024 lines per path.

## Reference setup paths

| Measurement | GCD | Ibex |
| --- | --- | --- |
| Clock period | 1.1 ns | 8.0 ns |
| Final setup worst slack | −1.20488 ns | −0.377013 ns |
| Final hold worst slack | +0.429847 ns | +0.426791 ns |
| Launch to capture | `dpath.b_reg.out[2]$_DFFE_PP_` → `dpath.a_reg.out[10]$_DFFE_PP_` | `if_stage_i.instr_rdata_id_o[20]$_DFFE_PP_` → `gen_regfile_ff.register_file_i.rf_reg[58]$_DFFE_PN0P_` |
| Data delay | 2.06 ± 0.01 ns | 8.15 ± 0.01 ns |
| Cell increment sum | 2.04 ± 0.055 ns | 8.09 ± 0.225 ns |
| Net increment sum | 0.00 ± 0.055 ns | 0.03 ± 0.225 ns |
| Final source | `6_finish.rpt` lines 132–205 | `6_finish.rpt` lines 395–594 |

Stage trends read reported `__timing__{setup,hold}__ws`. WNS clips the signed worst slack at zero. A matched path comparison requires the same endpoint check, clock relationship, corner and byte-identical stage SDC. For Ibex the global-route worst path launches from bit 21, while CTS and final launch from bit 20. The bit-20 path changes data pins and its rounded slack moves from −0.12 to −0.38 ns. Cell and net attribution stays uncertain within the ±0.42 ns residual bounds.

Both references recorded zero total global-route overflow and matched LVS. Ibex recorded one final slew violation. Path-local RC, congestion and sizing histories require additional measurement. [Full physical comparison](https://github.com/wellitsabhinav/eda-flow/blob/e18b0b8d9e1531c6a44a4bb2bbac8f8ae771180c/docs/PHYSICAL_DIAGNOSIS.md)

## JSON schema and validation

| Field | Meaning |
| --- | --- |
| `run_id`, `timing_corner`, `constraint_identity` | Recorded run and verified final SDC |
| `critical_paths`, `delay_breakdowns` | Sampled valid paths with signed terms and rounding bounds |
| `stage_trends`, `matched_paths` | Stage extrema and comparisons of the same endpoint check |
| `observed_findings`, `derived_findings`, `hypotheses` | Measured, computed and proposed explanations |
| `missing_measurements`, `suggested_investigations` | Explicit gaps and ways to measure them |
| `evidence_references`, `integrity_status`, `evidence_identity` | Relative paths, hashes and line or record locators for the verified scope |

Schema 1 normalizes times to ns and uses null for unavailable measurements. Modified source bytes withdraw the affected claims. The supervisor stores this report at `observation.diagnosis` and can prioritize its supplied choices. Mock and live validation preserved the deterministic reports and abstained before inference on malformed, ambiguous and missing path controls. [Recorded evaluation](https://github.com/wellitsabhinav/eda-flow/blob/e18b0b8d9e1531c6a44a4bb2bbac8f8ae771180c/docs/DIAGNOSIS_EVALUATION.md)
