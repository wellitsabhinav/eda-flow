import json
from pathlib import Path
from typing import Any

import pytest
from test_verification import physical_fixture

from autonomous_eda.evidence import Experiment, import_reference
from autonomous_eda.manifest import fingerprint, sha256
from autonomous_eda.reference import IMAGE, REVISION
from autonomous_eda.verification import eco, eco_proof, postroute, timing
from autonomous_eda.verification.policy import PROFILES
from autonomous_eda.verification.process import Execution
from autonomous_eda.verification.report import report_run

RESULTS = "results/sky130hd/gcd/base"
LOGS = "logs/sky130hd/gcd/base"
NETLIST = f"{RESULTS}/6_final.v"


def routed_evidence(root: Path, *, spef_nets: int = 2, slew: int = 0) -> Experiment:
    metrics = {
        "finish__timing__setup__tns": 0,
        "finish__timing__hold__tns": 0,
        "finish__timing__drv__max_slew": slew,
        "finish__timing__drv__max_cap": 0,
        "finish__timing__drv__max_fanout": 0,
    }
    index = physical_fixture(root, metrics)
    record = json.loads(index.read_bytes())
    additions = {
        f"{RESULTS}/5_route.odb": "route",
        f"{RESULTS}/5_route.sdc": "route constraints",
        f"{RESULTS}/6_final.odb": "finish",
        f"{RESULTS}/6_final.v": "gate netlist",
        f"{RESULTS}/6_final.spef": '*SPEF "ieee 1481-1999"\n*DESIGN "gcd"\n'
        + "*D_NET test_net 1\n" * spef_nets,
        f"{LOGS}/6_report.log": "[INFO RCX-0443] 2 nets finished\n",
    }
    for name, data in additions.items():
        path = root / name
        path.write_text(data)
        record["sha256"][name] = sha256(path)
    index.write_text(json.dumps(record))
    evidence = import_reference(root, index)
    evidence["origin"] = "controller"
    evidence["attempts"] = [
        {"stage": "route", "id": 6, "state": "passed"},
        {"stage": "finish", "id": 7, "state": "passed"},
    ]
    for name, artifact in evidence["artifacts"].items():
        artifact["attempt"] = "6" if Path(name).name.startswith("5_") else "7"
    return evidence


def replay(*, routed: bool = True, setup: float = 0.1, hold: float = 0.2) -> dict[str, Any]:
    return {
        "routed": routed,
        "setup_worst_slack_ns": setup,
        "hold_worst_slack_ns": hold,
        "setup_tns_ns": 0,
        "hold_tns_ns": 0,
    }


def test_strict_postroute_requires_current_native_evidence(tmp_path: Path) -> None:
    evidence = routed_evidence(tmp_path)
    # The fixture on disk is a historical archive with no controller attempts.
    legacy = report_run(tmp_path, "post-route")
    assert legacy["verdicts"]["full_acceptance"] == "BLOCKED"
    assert legacy["gates"]["routed_checkpoint"]["status"] == "BLOCKED"

    coverage = {"context": {"post_route_replay": replay()}}
    checks = postroute.evaluate(tmp_path, evidence, coverage)
    assert all(row.state == "PASSED" for row in checks.values())
    assert checks["parasitic_extraction"].measurements["spef_nets"] == 2

    evidence["artifacts"][f"{RESULTS}/5_route.odb"]["attempt"] = "4"
    assert postroute.evaluate(tmp_path, evidence, coverage)["routed_checkpoint"].state == "BLOCKED"
    evidence["attempts"].append({"stage": "route", "id": 8, "state": "running"})
    assert all(
        row.state == "BLOCKED" for row in postroute.evaluate(tmp_path, evidence, coverage).values()
    )


def test_postroute_reports_independent_failures(tmp_path: Path) -> None:
    coverage = {"context": {"post_route_replay": replay(routed=False, setup=0.11)}}
    evidence = routed_evidence(tmp_path, slew=2)
    checks = postroute.evaluate(tmp_path, evidence, coverage)
    assert checks["route_connectivity"].state == "FAILED"
    assert checks["electrical_limits"].state == "FAILED"
    assert checks["extracted_timing_replay"].state == "FAILED"
    evidence = routed_evidence(tmp_path, spef_nets=1)
    checks = postroute.evaluate(tmp_path, evidence, coverage)
    assert checks["parasitic_extraction"].state == "FAILED"
    assert checks["extracted_timing_replay"].state == "BLOCKED"


