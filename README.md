# AirPen

Recognising digits written in the air with a spiking neural network (SNN) on the PYNQ-Z2 FPGA board.

ECE2002 group project, Shiv Nadar University.

## How it works

1. An MPU6050 motion sensor on a pen records the hand movement 50 times a second.
2. The movement is turned into spikes, and only changes in motion create a spike.
3. A small spiking neural network (12 inputs, 128 hidden neurons, 10 outputs) runs on the FPGA and picks the digit.
4. A dashboard in the laptop browser shows the result live.

## Results

- 76% accuracy on digits the network had not seen (4-fold cross-validation, 155 recordings).
- The FPGA output matches the Python reference model exactly, spike for spike.
- One recognition takes 0.36 ms on the FPGA, against about 300 ms in Python on the board's ARM processor.
- About 92% of the additions are skipped, because most time steps have no spikes.

## Folders

| Folder | Contents |
|---|---|
| `hls/` | FPGA core in C++ (converted to Verilog by Vitis HLS) |
| `vivado/` | Script that builds the bitstream |
| `sw/` | Training, quantization and tests (Python) |
| `pynq/`, `board/` | Code that runs on the PYNQ-Z2 board |
| `laptop/` | USB serial bridge and dashboard |

## Running the demo

Copy `board/` to the PYNQ-Z2 and connect the board to the laptop over USB. Then, in the `laptop/` folder:

```
python serial_bridge.py --mode base      # live, with the sensor
python serial_bridge.py --no-sensor      # replay saved digits through the FPGA (press R)
```

Open http://localhost:8000 to see the dashboard.

## Tools

Vitis HLS and Vivado 2025.2, PYNQ, Python, snnTorch.
