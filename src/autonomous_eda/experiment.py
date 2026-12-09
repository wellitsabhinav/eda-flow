"""Persist runs, attempts, stage checkpoints, and their evidence in SQLite."""

from __future__ import annotations

import errno
import hashlib
import json
import shutil
import signal
import sqlite3
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import gcd_timing
from .diagnostic_artifacts import supplemental_artifacts
from .doctor import available_cpus, memory_bytes
from .manifest import ORFSManifest, fingerprint, integer, load_manifest, sha256
from .metrics import summarize
from .opentitan_physical import check_bundle, check_translated_rtl, selected, stage_bundle
from .orfs import (
    GDS_CHECK,
    DispatchGuard,
    DispatchStopped,
    Stage,
    artifact_hashes,
    container_command,
    execute,
    make_command,
    preflight,
    preserve_invalid_artifacts,
    record_interrupted_dispatch,
    remove_interrupted_container,
    stage_plan,
    terminate_on_signal,
)
from .reference import IMAGE
from .telemetry import ResourceContext, receipt_path, samples_path


def now() -> str:
    return datetime.now(UTC).isoformat()


def verification_files(variant: str, target: str) -> tuple[str, str]:
    if target == "drc":
        return f"reports/{variant}/6_drc_count.rpt", f"reports/{variant}/6_drc.lyrdb"
    return f"logs/{variant}/6_lvs.log", f"results/{variant}/6_lvs.lvsdb"


def lvs_reference_files(variant: str) -> tuple[str, str]:
    return f"results/{variant}/6_final.cdl", f"objects/{variant}/6_final_concat.cdl"


def db_version(db: sqlite3.Connection) -> int:
    version = int(db.execute("PRAGMA user_version").fetchone()[0])
    if version not in {0, 2}:
        raise ValueError(f"unsupported run database version: {version}")
    return version


def initialize(
    root: Path,
    manifest_path: Path,
    manifest: ORFSManifest,
    memory_mib: int,
    *,
    translated_rtl: Path | None = None,
) -> None:
    stage_plan(manifest)
    integer(memory_mib, "memory_mib", 1048576)
    if load_manifest(manifest_path) != manifest:
        raise ValueError("manifest changed before initialization")
    aes = selected(manifest.platform, manifest.design)
    if aes and translated_rtl is None:
        raise ValueError("the AES run requires --translated-rtl")
    if translated_rtl is not None:
        if not aes:
            raise ValueError("--translated-rtl is supported only for the pinned OpenTitan AES")
        check_translated_rtl(translated_rtl)
    root.mkdir(parents=True, exist_ok=False)
    if gcd_timing.selected(manifest.platform, manifest.design, manifest.clock_period_ns):
        gcd_timing.stage(root)
    if translated_rtl is not None:
        stage_bundle(translated_rtl, root)
    shutil.copyfile(manifest_path, root / "manifest.toml")
    if load_manifest(root / "manifest.toml") != manifest:
        raise ValueError("manifest changed during initialization")
    (root / "validate_gds.rb").write_text(GDS_CHECK, encoding="utf-8")
    with closing(sqlite3.connect(root / "run.sqlite3")) as db, db:
        db.executescript("""
            BEGIN;
            PRAGMA user_version=2;
            CREATE TABLE run (
              manifest TEXT NOT NULL,
              image TEXT NOT NULL,
              memory_mib INTEGER NOT NULL,
              run_id TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL,
              manifest_sha256 TEXT NOT NULL,
              configuration_sha256 TEXT NOT NULL,
              validation_sha256 TEXT NOT NULL
            );
            CREATE TABLE attempts (
              id INTEGER PRIMARY KEY,
              stage TEXT NOT NULL,
              state TEXT NOT NULL,
              runtime_seconds REAL,
              detail TEXT,
              artifacts TEXT,
              log TEXT NOT NULL,
              started_at TEXT,
              ended_at TEXT,
              command TEXT,
              exit_code INTEGER
            );
        """)
        db.execute(
            "INSERT INTO run VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                json.dumps(asdict(manifest)),
                IMAGE,
                memory_mib,
                uuid.uuid4().hex,
                now(),
                sha256(root / "manifest.toml"),
                fingerprint([asdict(manifest), IMAGE, memory_mib]),
                sha256(root / "validate_gds.rb"),
            ),
        )