def test_postroute_replay_rejects_ambiguous_and_nonfinite_values() -> None:
    assert timing.parse_replay(
        "AEDA_POST_ROUTE routed 0\n"
        "AEDA_POST_ROUTE setup_worst_slack_ns -1.1e-3\n"
        "AEDA_POST_ROUTE hold_worst_slack_ns 1e30\n"
        "AEDA_POST_ROUTE setup_tns_ns nan\n"
        "AEDA_POST_ROUTE hold_tns_ns 0\n"
        "AEDA_POST_ROUTE hold_tns_ns 0\n"
    ) == {"routed": False, "setup_worst_slack_ns": -0.0011}


def matrix(run_id: str, netlist_digest: str) -> dict[str, Any]:
    gates: dict[str, dict[str, Any]] = {
        name: {"status": "PASSED"} for name in PROFILES["post-route"]
    }
    gates["routed_checkpoint"]["inputs"] = {NETLIST: netlist_digest}
    gates["extracted_timing_replay"]["measurements"] = {"replay": replay()}
    return {
        "run_id": run_id,
        "decision_sha256": run_id,
        "run_inputs": {
            "manifest": {"top": "gcd", "design": "gcd", "platform": "sky130hd"},
            "rtl_identity": "c" * 64,
        },
        "timing_context": {
            "corner": "tt_025C_1v80",
            "clock_period_ns": 1.1,
            "synthesis_sdc_sha256": "d" * 64,
            "sdc_sha256": "e" * 64,
        },
        "toolchain": {"image": IMAGE, "orfs_revision": REVISION, "library": "sky130hd.lib"},
        "gates": gates,
        "verdicts": {"full_acceptance": "PASSED"},
    }


def test_eco_revalidates_proof_scope_and_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline, candidate = tmp_path / "baseline", tmp_path / "candidate"
    baseline.mkdir()
    candidate.mkdir()
    (baseline / "net.v").write_text("baseline")
    (candidate / "net.v").write_text("candidate")
    matrices = {
        baseline: matrix("baseline", sha256(baseline / "net.v")),
        candidate: matrix("candidate", sha256(candidate / "net.v")),
    }
    monkeypatch.setattr(eco, "report_run", lambda root, _profile: matrices[root])

    def fake_proof(work: Path, roots: tuple[Path, Path], *_args: object) -> dict[str, Any]:
        for label, root in zip(eco_proof.LABELS, roots, strict=True):
            (work / f"{label}.v").write_bytes((root / "net.v").read_bytes())
        (work / "prove.stdout.log").write_text("SAT proof finished - no model found: SUCCESS!\n")
        (work / "prove.stderr.log").write_text("")
        logs = {
            "command": ["yosys"],
            "return_code": 0,
            "started_at": "",
            "runtime_seconds": 0.1,
            "stop": None,
            "stdout": "prove.stdout.log",
            "stderr": "prove.stderr.log",
        }
        return {
            "status": "PASSED",
            "diagnostic": "",
            "matched_storage_cells": 1,
            "execution": [logs, logs],
            "image": IMAGE,
            "outputs": {item.name: sha256(item) for item in work.iterdir()},
        }

    monkeypatch.setattr(eco_proof, "run", fake_proof)
    result = eco.verify_eco(baseline, candidate)
    assert result["status"] == "PASSED"
    assert result == eco.report_eco(baseline, candidate)
    assert result.pop("decision_sha256") == fingerprint(result)

    matrices[candidate]["gates"]["extracted_timing_replay"]["measurements"]["replay"][
        "hold_tns_ns"
    ] = -0.01
    assert eco.report_eco(baseline, candidate)["gates"]["timing_regression"]["status"] == "FAILED"
    matrices[candidate]["timing_context"]["sdc_sha256"] = "0" * 64
    assert eco.report_eco(baseline, candidate)["gates"]["scope"]["status"] == "FAILED"
    matrices[candidate]["timing_context"]["sdc_sha256"] = "e" * 64
    receipt = candidate / result["gates"]["routed_equivalence"]["receipt"]
    (receipt.parent / "prove.stdout.log").write_text("tampered")
    assert eco.report_eco(baseline, candidate)["gates"]["routed_equivalence"]["status"] == "BLOCKED"
    with pytest.raises(KeyboardInterrupt):
        eco.verify_eco(baseline, candidate, cancelled=lambda: True)
    assert eco.report_eco(baseline, candidate)["attempt"] != result["attempt"]
    assert receipt.is_file()


def test_eco_solver_requires_a_single_completed_result(tmp_path: Path) -> None:
    output = tmp_path / "proof.stdout"
    (tmp_path / "proof.stderr").write_text("")
    execution = Execution(["yosys"], 0, "", 1, None, output.name, "proof.stderr")
    output.write_text("SAT proof finished - model found: FAIL!\n")
    assert eco_proof.outcome(tmp_path, execution)[0] == "FAILED"
    with output.open("a") as log:
        log.write("SAT proof finished - no model found: SUCCESS!\n")
    assert eco_proof.outcome(tmp_path, execution)[0] == "BLOCKED"
