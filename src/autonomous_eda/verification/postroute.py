"""Strict post-route checks over the current ORFS checkpoint and native replay."""

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..evidence import Experiment, checked_artifact_bytes
from ..experiment import lvs_reference_files
from ..metrics import number
from .policy import State
from .timing import variant

FINAL_FILES = ("6_final.odb", "6_final.v", "6_final.sdc", "6_final.spef", "6_final.gds")
SLACK_METRICS = (
    "setup_worst_slack_ns",
    "hold_worst_slack_ns",
    "setup_tns_ns",
    "hold_tns_ns",
)
ELECTRICAL = ("max_slew", "max_cap", "max_fanout")


@dataclass(frozen=True)
class Check:
    state: State
    diagnostic: str
    inputs: dict[str, str] = field(default_factory=dict)
    measurements: dict[str, Any] = field(default_factory=dict)


def current_files(
    evidence: Experiment, attempt: dict[str, Any], names: tuple[str, ...]
) -> dict[str, str]:
    observed = {}
    for name in names:
        item = evidence["artifacts"].get(name)
        if (
            item
            and item["availability"] == "VERIFIED"
            and item["attempt"] == str(attempt.get("id"))
            and item["sha256"]
            and item["size"]
        ):
            observed[name] = item["sha256"]
    return observed


def extraction(root: Path, evidence: Experiment, spef: str, log: str) -> Check:
    artifacts = evidence["artifacts"]
    raw = checked_artifact_bytes(root, log, artifacts[log])
    counts = re.findall(rb"^\[INFO RCX-0443\] ([0-9]+) nets finished\b", raw or b"", re.M)
    expected_top = evidence["input_manifest"]["top"].encode()
    if len(counts) != 1 or not 0 < len(counts[0]) <= 12:
        return Check("BLOCKED", "The finish log has no unambiguous OpenRCX extraction count")
    count = int(counts[0])
    with (root / spef).open("rb") as stream:
        header, design = stream.readline(1024), stream.readline(1024)
        nets = sum(line.startswith(b"*D_NET ") for line in stream)
    inputs = {name: artifacts[name]["sha256"] or "" for name in (spef, log)}
    measured = {"openrcx_nets": count, "spef_nets": nets}
    if (
        not header.startswith(b'*SPEF "')
        or design.strip() != b'*DESIGN "' + expected_top + b'"'
        or count == 0
        or nets != count
    ):
        return Check("FAILED", "SPEF design or net count disagrees with OpenRCX", inputs, measured)
    return Check("PASSED", f"OpenRCX and SPEF agree on {count} extracted nets", inputs, measured)


def electrical(root: Path, evidence: Experiment, report: str) -> Check:
    artifact = evidence["artifacts"][report]
    raw = checked_artifact_bytes(root, report, artifact)
    keys = {f"finish__timing__drv__{name}": name for name in ELECTRICAL}
    measures: dict[str, int] = {}
    try:
        if not raw or not raw.lstrip().startswith(b"{"):
            raise ValueError("Expected an ORFS metrics object")
        pairs = json.loads(raw or b"", object_pairs_hook=list)
        for key, value in pairs:
            if key in keys:
                name = keys[key]
                if type(value) is not int or value < 0 or name in measures:
                    raise ValueError("Invalid or duplicate electrical-rule count")
                measures[name] = value
    except (TypeError, ValueError):
        measures.clear()
    inputs = {report: artifact["sha256"] or ""}
    if measures.keys() != set(ELECTRICAL):
        return Check("BLOCKED", "Final slew, capacitance or fanout counts are missing", inputs)
    if any(measures.values()):
        return Check("FAILED", "Final electrical-rule violations were reported", inputs, measures)
    return Check("PASSED", "Final slew, capacitance and fanout counts are zero", inputs, measures)


