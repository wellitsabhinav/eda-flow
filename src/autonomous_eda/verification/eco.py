"""Verify a function-preserving physical ECO between two controller runs."""

import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..manifest import fingerprint, integer, sha256
from ..mcp.snapshot import ordinary, relative_parts
from ..metrics import number
from ..reference import IMAGE
from . import eco_proof
from .policy import PROFILES, State, verdict
from .postroute import SLACK_METRICS
from .process import Execution
from .report import atomic, read_json, report_run, writer

NAMESPACE = "eco"
LATEST = f"{NAMESPACE}/latest.json"
ATTEMPTS = f"{NAMESPACE}/attempts"
BASELINE_MUST_PASS = {
    "artifact_integrity",
    "synthesis",
    "routed_checkpoint",
    "route_connectivity",
    "parasitic_extraction",
    "extracted_timing_replay",
    "gds_generation",
    "gds_reopen",
    "timing_coverage",
}


def gate(status: State, diagnostic: str, **fields: Any) -> dict[str, Any]:
    return {"status": status, "diagnostic": diagnostic, **fields}


def selection(candidate: Path) -> dict[str, Any] | None:
    folder = candidate / NAMESPACE
    if not folder.exists() and not folder.is_symlink():
        return None
    ordinary(folder, directory=True)
    path = candidate / LATEST
    if not path.exists() and not path.is_symlink():
        return None
    value = read_json(path)
    attempt, digest = value.get("attempt"), value.get("receipt_sha256")
    if (
        set(value) != {"schema_version", "attempt", "receipt_sha256"}
        or value["schema_version"] != 1
        or not isinstance(attempt, str)
        or not re.fullmatch(r"[0-9a-f]{32}", attempt)
        or (
            digest is not None
            and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest))
        )
    ):
        raise ValueError("Invalid ECO attempt index")
    return value


def identity(matrix: dict[str, Any]) -> dict[str, Any]:
    manifest = matrix["run_inputs"].get("manifest", {})
    context = matrix["timing_context"]
    tools = matrix["toolchain"]
    return {
        "top": manifest.get("top"),
        "design": manifest.get("design"),
        "platform": manifest.get("platform"),
        "rtl_identity": matrix["run_inputs"].get("rtl_identity"),
        "orfs_revision": tools.get("orfs_revision"),
        "image": tools.get("image"),
        "library": tools.get("library"),
        "corner": context.get("corner"),
        "clock_period_ns": context.get("clock_period_ns"),
        "synthesis_sdc_sha256": context.get("synthesis_sdc_sha256"),
        "final_sdc_sha256": context.get("sdc_sha256"),
    }


