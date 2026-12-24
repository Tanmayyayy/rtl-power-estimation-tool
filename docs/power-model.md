# Power model

    P = f x (VDD / 1.8)^2 x [ register bits x E_clk + sum of E_cell(size, activity) ]

- **E_clk** is the energy a flip-flop bit uses every clock cycle, even when its
  data does not change: 45.6 fJ, or 46.3 fJ with an asynchronous reset.
- **E_cell** is the energy of one generic Yosys cell in a clock cycle. It depends on
  its operand width and on the activity.
- **Activity** is the chance that an input bit changes in a clock cycle. Both 0 to 1
  and 1 to 0 count, so random data is 0.5. The clock is not part of it.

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
The estimator is given the average activity from that simulation, so this tests the
energy model and not a guessed activity.

| Design | Input toggle rate | Average activity | Estimate (uW) | OpenSTA (uW) | Difference |
| --- | --- | --- | --- | --- | --- |
| counter | none | 0.20 | 55.3 | 55.4 | 0% |
| alu | 0.5 | 0.50 | 213.0 | 146.8 | +45% |
| alu | 0.2 | 0.20 | 102.9 | 82.0 | +25% |
| fsm | 0.5 | 0.30 | 69.1 | 51.7 | +34% |
| fsm | 0.2 | 0.26 | 64.0 | 50.0 | +28% |
| fifo | 0.5 | 0.11 | 419.4 | 454.2 | -8% |
| fifo | 0.2 | 0.07 | 386.2 | 420.8 | -8% |
| multiplier | 0.5 | 0.49 | 519.7 | 525.3 | -1% |
| multiplier | 0.2 | 0.26 | 426.1 | 397.7 | +7% |

- The ALU is high because the model charges for each operation separately, while
  synthesis shares gates between them. The FSM is probably high for a similar reason.
- Close results can include errors that cancel. With an activity of 0.25, the average
  of its output bits, the counter estimate is 60 uW, or 9% high.
- The reference also leaves out wires, clock buffers and glitches. It is not a
  measurement of a real chip.
- Five small designs do not prove an accuracy figure.

## Limits

- One activity value applies to every cell, and data is assumed random.
- VDD scaling is a formula. Temperature and process are fixed at 25 C and typical.
- **Short-circuit energy is included**, because the library combines it with internal
  energy. A separate figure would need another source of data.
- **Leakage is not included.** The library has leakage values for each cell, so it can
  be added later as another category.
