#!/usr/bin/env python3
"""Compare the estimator with OpenSTA on whole designs that were not calibrated.

The reference maps each design to SKY130, simulates it, and reads its power from
OpenSTA. The estimator then gets the average activity seen in that simulation:
the toggle rate of the primary inputs (without the clock) and the flip-flop outputs.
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
}


def compare(work, caps, name, rate):
    random_in, held, outputs, clocked = DESIGNS[name]
    path = os.path.join(ROOT, "designs", f"{name}.v")
    inputs = {**random_in, **{h: 1 for h in held}}
    names = (["clk"] if clocked else []) + list(inputs)
    y = ", ".join(f"o_{o}" for o in outputs)
    wrapper = (f"module top({'input clk, ' if clocked else ''}"
               + ", ".join(f"input [{w - 1}:0] {p}" for p, w in inputs.items())
               + f", output [{sum(outputs.values()) - 1}:0] y);\n"
               + "".join(f"wire [{w - 1}:0] o_{o};\n" for o, w in outputs.items())
               + f"{name} dut({', '.join(f'.{n}({n})' for n in names)}, "
               + ", ".join(f".{o}(o_{o})" for o in outputs) + f");\nassign y = {{{y}}};\nendmodule\n")
    with open(path) as f:
        d = m.synthesise(work, f"{name}_{rate}", f.read() + wrapper, caps)
    vectors = m.toggling(random_in, rate, CYCLES)
    for i, v in enumerate(vectors):
        v.update({h: values[i >= 2] for h, values in held.items()})
    clock = "clk" if clocked else None
    m.simulate(d, "ref", inputs, sum(outputs.values()), vectors, clock)
    ref = m.energy(d, "ref", CYCLES, caps, clock)

    bits = [n for p, t in ref["toggles"].items() if p in inputs for n in t]
    bits += [n for (_, pin), n in ref["pin_toggles"].items() if clocked and pin == "Q"]
    alpha = sum(bits) / len(bits) / CYCLES
    out = f"{d}/estimate"
    r = subprocess.run([os.path.join(ROOT, "rtlpower"), "--top", name, "--freq", "100",
                        "--activity", f"{alpha:.4f}", "--out", out, path], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"rtlpower failed on {name}: {r.stdout}{r.stderr}")
    with open(f"{out}/report.json") as f:
        estimate = json.load(f)["dynamic_power_w"] * 1e6
    reference = ref["total"] * 0.1      # fJ per cycle at 100 MHz -> uW
    return name, rate if random_in else None, alpha, estimate, reference


def main():
    with tempfile.TemporaryDirectory(prefix="rtlpower-cmp-") as work:
        caps = m.prepare(work)
        print("| Design | Input toggle rate | Average activity | Estimate (uW) | OpenSTA (uW) | Difference |")
        print("| --- | --- | --- | --- | --- | --- |")
        for name in DESIGNS:
            for rate in ((0.5, 0.2) if DESIGNS[name][0] else (0.5,)):
                n, r, a, est, ref = compare(work, caps, name, rate)
                print(f"| {n} | {'none' if r is None else r} | {a:.2f} | {est:.1f} | {ref:.1f} "
                      f"| {100 * (est / ref - 1):+.0f}% |", flush=True)


if __name__ == "__main__":
    main()
