#!/bin/bash
# run.sh -- run an AirPen script with PYNQ's Python, as root.
#
#   bash run.sh check_board.py
#   bash run.sh dashboard_server.py --mode airpen
#
# Why: PYNQ v3 keeps its Python packages in a separate environment (a "venv"),
# so plain "sudo python3 script.py" can't find pynq. This switches into it
# first (and works on older PYNQ images too). If it asks for a password: xilinx
if [ "$(id -u)" -ne 0 ]; then
    exec sudo -E bash "$0" "$@"
fi
[ -f /etc/profile.d/pynq_venv.sh ] && source /etc/profile.d/pynq_venv.sh
[ -f /etc/profile.d/xrt_setup.sh ] && source /etc/profile.d/xrt_setup.sh
cd "$(dirname "$(readlink -f "$0")")"
exec python3 "$@"
