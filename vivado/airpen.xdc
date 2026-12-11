# airpen.xdc -- pins for the MPU6050 on the PYNQ-Z2's Arduino-header SCL/SDA pins.
# Copied from the official PYNQ-Z2 base overlay constraints
# (Xilinx/PYNQ boards/Pynq-Z2/base/vivado/constraints/base.xdc).
set_property -dict {PACKAGE_PIN P15 IOSTANDARD LVCMOS33} [get_ports arduino_iic_scl_io]
set_property -dict {PACKAGE_PIN P16 IOSTANDARD LVCMOS33} [get_ports arduino_iic_sda_io]
set_property PULLUP true [get_ports arduino_iic_scl_io]
set_property PULLUP true [get_ports arduino_iic_sda_io]
