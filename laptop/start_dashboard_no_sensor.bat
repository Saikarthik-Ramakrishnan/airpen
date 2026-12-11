@echo off
REM Same as start_dashboard.bat, but with a simulated pen (real FPGA).
cd /d "%~dp0"
py -3 -c "import serial" 2>nul || py -3 -m pip install pyserial
py -3 serial_bridge.py --no-sensor %*
echo.
pause
