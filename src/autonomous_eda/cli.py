"""Command-line entry point."""

import argparse
import json
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TypedDict

from . import __version__
from .ai.cli import configure as configure_ai
from .ai.cli import main as ai_main
from .artifact_cli import configure as configure_artifacts
from .artifact_cli import main as artifacts_main
from .diagnostic_cli import configure as configure_diagnosis
from .diagnostic_cli import main as diagnosis_main
from .discovery import inspect_rtl
from .doctor import configure_doctor, doctor_main, environment_secrets, redact_diagnostics
from .experiment import continue_run, initialize, verify
from .fusesoc import import_edam
from .io_ring import configure as configure_io
from .io_ring import main as io_main
from .knowledge.cli import configure as configure_knowledge
from .knowledge.cli import main as knowledge_main
from .manifest import ORFSManifest, RTLManifest, fingerprint, integer, load_manifest
from .mcp.cli import configure as configure_mcp
from .mcp.cli import main as mcp_main
from .optimization_cli import configure as configure_optimization
from .optimization_cli import main as optimization_main
from .orfs import DispatchGuard, DispatchStopped, stage_plan
from .resource_budget import run_guard
from .resource_plan import POLICIES
from .resource_plan import plan as resource_plan
from .resource_plan import retry as resource_retry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eda-flow", description="Operator-controlled RTL-to-GDSII experiments and verification"
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    doctor = commands.add_parser("doctor", help="check the host and the pinned ORFS backend")
    configure_doctor(doctor)
    configure_mcp(commands.add_parser("mcp", help="inspect approved run evidence over local MCP"))
    configure_knowledge(commands.add_parser("knowledge", help="search approved local EDA sources"))
    configure_ai(commands.add_parser("ai", help="observe and explain approved run evidence"))
    configure_diagnosis(commands.add_parser("diagnose", help="analyze retained timing evidence"))
    configure_artifacts(commands.add_parser("artifacts", help="render verified PNG evidence"))
    configure_io(commands.add_parser("io", help="plan and inspect pinned ICeWall pad placement"))
    configure_optimization(
        commands.add_parser("optimize", help="plan and run bounded optimization")
    )
    eco = commands.add_parser("eco", help="verify a physical ECO against a routed baseline")
    eco_actions = eco.add_subparsers(dest="action", required=True)
    for action in ("verify", "report"):
        check = eco_actions.add_parser(action)
        check.add_argument("baseline", type=Path)
        check.add_argument("candidate", type=Path)
        if action == "verify":
            check.add_argument("--timeout", type=int, default=120, help="proof budget in seconds")
    ingest = commands.add_parser("ingest", help="import a FuseSoC synthesis EDAM export")
    ingest.add_argument("edam", type=Path, help="EDAM 0.2.1 converted to JSON")
    ingest.add_argument("manifest", type=Path, help="new TOML file under the export root")
    ingest.add_argument("--revision", required=True)
    ingest.add_argument("--generated-core-prefix", action="append", default=[])
    readiness = commands.add_parser(
        "readiness", help="inspect macro views and plan TopGen partition boundaries"
    )
    readiness_actions = readiness.add_subparsers(dest="readiness_action", required=True)
    macro = readiness_actions.add_parser(
        "macro", help="inspect the native views of a declared macro"
    )
    macro.add_argument("manifest", type=Path)
    macro.add_argument("output", type=Path, help="new evidence directory for pinned tool readback")
    partitions = readiness_actions.add_parser(
        "partitions", help="inventory resolved TopGen modules"
    )
    partitions.add_argument("topgen_json", type=Path)
    partitions.add_argument("edam_json", type=Path)
    partitions.add_argument("--revision", required=True)
    qualification = readiness_actions.add_parser(
        "qualification", help="evaluate independent implementation, physical and design gates"
    )
    qualification.add_argument("directory", type=Path)
    for action, help_text in (
        ("aes-contract", "inventory and validate pinned AES interface timing"),
        ("aes-peripheral", "run independent native AES interface and peripheral checks"),
    ):
        aes = readiness_actions.add_parser(action, help=help_text)
        aes.add_argument("directory", type=Path, help="retained AES physical run")
        aes.add_argument("--source-manifest", type=Path, required=True)
        aes.add_argument("--resolved", type=Path, required=True)
        aes.add_argument("--edam", type=Path, required=True)
        aes.add_argument("--inspection", type=Path, required=True)
        aes.add_argument("--timeout", type=int, default=240)
        if action == "aes-contract":
            aes.add_argument("--topgen", type=Path, required=True)
            aes.add_argument("--upstream", type=Path, required=True)
            aes.add_argument("--native-output", type=Path, help="new pre-route evidence directory")
            aes.add_argument("--diagnostic-budget", type=Path, help="experimental JSON delays")
        else:
            aes.add_argument("--output", type=Path, required=True, help="new experiment directory")
            aes.add_argument("--testbench", type=Path, required=True)
            aes.add_argument("--multi-clock", action="store_true", help="run all AES scenarios")
            aes.add_argument("--seed", type=int, default=41)
    aes_core = readiness_actions.add_parser("aes-core", help="run upstream AES cipher-core DV")
    aes_core.add_argument("directory", type=Path, help="fresh FuseSoC cipher-core build")
    aes_core.add_argument("--timeout", type=int, default=240)
    aes_record = readiness_actions.add_parser(
        "aes-record", help="bind AES receipts to a physical run"
    )
    aes_record.add_argument("directory", type=Path)
    aes_record.add_argument("--contract", type=Path, required=True)
    aes_record.add_argument("--core", type=Path)
    aes_record.add_argument("--peripheral", type=Path)
    aes_record.add_argument("--resource-plan", type=Path)
    resources = commands.add_parser("resources", help="plan and execute bounded checkpoint retries")
    resource_actions = resources.add_subparsers(dest="resource_action", required=True)
    history = resource_actions.add_parser("history", help="read verified attempt resource history")
    history.add_argument("directory", type=Path)
    history.add_argument("--limit", type=int, default=16)
    history.add_argument("--offset", type=int, default=0)
    history.add_argument("--samples", type=int, default=0)
    for action in ("plan", "retry"):
        resource = resource_actions.add_parser(action)
        resource.add_argument("directory", type=Path)
        if action == "retry":
            resource.add_argument("destination", type=Path)
        resource.add_argument("--stage", default="route")
        resource.add_argument("--stage-seconds", required=True, type=int)
        resource.add_argument("--wall-seconds", required=True, type=int)
        resource.add_argument("--artifact-mib", required=True, type=int)
        resource.add_argument(
            "--memory-mib", type=int, help="explicit container cap for the isolated retry"
        )
        resource.add_argument("--margin", default=0.1, type=float)
        resource.add_argument(
            "--policy", choices=POLICIES, default="evidence-required", required=action == "retry"
        )
    benchmarks = commands.add_parser("benchmark", help="export reproducible benchmark evidence")
    benchmark_actions = benchmarks.add_subparsers(dest="benchmark_action", required=True)
    build = benchmark_actions.add_parser("build", help="compare retained experiments")
    build.add_argument("directory", type=Path)
    build.add_argument("--case", metavar="LABEL=RUN", action="append", required=True)
    build.add_argument("--campaign", type=Path)
    figures = benchmark_actions.add_parser("figures", help="rebuild figures from a bound report")
    figures.add_argument("directory", type=Path)
    for name in ("inspect", "plan", "run"):
        item = commands.add_parser(
            name,
            help={
                "inspect": "elaborate and inspect ordered RTL sources",
                "plan": "show the physical implementation stage plan",
                "run": "initialize and execute a physical implementation",
            }[name],
        )
        item.add_argument("manifest", type=Path)
        if name == "inspect":
            item.add_argument("--netlist", type=Path)
            item.add_argument("--translated-verilog", type=Path)
            item.add_argument("--timeout", type=int, default=120, help="seconds per frontend tool")
        if name == "run":
            item.add_argument("directory", type=Path)
            item.add_argument("--memory-mib", type=int, default=3500)
            item.add_argument(
                "--translated-rtl", type=Path, help="pinned OpenTitan AES translation"
            )
            add_run_budget_args(item)
    for name in ("resume", "report", "verify"):
        command = commands.add_parser(
            name,
            help={
                "resume": "continue an experiment from verified checkpoints",
                "report": "read current experiment evidence",
                "verify": "run platform decks or evaluate an acceptance profile",
            }[name],
        )
        command.add_argument("directory", type=Path)
        command.add_argument("--profile", help="evaluate a named verification profile")
        command.add_argument("--markdown", action="store_true", help="print the acceptance matrix")
        if name == "report":
            command.add_argument(
                "--engineering", action="store_true", help="print a run engineering report"
            )
            command.add_argument(
                "--structured", action="store_true", help="read a versioned summary"
            )
            command.add_argument("--artifact", help="inspect a recorded artifact path")
            command.add_argument("--limit", type=int, default=16)
            command.add_argument("--offset", type=int, default=0)
        if name == "resume":
            add_run_budget_args(command)
        if name == "verify":
            command.add_argument("--render", action="store_true", help="export verified PNGs")
            command.add_argument(
                "--coverage", action="store_true", help="run pinned OpenSTA coverage"
            )
            command.add_argument("--decks", action="store_true", help="rerun platform DRC and LVS")
    experiments = commands.add_parser("experiments")
    actions = experiments.add_subparsers(dest="action", required=True)
    actions.add_parser("list").add_argument("directory", type=Path)
    imported = actions.add_parser("import-reference")
    imported.add_argument("directory", type=Path)
    imported.add_argument("index", type=Path)
    compare = actions.add_parser("compare")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("--descriptive", action="store_true")
    return parser


