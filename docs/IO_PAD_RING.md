# ICeWall pad placement and chip integration

Use Linux or WSL2 with the cached ORFS image. The pad adapter approves a fixed plan, places the ring around a mapped buffer, and records native OpenDB and DEF evidence.

## Run the placement example

~~~sh
eda-flow io doctor
eda-flow io plan examples/io/placement.toml experiments/icewall
eda-flow io approve experiments/icewall --digest PLAN_DIGEST
eda-flow io run experiments/icewall
eda-flow io verify experiments/icewall
eda-flow io chip experiments/icewall examples/io/chip.toml experiments/icewall-chip
~~~

The [placement manifest](../examples/io/placement.toml) sets die dimensions, fixed per-side locations, masters and scalar direction mapping. The [chip manifest](../examples/io/chip.toml) maps each signal pad to one external port. Inputs drive the core through `IN`, outputs connect through `OUT`, and the external pin uses `PAD` geometry. The routing range must include `met2`. Run `io resume` to recover or validate the placement checkpoint.

The pinned image provides LEF, black-box Verilog and dummy pad Liberty. The abstract run placed four pads, four corners and 156 continuity cells. Signal and supply continuity and chip stream-out require separate views and evidence. [Placement report](images/examples/io-placement/io-report.json) · [Figure provenance](images/examples/io-placement/provenance.json)

## Chip verification

`io chip` checks terminal association and driver counts, routes the inner signal nets and verifies wires in a reopened OpenDB. Qualified stream-out reads matching pad and standard-cell GDS with KLayout and checks hierarchy, multiplicities and die extent in a separate reopen. The command emits `chip-report.json` and stage receipts. Use `--require-acceptance` to fail on blocked or failed full-chip checks.

The 2 µm inset run routed two nets across 1,317 µm of wire with zero router violations. KLayout reopened the 1,200 µm square layout. The selected Liberty had 102 arc sets, but supplies still failed because some nets associated POWER and GROUND terminals. Full logical connectivity, chip DRC, LVS and STA remain blocked. The zero-inset trial recorded a 0.035 µm overhang. [Native run report](images/examples/io-integration/chip-report.json) · [Figure provenance](images/examples/io-integration/provenance.json)

## Reproduce the upstream view run

Prepare upstream pad GDS and a typical wrapped GPIO Liberty in a separate experiment directory. The recipe pins LambdaPDK and Open_PDKs. [Chip signoff scope](https://github.com/wellitsabhinav/eda-flow/issues/24)

~~~sh
base=experiments/io-09c-views
mkdir -p "$base"
git clone --filter=blob:none --sparse https://github.com/siliconcompiler/lambdapdk.git "$base/lambdapdk"
git -C "$base/lambdapdk" checkout 51ac6529207ce9b161a637fe596133a8b111928a
git -C "$base/lambdapdk" sparse-checkout set lambdapdk/sky130/libs/sky130io
git clone --filter=blob:none --sparse https://github.com/fossi-foundation/open-pdks.git "$base/open-pdks"
git -C "$base/open-pdks" checkout e7a6777d157a9d94c7ac757457b9e4309e9e9000
git -C "$base/open-pdks" sparse-checkout set sky130/custom/sky130_fd_io
open_views="$base/open-pdks/sky130/custom/sky130_fd_io"
cp "$base/lambdapdk/lambdapdk/sky130/libs/sky130io/gds/sky130_fd_io.gds" "$base"
cp "$open_views/gds/sky130_ef_io.gds" "$open_views/gds/sky130_ef_io__gpiov2_pad_wrapped.gds" "$base"
cp "$open_views/lib/sky130_ef_io__gpiov2_pad_wrapped_tt_tt_025C_1v80_3v30.lib" "$base"
cp examples/io/core.v "$base"
sed 's/^offset_um = 0$/offset_um = 2/' examples/io/placement.toml > "$base/placement.toml"
cp examples/io/chip.toml "$base/chip.toml"
cat >> "$base/chip.toml" <<'TOML'

[library]
provenance = "open-pdks e7a6777d157a9d94c7ac757457b9e4309e9e9000 and LambdaPDK 51ac6529207ce9b161a637fe596133a8b111928a"
gds = ["sky130_fd_io.gds", "sky130_ef_io.gds", "sky130_ef_io__gpiov2_pad_wrapped.gds"]
liberty = "sky130_ef_io__gpiov2_pad_wrapped_tt_tt_025C_1v80_3v30.lib"
TOML
placement=experiments/io-09c-inset-placement
chip=experiments/io-09c-inset
eda-flow io plan "$base/placement.toml" "$placement"
digest=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["plan_digest"])' "$placement/plan.json")
eda-flow io approve "$placement" --digest "$digest"
eda-flow io run "$placement"
eda-flow io chip "$placement" "$base/chip.toml" "$chip"
eda-flow io chip-render "$chip"
~~~
