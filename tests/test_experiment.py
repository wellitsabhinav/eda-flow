import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from autonomous_eda import gcd_timing
from autonomous_eda.evidence import get_experiment
from autonomous_eda.experiment import (
    check_inputs,
    initialize,
    report,
    restore_archived_global_route_report,
    run_stages,
)
from autonomous_eda.manifest import ORFSManifest, load_manifest, sha256
from autonomous_eda.mcp.snapshot import Source, load_evidence
from autonomous_eda.orfs import (
    artifact_hashes,
    make_command,
    preserve_invalid_artifacts,
    stage_plan,
)

REFERENCE = Path("configs/gcd-sky130hd.toml")
CLOSURE = Path("configs/gcd-sky130hd-closure.toml")


def test_gcd_closure_uses_only_the_fixed_period_override() -> None:
    original = load_manifest(REFERENCE)
    closure = load_manifest(CLOSURE)
    assert isinstance(original, ORFSManifest) and isinstance(closure, ORFSManifest)
    assert stage_plan(original) == stage_plan(closure)
    assert not any(option.startswith("SDC_FILE=") for option in make_command(original, "synth"))
    assert f"SDC_FILE=/work/{gcd_timing.CLOSURE_SDC_PATH}" in make_command(closure, "synth")
    reference_sdc = gcd_timing.CLOSURE_SDC.replace(b"set clk_period 2.60", b"set clk_period 1.1")
    assert hashlib.sha256(reference_sdc).hexdigest() == gcd_timing.UPSTREAM_SDC_SHA256
    with pytest.raises(ValueError, match="supported upstream reference"):
        stage_plan(replace(closure, clock_period_ns=2.59))


def test_gcd_closure_artifact_invalidates_readback_when_modified(tmp_path: Path) -> None:
    closure = load_manifest(CLOSURE)
    assert isinstance(closure, ORFSManifest)
    root = tmp_path / "run"
    initialize(root, CLOSURE, closure, 1024)
    relative = gcd_timing.CLOSURE_SDC_PATH
    evidence = load_evidence(Source.register(root), tmp_path / "snapshot")
    assert evidence["provenance"]["input_error"] is None
    assert evidence["artifacts"][relative]["availability"] == "VERIFIED"
    assert relative in evidence["constraints"]
    (root / relative).write_bytes(b"changed")
    changed = get_experiment(root)
    assert "closure constraint differs" in changed["provenance"]["input_error"]
    assert changed["artifacts"][relative]["availability"] == "MODIFIED"


def test_route_retry_preserves_and_restores_its_upstream_timing_report(tmp_path: Path) -> None:
    manifest = load_manifest(REFERENCE)
    assert isinstance(manifest, ORFSManifest)
    root = (tmp_path / "run").resolve()
    initialize(root, REFERENCE, manifest, 1024)
    name = "reports/sky130hd/gcd/base/5_global_route.rpt"
    report_path = root / name
    report_path.parent.mkdir(parents=True)
    report_path.write_bytes(b"verified global route report")
    log = f"attempts/aeda-{'0' * 32}/route.log"
    history = (root / log).parent / "previous"
    stale = report_path.with_name("5_route_drc.rpt")
    stale.write_bytes(b"interim route diagnostics")
    preserve_invalid_artifacts(root, "route", history)
    assert report_path.is_file() and (history / stale.relative_to(root)).is_file()
    digest = sha256(report_path)
    archived = history / name
    report_path.rename(archived)
    with closing(sqlite3.connect(root / "run.sqlite3")) as db, db:
        db.execute(
            "INSERT INTO attempts(stage,state,artifacts,log) VALUES ('grt','passed',?,'grt.log')",
            (json.dumps({name: digest}),),
        )
        db.execute("INSERT INTO attempts(stage,state,log) VALUES ('route','failed',?)", (log,))
        restore_archived_global_route_report(root, db, manifest)
        assert sha256(report_path) == sha256(archived) == digest
        report_path.write_bytes(b"changed output")
        restore_archived_global_route_report(root, db, manifest)
        assert report_path.read_bytes() == b"changed output"


