"""Reproducible secondary clock for the pinned Sky130HD GCD example."""

import hashlib
from pathlib import Path

ORIGINAL_PERIOD_NS = 1.1
CLOSURE_PERIOD_NS = 2.6
CLOSURE_SDC_PATH = "gcd-timing/constraint.sdc"
UPSTREAM_SDC_SHA256 = "7dc2766d530b78c92e12c8e84462f8dade2f0bf2074e85580f7364976252767c"

# Pinned ORFS flow/designs/sky130hd/gcd/constraint.sdc with the clock period
# changed. Both upstream clocks, latency and the I/O budget formula are retained.
CLOSURE_SDC = b"""current_design gcd

set clk_name core_clock
set clk_port_name clk
set clk_period 2.60
set clk_io_pct 0.2

set clk_port [get_ports $clk_port_name]

create_clock -name $clk_name -period $clk_period $clk_port
set clk_io_name vclk_$clk_name
create_clock -name $clk_io_name -period $clk_period
set_clock_latency 0.290 [get_clocks $clk_name]
set_clock_latency 0.290 [get_clocks $clk_io_name]

set non_clock_inputs [all_inputs -no_clocks]

set_input_delay [expr $clk_period * $clk_io_pct] -clock $clk_io_name $non_clock_inputs
set_output_delay [expr $clk_period * $clk_io_pct] -clock $clk_io_name [all_outputs]
"""
CLOSURE_SDC_SHA256 = hashlib.sha256(CLOSURE_SDC).hexdigest()


def selected(platform: str, design: str, period: float) -> bool:
    return (platform, design, period) == ("sky130hd", "gcd", CLOSURE_PERIOD_NS)


def stage(root: Path) -> None:
    target = root / CLOSURE_SDC_PATH
    target.parent.mkdir()
    target.write_bytes(CLOSURE_SDC)


def check(root: Path) -> None:
    target = root / CLOSURE_SDC_PATH
    if not target.resolve().is_relative_to(root):
        raise ValueError("GCD closure constraint escapes the experiment")
    with target.open("rb") as stream:
        if stream.read(len(CLOSURE_SDC) + 1) != CLOSURE_SDC:
            raise ValueError("GCD closure constraint differs from the pinned 2.60 ns variant")
