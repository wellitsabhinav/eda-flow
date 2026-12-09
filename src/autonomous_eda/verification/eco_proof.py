"""Prove output and state-transition correspondence in routed Sky130HD netlists."""

import json
import math
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..evidence import SKY130_LIBRARY
from ..manifest import identifier, sha256
from ..orfs import DispatchStopped, container_command, execute, preflight
from ..reference import IMAGE, ORFS_ROOT
from ..telemetry import ResourceContext, timestamp
from .policy import State
from .process import MAX_LOG, Execution, log_text
from .rtl import local_file
from .timing import cleanup_interrupted

YOSYS = f"{ORFS_ROOT}/tools/install/yosys/bin/yosys"
LIBERTY = f"{ORFS_ROOT}/flow/platforms/sky130hd/lib/{SKY130_LIBRARY}"
MODEL_LIMIT = 64 * 1024**2
COMBINATIONAL = {
    f"$_{name}_"
    for name in ("BUF", "NOT", "AND", "OR", "NAND", "NOR", "XOR", "XNOR", "MUX", "ANDNOT", "ORNOT")
}
STORAGE = re.compile(r"\$_DFF_[PN](?:[PN][01])?_")
# The pinned Liberty importer gives each flattened storage cell its physical
# instance prefix and an auto-generated suffix. Only the prefix is stable.
INSTANCE = re.compile(r"\$flatten\\(.+)\.\$auto\$liberty\.cc:\d+:create_ff\$\d+")
LABELS = ("baseline", "candidate")
STEPS = ("models", "prove")


def ports(model: dict[str, Any]) -> dict[str, tuple[object, ...]]:
    return {
        name: (
            p["direction"],
            len(p["bits"]),
            p.get("offset", 0),
            p.get("upto", 0),
            p.get("signed", 0),
        )
        for name, p in model["ports"].items()
    }


def load_model(path: Path, top: str) -> dict[str, Any]:
    if path.stat().st_size > MODEL_LIMIT:
        raise ValueError("Flattened Yosys model exceeds the proof size limit")
    modules = json.loads(path.read_bytes())["modules"]
    if modules.keys() != {top}:
        raise ValueError("Proof requires a fully flattened netlist with all cells modeled")
    model: dict[str, Any] = modules[top]
    if (
        not any(p["direction"] == "output" and p["bits"] for p in model["ports"].values())
        or any(p["direction"] not in {"input", "output"} for p in model["ports"].values())
        or {"blackbox", "whitebox"} & model["attributes"].keys()
    ):
        raise ValueError("Proof requires a concrete top with input/output ports")
    nets = model["netnames"].values()
    if any(
        "init" in net.get("attributes", {}) or any(bit in ("x", "z") for bit in net["bits"])
        for net in nets
    ) or any(
        bit in ("x", "z")
        for cell in model["cells"].values()
        for bits in cell["connections"].values()
        for bit in bits
    ):
        raise ValueError(
            "Proof encountered explicit initialization, unknown or high-impedance bits"
        )
    return model


def storage(model: dict[str, Any]) -> dict[str, tuple[str, str]]:
    matched = {}
    outputs = set()
    for name, cell in model["cells"].items():
        kind = cell["type"]
        if kind in COMBINATIONAL:
            continue
        instance = INSTANCE.fullmatch(name)
        if not STORAGE.fullmatch(kind) or not instance or cell["parameters"]:
            raise ValueError(f"Unsupported routed proof cell: {kind}")
        instance_name = instance[1]
        connections = cell["connections"]
        expected = {"C", "D", "Q", "R"} if len(kind) == len("$_DFF_PP0_") else {"C", "D", "Q"}
        if (
            instance_name in matched
            or set(connections) != expected
            or any(len(bits) != 1 for bits in connections.values())
            or type(connections["Q"][0]) is not int
            or connections["Q"][0] in outputs
        ):
            raise ValueError("The routed storage correspondence is ambiguous")
        outputs.add(connections["Q"][0])
        matched[instance_name] = (name, kind)
    return matched


def prepare_miter(work: Path, top: str) -> int:
    models = [load_model(work / f"{label}.json", top) for label in LABELS]
    if ports(models[0]) != ports(models[1]):
        raise ValueError("Baseline and candidate top ports differ")
    registers = [storage(model) for model in models]
    if {key: row[1] for key, row in registers[0].items()} != {
        key: row[1] for key, row in registers[1].items()
    }:
        raise ValueError("Storage instance names, clock edges or reset behaviors differ")
    for label, model, cells in zip(LABELS, models, registers, strict=True):
        for number, instance in enumerate(sorted(cells)):
            name, _ = cells[instance]
            cell = model["cells"].pop(name)
            # Compare D, clock and any asynchronous reset for every matched
            # register, with the two Q values replaced by one shared SAT input.
            for pin, bits in sorted(cell["connections"].items()):
                port = f"aeda_state_{number}_{pin}"
                if port in model["netnames"] or port in model["ports"]:
                    raise ValueError("Proof port name collides with a routed net")
                model["netnames"][port] = {"hide_name": 0, "bits": bits, "attributes": {}}
                model["ports"][port] = {
                    "direction": "input" if pin == "Q" else "output",
                    "bits": bits,
                }
        (work / f"{label}-cut.json").write_text(
            json.dumps({"modules": {top: model}}), encoding="utf-8"
        )
    return len(registers[0])