def evaluate(root: Path, evidence: Experiment, coverage: dict[str, Any]) -> dict[str, Check]:
    route_blocked = Check("BLOCKED", "Current detailed route and finish evidence is incomplete")
    replay_blocked = Check("BLOCKED", "No complete independent OpenROAD post-route replay")
    base = variant(evidence)
    results = f"results/{base}"
    logs = f"logs/{base}"
    final_report, finish_log = f"{logs}/6_report.json", f"{logs}/6_report.log"
    route_paths = (
        f"{results}/5_route.odb",
        f"{results}/5_route.sdc",
        f"{logs}/5_2_route.json",
    )
    final_paths = (*(f"{results}/{file}" for file in FINAL_FILES), final_report, finish_log)
    latest = {attempt["stage"]: attempt for attempt in evidence["attempts"]}
    route, finish = latest.get("route", {}), latest.get("finish", {})
    checks = {
        "routed_checkpoint": route_blocked,
        "route_connectivity": replay_blocked,
        "parasitic_extraction": route_blocked,
        "extracted_timing_replay": replay_blocked,
        "electrical_limits": route_blocked,
    }
    if evidence["origin"] != "controller" or evidence["provenance"].get("input_error"):
        return checks
    if "failed" in {route.get("state"), finish.get("state")}:
        checks["routed_checkpoint"] = Check("FAILED", "The latest detailed route or finish failed")
        return checks
    if (
        route.get("state") != "passed"
        or finish.get("state") != "passed"
        or route["id"] >= finish["id"]
    ):
        return checks
    routed = current_files(evidence, route, route_paths)
    finished = current_files(evidence, finish, final_paths)
    if len(routed) == len(route_paths) and len(finished) == len(final_paths):
        checks["routed_checkpoint"] = Check(
            "PASSED",
            "Current detailed-route and finish artifacts match their attempts",
            {**routed, **finished},
        )
    spef = f"{results}/6_final.spef"
    if spef in finished and finish_log in finished:
        checks["parasitic_extraction"] = extraction(root, evidence, spef, finish_log)
    if final_report in finished:
        checks["electrical_limits"] = electrical(root, evidence, final_report)

    context = coverage.get("context") or {}
    replay = context.get("post_route_replay") or {}
    replay_files = {**coverage.get("inputs", {}), **coverage.get("outputs", {})}
    connected = replay.get("routed")
    if isinstance(connected, bool):
        checks["route_connectivity"] = Check(
            "PASSED" if connected else "FAILED",
            "OpenROAD reports the final database fully routed"
            if connected
            else "OpenROAD found unrouted connections in the final database",
            replay_files,
        )
    if checks["parasitic_extraction"].state == "PASSED" and final_report in finished:
        compared = {
            name: (observed, recorded)
            for name in SLACK_METRICS
            if (observed := number(replay.get(name))) is not None
            and (recorded := evidence["metrics"][name]["value"]) is not None
        }
        if len(compared) == len(SLACK_METRICS):
            agrees = all(
                (observed < 0) == (recorded < 0)
                and math.isclose(observed, recorded, abs_tol=1e-6, rel_tol=1e-5)
                for observed, recorded in compared.values()
            )
            for analysis in ("setup", "hold"):
                worst = compared[f"{analysis}_worst_slack_ns"][0]
                total = compared[f"{analysis}_tns_ns"][0]
                agrees = agrees and total <= 0 and (worst < 0) == (total < 0)
            checks["extracted_timing_replay"] = Check(
                "PASSED" if agrees else "FAILED",
                "Independent extracted setup and hold agree with finish WNS and TNS"
                if agrees
                else "Independent extracted setup or hold disagrees with finish WNS/TNS",
                {**replay_files, final_report: finished[final_report]},
                {
                    "replay": {name: values[0] for name, values in compared.items()},
                    "finish": {name: values[1] for name, values in compared.items()},
                },
            )
    return checks


def deck_is_bound(evidence: Experiment, target: str) -> bool:
    finish: dict[str, Any] = next(
        (row for row in reversed(evidence["attempts"]) if row["stage"] == "finish"), {}
    )
    base = variant(evidence)
    inputs = [f"results/{base}/6_final.gds"]
    if target == "lvs":
        inputs.extend(f"results/{base}/{name}" for name in ("6_final.v", "6_final.odb"))
    current = current_files(evidence, finish, tuple(inputs))
    record = (evidence["provenance"].get("verification") or {}).get(target, {})
    if (
        finish.get("state") != "passed"
        or not current
        or len(current) != len(inputs)
        or record.get("finish_attempt") != finish["id"]
        or record.get("input_sha256") != current
    ):
        return False
    return target != "lvs" or all(
        (item := evidence["artifacts"].get(name))
        and item["availability"] == "VERIFIED"
        and item["sha256"] == record.get("artifacts", {}).get(name)
        for name in lvs_reference_files(base)
    )
