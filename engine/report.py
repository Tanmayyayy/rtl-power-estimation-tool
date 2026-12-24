"""Turn an Estimate into text and JSON."""
from .model import CLOCK

ASSUMPTIONS = [
    "Energies were measured on small SKY130 blocks (typical process, 25 C), then scaled by VDD squared.",
    "Leakage is the average over each cell's input states, for a typical chip.",
    "Internal energy includes short-circuit energy, because the SKY130 library combines them.",
]
GIVEN = "Every cell input has the same activity, with random and unrelated data."
SIMULATED = "Each cell uses the average activity of its own inputs, counted in your simulation."
EXCLUDED = [
    "Wires and clock tree buffers (they exist only after layout)",
    "Glitches (extra switching while signals settle)",
]


def assumptions(e):
    return [SIMULATED if e.cycles else GIVEN] + ASSUMPTIONS


def watts(value):
    """Three significant digits with a readable unit."""
    for unit, scale in (("W", 1), ("mW", 1e-3), ("uW", 1e-6), ("nW", 1e-9), ("pW", 1e-12)):
        if value >= scale:
            break
    n = value / scale
    return f"{n:.{2 if n < 10 else 1 if n < 100 else 0}f} {unit}"


def text(e, top, files):
    total = e.watts()
    sequential = e.watts([p for p in e.parts if p.category in (CLOCK, "Register data")])
    lines = [f"RTL dynamic power estimate: {top}", "=" * (29 + len(top)), ""]
    if e.unsupported:
        lines += ["INCOMPLETE: some cells have no energy data and are NOT in this total.", ""]
    lines += [f"Estimated dynamic power   {watts(total)}",
              f"  Sequential              {watts(sequential)}",
              f"  Combinational           {watts(total - sequential)}", "",
              f"Estimated leakage power, separate from the figure above (at {e.source['vdd']:g} V)"]
    lines += [f"  At {t + ' C':<21}{watts(sum(w.values()))}" for t, w in e.leakage.items()]
    lines += ["",
              "Inputs",
              f"  Files      {', '.join(files)}",
              f"  VDD        {e.vdd:g} V",
              f"  Frequency  {e.frequency / 1e6:g} MHz",
              f"  Activity   {e.alpha:.3g} " + (f"on average, from {e.cycles:.0f} simulated cycles" if e.cycles
                                              else "(chance that an input bit changes in a cycle)"), "",
              "Breakdown"]
    for name, w in e.by_category():
        share = 100 * w / total if total else 0
        lines.append(f"  {name:<20}{watts(w):>10}{'<1' if 0 < share < 1 else f'{share:.0f}':>6}%")
    lines += ["", f"Generic cells ({sum(e.counts.values())}, with {e.register_bits:g} register bits)"]
    lines += [f"  {t:<20}{n:>6}" for t, n in sorted(e.counts.items())]
    if e.unsupported:
        lines += ["", "Unsupported cells"]
        lines += [f"  {t:<20}{n:>6}  {why}" for t, (n, why) in sorted(e.unsupported.items())]
    if e.warnings:
        lines += ["", "Warnings"] + [f"  - {w}" for w in e.warnings]
    lines += ["", "Assumptions"] + [f"  - {a}" for a in assumptions(e)]
    lines += ["", "Not included"] + [f"  - {x}" for x in EXCLUDED]
    s = e.source
    lines += ["", f"Energy data: {s['library']}, measured {s['date']} with {s['tools']}.",
              "This is an early estimate for comparing designs, not a signoff figure.", ""]
    return "\n".join(lines)


def as_dict(e, top, files):
    return {
        "top": top, "files": files, "complete": not e.unsupported,
        "inputs": {"vdd_v": e.vdd, "frequency_hz": e.frequency, "activity": e.alpha,
                   "simulated_cycles": e.cycles},
        "dynamic_power_w": e.watts(),
        "breakdown_w": dict(e.by_category()),
        "leakage": {"vdd_v": e.source["vdd"],
                    "at_temperature_c": {t: {"total_w": sum(w.values()), "breakdown_w": w}
                                         for t, w in e.leakage.items()}},
        "generic_cells": dict(sorted(e.counts.items())), "register_bits": e.register_bits,
        "unsupported_cells": {t: {"count": n, "reason": r} for t, (n, r) in e.unsupported.items()},
        "warnings": e.warnings, "assumptions": assumptions(e), "excluded": EXCLUDED,
        "energy_data": e.source,
    }
