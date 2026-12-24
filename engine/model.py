"""The power model.

    P = f * (VDD / 1.8)^2 * [ flip-flop bits * E_clk + sum of E_cell(size, alpha) ]

E_clk and E_cell come from calibration/calibrate.py. alpha is the chance that an
input bit changes in a clock cycle, counting both 0->1 and 1->0. The clock is not
part of alpha.

Internal energy in the SKY130 library includes short-circuit energy, so that is
part of the result. Leakage is kept apart from dynamic power: it does not depend
on frequency or activity, and is reported at 1.8 V for each measured temperature.
"""
import json
import os
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field

from .classify import REGISTER, Unsupported, classify

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sky130_hd_tt_025C_1v80.json")
CLOCK = "Register clocking"
# Every bit of these works alone, so a wider one is simply more of the same.
BITWISE = ("and", "or", "xor", "not", "mux")


class ModelError(Exception):
    """The inputs are outside what the model can support."""


@dataclass
class Part:
    category: str
    operator: str
    cell_type: str
    source: str
    energy: float       # fJ per clock cycle at the calibration voltage


@dataclass
class Estimate:
    parts: list
    unsupported: dict   # cell type -> (count, reason)
    counts: Counter     # generic cell type -> count
    register_bits: int
    vdd: float
    frequency: float    # Hz
    alpha: float        # the given activity, or the average one from the simulation
    cycles: float       # simulated clock cycles, or None if the activity was given
    source: dict        # where the energy table came from
    leakage: dict       # temperature in C -> {category: W} at the calibration voltage
    warnings: list = field(default_factory=list)

    def watts(self, parts=None):
        energy = sum(p.energy for p in (self.parts if parts is None else parts))
        return energy * 1e-15 * (self.vdd / self.source["vdd"]) ** 2 * self.frequency

    def by_category(self):
        out = {}
        for p in self.parts:
            out.setdefault(p.category, []).append(p)
        return sorted(((c, self.watts(p)) for c, p in out.items()), key=lambda x: -x[1])


class EnergyTable:
    def __init__(self, path=TABLE):
        with open(path) as f:
            data = json.load(f)
        self.source = data["source"]
        self.alphas = [0.0] + data["source"]["alphas"]
        self.registers = data["registers"]
        self.operators = {op: sorted((int(s), [0.0] + e) for s, e in rows.items())
                          for op, rows in data["operators"].items()}

        leakage = data["leakage"]
        self.temperatures = leakage["temperatures"]
        self.register_leakage = leakage["registers"]
        self.operator_leakage = {op: sorted((int(s), nw) for s, nw in rows.items())
                                 for op, rows in leakage["operators"].items()}

    @property
    def max_alpha(self):
        return self.alphas[-1]

    def _at_alpha(self, energies, alpha):
        # A single signal can change in every cycle, so go past the last point if needed.
        i = min(max(1, bisect_left(self.alphas, alpha)), len(self.alphas) - 1)
        a0, a1 = self.alphas[i - 1], self.alphas[i]
        return energies[i - 1] + (energies[i] - energies[i - 1]) * (alpha - a0) / (a1 - a0)

    def max_size(self, operator):
        return self.operators[operator][-1][0]

    @staticmethod
    def _at_size(rows, operator, size):
        """Interpolate [(measured size, value)] at `size`."""
        square = operator == "mul"      # a multiplier grows with the square of its width
        if size <= rows[0][0]:
            return rows[0][1] * size / rows[0][0]
        if size > rows[-1][0]:
            return rows[-1][1] * (size / rows[-1][0]) ** (2 if square else 1)
        i = bisect_left([s for s, _ in rows], size)
        (s0, v0), (s1, v1) = rows[i - 1], rows[i]
        t = (size ** 2 - s0 ** 2) / (s1 ** 2 - s0 ** 2) if square else (size - s0) / (s1 - s0)
        return v0 + (v1 - v0) * t

    def cell(self, operator, size, alpha):
        """Energy of one block in fJ per cycle."""
        return self._at_size([(s, self._at_alpha(e, alpha)) for s, e in self.operators[operator]],
                             operator, size)

    def leakage(self, block):
        """Leakage of a block in W, one value for each temperature."""
        if block.category == REGISTER:
            return [block.size * nw * 1e-9 for nw in self.register_leakage[block.operator]]
        rows = self.operator_leakage[block.operator]
        return [block.copies * 1e-9 * self._at_size([(s, nw[i]) for s, nw in rows], block.operator, block.size)
                for i in range(len(self.temperatures))]

    def register(self, kind, bits, alpha):
        """(clock energy, data energy) of a register, in fJ per cycle."""
        r = self.registers[kind]
        return bits * r["clock_fj_per_bit"], bits * self._at_alpha([0.0] + r["data_fj_per_bit"], alpha)


NOT_DATA = ("CLK", "ARST")


def input_bits(cell):
    """The data and select bits that drive a cell."""
    outputs = ("Y", "Q", "RD_DATA")
    return [b for port, bits in cell.pins.items() if port not in outputs + NOT_DATA for b in bits]


def estimate(cells, vdd, frequency, alpha=None, table=None, activity=None):
    """Estimate the dynamic power of a list of generic cells.

    Give either `alpha`, one activity for the whole design, or `activity`, which
    has a measured value for every net.
    """
    table = table or EnergyTable()
    if activity:
        alpha = activity.of({b for c in cells for b in input_bits(c)})
    elif not 0 <= alpha <= table.max_alpha:
        raise ModelError(f"activity must be between 0 and {table.max_alpha} (random data is 0.5)")
    if frequency <= 0:
        raise ModelError("frequency must be greater than 0")
    if not 1.28 <= vdd <= 1.95:
        raise ModelError("supply voltage must be between 1.28 and 1.95 V, the range of the SKY130 hd library")

    parts, unsupported, bits, beyond = [], {}, 0, set()
    leakage = {t: {} for t in table.temperatures}
    for cell in cells:
        blocks = classify(cell)
        if isinstance(blocks, Unsupported):
            n, _ = unsupported.get(cell.type, (0, ""))
            unsupported[cell.type] = (n + 1, blocks.reason)
            continue
        a = activity.of(input_bits(cell)) if activity else alpha
        for b in blocks:
            for t, w in zip(table.temperatures, table.leakage(b)):
                leakage[t][b.category] = leakage[t].get(b.category, 0) + w
            if b.category == REGISTER:
                bits += b.size
                clock, data = table.register(b.operator, b.size, a)
                if activity:
                    clock *= activity.clock_rate(cell.pins["CLK"][0])
                parts.append(Part(CLOCK, b.operator, cell.type, cell.source, clock))
                parts.append(Part("Register data", b.operator, cell.type, cell.source, data))
            else:
                if b.size > table.max_size(b.operator) and b.operator not in BITWISE:
                    beyond.add(f"{b.operator} ({b.size:.0f}, measured up to {table.max_size(b.operator)})")
                e = b.copies * table.cell(b.operator, b.size, a)
                parts.append(Part(b.category, b.operator, cell.type, cell.source, e))

    result = Estimate(parts, unsupported, Counter(c.type for c in cells), bits, vdd, frequency,
                      alpha, activity.cycles if activity else None, table.source, leakage)
    if beyond:
        result.warnings.append("Extrapolated beyond the measured sizes: " + ", ".join(sorted(beyond)))
    if not bits and not activity:
        result.warnings.append("The design has no registers, so the frequency means input changes per second.")
    return result