def compare_scope(
    matrices: tuple[dict[str, Any], dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    baseline, candidate = matrices
    if baseline["run_id"] == candidate["run_id"]:
        return gate("FAILED", "The candidate must have a different controller run ID"), None
    identities = [identity(matrix) for matrix in matrices]
    for matrix, scope in zip(matrices, identities, strict=True):
        if (
            matrix["gates"]["artifact_integrity"]["status"] != "PASSED"
            or matrix["gates"]["routed_checkpoint"]["status"] != "PASSED"
            or any(value is None for value in scope.values())
        ):
            return gate(
                "BLOCKED", "Both runs need intact controller routes and timing inputs"
            ), None
    changed = [key for key in identities[0] if identities[0][key] != identities[1][key]]
    if changed:
        return gate("FAILED", f"ECO scope changed ({', '.join(changed)})"), None
    scope = identities[0]
    if scope["image"] != IMAGE or scope["platform"] != "sky130hd":
        return gate("BLOCKED", "Routed proof requires the pinned Sky130HD toolchain"), None
    netlist = f"results/{scope['platform']}/{scope['design']}/base/6_final.v"
    binding = {
        "scope": scope,
        "run_ids": [matrix["run_id"] for matrix in matrices],
        "netlists": [
            {"path": netlist, "sha256": matrix["gates"]["routed_checkpoint"]["inputs"][netlist]}
            for matrix in matrices
        ],
    }
    return gate("PASSED", "Both runs match the frozen RTL and timing scope", scope=scope), binding


def timing_regression(matrices: tuple[dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    replays = [matrix["gates"]["extracted_timing_replay"] for matrix in matrices]
    unavailable = gate("BLOCKED", "Both runs need matching independent extracted timing replay")
    if any(row["status"] != "PASSED" for row in replays):
        return unavailable
    values = [row["measurements"]["replay"] for row in replays]
    deltas = {}
    for name in SLACK_METRICS:
        baseline, candidate = number(values[0].get(name)), number(values[1].get(name))
        if baseline is None or candidate is None:
            return unavailable
        deltas[name] = {"baseline": baseline, "candidate": candidate, "delta": candidate - baseline}
    worsened = [name for name, change in deltas.items() if change["delta"] < -1e-6]
    if worsened:
        return gate("FAILED", f"ECO timing regressed ({', '.join(worsened)})", metrics_ns=deltas)
    return gate(
        "PASSED", "Extracted setup and hold worst slack and TNS did not regress", metrics_ns=deltas
    )


def read_proof(
    candidate: Path, selected: dict[str, Any] | None, binding: dict[str, Any] | None
) -> dict[str, Any]:
    if binding is None:
        return gate("BLOCKED", "Routed netlist proof requires a compatible baseline")
    if not selected or not selected["receipt_sha256"]:
        return gate("BLOCKED", "No completed routed-netlist proof attempt")
    rel = f"{ATTEMPTS}/{selected['attempt']}"
    work = candidate / rel
    try:
        ordinary(work.parent, directory=True)
        ordinary(work, directory=True)
        receipt = work / "receipt.json"
        ordinary(receipt, directory=False)
        if sha256(receipt) != selected["receipt_sha256"]:
            raise ValueError("ECO proof receipt digest changed")
        proof = read_json(receipt)
        if (
            proof["schema_version"] != 1
            or proof["attempt"] != selected["attempt"]
            or proof["binding"] != binding
            or proof["image"] != IMAGE
        ):
            raise ValueError("ECO proof inputs, toolchain or attempt changed")
        outputs = proof["outputs"]
        for name, digest in outputs.items():
            if len(relative_parts(name)) != 1:
                raise ValueError("Invalid ECO proof artifact path")
            path = work / name
            ordinary(path, directory=False)
            if sha256(path) != digest:
                raise ValueError(f"ECO proof artifact digest changed ({name})")
        if proof["status"] in {"PASSED", "FAILED"}:
            if len(proof["execution"]) != 2:
                raise ValueError("The ECO proof tool did not complete both steps")
            run = Execution(**proof["execution"][-1])
            if not {run.stdout, run.stderr} <= outputs.keys() or any(
                outputs.get(f"{label}.v") != netlist["sha256"]
                for label, netlist in zip(eco_proof.LABELS, binding["netlists"], strict=True)
            ):
                raise ValueError("The proof logs or staged routed netlists are unbound")
            status, reason = eco_proof.outcome(work, run)
            if status != proof["status"]:
                raise ValueError("The ECO proof status disagrees with the retained solver output")
        elif proof["status"] == "BLOCKED":
            status, reason = "BLOCKED", proof["diagnostic"]
        else:
            raise ValueError("Unrecognized ECO proof status")
        return gate(
            status,
            reason,
            receipt=f"{rel}/receipt.json",
            receipt_sha256=selected["receipt_sha256"],
            matched_storage_cells=proof["matched_storage_cells"],
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        return gate("BLOCKED", str(error))


def roots(baseline: Path, candidate: Path) -> tuple[Path, Path]:
    paths = (baseline.resolve(), candidate.resolve())
    if paths[0] == paths[1] or not all(path.is_dir() for path in paths):
        raise ValueError("ECO requires two distinct existing run directories")
    return paths


def report_eco(baseline: Path, candidate: Path) -> dict[str, Any]:
    baseline, candidate = roots(baseline, candidate)
    selected = selection(candidate)
    matrices = (report_run(baseline, "post-route"), report_run(candidate, "post-route"))
    scope, binding = compare_scope(matrices)
    required = {name: matrices[0]["gates"][name]["status"] for name in PROFILES["post-route"]}
    unresolved = [
        name
        for name, state in required.items()
        if state not in ({"PASSED"} if name in BASELINE_MUST_PASS else {"PASSED", "FAILED"})
    ]
    candidate_status = matrices[1]["verdicts"]["full_acceptance"]
    gates = {
        "scope": scope,
        "baseline_evidence": gate(
            "BLOCKED" if unresolved else "PASSED",
            f"Baseline evidence is unresolved ({', '.join(unresolved)})"
            if unresolved
            else "Baseline physical checks have recorded outcomes",
            gates=required,
        ),
        "routed_equivalence": read_proof(candidate, selected, binding),
        "timing_regression": (
            timing_regression(matrices)
            if binding
            else gate("BLOCKED", "ECO timing contexts differ")
        ),
        "candidate_post_route": gate(candidate_status, "Candidate strict post-route acceptance"),
    }
    result = {
        "schema_version": 1,
        "baseline": {
            "run_id": matrices[0]["run_id"],
            "post_route_sha256": matrices[0]["decision_sha256"],
        },
        "candidate": {
            "run_id": matrices[1]["run_id"],
            "post_route_sha256": matrices[1]["decision_sha256"],
        },
        "attempt": selected["attempt"] if selected else None,
        "gates": gates,
        "status": verdict([row["status"] for row in gates.values()]),
    }
    if selected != selection(candidate):
        raise ValueError("ECO attempt changed during evaluation; retry report")
    return {**result, "decision_sha256": fingerprint(result)}


def verify_eco(
    baseline: Path,
    candidate: Path,
    *,
    timeout: int = 120,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    baseline, candidate = roots(baseline, candidate)
    timeout = integer(timeout, "ECO proof timeout", 900)
    with writer(candidate, NAMESPACE):
        previous = selection(candidate)
        if previous and previous["receipt_sha256"] is None:
            prior_work = candidate / ATTEMPTS / previous["attempt"]
            if prior_work.exists() or prior_work.is_symlink():
                ordinary(prior_work.parent, directory=True)
                ordinary(prior_work, directory=True)
                eco_proof.cleanup(prior_work)
        attempt = uuid.uuid4().hex
        latest: dict[str, Any] = {"schema_version": 1, "attempt": attempt, "receipt_sha256": None}
        atomic(candidate / LATEST, latest)
        if cancelled():
            raise KeyboardInterrupt
        matrices = (report_run(baseline, "post-route"), report_run(candidate, "post-route"))
        _, binding = compare_scope(matrices)
        if binding is not None:
            ordinary(candidate / NAMESPACE, directory=True)
            attempts = candidate / ATTEMPTS
            attempts.mkdir(exist_ok=True)
            ordinary(attempts, directory=True)
            work = attempts / attempt
            work.mkdir()
            proof = eco_proof.run(
                work,
                (baseline, candidate),
                binding["netlists"],
                binding["scope"]["top"],
                matrices[1]["run_id"],
                timeout,
                cancelled,
            )
            receipt = work / "receipt.json"
            atomic(receipt, {**proof, "schema_version": 1, "attempt": attempt, "binding": binding})
            latest["receipt_sha256"] = sha256(receipt)
            atomic(candidate / LATEST, latest)
        return report_eco(baseline, candidate)
