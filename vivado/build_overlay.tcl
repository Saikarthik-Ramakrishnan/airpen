# build_overlay.tcl -- builds the whole AirPen overlay with no clicking.
#
# Run AFTER hls/run_hls.tcl has finished (it creates the IP this script uses).
# In the "Vivado 2025.x Tcl Shell" (Start menu):
#     cd C:/airpen/vivado          (forward slashes)
#     source build_overlay.tcl
# Takes ~15-30 minutes. When it's done, the files to copy to the board are:
#     vivado/out/airpen.bit
#     vivado/out/airpen.hwh
#
# WHAT IT BUILDS (the "block design")
#   ZYNQ processor (the ARM) --control--> AirPen SNN core   (start/stop + buffer addresses)
#                            --control--> AXI IIC           (talks to the MPU6050)
#   AirPen SNN core --HP0 port--> DDR memory                (reads samples/weights, writes results)
#   AXI IIC --SCL/SDA--> Arduino header pins P15/P16 --> sensor
#
# If something fails: copy the LAST ~30 lines of the Tcl console and send them.

set here    [file normalize [file dirname [info script]]]
set ip_repo [file normalize "$here/../hls/airpen_hls/sol1/impl/ip"]
set outdir  "$here/out"

if {![file exists $ip_repo]} {
    puts "ERROR: $ip_repo not found. Run hls/run_hls.tcl first."
    return
}
if {[string first " " $here] >= 0} {
    puts "ERROR: the folder path '$here' contains a space. Move airpen to e.g. C:/airpen"
    return
}

proc latest_ip {name} {
    set defs [lsort [get_ipdefs -filter "NAME == $name"]]
    if {[llength $defs] == 0} { error "IP '$name' not found in the IP catalog" }
    return [lindex $defs end]
}

# Find a file by name anywhere under a folder (Vivado versions put files in different places).
proc find_file {dir name} {
    foreach f [glob -nocomplain -directory $dir -types f $name] { return $f }
    foreach d [glob -nocomplain -directory $dir -types d *] {
        set hit [find_file $d $name]
        if {$hit ne ""} { return $hit }
    }
    return ""
}

# ---------- 1. project ----------
create_project airpen "$here/build" -part xc7z020clg400-1 -force
set bp [lindex [lsort [get_board_parts -quiet *pynq-z2*]] end]
if {$bp ne ""} {
    set_property board_part $bp [current_project]
    puts "INFO: using board files $bp"
} else {
    # Fine for PYNQ overlays: Linux on the board already set up the ARM side.
    puts "INFO: PYNQ-Z2 board files not installed, using the bare chip part"
}
set_property ip_repo_paths [list $ip_repo] [current_project]
update_ip_catalog

# ---------- 2. block design ----------
create_bd_design airpen

set ps [create_bd_cell -type ip -vlnv [latest_ip processing_system7] ps7]
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 \
    -config [list make_external "FIXED_IO, DDR" apply_board_preset [expr {$bp ne "" ? 1 : 0}] \
                  Master "Disable" Slave "Disable"] $ps
set_property -dict [list \
    CONFIG.PCW_USE_M_AXI_GP0 {1} \
    CONFIG.PCW_USE_S_AXI_HP0 {1} \
    CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {50}] $ps   ;# 50 MHz: 100 MHz missed timing by 5 ns (2025.2 build)

create_bd_cell -type ip -vlnv [latest_ip airpen_snn] airpen_snn_0
create_bd_cell -type ip -vlnv [latest_ip axi_iic] axi_iic_0

# ARM -> control registers of both blocks
foreach slave {airpen_snn_0/s_axi_control axi_iic_0/S_AXI} {
    apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list \
        Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} \
        Master {/ps7/M_AXI_GP0} Slave "/$slave" \
        ddr_seg {Auto} intc_ip {Auto} master_apm {0}] [get_bd_intf_pins $slave]
}
# SNN core -> DDR memory through the high-performance port
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list \
    Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} \
    Master {/airpen_snn_0/m_axi_gmem} Slave {/ps7/S_AXI_HP0} \
    ddr_seg {Auto} intc_ip {Auto} master_apm {0}] [get_bd_intf_pins ps7/S_AXI_HP0]

# I2C pins out of the chip
make_bd_intf_pins_external [get_bd_intf_pins axi_iic_0/IIC]
set_property name arduino_iic [get_bd_intf_ports -filter {NAME =~ "IIC*"}]

assign_bd_address
validate_bd_design
save_bd_design

# ---------- 3. wrapper + pins ----------
set bd_file [get_files airpen.bd]
set wrapper [make_wrapper -files $bd_file -top]
if {$wrapper eq "" || ![file exists $wrapper]} {
    set wrapper [find_file "$here/build" airpen_wrapper.v]
}
if {$wrapper eq ""} { error "could not find airpen_wrapper.v" }
add_files -norecurse $wrapper
set_property top airpen_wrapper [current_fileset]
add_files -fileset constrs_1 -norecurse "$here/airpen.xdc"
update_compile_order -fileset sources_1

# ---------- 4. synthesis -> implementation -> bitstream ----------
launch_runs impl_1 -to_step write_bitstream -jobs 4
if {[llength [info commands wait_on_runs]]} { wait_on_runs impl_1 } else { wait_on_run impl_1 }
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {
    puts "ERROR: bitstream build failed. Open build/airpen.runs/impl_1/runme.log"
    return
}

# ---------- 5. copy the two files PYNQ needs (same name, different extension) ----------
file mkdir $outdir
set bit [find_file "$here/build/airpen.runs/impl_1" *.bit]
set hwh [find_file "$here/build" airpen.hwh]
if {$bit eq "" || $hwh eq ""} { error "bitstream or .hwh not found (bit='$bit' hwh='$hwh')" }
file copy -force $bit "$outdir/airpen.bit"
file copy -force $hwh "$outdir/airpen.hwh"

# Resource + power + timing numbers for the report
open_run impl_1
report_utilization -file "$outdir/utilization.txt"
report_power -file "$outdir/power.txt"
report_timing_summary -file "$outdir/timing.txt"
# Timing check: WNS < 0 means some signal can't finish within one clock tick.
set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
if {$wns < 0} {
    puts "WARNING: TIMING FAILED (worst slack $wns ns). The bitstream may give wrong answers. Send send_to_claude.zip."
} else {
    puts "TIMING OK (worst slack $wns ns)"
}
puts "DONE: copy out/airpen.bit and out/airpen.hwh to the board"
