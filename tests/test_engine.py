"""Run with: python3 -m unittest discover tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from engine import model, netlist, report                              # noqa: E402
from engine.classify import Unsupported, _signed_digits, classify      # noqa: E402


def cell(kind, params=None, **pins):
    """A cell for tests. An int makes that many new signals; a string is constant bits, lowest first."""
    cell.next = getattr(cell, "next", 100)
    out = {}
    for port, v in pins.items():
        if isinstance(v, int):
            out[port] = list(range(cell.next, cell.next + v))
            cell.next += v
        else:
            out[port] = list(v)
    return netlist.Cell("c", kind, params or {}, out)


def blocks(c):
    return [(b.operator, b.size, b.copies) for b in classify(c)]


class Classification(unittest.TestCase):
    def test_adder_uses_operand_width(self):
        self.assertEqual(blocks(cell("$add", A=8, B=8, Y=8)), [("add", 8, 1)])
        self.assertEqual(blocks(cell("$add", A=8, B=4, Y=9)), [("add", 8, 1)])

    def test_constant_operands(self):
        self.assertEqual(blocks(cell("$add", A=8, B="1", Y=8)), [("inc", 8, 1)])
        self.assertEqual(blocks(cell("$add", A=8, B="101", Y=8)), [("add_const", 8, 1)])
        self.assertEqual(blocks(cell("$add", A=8, B="000", Y=8)), [])
        self.assertEqual(blocks(cell("$sub", A="0", B=8, Y=8)), [("neg", 8, 1)])
        self.assertEqual(blocks(cell("$lt", A=8, B="0101", Y=1)), [("lt_const", 8, 1)])
        self.assertEqual(blocks(cell("$eq", A=3, B="011", Y=1)), [("eq_const", 3, 1)])

    def test_bitwise_with_constants(self):
        c = cell("$xor", A=4, B="0011", Y=4)
        self.assertEqual(blocks(c), [("not", 2, 1)])
        self.assertEqual(blocks(cell("$and", A=4, B="0011", Y=4)), [])

    def test_mux_with_constant_side(self):
        self.assertEqual(blocks(cell("$mux", A=8, B=8, S=1, Y=8)), [("mux", 8, 1)])
        self.assertEqual(blocks(cell("$mux", A=8, B="0" * 8, S=1, Y=8)), [("and", 8, 1)])

    def test_pmux_counts_choices(self):
        self.assertEqual(blocks(cell("$pmux", A="x" * 8, B=32, S=4, Y=8)), [("pmux", 4, 8)])

    def test_multiply(self):
        self.assertEqual(blocks(cell("$mul", A=8, B=8, Y=16)), [("mul", 8, 1)])
        self.assertEqual(blocks(cell("$mul", A=8, B="0001", Y=16)), [])            # by 8: wiring
        self.assertEqual(blocks(cell("$mul", A=8, B="101", Y=16)), [("add", 8, 1)])  # by 5
        self.assertEqual([_signed_digits(n) for n in (0, 1, 3, 7, 10, 255)], [0, 1, 2, 2, 2, 2])

    def test_constant_shift_is_free(self):
        self.assertEqual(blocks(cell("$shl", A=8, B="110", Y=8)), [])
        self.assertEqual(blocks(cell("$shl", A=8, B=3, Y=8)), [("shl", 8, 1)])

    def test_unknown_cells_are_reported(self):
        self.assertIsInstance(classify(cell("$div", A=8, B=8, Y=8)), Unsupported)
        self.assertIsInstance(classify(cell("vendor_ram", A=8)), Unsupported)


class Model(unittest.TestCase):
    def setUp(self):
        self.cells = [cell("$dff", CLK=1, D=8, Q=8), cell("$add", A=8, B=8, Y=8)]

    def power(self, vdd=1.8, f=1e8, alpha=0.25, cells=None):
        return model.estimate(cells or self.cells, vdd, f, alpha).watts()

    def test_scaling(self):
        base = self.power()
        self.assertAlmostEqual(self.power(f=2e8) / base, 2)
        self.assertAlmostEqual(self.power(vdd=1.6) / base, (1.6 / 1.8) ** 2)

    def test_clock_power_remains_without_activity(self):
        e = model.estimate(self.cells, 1.8, 1e8, 0)
        self.assertEqual([c for c, w in e.by_category() if w > 0], [model.CLOCK])

    def test_more_activity_or_width_means_more_power(self):
        table = model.EnergyTable()
        for op, rows in table.operators.items():
            for size in (rows[0][0], 5, 8, 24, rows[-1][0], 100):
                e = [table.cell(op, size, a) for a in (0, 0.03, 0.05, 0.2, 0.5, 0.75)]
                self.assertEqual(e, sorted(e), f"{op} {size}")
            # Below 4 bits one library gate can cost less than a smaller one.
            e = [table.cell(op, s, 0.25) for s in (4, 6, 8, 12, 20, 32, 40, 64, 100)]
            self.assertEqual(e, sorted(e), op)

    def test_measured_points_are_returned_exactly(self):
        table = model.EnergyTable()
        size, energies = table.operators["add"][3]
        self.assertAlmostEqual(table.cell("add", size, table.alphas[3]), energies[3])

    def test_unsupported_cells_are_not_priced(self):
        e = model.estimate(self.cells + [cell("$div", A=8, B=8, Y=8)], 1.8, 1e8, 0.25)
        self.assertAlmostEqual(e.watts(), self.power())
        self.assertEqual(e.unsupported["$div"][0], 1)
        self.assertIn("INCOMPLETE", report.text(e, "t", []))

    def test_bad_inputs(self):
        for bad in ({"alpha": 0.9}, {"alpha": -0.1}, {"f": 0}, {"vdd": 3.3}):
            with self.assertRaises(model.ModelError):
                self.power(**bad)

    def test_breakdown_adds_up(self):
        e = model.estimate(self.cells, 1.8, 1e8, 0.25)
        self.assertAlmostEqual(sum(w for _, w in e.by_category()), e.watts())


class Netlist(unittest.TestCase):
    def test_bad_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "n.json")
            for content in ("not json", "[]", '{"modules": {}}', '{"modules": {"t": {"cells": {"a": {}}}}}'):
                with open(path, "w") as f:
                    f.write(content)
                with self.assertRaises(netlist.NetlistError):
                    netlist.load(path, "t")
            with self.assertRaises(netlist.NetlistError):
                netlist.load(os.path.join(d, "missing.json"), "t")


@unittest.skipUnless(shutil.which("yosys"), "yosys is not installed")
class CommandLine(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([os.path.join(ROOT, "rtlpower"), *args], capture_output=True, text=True)

    def estimate(self, source, top, *args):
        with tempfile.TemporaryDirectory(prefix="with space ") as d:
            path = os.path.join(d, "design.v")
            with open(path, "w") as f:
                f.write(source)
            r = self.run_tool("--top", top, "--freq", "100", "--out", os.path.join(d, "out"), *args, path)
            result = None
            if os.path.exists(os.path.join(d, "out", "report.json")):
                with open(os.path.join(d, "out", "report.json")) as f:
                    result = json.load(f)
            return r, result

    def test_every_example_design(self):
        registers = {"counter": 8, "alu": 0, "fsm": 6, "fifo": 72, "multiplier": 32}
        for name, bits in registers.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as out:
                r = self.run_tool("--top", name, "--freq", "100", "--out", out,
                                  os.path.join(ROOT, "designs", f"{name}.v"))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                with open(os.path.join(out, "report.json")) as f:
                    result = json.load(f)
                self.assertEqual(result["register_bits"], bits)
                self.assertGreater(result["dynamic_power_w"], 0)

    def test_hierarchy_is_flattened(self):
        r, result = self.estimate(
            "module inv(input a, output y); assign y = ~a; endmodule\n"
            "module t(input [1:0] a, output [1:0] y); inv u0(a[0], y[0]); inv u1(a[1], y[1]); endmodule", "t")
        self.assertEqual((r.returncode, result["generic_cells"]), (0, {"$not": 2}))

    def test_unsupported_cell_sets_exit_status(self):
        r, result = self.estimate("module t(input [7:0] a, b, output [7:0] y); assign y = a / b; endmodule", "t")
        self.assertEqual(r.returncode, 3)
        self.assertFalse(result["complete"])
        self.assertIn("$div", r.stdout)

    def test_errors_are_readable(self):
        good = os.path.join(ROOT, "designs", "counter.v")
        for args in (["--freq", "100", good], ["--top", "counter", good],
                     ["--top", "nope", "--freq", "100", good],
                     ["--top", "counter", "--freq", "fast", good],
                     ["--top", "counter", "--freq", "100", "--activity", "2", good],
                     ["--top", "counter", "--freq", "100", "missing.v"],
                     ["--top", "x; exec touch /tmp/pwned", "--freq", "100", good]):
            r = self.run_tool(*args)
            self.assertEqual(r.returncode, 1, args)
            self.assertIn("error", (r.stderr + r.stdout).lower(), args)
        r, _ = self.estimate("module t(input a output y); endmodule", "t")
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