def add_run_budget_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--wall-clock-seconds", type=int, help="stop this implementation invocation"
    )
    parser.add_argument(
        "--max-artifact-mib", type=int, help="stop at the sampled retained size limit"
    )
    parser.add_argument("--max-tool-processes", type=int, help="container PID limit")
    parser.add_argument("--max-retries", type=int, help="maximum retries per implementation stage")


class RunOptions(TypedDict):
    guard: DispatchGuard | None
    max_processes: int | None
    max_retries: int | None


def run_options(args: argparse.Namespace) -> RunOptions:
    processes = args.max_tool_processes
    retries = args.max_retries
    if retries is not None and not 0 <= retries <= 100:
        raise ValueError("max-retries must be between 0 and 100")
    return {
        "guard": run_guard(
            args.directory,
            wall_seconds=args.wall_clock_seconds,
            artifact_mib=args.max_artifact_mib,
        ),
        "max_processes": (
            integer(processes, "max-tool-processes", 65536) if processes is not None else None
        ),
        "max_retries": retries,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor_main(args)
    if args.command == "mcp":
        return mcp_main(args)
    if not args.command:
        parser.print_help()
        return 0
    try:
        if args.command == "knowledge":
            return knowledge_main(args)
        if args.command == "ai":
            return ai_main(args)
        if args.command == "diagnose":
            return diagnosis_main(args)
        if args.command == "optimize":
            return optimization_main(args)
        if args.command == "eco":
            from .verification.eco import report_eco, verify_eco

            result = (
                verify_eco(args.baseline, args.candidate, timeout=args.timeout)
                if args.action == "verify"
                else report_eco(args.baseline, args.candidate)
            )
            print(json.dumps(result, indent=2, allow_nan=False))
            return 0 if result["status"] == "PASSED" else 1
        if args.command == "artifacts":
            return artifacts_main(args)
        if args.command == "io":
            return io_main(args)
        return controller_main(args)
    except DispatchStopped as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            {"knowledge": "Knowledge operation interrupted", "ai": "AI workflow interrupted"}.get(
                args.command, "Experiment interrupted"
            ),
            file=sys.stderr,
        )
        return 130
    except (ValueError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        print(redact_diagnostics(str(error), environment_secrets()), file=sys.stderr)
        return 2


def controller_main(args: argparse.Namespace) -> int:
    from .evidence import compare_experiments, get_experiment, import_reference, list_experiments

    result: object
    success = True
    if args.command == "ingest":
        result = import_edam(
            args.edam, args.manifest, args.revision, tuple(args.generated_core_prefix)
        )
    elif args.command == "benchmark":
        from .benchmark import make_report, rebuild, write_report

        if args.benchmark_action == "figures":
            result = rebuild(
                args.directory, ["autonomous-eda", "benchmark", "figures", str(args.directory)]
            )
        else:
            cases = []
            command = ["autonomous-eda", "benchmark", "build", str(args.directory)]
            for specification in args.case:
                label, separator, path = specification.partition("=")
                if not separator or not label or not path or len(label) > 64:
                    raise ValueError("use --case LABEL=RUN with a label of up to 64 characters")
                cases.append((label, Path(path)))
                command.extend(("--case", specification))
            if args.campaign is not None:
                command.extend(("--campaign", str(args.campaign)))
            benchmark = make_report(cases, args.campaign)
            write_report(args.directory, benchmark, command)
            result = {"report_sha256": benchmark["report_sha256"], "directory": str(args.directory)}
    elif args.command == "resources" and args.resource_action == "history":
        from .structured import resource_page

        result = resource_page(
            args.directory, limit=args.limit, offset=args.offset, sample_limit=args.samples
        )
    elif args.command == "resources":
        budgets = {
            "stage_seconds": args.stage_seconds,
            "wall_seconds": args.wall_seconds,
            "artifact_mib": args.artifact_mib,
            "memory_mib": args.memory_mib,
            "margin": args.margin,
            "policy": args.policy,
        }
        if args.resource_action == "plan":
            result = resource_plan(args.directory, args.stage, **budgets)
        else:
            planned, success = resource_retry(
                args.directory, args.destination, args.stage, **budgets
            )
            result = {
                "plan": planned,
                "implementation_completed": success,
                "run": get_experiment(args.destination) if args.destination.is_dir() else None,
            }
    elif args.command == "readiness":
        if args.readiness_action == "macro":
            from .macro_readiness import inspect_macro

            result = inspect_macro(args.manifest, args.output)
        elif args.readiness_action == "partitions":
            from .partition_readiness import plan_partitions

            result = plan_partitions(args.topgen_json, args.edam_json, args.revision)
        elif args.readiness_action == "aes-core":
            from .verification.aes_native import cipher_core

            result = cipher_core(args.directory, timeout=args.timeout)
        elif args.readiness_action == "aes-contract":
            from .aes_contract import pre_route, timing_contract

            result = timing_contract(
                args.directory,
                args.source_manifest,
                args.resolved,
                args.edam,
                args.topgen,
                args.upstream,
                args.inspection,
            )
            if args.diagnostic_budget and not args.native_output:
                raise ValueError("The diagnostic budget requires --native-output")
            if args.native_output:
                native = pre_route(
                    args.directory,
                    args.native_output,
                    timeout=args.timeout,
                    ports=result["ports"],
                    budget=args.diagnostic_budget,
                )
                result["pre_route"] = {**native, "native_receipt_sha256": fingerprint(native)}
        elif args.readiness_action == "aes-peripheral":
            from .aes_contract import INSPECTION_DIGEST, require_digest, source_identity
            from .opentitan_physical import INPUTS, check_translated_rtl
            from .partition_readiness import metadata
            from .verification.aes_native import peripheral

            rtl, identity = source_identity(args.source_manifest, args.resolved, args.edam)
            require_digest(args.inspection, INSPECTION_DIGEST, "elaborated interface inventory")
            data, _ = metadata(args.inspection)
            if data["manifest_sha256"] != identity["source_manifest_sha256"]:
                raise ValueError("AES inspection and manifest identify different sources")
            translated = args.directory.resolve() / INPUTS[0]
            check_translated_rtl(translated)
            result = peripheral(
                rtl,
                translated,
                args.testbench.resolve(),
                args.output,
                data["modules"]["aes"]["ports"],
                timeout=args.timeout,
                multi_clock=args.multi_clock,
                seed=args.seed,
            )
        elif args.readiness_action == "aes-record":
            from .aes_qualification import record

            result = record(
                get_experiment(args.directory),
                args.contract,
                args.core,
                args.peripheral,
                args.resource_plan,
            )
        else:
            from .qualification import qualify

            result = qualify(args.directory)
    elif args.command == "experiments":
        if args.action == "list":
            result = list_experiments(args.directory)
        elif args.action == "import-reference":
            result = import_reference(args.directory, args.index)
        else:
            result = compare_experiments(
                get_experiment(args.baseline),
                get_experiment(args.candidate),
                descriptive=args.descriptive,
            )
    elif args.command in {"inspect", "plan", "run"}:
        manifest = load_manifest(args.manifest)
        if args.command == "inspect":
            if isinstance(manifest, RTLManifest):
                result = inspect_rtl(
                    manifest,
                    args.netlist,
                    timeout=integer(args.timeout, "timeout", 86400),
                    translated=args.translated_verilog,
                )
            else:
                stage_plan(manifest)
                if args.netlist is not None or args.translated_verilog is not None:
                    raise ValueError("RTL export options require an explicit RTL manifest")
                result = asdict(manifest)
        else:
            if not isinstance(manifest, ORFSManifest):
                raise ValueError("physical planning and execution require an ORFS manifest")
            if args.command == "plan":
                result = [asdict(stage) for stage in stage_plan(manifest)]
            else:
                if not 128 <= args.memory_mib <= 1048576:
                    raise ValueError("memory-mib must be between 128 and 1048576")
                options = run_options(args)
                initialize(
                    args.directory,
                    args.manifest,
                    manifest,
                    args.memory_mib,
                    translated_rtl=args.translated_rtl,
                )
                success = continue_run(args.directory, **options)
                result = get_experiment(args.directory)
    else:
        from .verification.report import LATEST, native_run, report_run, verify_run

        if args.command == "report" and (args.structured or args.artifact is not None):
            from .structured import summary

            if args.engineering or args.markdown or args.profile:
                raise ValueError("structured reports use their own evidence query")
            value = summary(
                args.directory, limit=args.limit, offset=args.offset, artifact=args.artifact
            )
            print(json.dumps(value, indent=2, allow_nan=False))
            return 0
        if args.command == "report" and args.engineering:
            from .engineering_report import engineering_markdown

            if args.markdown or args.profile:
                raise ValueError("--engineering is separate from acceptance profile reporting")
            print(engineering_markdown(get_experiment(args.directory)), end="")
            return 0
        selected = (args.directory / LATEST).is_file()
        configured = bool(args.profile or args.markdown or selected and args.command == "report")
        if configured or args.command == "verify" and (args.coverage or args.decks):
            from .verification.report import markdown

            if args.command == "verify":
                matrix = verify_run(
                    args.directory, args.profile or "full", coverage=args.coverage, decks=args.decks
                )
                if args.render:
                    from .verification.figures import render

                    render(args.directory, matrix)
            elif args.command == "resume" and native_run(args.directory):
                profile = args.profile or report_run(args.directory)["profile"]
                matrix = verify_run(args.directory, profile)
                success = matrix["verdicts"]["full_acceptance"] == "PASSED"
            else:
                if args.command == "resume":
                    success = continue_run(args.directory, **run_options(args))
                matrix = report_run(args.directory, args.profile)
            if args.markdown:
                print(markdown(matrix), end="")
            else:
                print(json.dumps(matrix, indent=2, allow_nan=False))
            if args.command == "verify":
                return 0 if matrix["verdicts"]["full_acceptance"] == "PASSED" else 1
            return 0 if success else 1
        if args.command == "resume":
            if selected and native_run(args.directory):
                matrix = report_run(args.directory)
                matrix = verify_run(args.directory, matrix["profile"])
                print(json.dumps(matrix, indent=2, allow_nan=False))
                return 0 if matrix["verdicts"]["full_acceptance"] == "PASSED" else 1
            success = continue_run(args.directory, **run_options(args))
        if args.command == "verify":
            verify(args.directory)
        evidence = get_experiment(args.directory)
        if args.command == "verify":
            success = all(
                evidence["verification_gates"][name]["state"] == "PASSED"
                for name in ("platform_drc", "lvs")
            )
            if args.render:
                from .visual_artifacts import render_run

                render_run(args.directory)
        result = evidence
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if success else 1
