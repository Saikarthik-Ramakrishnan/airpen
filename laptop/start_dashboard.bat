@echo off
REM Double-click to start the AirPen dashboard over the micro-USB cable.
REM Board ON, micro-USB in PROG UART, PuTTY CLOSED.
cd /d "%~dp0"
py -3 -c "import serial" 2>nul || py -3 -m pip install pyserial
py -3 serial_bridge.py %*
echo.
pause
