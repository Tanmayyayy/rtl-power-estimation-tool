"""Translate generic Yosys cells into blocks that the energy table can price.

A cell becomes zero or more blocks. Constant inputs matter: a gate with one
constant input is only a wire or an inverter, so it is priced as such.
"""
import math
from dataclasses import dataclass

from .netlist import is_constant

ARITHMETIC, MULTIPLY, COMPARE = "Arithmetic", "Multiplication", "Comparison"
SELECT, LOGIC, SHIFT = "Selection", "Logic", "Shift"
REGISTER = "Registers"


@dataclass
class Block:
    category: str
    operator: str      # row in the energy table
    size: float        # operand width, or the number of choices for a selector
    copies: float = 1


@dataclass
class Unsupported:
    reason: str


# Cells that describe checks or names, not hardware.
IGNORED = {"$assert", "$assume", "$cover", "$live", "$fair", "$check", "$print", "$scopeinfo",
           "$specify2", "$specify3", "$specrule", "$initstate"}


def live(bits):
    """The number of bits that are real signals."""
    return sum(not is_constant(b) for b in bits)


def _block(category, operator, size, copies=1):
    return [Block(category, operator, size, copies)] if size > 0 and copies > 0 else []


def _operand_width(cell, port):
    """Width of the changing part of an operand, ignoring constant upper bits."""
    bits = cell.pins[port]
    return max((i + 1 for i, b in enumerate(bits) if not is_constant(b)), default=0)


def _value(bits):
    """The value of a fully constant operand (x and z count as 0)."""
    return sum(1 << i for i, b in enumerate(bits) if b == "1")


def _signed_digits(value):
    """How many signed powers of two add up to `value`; for example 7 = 8 - 1 needs 2."""
    n = 0
    while value:
        if value & 1:
            n += 1
            value += 1 if value & 3 == 3 else -1
        value >>= 1
    return n


def _add(cell):
    a, b = _operand_width(cell, "A"), _operand_width(cell, "B")
    y = len(cell.pins["Y"])
    if a and b:
        return _block(ARITHMETIC, "add" if cell.type == "$add" else "sub", min(max(a, b), y))
    if not a and not b:
        return []
    if not a:   # constant - b
        return _block(ARITHMETIC, "neg" if _value(cell.pins["A"]) == 0 else "add_const", min(b, y))
    k, width = _value(cell.pins["B"]), len(cell.pins["B"])
    if k == 0:
        return []
    one = k == 1 or k == (1 << width) - 1      # +1 or -1
    return _block(ARITHMETIC, "inc" if one else "add_const", min(a, y))


def _compare(cell):
    a, b = _operand_width(cell, "A"), _operand_width(cell, "B")
    if not a and not b:
        return []
    if a and b:
        signed = cell.params.get("A_SIGNED") and cell.params.get("B_SIGNED")
        return _block(COMPARE, "lt_signed" if signed else "lt", max(a, b))
    return _block(COMPARE, "lt_const", max(a, b))


def _equal(cell):
    a, b = _operand_width(cell, "A"), _operand_width(cell, "B")
    if a and b:
        return _block(COMPARE, "eq", max(a, b))
    return _block(COMPARE, "eq_const", max(a, b))


def _bitwise(cell):
    a, b = cell.pins["A"], cell.pins["B"]
    gates = inverters = 0
    for x, y in zip(a, b):
        if not is_constant(x) and not is_constant(y):
            gates += x != y
        elif cell.type in ("$xor", "$xnor") and (is_constant(x) != is_constant(y)):
            constant = x if is_constant(x) else y
            inverters += (constant == "1") == (cell.type == "$xor")
    op = {"$and": "and", "$or": "or"}.get(cell.type, "xor")
    return _block(LOGIC, op, gates) + _block(LOGIC, "not", inverters)


def _reduce(cell):
    op = {"$reduce_and": "reduce_and", "$reduce_xor": "reduce_xor",
          "$reduce_xnor": "reduce_xor"}.get(cell.type, "reduce_or")
    n = live(cell.pins["A"])
    if n == 1:
        return _block(LOGIC, "not", 1) if cell.type in ("$logic_not", "$reduce_xnor") else []
    return _block(LOGIC, op, n)


def _logic(cell):
    a, b = live(cell.pins["A"]), live(cell.pins["B"])
    out = [x for n in (a, b) if n > 1 for x in _block(LOGIC, "reduce_or", n)]
    if a and b:
        out += _block(LOGIC, "and" if cell.type == "$logic_and" else "or", 1)
    return out


def _mux(cell):
    full = half = 0
    for a, b in zip(cell.pins["A"], cell.pins["B"]):
        changing = (not is_constant(a)) + (not is_constant(b))
        full += changing == 2 and a != b
        half += changing == 1       # one constant input leaves a single AND or OR gate
    return _block(SELECT, "mux", full) + _block(SELECT, "and", half)


