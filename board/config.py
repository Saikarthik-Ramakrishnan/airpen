"""
config.py -- every shared number for AirPen lives here.

The Python model, the 8-bit "golden" model and the FPGA code must all agree
on these values. The sizes (T, N_IN, N_HID, N_OUT, LEAK_SHIFT, FRAC_BITS) are
also written in hls/airpen_snn.h -- change both together, and that needs a new
Vivado build. The thresholds and weights travel in airpen_weights.npz, so
changing those never needs a rebuild.
"""

# ---------------- Sensor (MPU6050) ----------------
SAMPLE_RATE_HZ = 50          # we read the sensor 50 times per second
WINDOW_S = 2.0               # one character = a 2-second recording
T = int(SAMPLE_RATE_HZ * WINDOW_S)   # = 100 time steps per character
N_AXES = 6                   # ax, ay, az (acceleration), gx, gy, gz (rotation)

# MPU6050 ranges: accel +-4 g, gyro +-500 deg/s (set in pynq/mpu6050.py).
# The chip's defaults (+-2 g, +-250 deg/s) clip fast air-writing strokes, so we
# use the next range up. Precision is still far finer than the sensor's noise.
ACCEL_LSB_PER_G = 8192       # raw count for 1 g
GYRO_LSB_PER_DPS = 65.5      # raw count for 1 degree/second
G = 9.81

# ---------------- Spike encoder (delta modulation) ----------------
# A spike fires on an axis when the reading moves this far (in raw counts)
# away from the value at that axis's last spike.
ACCEL_THRESH = 600           # about 0.07 g
GYRO_THRESH = 650            # about 10 deg/s
THRESH = [ACCEL_THRESH] * 3 + [GYRO_THRESH] * 3
N_IN = 2 * N_AXES            # each axis has an UP wire and a DOWN wire = 12 inputs

# ---------------- Network ----------------
N_HID = 64
N_OUT = 10                   # digits 0..9
LEAK_SHIFT = 4               # leak: mem -= mem >> 4   (keeps 15/16 = 0.9375 each step)
BETA = 1.0 - 2.0 ** -LEAK_SHIFT

# ---------------- Fixed point for the FPGA ----------------
WEIGHT_BITS = 8              # weights stored as int8 (-127..127)
FRAC_BITS = 4                # membrane keeps 4 extra fraction bits for a smoother leak
