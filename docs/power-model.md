# Power model

    P = f x (VDD / 1.8)^2 x [ register bits x E_clk + sum of E_cell(size, activity) ]

- **E_clk** is the energy a flip-flop bit uses every clock cycle, even when its
  data does not change: 45.6 fJ, or 46.3 fJ with an asynchronous reset.
- **E_cell** is the energy of one generic Yosys cell in a clock cycle. It depends on
  its operand width and on the activity.
- **Activity** is the chance that an input bit changes in a clock cycle. Both 0 to 1
  and 1 to 0 count, so random data is 0.5. The clock is not part of it.

## Two ways to give the activity

- **One number** (`--activity`): every cell uses the same value. It needs no
  simulation, so it is the quick option.
- **Your testbench** (`--testbench`): the tool simulates the generic netlist with
  your testbench and counts how often every net changes. Each cell then uses the
  average activity of its own inputs, and each register uses its own clock. The
  netlist is simulated instead of the RTL because the nets between generic cells do
  not exist in the RTL. The whole simulation is counted, including the reset.

## Designs made of several modules

Yosys replaces every instance with its contents before the estimate, so a module that
is used twice is counted twice, with the parameters of each copy. Registers or logic
that do exactly the same thing in two copies are kept once, as in real synthesis.

A top module is one that no other module uses. If the files hold several, they are
separate designs. Each gets its own estimate, because the tool cannot know whether
they would share a chip, a clock or an activity.

## Where the energies come from

`calibration/calibrate.py` measures them once and writes
`engine/data/sky130_hd_tt_025C_1v80.json`. For each operator, at several widths and
activities, it maps a small block to SKY130 with Yosys, simulates it with 2,000
random inputs, and gets its energy from OpenSTA.

The estimator interpolates between the measured points. No energy is typed in by
hand or adjusted to make a design match.

Each block pays for charging its own input pins, and its outputs are unloaded, so a
connection between two blocks is counted once. In the SKY130 library, half of the
load energy is added to the rising value and subtracted from the falling one. Adding
both leaves only the cell's internal energy.

## How cells are classified

`engine/classify.py` holds the full list.

| Category | Yosys cells |
| --- | --- |
| Registers | `$dff`, `$adff` (enables and synchronous resets appear as `$mux`) |
| Arithmetic | `$add`, `$sub`, `$neg` |
| Multiplication | `$mul` |
| Comparison | `$lt`, `$le`, `$gt`, `$ge`, `$eq`, `$ne`, `$eqx`, `$nex` |
| Selection | `$mux`, `$pmux`, `$shiftx` |
| Shift | `$shl`, `$shr`, `$sshl`, `$sshr` (a constant shift is only wiring) |
| Logic | `$and`, `$or`, `$xor`, `$xnor`, `$not`, `$reduce_*`, `$logic_*` |

Memories are turned into registers and selectors. An operand that is constant has
its own measurement, because adding 1 is much cheaper than a full adder. Anything
else, such as `$div` or a latch, is listed as unsupported and the report is marked
INCOMPLETE.

Two cases are derived, not measured:

- Multiplying by a constant is priced as the additions it needs.
- Operands of different widths in a multiplier use the square root of their product.

## Comparison with OpenSTA

From `calibration/compare.py`, at 100 MHz and 1.8 V. The reference is the same design
mapped to SKY130 and simulated. A positive difference means the estimate is higher.
"One number" is given the average activity from that simulation, so this tests the
energy model and not a guessed activity. "Testbench" runs the same testbench itself.