def _pmux(cell):
    width = len(cell.pins["Y"])
    data = cell.pins["B"] + [b for b in cell.pins["A"] if not is_constant(b)]
    # A constant 1 still needs its select signal; a constant 0 needs nothing.
    choices = (live(data) + sum(b == "1" for b in data)) / width
    return _block(SELECT, "pmux", choices, width)


def _multiply(cell):
    a, b = _operand_width(cell, "A"), _operand_width(cell, "B")
    if a and b:
        # A multiplier adds up a x b one-bit products. Those above the output are not built.
        y = len(cell.pins["Y"])
        products = sum(max(0, min(b, y - i)) for i in range(a))
        return _block(MULTIPLY, "mul", math.sqrt(products))
    if not a and not b:
        return []
    # A constant multiplier is a few additions of shifted copies.
    constant = cell.pins["B"] if a else cell.pins["A"]
    adders = _signed_digits(_value(constant)) - 1
    return _block(MULTIPLY, "add", a or b, max(adders, 0))


def _shift(cell):
    amount = live(cell.pins["B"])
    if not amount:
        return []           # shifting by a constant is only wiring
    if cell.type == "$shiftx":
        width = len(cell.pins["Y"])
        if not live(cell.pins["A"]):        # fixed contents
            return _lookup(amount, len(cell.pins["A"]) // width, width, _value(cell.pins["A"]))
        return _block(SELECT, "bit_select", live(cell.pins["A"]) / width, width)
    a, y = live(cell.pins["A"]), len(cell.pins["Y"])
    if a <= 1:      # such as 1 << n, which switches on one output
        return _block(SELECT, "decode", min(y, 2 ** amount)) if a or _value(cell.pins["A"]) else []
    if cell.type == "$shift":
        return Unsupported("shift in both directions")
    op = {"$shl": "shl", "$sshl": "shl", "$shr": "shr"}.get(cell.type, "sshr")
    if op == "sshr" and not cell.params.get("A_SIGNED"):
        op = "shr"
    # The table is measured with the same width in and out, and log2(width) stages that
    # shift by 1, 2, 4 and so on. Count the bits that each stage really has to select.
    wide = y if op == "shl" else a
    selected = 0
    for k in range(min(amount, math.ceil(math.log2(max(wide, 2))))):
        if op == "shl":     # a narrow input spreads out from stage to stage
            selected += min(y, a + 2 ** k - 1)
        else:               # a narrow output needs fewer bits from the later stages
            selected += min(a, math.ceil(a / 2 ** (k + 1)) * min(y, 2 ** (k + 1)))
    return _block(SHIFT, op, wide, selected / (wide * math.ceil(math.log2(max(wide, 2)))))


def _lookup(address_bits, entries, width, contents):
    """A table with fixed contents; size = number of entries that can be reached."""
    return _block(SELECT, "lookup", min(2 ** address_bits, entries), width) if contents else []


def _memory(cell):
    """rtlpower keeps only memories that are never written. The others become registers."""
    p = cell.params
    if p["WR_PORTS"] or _value(cell.pins["RD_CLK"]) or p["RD_CLK_ENABLE"]:
        return Unsupported("memory with a write port or a clocked read")
    n = len(cell.pins["RD_ADDR"]) // p["RD_PORTS"]
    out = []
    for i in range(p["RD_PORTS"]):
        address = live(cell.pins["RD_ADDR"][i * n:(i + 1) * n])
        if address:
            out += _lookup(address, p["SIZE"], p["WIDTH"], p["INIT"])
    return out


def _register(cell):
    return _block(REGISTER, cell.type[1:], len(cell.pins["Q"]))


HANDLERS = {
    "$add": _add, "$sub": _add,
    "$neg": lambda c: _block(ARITHMETIC, "neg", min(live(c.pins["A"]), len(c.pins["Y"]))),
    "$mul": _multiply,
    "$lt": _compare, "$le": _compare, "$gt": _compare, "$ge": _compare,
    "$eq": _equal, "$ne": _equal, "$eqx": _equal, "$nex": _equal,
    "$and": _bitwise, "$or": _bitwise, "$xor": _bitwise, "$xnor": _bitwise,
    "$not": lambda c: _block(LOGIC, "not", live(c.pins["A"])),
    "$pos": lambda c: [],
    "$reduce_and": _reduce, "$reduce_or": _reduce, "$reduce_bool": _reduce,
    "$reduce_xor": _reduce, "$reduce_xnor": _reduce, "$logic_not": _reduce,
    "$logic_and": _logic, "$logic_or": _logic,
    "$mux": _mux, "$pmux": _pmux,
    "$shl": _shift, "$shr": _shift, "$sshl": _shift, "$sshr": _shift, "$shift": _shift, "$shiftx": _shift,
    "$mem_v2": _memory,
    "$dff": _register, "$adff": _register,
}


def classify(cell):
    """Return the list of blocks for `cell`, or Unsupported."""
    if cell.type in IGNORED:
        return []
    handler = HANDLERS.get(cell.type)
    if handler:
        return handler(cell)
    if not cell.type.startswith("$"):
        return Unsupported("instance of a module with no Verilog source")
    return Unsupported("no measured energy for this cell type")
