# run_hls.tcl -- build the AirPen core with Vitis HLS (no clicking needed).
#
# From the hls/ folder, in a terminal where Vivado/Vitis is set up:
#     Vivado/Vitis 2024.2 or newer (our lab has 2025):
#         vitis-run --mode hls --tcl run_hls.tcl
#     Older versions (2020.2 - 2024.1):
#         vitis_hls -f run_hls.tcl
#
# Steps it runs:
#   csim   - runs tb_airpen_snn.cpp: must print PASS (same check as on the laptop)
#   csynth - turns the C++ into hardware; read the report for latency and resources
#   cosim  - simulates the generated hardware with the same testbench (slow, optional)
#   export - packages an IP block that Vivado can drop into a block design
#
# The board's PYNQ image was built with an older Vivado (v3.1 -> 2024.1). Bitstreams from
# newer Vivado usually still load; test this early with a tiny design.

open_project -reset airpen_hls
set_top airpen_snn
add_files airpen_snn.cpp
add_files -tb tb_airpen_snn.cpp
add_files -tb weights_packed.txt
add_files -tb tv_input.txt
add_files -tb tv_expected.txt

open_solution -reset sol1 -flow_target vivado
set_part xc7z020clg400-1          ;# the PYNQ-Z2's chip
create_clock -period 10 -name default   ;# HLS plans for 100 MHz; the board runs it at 50 MHz for safety margin

csim_design
csynth_design
# cosim_design                      ;# uncomment once csynth looks good
export_design -format ip_catalog -display_name "AirPen SNN"
exit
