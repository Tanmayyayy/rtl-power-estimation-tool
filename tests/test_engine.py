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

    def test_narrow_products_and_shifts(self):
        # An 8 x 8 multiplier that keeps 8 bits needs 36 of the 64 one-bit products.
        self.assertEqual(blocks(cell("$mul", A=8, B=8, Y=8)), [("mul", 6, 1)])
        (op, size, share), = blocks(cell("$shl", A=8, B=5, Y=32))
        self.assertEqual((op, size, share * 32 * 5), ("shl", 32, 8 + 9 + 11 + 15 + 23))
        (op, size, share), = blocks(cell("$shr", A=64, B=6, Y=8))
        self.assertEqual((op, size, share * 64 * 6), ("shr", 64, 64 * 3 + 32 + 16 + 8))
        self.assertEqual(blocks(cell("$shr", A=32, B=5, Y=32)), [("shr", 32, 1)])

    def test_decoders(self):
        self.assertEqual(blocks(cell("$shl", A="1", B=3, Y=8)), [("decode", 8, 1)])
        self.assertEqual(blocks(cell("$shl", A="1", B=5, Y=20)), [("decode", 20, 1)])
        self.assertEqual(blocks(cell("$shl", A="0", B=3, Y=8)), [])
        self.assertIsInstance(classify(cell("$shift", A=8, B=4, Y=8)), Unsupported)

    def test_lookup_tables(self):
        self.assertEqual(blocks(cell("$shiftx", A="0110" * 32, B=5, Y=8)), [("lookup", 16, 8)])
        self.assertEqual(blocks(cell("$shiftx", A="0" * 128, B=4, Y=8)), [])
        rom = {"WR_PORTS": 0, "RD_CLK_ENABLE": 0, "RD_PORTS": 2, "SIZE": 16, "WIDTH": 8, "INIT": 7}
        pins = {"RD_ADDR": 8, "RD_DATA": 16, "RD_CLK": "xx"}
        self.assertEqual(blocks(cell("$mem_v2", rom, **pins)), [("lookup", 16, 8)] * 2)
        self.assertIsInstance(classify(cell("$mem_v2", {**rom, "WR_PORTS": 1}, **pins)), Unsupported)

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

    def test_leakage_is_separate(self):
        a = model.estimate(self.cells, 1.8, 1e8, 0.25)
        b = model.estimate(self.cells, 1.6, 2e8, 0.5)
        self.assertEqual(a.leakage, b.leakage)
        table = model.EnergyTable()
        nw = [8 * r + o for r, o in zip(table.register_leakage["dff"], dict(table.operator_leakage["add"])[8])]
        for t, expected in zip(("25", "100"), nw):
            self.assertAlmostEqual(sum(a.leakage[t].values()) * 1e9, expected)
        self.assertNotIn("Leakage", dict(a.by_category()))

    def test_every_operator_has_leakage(self):
        table = model.EnergyTable()
        self.assertEqual(table.operators.keys(), table.operator_leakage.keys())
        self.assertEqual(table.registers.keys(), table.register_leakage.keys())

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
            r = self.run_tool(*(["--top", top] if top else []), "--freq", "100", "--out", os.path.join(d, "out"), *args, path)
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

    def designs(self, *names, args=()):
        """Run on files in designs/ and return the process and report.json."""
        with tempfile.TemporaryDirectory() as out:
            r = self.run_tool("--freq", "100", "--out", out, *args,
                              *(os.path.join(ROOT, "designs", f"{n}.v") for n in names))
            path = os.path.join(out, "report.json")
            result = None
            if os.path.exists(path):
                with open(path) as f:
                    result = json.load(f)
            return r, result

    def test_every_copy_of_a_module_counts(self):
        _, both = self.designs("two_counters", "counter")
        alone = 0
        for width in (8, 16):
            _, one = self.estimate(
                "module counter #(parameter WIDTH = 8) (input clk, rst, en, output reg [WIDTH-1:0] count);"
                "always @(posedge clk) if (rst) count <= 0; else if (en) count <= count + 1'b1; endmodule\n"
                f"module t(input clk, rst, en, output [{width - 1}:0] c); counter #({width}) u(clk, rst, en, c); endmodule",
                "t")
            alone += one["dynamic_power_w"]
        self.assertEqual(both["top"], "two_counters")
        self.assertAlmostEqual(both["dynamic_power_w"] / alone, 1, places=6)

    def test_three_levels_need_no_top(self):
        files = ("alu", "multiplier", "fifo", "dsp", "mac")
        r, result = self.designs(*files)
        self.assertEqual((r.returncode, result["top"], result["warnings"]), (0, "dsp", []))
        # Both multipliers get the same sample, so Yosys keeps one copy of that 8-bit register.
        self.assertEqual(result["register_bits"], 72 + 2 * (32 + 20) + 20 - 8)
        _, named = self.designs(*files, args=("--top", "dsp"))
        self.assertEqual(result["dynamic_power_w"], named["dynamic_power_w"])
        r, _ = self.designs(*files, args=("--testbench", os.path.join(ROOT, "designs", "dsp_tb.v")))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_separate_designs(self):
        r, result = self.designs("fsm", "mac", "multiplier", "fifo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([d["top"] for d in result["designs"]], ["fsm", "mac", "fifo"])
        for d in result["designs"]:
            files = {"mac": ("mac", "multiplier")}.get(d["top"], (d["top"],))
            self.assertEqual(d["dynamic_power_w"], self.designs(*files)[1]["dynamic_power_w"])
        r, result = self.designs("fsm", "fifo", args=("--top", "fsm"))
        self.assertIn("Not in this estimate: fifo", result["warnings"][0])
        r, _ = self.designs("fsm", "counter", args=("--testbench", os.path.join(ROOT, "designs", "counter_tb.v")))
        self.assertIn("Choose one with --top", r.stderr)

    def test_one_bad_design_does_not_hide_the_others(self):
        r, result = self.designs("mac", "fsm")          # multiplier.v is missing
        self.assertEqual(r.returncode, 3)
        self.assertEqual([d["top"] for d in result["designs"]], ["fsm"])
        self.assertIn("multiplier", result["failed"]["mac"])

    def test_instance_arrays_and_testbench_files(self):
        r, result = self.estimate("module t(input [1:0] a, output [1:0] y); inv u[1:0](a, y); endmodule\n"
                                  "module inv(input a, output y); assign y = ~a; endmodule", None)
        self.assertEqual((result["top"], result["generic_cells"]), ("t", {"$not": 2}))
        r, _ = self.designs("counter", "counter_tb")
        self.assertIn("If this is a testbench", r.stderr)

    def test_lookup_table_styles_cost_the_same(self):
        values = [(i * 37 + 11) ^ (i * i) & 255 for i in range(16)]
        case = " ".join(f"{i}: y = {v % 256};" for i, v in enumerate(values))
        packed = sum((v % 256) << (8 * i) for i, v in enumerate(values))
        results = []
        for body in (f"output reg [7:0] y); always @* case (a) {case} endcase endmodule",
                     f"output [7:0] y); localparam [127:0] T = 128'h{packed:x}; assign y = T[{{a, 3'b0}} +: 8]; endmodule"):
            r, result = self.estimate("module t(input [3:0] a, " + body, "t")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            results.append(result["dynamic_power_w"])
        self.assertGreater(results[0], 0)
        self.assertAlmostEqual(results[0] / results[1], 1)

        with tempfile.TemporaryDirectory() as d:        # the table also works in a simulation
            path = os.path.join(d, "tb.v")
            with open(path, "w") as f:
                f.write("module tb; reg [3:0] a = 0; wire [7:0] y; t u(a, y); initial begin "
                        "repeat (100) #10 a = a + 1; $finish; end endmodule")
            r, result = self.estimate(f"module t(input [3:0] a, output reg [7:0] y); always @* case (a) {case} "
                                      "endcase endmodule", "t", "--testbench", path, "--cycle", "10")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertGreater(result["dynamic_power_w"], 0)

    def test_include_folder_and_macro(self):
        with tempfile.TemporaryDirectory(prefix="with space ") as d:
            with open(os.path.join(d, "width.vh"), "w") as f:
                f.write("`define WIDTH 5\n")
            r, result = self.estimate('`include "width.vh"\nmodule t(input [`WIDTH-1:0] a, output [`WIDTH-1:0] y);'
                                      "`ifdef INVERT assign y = ~a; `endif endmodule", "t", "-I", d, "-D", "INVERT")
        self.assertEqual((r.returncode, result["generic_cells"]), (0, {"$not": 1}), r.stderr)

    def test_unsupported_cell_sets_exit_status(self):
        r, result = self.estimate("module t(input [7:0] a, b, output [7:0] y); assign y = a / b; endmodule", "t")
        self.assertEqual(r.returncode, 3)
        self.assertFalse(result["complete"])
        self.assertIn("$div", r.stdout)

    TOGGLE = ("module t(input clk, input d, output reg q); always @(posedge clk) q <= d; endmodule",
              "module tb; reg clk = 0, d = 0; wire q; t u(clk, d, q); initial begin $dumpfile(\"mine.vcd\");"
              " $dumpvars(0, tb); repeat (100) begin #5 clk = 1; #5 clk = 0; %s end $finish; end endmodule")

    def simulate(self, change, *args):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tb.v")
            with open(path, "w") as f:
                f.write(self.TOGGLE[1] % change)
            return self.estimate(self.TOGGLE[0], "t", "--testbench", path, *args)

    def test_testbench_activity(self):
        for change, expected in (("d = ~d;", 1), ("", 0), ("if ($time % 40 == 0) d = ~d;", 0.25)):
            r, result = self.simulate(change)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertAlmostEqual(result["inputs"]["activity"], expected, delta=0.011)
            self.assertEqual(result["inputs"]["simulated_cycles"], 100)
        self.assertFalse(os.path.exists("mine.vcd"))

    def test_unknown_signals_are_reported(self):
        self.assertEqual(self.simulate("d = ~d;")[1]["warnings"], [])
        r, result = self.simulate("d = 1'bx;")
        self.assertIn("still unknown", " ".join(result["warnings"]))

    def test_testbench_matches_given_activity(self):
        r, measured = self.simulate("if ($time % 20 == 0) d = ~d;")
        _, given = self.estimate(self.TOGGLE[0], "t", "--activity", str(measured["inputs"]["activity"]))
        self.assertAlmostEqual(measured["dynamic_power_w"] / given["dynamic_power_w"], 1, places=3)

    def test_testbench_errors(self):
        alu, tb = (os.path.join(ROOT, "designs", f) for f in ("alu.v", "counter_tb.v"))
        counter = os.path.join(ROOT, "designs", "counter.v")
        r = self.run_tool("--top", "alu", "--freq", "1", "--testbench", tb, alu)
        self.assertEqual(r.returncode, 1)
        r = self.run_tool("--top", "counter", "--freq", "1", "--testbench", tb, "--activity", "0.1", counter)
        self.assertIn("not both", r.stderr)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tb.v")
            with open(path, "w") as f:
                f.write("module tb; reg [7:0] a = 0; wire [7:0] y; alu u(a, a, 3'd0, y, ); "
                        "initial begin repeat (50) #10 a = a + 1; $finish; end endmodule")
            r = self.run_tool("--top", "alu", "--freq", "1", "--testbench", path, alu)
            self.assertIn("--cycle", r.stderr)
            r = self.run_tool("--top", "alu", "--freq", "1", "--testbench", path, "--cycle", "10", alu)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_errors_are_readable(self):
        good = os.path.join(ROOT, "designs", "counter.v")
        for args in (["--freq", "100"], ["--top", "counter", good],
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