| Design | Input toggle rate | Average activity | OpenSTA (uW) | One number (uW) | Difference | Testbench (uW) | Difference |
| --- | --- | --- | --- | --- | --- | --- | --- |
| counter | none | 0.20 | 55.4 | 55.3 | 0% | 59.3 | +7% |
| alu | 0.5 | 0.50 | 146.8 | 213.0 | +45% | 183.0 | +25% |
| alu | 0.2 | 0.20 | 82.0 | 102.9 | +25% | 92.0 | +12% |
| fsm | 0.5 | 0.30 | 51.7 | 69.1 | +34% | 63.6 | +23% |
| fsm | 0.2 | 0.26 | 50.0 | 64.0 | +28% | 60.3 | +20% |
| fifo | 0.5 | 0.11 | 454.2 | 419.4 | -8% | 467.6 | +3% |
| fifo | 0.2 | 0.07 | 420.8 | 386.2 | -8% | 420.4 | 0% |
| multiplier | 0.5 | 0.49 | 525.3 | 519.7 | -1% | 522.7 | 0% |
| multiplier | 0.2 | 0.26 | 397.7 | 426.1 | +7% | 391.7 | -2% |
| two_counters | none | 0.15 | 144.0 | 152.9 | +6% | 155.5 | +8% |
| mac | 0.5 | 0.45 | 755.9 | 760.0 | +1% | 766.9 | +1% |
| mac | 0.2 | 0.30 | 623.5 | 653.8 | +5% | 629.3 | +1% |
| dsp | 0.5 | 0.19 | 1686.2 | 1901.9 | +13% | 1813.8 | +8% |
| dsp | 0.2 | 0.11 | 1409.4 | 1550.0 | +10% | 1526.1 | +8% |

- The testbench is closer in most cases, because activity really does differ from
  cell to cell.
- The ALU and FSM stay high, probably because the model charges for each operation
  separately, while synthesis shares gates between them.
- Close results can include errors that cancel. The counter looks exact with one
  number, but is 7% high once every cell has its own activity.
- The reference also leaves out wires, clock buffers and glitches. It is not a
  measurement of a real chip.
- The last three designs are built from other modules (`dsp` has three levels). Their
  errors are in the same range as those of the single modules.
- Eight small designs do not prove an accuracy figure.

## Leakage

Leakage is the power a design uses even when nothing switches. The report gives it
separately, and it is never added to the dynamic figure.

The SKY130 library has a leakage value for every cell, averaged over the cell's input
states. For each operator, `calibration/calibrate.py --leakage` adds up the cells in
the same mapped blocks that were used for the energies. It does this for the two
typical-process libraries at 1.80 V, 25 C and 100 C.

Leakage does not depend on frequency or activity. It is always reported at 1.8 V,
because it does not follow VDD squared and there is no typical library at another
voltage.

| Design | Temperature | OpenSTA leakage (nW) | Estimate (nW) | Difference |
| --- | --- | --- | --- | --- |
| counter | 25 C | 0.129 | 0.186 | +44% |
| counter | 100 C | 43.8 | 63.5 | +45% |
| alu | 25 C | 0.458 | 0.668 | +46% |
| alu | 100 C | 154 | 226 | +46% |
| fsm | 25 C | 0.143 | 0.289 | +102% |
| fsm | 100 C | 49.2 | 102 | +108% |
| fifo | 25 C | 1.17 | 1.59 | +36% |
| fifo | 100 C | 381 | 535 | +40% |
| multiplier | 25 C | 1.36 | 1.37 | +1% |
| multiplier | 100 C | 450 | 453 | +1% |
| two_counters | 25 C | 0.397 | 0.567 | +43% |
| two_counters | 100 C | 138 | 194 | +40% |
| mac | 25 C | 1.86 | 1.97 | +6% |
| mac | 100 C | 625 | 659 | +6% |
| dsp | 25 C | 5.97 | 7.37 | +23% |
| dsp | 100 C | 1990 | 2470 | +24% |

- For these designs, leakage at 25 C is far below a thousandth of the dynamic power
  at 100 MHz. At 100 C it is roughly 300 times larger, but still small.
- The estimate is usually high, and about double for the FSM. Leakage follows the
  number of gates, so charging separately for gates that synthesis would share counts
  in full. For the FSM, the reset measurement also includes an inverter for each
  flip-flop, which its active-low reset does not need.

## Limits

- The energies were measured with random, unrelated data. Real data can differ, even
  when a testbench supplies the activity.
- VDD scaling is a formula. Temperature and process are fixed at 25 C and typical.
- **Short-circuit energy is included**, because the library combines it with internal
  energy. A separate figure would need another source of data.
- **Leakage** covers a typical chip at two temperatures. Fast chips leak more.
