# Drives the real window without showing it. Run by tests/test_gui.py.
set root [file dirname [file dirname [file normalize [info script]]]]
set argv {}
source [file join $root rtlpower-gui]
wm withdraw .
set failures 0

proc check {name actual expected} {
    if {$actual ne $expected} {
        puts "FAIL $name: got '$actual', expected '$expected'"
        incr ::failures
    }
}
proc run {} {
    gui::start
    while {$gui::run ne ""} { vwait gui::run }
    update
}
proc label {name} { return [.out.tabs.summary.$name cget -text] }
proc write {name text} {
    set path [file join $::folder $name]
    set f [open $path w]
    puts $f $text
    close $f
    return $path
}
proc use {args} {
    set gui::files {}
    gui::addFiles $args
}
set folder [exec mktemp -d]

# Helpers
check json [gui::json {{"a": [1, "x y"], "b": {"c": null, "d": []}}}] {a {1 {x y}} b {c null d {}}}
check watts [list [gui::watts 4.11e-4] [gui::watts 1.59e-9] [gui::watts 2.5]] [list "411 \u00b5W" "1.59 nW" "2.50 W"]
set pair [write pair.v "module leaf(input a, output y); assign y = ~a; endmodule\n// module fake (\nmodule parent(input a, output y); leaf #(.X(1)) u0 (a, y); endmodule"]
check modules [gui::modules $pair] {parent leaf}
check "separate modules" [gui::modules [list [file join $root designs fifo.v]]] {fifo {}}

# Nothing entered yet
run
check "no files" [label warn] "Add at least one Verilog file."

# The window shows what the command line reports
use [file join $root designs fifo.v]
check "top module" $gui::in(top) fifo
run
set report [exec [file join $root rtlpower] --top fifo --freq 100 --activity 0.5 [file join $root designs fifo.v]]
regexp {Estimated dynamic power\s+(\S+) uW} $report - expected
check "same as command line" [label total] "$expected \u00b5W"
check bars [llength [.out.tabs.summary.chart find withtag bar]] [dict size [dict get $gui::result breakdown_w]]
check "save enabled" [.in.buildButtons.save instate disabled] 0

# Saving
foreach type {txt json} {
    gui::save [file join $folder saved.$type]
    check "saved $type" [expr {[file size [file join $folder saved.$type]] > 500}] 1
}

# Errors clear the old result and are readable
set gui::in(freq) fast
run
check "bad frequency" [label warn] "error: Frequency must be a number, not 'fast'"
check "old result cleared" [label total] "\u2013"
check "save disabled" [.in.buildButtons.save instate disabled] 1
set gui::in(freq) 100

# Cells with no energy data
use [write div.v {module div(input [7:0] a, b, output [7:0] y); assign y = a / b; endmodule}]
run
check incomplete [label warntitle] "Incomplete result"
check "names the cell" [string match {*$div*} [label warn]] 1

# Separate designs in one run
use [file join $root designs fsm.v]
gui::addFiles [list [file join $root designs fifo.v] [write needs.v {module needs(input a, output y); absent u(a, y); endmodule}]]
check "suggests all designs" $gui::in(top) $gui::every
run
set table .out.tabs.summary.table.list
check "one row each" [$table children {}] {fsm fifo needs}
check "first is shown" [label name] "Dynamic power of fsm"
$table selection set fifo
update
check "second is shown" [list [label name] [label total]] [list "Dynamic power of fifo" "$expected \u00b5W"]
$table selection set needs
update
check "reason for no result" [list [label total] [string match "*absent*" [label warn]]] [list \u2013 1]
gui::save [file join $folder all.txt]
set f [open [file join $folder all.txt]]
check "saves every design" [regexp {fsm.*fifo.*needs.*estimate: fsm.*estimate: fifo} [read $f]] 1
close $f
set gui::in(top) fsm
run
check "leaves one out clearly" [string match "Not in this estimate: fifo, needs*" [label warn]] 1
check "no table for one design" [winfo manager .out.tabs.summary.table] ""

# A design made of other modules
use [file join $root designs mac.v] [file join $root designs multiplier.v]
check "top of a hierarchy" $gui::in(top) mac

# Testbench
use [file join $root designs counter.v]
set gui::in(mode) testbench
run
check "no testbench" [string match "Choose a testbench*" [label warn]] 1
set gui::in(testbench) [file join $root designs counter_tb.v]
run
check measured [string match "*(measured)" [label note]] 1

# Stop ends a testbench that never finishes, and leaves nothing running
set gui::in(testbench) [write forever.v {module tb; reg clk = 0; wire [7:0] c; counter u(clk, 1'b0, 1'b1, c); always #5 clk = ~clk; endmodule}]
after 2500 gui::stop
run
check stopped [label note] "Stopped."
after 300
check "simulator ended" [catch {exec pgrep -f $gui::work/simulation}] 1
check "ready again" [.in.buildButtons.run cget -text] Run

file delete -force $folder $gui::work
puts [expr {$failures ? "$failures failed" : "all passed"}]
exit [expr {$failures > 0}]