@contextmanager
def execution_lock(root: Path) -> Iterator[None]:
    if sys.platform != "linux":
        raise ValueError("experiment execution requires Linux")
    import fcntl

    with (root / "execution.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("another process is already executing this experiment") from error
        previous = signal.signal(signal.SIGTERM, terminate_on_signal)
        try:
            yield
        finally:
            signal.signal(signal.SIGTERM, previous)


def check_inputs(root: Path, db: sqlite3.Connection, manifest: ORFSManifest) -> int:
    if gcd_timing.selected(manifest.platform, manifest.design, manifest.clock_period_ns):
        gcd_timing.check(root)
    if selected(manifest.platform, manifest.design):
        check_bundle(root)
    expected, image, limit = db.execute("SELECT manifest, image, memory_mib FROM run").fetchone()
    saved = json.loads(expected)
    saved.setdefault("core_utilization", None)
    if saved != asdict(manifest) or image != IMAGE:
        raise ValueError("manifest or tool image changed since initialization")
    if db_version(db) == 2:
        identity = db.execute(
            "SELECT manifest_sha256, configuration_sha256, validation_sha256 FROM run"
        ).fetchone()
        validation = root / "validate_gds.rb"
        if (
            not validation.resolve().is_relative_to(root)
            or validation.read_text(encoding="utf-8") != GDS_CHECK
        ):
            raise ValueError("invalid GDS validation script")
        if tuple(identity) != (
            sha256(root / "manifest.toml"),
            fingerprint([saved, image, limit]),
            sha256(root / "validate_gds.rb"),
        ):
            raise ValueError("immutable run input or configuration hash mismatch")
    elif (root / "validate_gds.rb").read_text(encoding="utf-8") != GDS_CHECK:
        raise ValueError("legacy GDS validation script differs from the controller's fixed script")
    return integer(limit, "memory_mib", 1048576)


def continue_run(
    root: Path,
    *,
    guard: DispatchGuard | None = None,
    max_processes: int | None = None,
    max_retries: int | None = None,
    stage_timeouts: dict[str, int] | None = None,
    must_reuse: frozenset[str] = frozenset(),
) -> bool:
    root = root.resolve()
    if not (root / "run.sqlite3").is_file():
        raise ValueError(f"experiment database missing in {root}")
    manifest = load_manifest(root / "manifest.toml")
    if not isinstance(manifest, ORFSManifest):
        raise ValueError("physical runs require an ORFS manifest")
    cpus = available_cpus()
    if cpus is None or manifest.cores > cpus:
        raise ValueError("manifest requests more cores than this host exposes")
    with execution_lock(root), closing(sqlite3.connect(root / "run.sqlite3", timeout=1)) as db:
        memory_mib = check_inputs(root, db, manifest)
        total, _available = memory_bytes()
        if memory_mib * 2**20 > total:
            raise ValueError("configured memory exceeds the visible host limit")
        from .resource_plan import restore_budget

        policy = restore_budget(root, db, lambda: memory_bytes()[1])
        limits = None
        if policy is not None:
            original_guard = guard
            guard = (
                policy.guard
                if original_guard is None
                else lambda: min(policy.guard(), original_guard())
            )
            stage_timeouts = dict(stage_timeouts or {})
            stage_timeouts["route"] = min(
                stage_timeouts.get("route", policy.stage_seconds), policy.stage_seconds
            )
            must_reuse |= policy.checkpoint_stages
            limits = policy.attempt_limits
        docker = preflight()
        cleanup_verification(root, docker)
        return run_stages(
            root,
            db,
            manifest,
            docker,
            memory_mib,
            guard=guard,
            max_processes=max_processes,
            max_retries=max_retries,
            stage_timeouts=stage_timeouts,
            must_reuse=must_reuse,
            attempt_limits=limits,
        )


def cleanup_verification(root: Path, docker: str) -> None:
    for target in ("drc", "lvs"):
        status_file = root / f"verification-{target}.json"
        if status_file.is_file():
            existing = json.loads(status_file.read_text(encoding="utf-8"))
            if existing.get("exit_code") is None and existing.get("attempt"):
                log = root / "attempts" / existing["attempt"] / f"{target}.log"
                if log.resolve().is_relative_to(root):
                    record_interrupted_dispatch(docker, existing["attempt"], log)
                remove_interrupted_container(docker, existing["attempt"])


def restore_archived_global_route_report(
    root: Path, db: sqlite3.Connection, manifest: ORFSManifest
) -> None:
    """Recover the report moved by the older detailed-route archive rule."""
    name = f"reports/{manifest.platform}/{manifest.design}/base/5_global_route.rpt"
    target = root / name
    if target.exists() or target.is_symlink() or not target.resolve().is_relative_to(root):
        return
    row = db.execute(
        "SELECT state, artifacts FROM attempts WHERE stage='grt' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    digest = (json.loads(row[1] or "{}") or {}).get(name) if row and row[0] == "passed" else None
    if not digest:
        return
    for (relative,) in db.execute("SELECT log FROM attempts WHERE stage='route' ORDER BY id DESC"):
        archived = (root / relative).parent / "previous" / name
        if archived.resolve().is_relative_to(root) and archived.is_file():
            with archived.open("rb") as stream:
                content = stream.read(4 * 2**20 + 1)
            # Restore only the ledger's exact bytes. Exclusive create protects any later output.
            if len(content) <= 4 * 2**20 and hashlib.sha256(content).hexdigest() == digest:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(content)
                return


def run_stages(
    root: Path,
    db: sqlite3.Connection,
    manifest: ORFSManifest,
    docker: str,
    memory_mib: int,
    *,
    guard: DispatchGuard | None = None,
    max_processes: int | None = None,
    max_retries: int | None = None,
    stage_timeouts: dict[str, int] | None = None,
    must_reuse: frozenset[str] = frozenset(),
    attempt_limits: dict[str, int] | None = None,
) -> bool:
    version = db_version(db)
    restore_archived_global_route_report(root, db, manifest)
    run_id = db.execute("SELECT run_id FROM run").fetchone()[0] if version == 2 else None
    from .resource_plan import checked_resource_receipt

    recoverable = db.execute(
        "SELECT id, log, state, artifacts FROM attempts "
        "WHERE state IN ('running', 'failed', 'interrupted')"
    ).fetchall()
    for attempt_id, relative, state, raw_hashes in recoverable:
        log = root / relative
        name = Path(relative).parent.name
        recovered: dict[str, str] = json.loads(raw_hashes or "null") or {}
        recovery_logs = (log, log.with_name("gds-validation.log"))
        if state != "running" and not any(
            (
                checked_resource_receipt(root, item.relative_to(root).as_posix(), recovered) or {}
            ).get("cleanup_succeeded")
            is False
            for item in recovery_logs
            if item.resolve().is_relative_to(root)
        ):
            continue
        if log.resolve().is_relative_to(root):
            for dispatched_log in recovery_logs:
                record_interrupted_dispatch(docker, name, dispatched_log)
                record_dispatch_artifacts(root, recovered, dispatched_log)
        remove_interrupted_container(docker, name)
        if recovered:
            with db:
                db.execute(
                    "UPDATE attempts SET artifacts=? WHERE id=?",
                    (json.dumps(recovered), attempt_id),
                )
    with db:
        if version == 2:
            db.execute(
                "UPDATE attempts SET ended_at=?, detail=? WHERE state='running'",
                (now(), "Previous dispatch did not record a terminal state"),
            )
        db.execute("UPDATE attempts SET state='interrupted' WHERE state='running'")
    dirty = False
    passed: set[str] = set()
    reused: list[str] = []
    for stage in stage_plan(manifest, legacy=version == 0):
        if not set(stage.after).issubset(passed):
            raise ValueError(f"unmet dependency for {stage.name}")
        previous = db.execute(
            "SELECT state, artifacts FROM attempts WHERE stage=? ORDER BY id DESC LIMIT 1",
            (stage.name,),
        ).fetchone()
        if not dirty and previous and previous[0] == "passed":
            try:
                if checkpoint_valid(root, stage, json.loads(previous[1])):
                    passed.add(stage.name)
                    reused.append(stage.name)
                    continue
            except (OSError, ValueError):
                # A lost or modified checkpoint invalidates dependent stages.
                pass
        if stage.name in must_reuse:
            raise ValueError(f"required checkpoint could not be reused: {stage.name}")
        attempts = db.execute(
            "SELECT COUNT(*) FROM attempts WHERE stage=?", (stage.name,)
        ).fetchone()[0]
        if max_retries is not None and attempts > max_retries:
            raise DispatchStopped(f"{stage.name} retry budget exhausted after {attempts} attempts")
        if attempt_limits is not None and attempts >= attempt_limits.get(stage.name, 0):
            raise DispatchStopped(f"{stage.name} exhausted the saved trial attempt budget")
        if guard is not None:
            guard()
        name = f"aeda-{uuid.uuid4().hex}"
        attempt = root / "attempts" / name
        attempt.mkdir(parents=True)
        if not dirty:
            first = "grt" if stage.name == "route" and version == 0 else stage.name
            preserve_invalid_artifacts(root, first, attempt / "previous")
            dirty = True
        log = attempt / f"{stage.name}.log"
        resource_options = {"max_processes": max_processes} if max_processes is not None else {}
        command = container_command(
            docker, root, name, manifest.cores, memory_mib, **resource_options
        )
        commands = [command + make_command(manifest, stage.name)]
        if stage.name == "finish":
            gds = next(item for item in stage.outputs if item.endswith(".gds"))
            commands.append(
                command
                + [
                    "klayout",
                    "-b",
                    "-r",
                    "/work/validate_gds.rb",
                    "-rd",
                    f"gds=/work/{gds}",
                    "-rd",
                    f"top={manifest.top}",
                ]
            )
        if version == 2:
            check_inputs(root, db, manifest)
        with db:
            cursor = db.execute(
                "INSERT INTO attempts(stage,state,log) VALUES (?, 'running', ?)",
                (stage.name, str(log.relative_to(root))),
            )
            if version == 2:
                db.execute(
                    "UPDATE attempts SET started_at=?, command=? WHERE id=?",
                    (now(), json.dumps(commands), cursor.lastrowid),
                )
        state, detail, elapsed, hashes = "failed", None, 0.0, None
        code: int | None = None
        start = time.monotonic()
        logs = [log, attempt / "gds-validation.log"] if len(commands) == 2 else [log]
        try:
            timeout = integer(
                (stage_timeouts or {}).get(stage.name, manifest.stage_timeout_seconds),
                "stage timeout seconds",
                86400,
            )
            resources = ResourceContext(
                root,
                stage.name,
                run_id,
                name,
                IMAGE,
                manifest.cores,
                memory_mib * 2**20,
                max_processes,
                attempts,
                tuple(reused),
            )
            code, elapsed = execute(
                commands[0],
                timeout,
                log,
                name,
                guard=guard,
                resources=resources,
            )
            if code:
                reason = dispatch_classification(log)
                suffix = f" ({reason})" if reason else ""
                raise ValueError(f"ORFS {stage.name} exited {code}{suffix}")
            hashes = artifact_hashes(root, stage)
            if version == 2 and log.is_file():
                hashes[log.relative_to(root).as_posix()] = sha256(log)
            if version == 2 and stage.name == "synth":
                yosys_log = f"logs/{manifest.platform}/{manifest.design}/base/1_2_yosys.log"
                if (root / yosys_log).resolve().is_relative_to(root) and (
                    root / yosys_log
                ).is_file():
                    hashes[yosys_log] = sha256(root / yosys_log)
            if len(commands) == 2:
                code, duration = execute(
                    commands[1],
                    timeout,
                    logs[1],
                    name,
                    guard=guard,
                    resources=resources,
                )
                elapsed += duration
                if version == 2 and code == 0:
                    relative = (attempt / "gds-validation.log").relative_to(root).as_posix()
                    hashes[relative] = sha256(root / relative)
                if code:
                    raise ValueError(f"KLayout GDS validation exited {code}")
            if version == 2:
                for relative in supplemental_artifacts(
                    f"{manifest.platform}/{manifest.design}/base", stage.name
                ):
                    path = root / relative
                    if path.resolve().is_relative_to(root) and path.is_file():
                        try:
                            hashes[relative] = sha256(path)
                        except OSError:
                            continue
            state = "passed"
            passed.add(stage.name)
        except OSError as error:
            detail = "disk exhausted" if error.errno == errno.ENOSPC else str(error)
        except ValueError as error:
            detail = str(error)
        except DispatchStopped as error:
            state, detail = "interrupted", str(error)
            elapsed = time.monotonic() - start
            raise
        except KeyboardInterrupt:
            state, detail = "interrupted", "Stage execution interrupted"
            elapsed = time.monotonic() - start
            raise
        finally:
            with db:
                if version == 2:
                    hashes = hashes or {}
                    for dispatched_log in logs:
                        record_dispatch_artifacts(root, hashes, dispatched_log)
                    db.execute(
                        "UPDATE attempts SET ended_at=?, exit_code=? WHERE id=?",
                        (now(), code, cursor.lastrowid),
                    )
                db.execute(
                    "UPDATE attempts SET state=?, runtime_seconds=?, detail=?, artifacts=? "
                    "WHERE id=?",
                    (state, elapsed, detail, json.dumps(hashes), cursor.lastrowid),
                )
        if state != "passed":
            return False
    return True


def dispatch_classification(log: Path) -> str | None:
    if not receipt_path(log).is_file():
        return None
    value = json.loads(receipt_path(log).read_bytes()).get("classification")
    return value if isinstance(value, str) else None


def record_dispatch_artifacts(root: Path, hashes: dict[str, str], log: Path) -> None:
    for path in (
        log,
        receipt_path(log),
        samples_path(log),
        log.with_suffix(".resources-recovery.json"),
    ):
        if path.resolve().is_relative_to(root) and path.is_file():
            hashes[path.relative_to(root).as_posix()] = sha256(path)


def checkpoint_valid(root: Path, stage: Stage, hashes: dict[str, str]) -> bool:
    if not hashes:
        return False
    actual = artifact_hashes(root, stage)
    variant = Path(stage.outputs[0]).parent.relative_to("results").as_posix()
    optional = supplemental_artifacts(variant, stage.name)
    return all(hashes.get(path) == digest for path, digest in actual.items()) and all(
        (root / path).resolve().is_relative_to(root) and sha256(root / path) == digest
        for path, digest in hashes.items()
        if path not in actual
        and path not in optional
        and not path.endswith((".resources.json", ".resources.ndjson"))
    )


def report(root: Path) -> dict[str, Any]:
    root = root.resolve()
    database = root / "run.sqlite3"
    if not database.is_file():
        raise ValueError(f"experiment database missing in {root}")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        version = db_version(db)
        db.row_factory = sqlite3.Row
        data = dict(db.execute("SELECT * FROM run").fetchone())
        attempts = [dict(row) for row in db.execute("SELECT * FROM attempts ORDER BY id")]
        manifest = ORFSManifest(**json.loads(data["manifest"]))
        input_error = None
        try:
            if load_manifest(root / "manifest.toml") != manifest:
                raise ValueError("run manifest differs from recorded inputs")
            check_inputs(root, db, manifest)
        except (OSError, ValueError) as error:
            input_error = str(error)
    data["manifest"] = json.loads(data["manifest"])
    for item in attempts:
        if item["artifacts"]:
            item["artifacts"] = json.loads(item["artifacts"])
        if item.get("command"):
            item["command"] = json.loads(item["command"])
    data["attempts"] = attempts
    latest = {item["stage"]: item for item in attempts}
    finish = latest.get("finish")
    gds_status = "not checked"
    if input_error:
        gds_status = "blocked"
    elif finish and finish["state"] == "passed":
        try:
            stages = stage_plan(manifest, legacy=version == 0)
            previous_id = 0
            gds_status = "passed"
            for stage in stages:
                attempt = latest.get(stage.name)
                if (
                    not attempt
                    or attempt["state"] != "passed"
                    or attempt["id"] <= previous_id
                    or not checkpoint_valid(root, stage, attempt["artifacts"])
                ):
                    gds_status = "blocked"
                    break
                previous_id = attempt["id"]
        except (OSError, ValueError):
            gds_status = "blocked"
    elif finish:
        gds_status = "blocked"
    design = data["manifest"]
    variant = Path(design["platform"], design["design"], "base")
    metrics, gates = summarize(
        root / "logs" / variant,
        root / "reports" / variant,
        root / "results" / variant,
        final_valid=gds_status == "passed",
        route_valid=gds_status == "passed",
    )
    data["metrics"] = metrics
    data["runtime_seconds_all_attempts"] = sum(item["runtime_seconds"] or 0 for item in attempts)
    if gds_status == "passed" and finish:
        gds_sha = finish["artifacts"][(Path("results") / variant / "6_final.gds").as_posix()]
        for target in ("drc", "lvs"):
            status_path = root / f"verification-{target}.json"
            if status_path.is_file():
                status = json.loads(status_path.read_text(encoding="utf-8"))
                if status["gds_sha256"] == gds_sha and status["exit_code"] != 0:
                    gates[target] = "blocked"
                if version == 2 and (
                    status.get("gds_sha256") != gds_sha
                    or not set(verification_files(variant.as_posix(), target)).issubset(
                        status.get("artifacts", {})
                    )
                    or not all(
                        (root / relative).resolve().is_relative_to(root)
                        and (root / relative).is_file()
                        and sha256(root / relative) == digest
                        for relative, digest in status.get("artifacts", {}).items()
                    )
                ):
                    gates[target] = "blocked"
            elif version == 2:
                gates[target] = "not checked"
    elif finish or input_error:
        gates.update(setup="blocked", hold="blocked", drc="blocked", lvs="blocked")
    data["gates"] = {
        "gds_integrity": gds_status,
        "rtl_regression": "not checked",
        "equivalence": "not checked",
        "timing_coverage": "not checked",
        **gates,
        "connectivity": "not checked",
    }
    verification = {}
    for target in ("drc", "lvs"):
        path = root / f"verification-{target}.json"
        if path.is_file():
            verification[target] = json.loads(path.read_text(encoding="utf-8"))
    data["verification"] = verification
    data["database_version"] = version
    data["input_error"] = input_error
    return data


def verify(root: Path, *, guard: DispatchGuard | None = None) -> dict[str, Any]:
    if sys.platform != "linux":
        raise ValueError("physical verification requires Linux")
    root = root.resolve()
    if not (root / "run.sqlite3").is_file():
        raise ValueError(f"experiment database missing in {root}")
    manifest = load_manifest(root / "manifest.toml")
    if not isinstance(manifest, ORFSManifest):
        raise ValueError("physical verification requires an ORFS manifest")
    docker = preflight()
    with execution_lock(root):
        with closing(sqlite3.connect(root / "run.sqlite3")) as db:
            check_inputs(root, db, manifest)
        cleanup_verification(root, docker)
        baseline = report(root)
        if baseline["gates"]["gds_integrity"] != "passed":
            raise ValueError("verification requires a valid GDS checkpoint")
        memory_mib = integer(baseline["memory_mib"], "memory_mib", 1048576)
        finish = next(item for item in reversed(baseline["attempts"]) if item["stage"] == "finish")
        relative = f"results/{manifest.platform}/{manifest.design}/base/6_final.gds"
        variant = f"{manifest.platform}/{manifest.design}/base"
        for target in ("drc", "lvs"):
            input_paths = [relative]
            files: tuple[str, ...] = verification_files(variant, target)
            if target == "lvs":
                input_paths.extend(
                    f"results/{variant}/{name}" for name in ("6_final.v", "6_final.odb")
                )
                files += lvs_reference_files(variant)
            inputs = {path: finish["artifacts"][path] for path in input_paths}
            if guard is not None:
                guard()
                previous_status = root / f"verification-{target}.json"
                if previous_status.is_file():
                    record = json.loads(previous_status.read_bytes())
                    if (
                        record.get("exit_code") == 0
                        and record.get("finish_attempt") == finish["id"]
                        and record.get("input_sha256") == inputs
                        and set(files) <= record.get("artifacts", {}).keys()
                        and all(
                            (root / path).resolve().is_relative_to(root)
                            and (root / path).is_file()
                            and sha256(root / path) == digest
                            for path, digest in record["artifacts"].items()
                        )
                    ):
                        continue
            name = f"aeda-{uuid.uuid4().hex}"
            attempt = root / "attempts" / name
            attempt.mkdir(parents=True)
            retries = sum(1 for path in (root / "attempts").glob(f"aeda-*/{target}.log"))
            command = container_command(docker, root, name, manifest.cores, memory_mib)
            status = root / f"verification-{target}.json"
            started = now()
            result: dict[str, Any] = {
                "gds_sha256": finish["artifacts"][relative],
                "finish_attempt": finish["id"],
                "input_sha256": inputs,
                "exit_code": None,
                "runtime_seconds": None,
                "attempt": name,
                "started_at": started,
            }
            write_verification_status(status, result)
            for path in files:
                original = root / path
                if original.is_file():
                    preserved = attempt / "previous" / path
                    preserved.parent.mkdir(parents=True, exist_ok=True)
                    original.rename(preserved)
            log = attempt / f"{target}.log"
            resources = ResourceContext(
                root,
                target,
                baseline.get("run_id"),
                name,
                IMAGE,
                manifest.cores,
                memory_mib * 2**20,
                None,
                retries,
                ("finish",),
            )
            code, elapsed = execute(
                command + make_command(manifest, target),
                manifest.stage_timeout_seconds,
                log,
                name,
                guard=guard,
                resources=resources,
            )
            result.update(exit_code=code, runtime_seconds=elapsed)
            result.update(
                attempt=name,
                started_at=started,
                ended_at=now(),
                command=command + make_command(manifest, target),
                artifacts={path: sha256(root / path) for path in files if (root / path).is_file()},
            )
            record_dispatch_artifacts(root, result["artifacts"], log)
            snapshot = json.dumps(result)
            (attempt / "verification.json").write_text(snapshot, encoding="utf-8")
            write_verification_status(status, result)
        return report(root)


def write_verification_status(path: Path, result: dict[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(result), encoding="utf-8")
    temporary.replace(path)
