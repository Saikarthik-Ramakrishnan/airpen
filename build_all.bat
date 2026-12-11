@echo off
REM ======================================================================
REM  build_all.bat -- the whole AirPen FPGA build with one double-click.
REM    Step 1: Vitis HLS turns hls\airpen_snn.cpp into a hardware block
REM    Step 2: Vivado builds the chip design -> vivado\out\airpen.bit/.hwh
REM    Step 3: packs everything Claude needs into send_to_claude.zip
REM  Run it from C:\airpen (double-click it, or type build_all in cmd).
REM ======================================================================
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%CD%"
if not "%ROOT: =%"=="%ROOT%" (
  echo ERROR: the folder "%ROOT%" has a space in its path. Move airpen to C:\airpen and run again.
  goto :fail
)
if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"

echo.
echo === Finding the AMD tools ===
set "VITIS_SET="
set "VIVADO_SET="
for %%D in (C D E) do (
  for %%B in (AMDDesignTools Xilinx AMD) do (
    if exist "%%D:\%%B" (
      for /f "delims=" %%F in ('dir /s /b "%%D:\%%B\settings64.bat" 2^>nul') do (
        echo %%F | findstr /i "\\Vitis\\" >nul && set "VITIS_SET=%%F"
        echo %%F | findstr /i "\\Vivado\\" >nul && set "VIVADO_SET=%%F"
      )
    )
  )
)
if defined VITIS_SET (echo Vitis : !VITIS_SET!) else (echo Vitis : not found)
if defined VIVADO_SET (echo Vivado: !VIVADO_SET!) else (echo Vivado: not found)
if defined VITIS_SET call "!VITIS_SET!" >nul 2>&1
if defined VIVADO_SET call "!VIVADO_SET!" >nul 2>&1

echo.
echo === Step 1 of 2: HLS (C++ to hardware), about 5-10 minutes ===
echo     (quiet while it works; full log in logs\hls.log)
cd /d "%ROOT%\hls"
where vitis-run >nul 2>&1
if !errorlevel!==0 (
  call vitis-run --mode hls --tcl run_hls.tcl > "%ROOT%\logs\hls.log" 2>&1
) else (
  where vitis_hls >nul 2>&1
  if !errorlevel!==0 (
    call vitis_hls -f run_hls.tcl > "%ROOT%\logs\hls.log" 2>&1
  ) else (
    echo ERROR: could not find vitis-run or vitis_hls. Is Vitis installed on this laptop?
    goto :pack
  )
)
cd /d "%ROOT%"
findstr /c:"PASS" "%ROOT%\logs\hls.log" >nul && echo     C++ test: PASS
if not exist "%ROOT%\hls\airpen_hls\sol1\impl\ip" (
  echo ERROR: HLS did not produce the IP block. Last lines of logs\hls.log:
  powershell -NoProfile -Command "Get-Content '%ROOT%\logs\hls.log' -Tail 30"
  goto :pack
)
echo     HLS done: hardware block created.

echo.
echo === Step 2 of 2: Vivado (build the chip), about 25-35 minutes ===
echo     (long quiet pauses are normal; full log in logs\vivado.log)
where vivado >nul 2>&1
if not !errorlevel!==0 (
  echo ERROR: could not find vivado. Is Vivado installed on this laptop?
  goto :pack
)
cd /d "%ROOT%\vivado"
call vivado -mode batch -nojournal -source build_overlay.tcl -log "%ROOT%\logs\vivado.log" > "%ROOT%\logs\vivado_console.log" 2>&1
cd /d "%ROOT%"
if not exist "%ROOT%\vivado\out\airpen.bit" (
  echo ERROR: no bitstream. Last lines of the Vivado log:
  powershell -NoProfile -Command "Get-Content '%ROOT%\logs\vivado_console.log' -Tail 30"
  goto :pack
)
echo     Vivado done: vivado\out\airpen.bit and airpen.hwh are ready.
set "OK=1"

:pack
echo.
echo === Packing results for Claude ===
cd /d "%ROOT%"
if exist send_to_claude rmdir /s /q send_to_claude
mkdir send_to_claude
copy /y logs\*.log send_to_claude\ >nul 2>&1
for %%F in (utilization.txt power.txt timing.txt airpen.hwh) do if exist "vivado\out\%%F" copy /y "vivado\out\%%F" send_to_claude\ >nul
for /f "delims=" %%F in ('dir /s /b "hls\airpen_hls\sol1\syn\report\*.rpt" 2^>nul') do copy /y "%%F" send_to_claude\ >nul
if exist "vivado\build\airpen.runs\impl_1\runme.log" copy /y "vivado\build\airpen.runs\impl_1\runme.log" send_to_claude\impl_runme.log >nul
if exist send_to_claude.zip del /q send_to_claude.zip
powershell -NoProfile -Command "Compress-Archive -Path 'send_to_claude\*' -DestinationPath 'send_to_claude.zip' -Force"
echo.
if defined OK (
  echo ==================  ALL DONE  ==================
  echo  For the board : %ROOT%\vivado\out\airpen.bit  and  airpen.hwh
  echo  For Claude    : %ROOT%\send_to_claude.zip
) else (
  echo ===============  STOPPED WITH AN ERROR  ===============
  echo  Send %ROOT%\send_to_claude.zip to Claude.
)
goto :end

:fail
echo Stopped.
:end
echo.
pause
