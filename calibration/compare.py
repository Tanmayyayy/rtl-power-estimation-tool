#!/usr/bin/env python3
"""Compare the estimator with OpenSTA on whole designs that were not calibrated.

The reference maps each design to SKY130, simulates it, and reads its power from
OpenSTA. The estimator runs twice on the same design:

- "One number" gets the average activity seen in that simulation: the toggle rate
  of the primary inputs (without the clock) and the flip-flop outputs.
- "Testbench" runs the same testbench itself and measures every net.

Name some designs to compare only those.
"""
import json
import os
import subprocess
import sys
import tempfile

import measure as m

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CYCLES = 3000
# name: (random inputs, held inputs {name: (while resetting, while running)}, outputs, clocked)
DESIGNS = {
    "counter": ({}, {"rst": (1, 0), "en": (1, 1)}, {"count": 8}, True),
    "alu": ({"a": 8, "b": 8, "op": 3}, {}, {"y": 8, "zero": 1}, False),
    "fsm": ({"car_waiting": 1}, {"rst_n": (0, 1)}, {"main_light": 3, "side_light": 3}, True),
    "fifo": ({"write": 1, "read": 1, "din": 8}, {"rst": (1, 0)}, {"dout": 8, "full": 1, "empty": 1}, True),
    "multiplier": ({"a": 8, "b": 8}, {}, {"product": 16}, True),
    "two_counters": ({}, {"rst": (1, 0), "en": (1, 1)}, {"small_count": 8, "big_count": 16}, True),
    "mac": ({"a": 8, "b": 8}, {"rst": (1, 0)}, {"sum": 20}, True),
    "dsp": ({"write": 1, "din": 8, "gain0": 8, "gain1": 8, "op": 3}, {"rst": (1, 0)},
            {"result": 20, "full": 1}, True),
}
# Designs that use modules from other files.
USES = {"two_counters": ["counter"], "mac": ["multiplier"], "dsp": ["fifo", "mac", "multiplier", "alu"]}


def compare(work, caps, name, rate):
    random_in, held, outputs, clocked = DESIGNS[name]
    paths = [os.path.join(ROOT, "designs", f"{n}.v") for n in [name, *USES.get(name, [])]]
    inputs = {**random_in, **{h: 1 for h in held}}
    names = (["clk"] if clocked else []) + list(inputs)
    y = ", ".join(f"o_{o}" for o in outputs)
    wrapper = (f"module top({'input clk, ' if clocked else ''}"
               + ", ".join(f"input [{w - 1}:0] {p}" for p, w in inputs.items())
               + f", output [{sum(outputs.values()) - 1}:0] y);\n"
               + "".join(f"wire [{w - 1}:0] o_{o};\n" for o, w in outputs.items())
               + f"{name} dut({', '.join(f'.{n}({n})' for n in names)}, "
               + ", ".join(f".{o}(o_{o})" for o in outputs) + f");\nassign y = {{{y}}};\nendmodule\n")
    source = ""
    for path in paths:
        with open(path) as f:
            source += f.read()
    d = m.synthesise(work, f"{name}_{rate}", source + wrapper, caps)
    vectors = m.toggling(random_in, rate, CYCLES)
    # Unknown values must leave every pipeline stage before the reset ends.
    for i, v in enumerate(vectors):
        v.update({h: values[i >= 8] for h, values in held.items()})
    clock = "clk" if clocked else None
    m.simulate(d, "ref", inputs, sum(outputs.values()), vectors, clock)
    ref = m.energy(d, "ref", CYCLES, caps, clock)

    bits = [n for p, t in ref["toggles"].items() if p in inputs for n in t]
    bits += [n for (_, pin), n in ref["pin_toggles"].items() if clocked and pin == "Q"]
    alpha = sum(bits) / len(bits) / CYCLES
    with open(f"{d}/ref_tb.v") as f:
        testbench = f.read() + "\n" + wrapper
    with open(f"{d}/estimate_tb.v", "w") as f:
        f.write(testbench)
    simulated = ["--testbench", f"{d}/estimate_tb.v"] + ([] if clocked else ["--cycle", str(m.PERIOD_NS)])
    estimates = []
    for how in (["--activity", f"{alpha:.4f}"], simulated):
        out = f"{d}/estimate"
        r = subprocess.run([os.path.join(ROOT, "rtlpower"), "--top", name, "--freq", "100",
                            *how, "--out", out, *paths], capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"rtlpower failed on {name}: {r.stdout}{r.stderr}")
        with open(f"{out}/report.json") as f:
            result = json.load(f)
        estimates.append(result["dynamic_power_w"] * 1e6)
    reference = ref["total"] * 0.1      # fJ per cycle at 100 MHz -> uW
    leakage = [(result["leakage"]["at_temperature_c"][t]["total_w"] * 1e9, m.reference_leakage(d, corner))
               for t, corner in m.LEAKAGE_CORNERS.items()]
    return name, rate if random_in else None, alpha, estimates, reference, leakage


def main():
    chosen = sys.argv[1:] or list(DESIGNS)
    with tempfile.TemporaryDirectory(prefix="rtlpower-cmp-") as work:
        caps = m.prepare(work)
        print("| Design | Input toggle rate | Average activity | OpenSTA (uW) "
              "| One number (uW) | Difference | Testbench (uW) | Difference |")
        print("| --- | --- | --- | --- | --- | --- | --- | --- |")
        leakage = {}
        for name in chosen:
            for rate in ((0.5, 0.2) if DESIGNS[name][0] else (0.5,)):
                n, r, a, est, ref, leakage[name] = compare(work, caps, name, rate)
                print(f"| {n} | {'none' if r is None else r} | {a:.2f} | {ref:.1f} "
                      + "".join(f"| {x:.1f} | {round(100 * (x / ref - 1)):+d}% ".replace(" +0%", " 0%") for x in est) + "|", flush=True)
        print("\n| Design | Temperature | OpenSTA leakage (nW) | Estimate (nW) | Difference |")
        print("| --- | --- | --- | --- | --- |")
        for name, rows in leakage.items():
            for t, (est, ref) in zip(m.LEAKAGE_CORNERS, rows):
                print(f"| {name} | {t} C | {ref:.3g} | {est:.3g} | {100 * (est / ref - 1):+.0f}% |")


if __name__ == "__main__":
    main()
