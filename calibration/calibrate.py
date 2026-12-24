#!/usr/bin/env python3
"""Measure the energy of every supported operator and write the energy table.

    calibration/calibrate.py            all operators (several minutes)
    calibration/calibrate.py add mux    only these; the rest of the table is kept
    calibration/calibrate.py --leakage  only leakage, which needs no simulation
"""
import datetime
import json
import os
import random
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import measure as m

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine", "data",
                     "sky130_hd_tt_025C_1v80.json")
ALPHAS = [0.05, 0.1, 0.25, 0.5, 0.75]
WIDTHS = [1, 2, 4, 8, 16, 32, 64]
CYCLES = 2000
PER_BIT = ("pmux", "lookup")       # measured with 8 output bits, stored for one

# Operators whose size is one operand width: Verilog expression, output width.
SAME = "w"
TWO_INPUT = {
    "add": ("a + b", SAME), "sub": ("a - b", SAME), "lt": ("a < b", 1), "lt_signed": ("$signed(a) < $signed(b)", 1),
    "eq": ("a == b", 1), "and": ("a & b", SAME), "or": ("a | b", SAME), "xor": ("a ^ b", SAME),
}
ONE_INPUT = {
    "not": ("~a", SAME), "neg": ("-a", SAME), "inc": ("a + 1'b1", SAME),
    "reduce_and": ("&a", 1), "reduce_or": ("|a", 1), "reduce_xor": ("^a", 1),
}
# One operand is a constant. Its value matters, so three random ones are averaged.
CONSTANT = {"add_const": ("a + K", SAME), "lt_const": ("a < K", 1), "eq_const": ("a == K", 1)}
SHIFT = {"shl": "a << s", "shr": "a >> s", "sshr": "$signed(a) >>> s"}


def ports(widths):
    return ", ".join(f"input [{w - 1}:0] {p}" for p, w in widths.items())


def simple(expr, widths, out):
    return f"module top({ports(widths)}, output [{out - 1}:0] y); assign y = {expr}; endmodule"


def jobs():
    """Yield (operator, size, variant, verilog, inputs, output width, clock, vectors(alpha))."""
    for op, (expr, out) in TWO_INPUT.items():
        for w in WIDTHS:
            ins, o = {"a": w, "b": w}, w if out == SAME else out
            yield op, w, 0, simple(expr, ins, o), ins, o, None, None
    for op, (expr, out) in ONE_INPUT.items():
        for w in WIDTHS:
            ins, o = {"a": w}, w if out == SAME else out
            if not (w == 1 and op.startswith("reduce")):
                yield op, w, 0, simple(expr, ins, o), ins, o, None, None
    for op, (expr, out) in CONSTANT.items():
        for w in WIDTHS[1:]:
            rnd = random.Random(w)
            for i in range(3):
                k = f"{w}'h{rnd.randrange(1, 2 ** w):x}"
                ins, o = {"a": w}, w if out == SAME else out
                yield op, w, i, simple(expr.replace("K", k), ins, o), ins, o, None, None
    for w in WIDTHS:
        ins = {"a": w, "b": w, "s": 1}
        yield "mux", w, 0, simple("s ? b : a", ins, w), ins, w, None, None
    for w in [2, 4, 8, 16, 32]:
        ins = {"a": w, "b": w}
        yield "mul", w, 0, simple("a * b", ins, 2 * w), ins, 2 * w, None, None
    for op, expr in SHIFT.items():
        for w in WIDTHS[1:]:
            ins = {"a": w, "s": w.bit_length() - 1}
            yield op, w, 0, simple(expr, ins, w), ins, w, None, None
    for w in WIDTHS[1:]:
        ins = {"a": w, "s": w.bit_length() - 1}
        yield "bit_select", w, 0, simple("a[s]", ins, 1), ins, 1, None, None
    # One-hot decoder; size = number of outputs.
    for n in [2, 4, 8, 16, 32, 64, 128, 256]:
        ins = {"a": n.bit_length() - 1}
        yield "decode", n, 0, simple(f"{n}'d1 << a", ins, n), ins, n, None, None
    # Lookup table with fixed, random contents, per output bit; size = number of entries.
    for n in [4, 8, 16, 32, 64, 128, 256, 512, 1024]:
        rnd = random.Random(n)
        for i in range(3):
            ins = {"a": n.bit_length() - 1}
            k = f"{8 * n}'h{rnd.getrandbits(8 * n):x}"
            yield "lookup", n, i, (f"module top({ports(ins)}, output [7:0] y); localparam [{8 * n - 1}:0] T = {k}; "
                                   "assign y = T[{a, 3'b0} +: 8]; endmodule"), ins, 8, None, None
    # One-hot selector (Yosys $pmux), per output bit; size = number of choices.
    for n in [2, 4, 8, 16, 32]:
        ins = {"d": 8 * n, "s": n}
        expr = " | ".join(f"({{8{{s[{i}]}}}} & d[{8 * i + 7}:{8 * i}])" for i in range(n))
        yield "pmux", n, 0, simple(expr, ins, 8), ins, 8, None, one_hot(n)
    for op, sens, body in (("dff", "posedge clk", "y <= d;"),
                           ("adff", "posedge clk or posedge r", "if (r) y <= 0; else y <= d;")):
        ins = {"d": 8, **({"r": 1} if op == "adff" else {})}
        v = f"module top(input clk, {ports(ins)}, output reg [7:0] y); always @({sens}) {body} endmodule"
        yield op, 8, 0, v, ins, 8, "clk", (lambda a, ins=ins: [
            {**x, **({"r": 0} if "r" in ins else {})} for x in m.toggling({"d": 8}, a, CYCLES)])