def test_stage_plan_and_validation(tmp_path: Path) -> None:
    manifest = load_manifest(REFERENCE)
    assert isinstance(manifest, ORFSManifest)
    stages = stage_plan(manifest)
    assert [stage.name for stage in stages] == [
        "synth",
        "floorplan",
        "place",
        "cts",
        "grt",
        "route",
        "finish",
    ]
    assert stages[-1].after == ("route",)
    with pytest.raises(ValueError, match="missing"):
        artifact_hashes(tmp_path, stages[0])
    for relative in stages[0].outputs:
        output = tmp_path / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.touch()
    with pytest.raises(ValueError, match="empty"):
        artifact_hashes(tmp_path, stages[0])


def test_checkpoint_reuse_requires_matching_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = load_manifest(REFERENCE)
    assert isinstance(manifest, ORFSManifest)
    root = tmp_path / "run"
    initialize(root, REFERENCE, manifest, 1024)
    first = stage_plan(manifest)[0]
    for relative in first.outputs:
        output = root / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("checkpoint", encoding="utf-8")
    monkeypatch.setattr("autonomous_eda.experiment.container_command", lambda *args: ["docker"])
    monkeypatch.setattr("autonomous_eda.experiment.execute", lambda *args, **kwargs: (1, 0.1))
    with closing(sqlite3.connect(root / "run.sqlite3")) as db:
        with db:
            db.execute(
                "INSERT INTO attempts(stage,state,artifacts,log) VALUES (?,?,?,?)",
                ("synth", "passed", json.dumps(artifact_hashes(root, first)), "original.log"),
            )
        assert not run_stages(root, db, manifest, "docker", 1024)
        assert [row["stage"] for row in report(root)["attempts"]] == ["synth", "floorplan"]
        (root / first.outputs[0]).write_text("damaged", encoding="utf-8")
        assert not run_stages(root, db, manifest, "docker", 1024)
        assert report(root)["attempts"][-1]["stage"] == "synth"
        assert list((root / "attempts").glob("*/previous/results/*/*/base/1_synth.odb"))


def test_interrupted_dispatch_recovers_and_changed_input_disallows_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = load_manifest(REFERENCE)
    assert isinstance(manifest, ORFSManifest)
    root = tmp_path / "run"
    initialize(root, REFERENCE, manifest, 1024)
    container = "aeda-" + "0" * 32
    removed = []

    def remove(_docker: str, name: str) -> None:
        removed.append(name)

    monkeypatch.setattr("autonomous_eda.experiment.remove_interrupted_container", remove)
    monkeypatch.setattr("autonomous_eda.experiment.container_command", lambda *args: ["docker"])
    monkeypatch.setattr("autonomous_eda.experiment.execute", lambda *args, **kwargs: (1, 0.1))
    with closing(sqlite3.connect(root / "run.sqlite3")) as db:
        with db:
            db.execute(
                "INSERT INTO attempts(stage,state,log) VALUES ('synth','running',?)",
                (f"attempts/{container}/synth.log",),
            )
        assert not run_stages(root, db, manifest, "docker", 1024)
        assert removed == [container]
        attempts = report(root)["attempts"]
        assert [attempt["state"] for attempt in attempts] == ["interrupted", "failed"]
        assert attempts[0]["ended_at"] and attempts[1]["command"]
        with (root / "manifest.toml").open("a") as stream:
            stream.write("\n# Different bytes\n")
        with pytest.raises(ValueError, match="immutable run input"):
            check_inputs(root, db, manifest)
        assert report(root)["input_error"]


def test_unknown_checkpoint_schema_fails_closed(tmp_path: Path) -> None:
    manifest = load_manifest(REFERENCE)
    assert isinstance(manifest, ORFSManifest)
    initialize(tmp_path / "run", REFERENCE, manifest, 1024)
    with closing(sqlite3.connect(tmp_path / "run" / "run.sqlite3")) as db:
        db.execute("PRAGMA user_version=99")
    with pytest.raises(ValueError, match="unsupported run database version"):
        report(tmp_path / "run")
