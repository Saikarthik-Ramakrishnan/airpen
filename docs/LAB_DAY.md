# AirPen lab day: exactly what to do

You type, Claude debugs. Whenever anything says **FAIL** or **Error**, copy the last
~30 lines, paste them to Claude, and wait for the fix.

The Vivado build takes about 30 minutes, so **start it first** and do the board and
sensor steps while it runs.

---

## 0. Before you start (on the lab laptop)

1. Unzip `airpen.zip` to **`C:\airpen`**. Keep the path short with **no spaces**, because Vivado breaks on spaces.
2. In the Start menu, check that both **Vivado** and **Vitis** are there (same version, e.g. 2025.1).
3. You need the **PYNQ SD card** in the board (see the SD card notes Claude gave you).

## 1. Start the hardware build (≈ 35 min, runs by itself)

**Step 1a: turn the C++ core into hardware (HLS, ≈ 5 min)**
1. Open **Command Prompt**.
2. Run Vitis's `settings64.bat`. It's in the Vitis install folder, e.g.
   `C:\AMDDesignTools\2025.1\Vitis\settings64.bat` or `C:\Xilinx\Vitis\2025.1\settings64.bat`.
   Type its full path and press Enter.
3. Then:
   ```
   cd C:\airpen\hls
   vitis-run --mode hls --tcl run_hls.tcl
   ```
4. ✅ **Good:** the output contains `PASS: core matches golden model bit-for-bit`, and the folder
   `C:\airpen\hls\airpen_hls\sol1\impl\ip` exists.

**Step 1b: build the overlay (Vivado, ≈ 30 min)**
1. Start menu → **Vivado 2025.x Tcl Shell**.
2. Type (forward slashes):
   ```
   cd C:/airpen/vivado
   source build_overlay.tcl
   ```
3. Leave it running and go to step 2.
4. ✅ **Good:** the last line says `DONE: copy out/airpen.bit and out/airpen.hwh to the board`.

## 2. Connect the board

1. **Board OFF.** Wire the sensor: MPU6050 **VCC → 3.3V**, **GND → GND**, **SCL → SCL**, **SDA → SDA**.
   Use the pins labelled SCL/SDA at the top-left of the Arduino header, next to AREF.
2. SD card in, boot jumper on **SD**, Ethernet cable from the board to the laptop, power on. Wait about 1 minute.
3. Give the laptop's Ethernet a fixed address: **Settings → Network & Internet → Ethernet →
   IP assignment → Edit → Manual → IPv4 on** →
   - IP address `192.168.2.1`, subnet mask `255.255.255.0`. Save.
4. In a browser, open **http://192.168.2.99:9090** (password `xilinx`). ✅ Jupyter opens.

## 3. Copy the AirPen files to the board (once)

**Easiest:** in Jupyter, click **Upload**, choose `C:\airpen\board.zip`, and confirm the upload.
Then **New → Terminal** and type:
```
cd /home/xilinx
unzip -o board.zip -d airpen
cd airpen
```
(Alternative: in File Explorer, open `\\192.168.2.99\xilinx` (user/password `xilinx`) and
drag the `C:\airpen\board` folder in, renamed to `airpen`.)

## 4. Check the sensor (≈ 1 min)

In the Jupyter terminal (inside `/home/xilinx/airpen`):
```
bash run.sh check_board.py --sensor
```
Follow the prompts: hold the pen **still** for 3 s, then **move** it for 3 s.
✅ **Good:** `sensor found: ...` and `SENSOR SELFTEST: PASS`.
❌ `MPU6050 not found`: switch off, check the 4 wires, and try again.

## 5. Record training data (while Vivado builds)

```
bash run.sh dashboard_server.py --mode base
```
In the browser, open **http://192.168.2.99:8000** and click the **Collect data** tab.
- Type your name, press **SPACE**, and write the big purple digit while the bar fills (2 s).
  It picks the next digit automatically. If a take goes wrong, click **Undo last**.
- Hold the pen the same way every time, and use one continuous stroke per digit.
- **Goal: at least 15 of each digit per person** (that's 150 takes, about 10 minutes).
  More people and more takes give better accuracy, especially for strangers.
- When done: **Download recordings** and send that zip to Claude. Claude runs the training and
  sends back a new **`airpen_weights.npz`**.

> If `--mode base` can't find the sensor but step 4 worked with the airpen overlay, wait for
> the bitstream (step 6) and record with `--mode airpen` instead. Collecting works the same.

## 6. Put the hardware on the board

1. When Vivado says DONE, copy **`C:\airpen\vivado\out\airpen.bit`** and **`airpen.hwh`** into the
   board's `airpen` folder (Jupyter **Upload**, then move them into `airpen`, or drag via `\\192.168.2.99\xilinx\airpen`).
2. Stop the dashboard (Ctrl+C), then run:
   ```
   bash run.sh check_board.py
   ```
   ✅ **Good:** steps 1–4 all say PASS. **Send the whole output to Claude.**
3. The numbers for the report:
   ```
   bash run.sh bench.py
   ```
   Send that output too, along with `C:\airpen\vivado\out\utilization.txt`, `power.txt` and `timing.txt`.

## 7. The demo

```
bash run.sh dashboard_server.py --mode airpen
```
Open **http://192.168.2.99:8000**. The badge says **FPGA**.
- **SPACE**: record and recognise one digit.
- **H**: hands-free. Just write, and it starts recording when the pen moves.
- **R**: replay a stored recording through the FPGA. Use this if the sensor acts up during the presentation.

## 8. When Claude sends new weights

Replace `airpen_weights.npz` (and `test_vectors.npz`) in the board's `airpen` folder, then
restart the dashboard. **No Vivado, no rebuild.**

---

## If something goes wrong

| You see | Do this |
|---|---|
| asked for a password | `xilinx` |
| `$'\r': command not found` | `sed -i 's/\r$//' run.sh`, then try again |
| Jupyter won't open | wait 1 more minute; check the cable and the laptop's IP (step 2.3); try `http://pynq:9090` |
| `ModuleNotFoundError: pynq` | you used `python3` directly; always start with `bash run.sh ...` |
| Vivado: `IP 'airpen_snn' not found` | step 1a didn't finish; run it again and send the output |
| `check_board` step 3 FAIL | send the full output to Claude |
| sensor numbers stuck / all zero | board off, re-seat the 4 wires, run step 4 again |
| page at :8000 doesn't load | is the dashboard command still running in the terminal? |