def one_hot(n):
    def vectors(alpha):
        rnd, choice = random.Random(2), 0
        out = m.toggling({"d": 8 * n}, alpha, CYCLES)
        for v in out:
            if rnd.random() < alpha:
                choice = (choice + rnd.randrange(1, n)) % n
            v["s"] = 1 << choice
        return out
    return vectors


def average(results):
    """[(operator, size, values)] -> {operator: {size: values}}, averaging variants."""
    raw = {}
    for op, size, values in results:
        raw.setdefault(op, {}).setdefault(size, []).append(values)
    return {op: {s: [sum(c) / len(c) for c in zip(*v)] for s, v in sizes.items()}
            for op, sizes in raw.items()}


def main(only, leakage_only):
    with tempfile.TemporaryDirectory(prefix="rtlpower-cal-") as work:
        caps = m.prepare(work)
        leakage = [m.cell_leakage(c) for c in m.LEAKAGE_CORNERS.values()]

        def measure(job):
            op, size, variant, verilog, ins, out, clock, vectors = job
            d = m.synthesise(work, f"{op}_{size}_{variant}", verilog, caps)
            cells = m.mapped_cells(d)
            nw = [sum(corner[c] for c in cells) for corner in leakage]
            if leakage_only:
                return (op, size, None), (op, size, nw)
            result = []
            for a in ([0.0] + ALPHAS if clock else ALPHAS):
                tag = f"a{int(a * 100)}"
                m.simulate(d, tag, ins, out, vectors(a) if vectors else m.toggling(ins, a, CYCLES), clock)
                result.append(m.energy(d, tag, CYCLES, caps, clock)["total"])
                os.remove(f"{d}/{tag}.vcd")
            print(f"{op} {size}: " + " ".join(f"{e:.1f}" for e in result), flush=True)
            return (op, size, result), (op, size, nw)

        todo = [j for j in jobs() if not only or j[0] in only]
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            results = list(pool.map(measure, todo))

    table = {"operators": {}, "registers": {}}
    if (only or leakage_only) and os.path.exists(TABLE):
        with open(TABLE) as f:
            table = json.load(f)
    for op, sizes in average([] if leakage_only else [r[0] for r in results]).items():
        if op in ("dff", "adff"):
            idle, *active = sizes[8]
            table["registers"][op] = {"clock_fj_per_bit": round(idle / 8, 3),
                                      "data_fj_per_bit": [round((e - idle) / 8, 3) for e in active]}
        else:
            per = 8 if op in PER_BIT else 1
            table["operators"][op] = {str(s): [round(e / per, 3) for e in v] for s, v in sorted(sizes.items())}
    leak = table.setdefault("leakage", {"units": "nW at 1.8 V; pmux and lookup are per output bit, registers are per bit",
                                        "temperatures": list(m.LEAKAGE_CORNERS), "operators": {}, "registers": {}})
    for op, sizes in average([r[1] for r in results]).items():
        if op in ("dff", "adff"):
            leak["registers"][op] = [round(v / 8, 6) for v in sizes[8]]
        else:
            per = 8 if op in PER_BIT else 1
            leak["operators"][op] = {str(s): [round(x / per, 6) for x in v] for s, v in sorted(sizes.items())}
    if not leakage_only:
        table["source"] = {
            "library": f"{m.LIBRARY}__{m.CORNER}", "vdd": m.VDD, "alphas": ALPHAS, "cycles": CYCLES,
            "units": "fJ per clock cycle; pmux and lookup are per output bit",
            "tools": "Yosys 0.30+48, Icarus Verilog 11.0, OpenSTA 2.4.0",
            "script": "calibration/calibrate.py", "date": datetime.date.today().isoformat()}
    os.makedirs(os.path.dirname(TABLE), exist_ok=True)
    with open(TABLE, "w", newline="\n") as f:
        json.dump(table, f, indent=1)
        f.write("\n")


if __name__ == "__main__":
    names = set(sys.argv[1:])
    main(names - {"--leakage"}, "--leakage" in names)