def outcome(work: Path, run: Execution) -> tuple[State, str]:
    if run.stop or run.return_code != 0:
        return "BLOCKED", run.stop or "Yosys did not complete the routed-netlist proof"
    stdout, stderr = log_text(work, run.stdout), log_text(work, run.stderr)
    if re.search(r"(?m)^ERROR:", stdout + "\n" + stderr):
        return "BLOCKED", "Yosys reported a proof error"
    success = stdout.splitlines().count("SAT proof finished - no model found: SUCCESS!")
    failure = stdout.splitlines().count("SAT proof finished - model found: FAIL!")
    if success == 1 and failure == 0:
        return "PASSED", "Yosys proved equal outputs and storage inputs for all defined states"
    if failure == 1 and success == 0:
        return "FAILED", "Yosys found a routed output or storage-input counterexample"
    return "BLOCKED", "Yosys did not emit one unambiguous SAT outcome"


def cleanup(work: Path) -> None:
    for step in STEPS:
        cleanup_interrupted(work, label=step, marker_name=f"{step}.dispatch.txt")


def run(
    work: Path,
    roots: tuple[Path, Path],
    netlists: list[dict[str, str]],
    top: str,
    candidate_id: str,
    timeout: int,
    cancelled: Callable[[], bool],
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    runs: list[Execution] = []
    state: State = "BLOCKED"
    registers = None
    try:
        docker = preflight(timeout=min(timeout, 30))
        top = identifier(top, "ECO proof top")

        def invoke(step: str, script: list[str]) -> Execution:
            (work / f"{step}.ys").write_text("\n".join(script) + "\n", encoding="utf-8")
            name = f"aeda-{uuid.uuid4().hex}"
            (work / f"{step}.dispatch.txt").write_text(name, encoding="ascii")
            command = [
                *container_command(docker, work, name, 1, 1200, max_processes=128),
                YOSYS,
                "-Q",
                "-T",
                "-s",
                f"/work/{step}.ys",
            ]
            stdout, stderr = work / f"{step}.stdout.log", work / f"{step}.stderr.log"

            def guard() -> float:
                if cancelled():
                    raise DispatchStopped("cancelled")
                if any(
                    path.exists() and path.stat().st_size > MAX_LOG for path in (stdout, stderr)
                ):
                    raise DispatchStopped("Yosys output limit exceeded")
                return deadline - time.monotonic()

            resources = ResourceContext(
                work, "eco_equivalence", candidate_id, name, IMAGE, 1, 1200 * 2**20, 128, 0
            )
            started = timestamp()
            remaining = guard()
            if remaining <= 0:
                raise ValueError("ECO proof deadline expired")
            code, elapsed = execute(
                command,
                math.ceil(remaining),
                stdout,
                name,
                resources=resources,
                guard=guard,
                stderr_path=stderr,
            )
            stop = (
                "Yosys output limit exceeded"
                if max(stdout.stat().st_size, stderr.stat().st_size) > MAX_LOG
                else None
            )
            result = Execution(command, code, started, elapsed, stop, stdout.name, stderr.name)
            runs.append(result)
            return result

        commands = []
        for label, root, netlist in zip(LABELS, roots, netlists, strict=True):
            staged = work / f"{label}.v"
            shutil.copyfile(local_file(root, netlist["path"]), staged)
            if sha256(staged) != netlist["sha256"]:
                raise ValueError(f"{label} routed netlist changed during staging")
            commands.extend(
                [
                    "read_liberty -ignore_miss_func -ignore_miss_dir "
                    f"-ignore_miss_data_latch {LIBERTY}",
                    f"read_verilog -noautowire /work/{label}.v",
                    f"hierarchy -check -top {top}",
                    "proc",
                    "flatten -noscopeinfo",
                    "opt_clean",
                    "check -assert",
                    f"write_json /work/{label}.json",
                    "design -reset",
                ]
            )
        models = invoke("models", commands)
        if models.stop or models.return_code != 0:
            raise ValueError(models.stop or "Yosys could not model both routed netlists")
        registers = prepare_miter(work, top)
        proved = invoke(
            "prove",
            [
                "read_json /work/baseline-cut.json",
                f"rename {top} aeda_gold",
                "read_json /work/candidate-cut.json",
                f"rename {top} aeda_gate",
                "miter -equiv -flatten aeda_gold aeda_gate aeda_miter",
                "hierarchy -check -top aeda_miter",
                "check -assert",
                "sat -set-def-inputs -prove trigger 0 -show-inputs -show-outputs",
            ],
        )
        state, reason = outcome(work, proved)
    except (
        DispatchStopped,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ) as error:
        reason = str(error)
    if cancelled() or reason == "cancelled":
        raise KeyboardInterrupt
    return {
        "status": state,
        "diagnostic": reason,
        "matched_storage_cells": registers,
        "image": IMAGE,
        "execution": [asdict(item) for item in runs],
        "outputs": {path.name: sha256(path) for path in sorted(work.iterdir()) if path.is_file()},
    }
