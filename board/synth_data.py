"""
synth_data.py -- fake MPU6050 recordings of digits written in the air.

WHY THIS EXISTS
We don't have the sensor yet, but we want to build and test the whole
pipeline (spikes -> SNN -> 8-bit model -> FPGA code) right now. So we
simulate what the sensor *would* report while someone writes a digit.
When real recordings exist (pynq/record_digits.py), train.py uses those
instead -- nothing else changes.

HOW IT WORKS (one recording)
1. Each digit has a "pen path" template: a list of points you'd trace in the
   air without lifting the pen (e.g. 7 = across the top, then down-left).
2. We randomise it like a real person would: size, slant, rotation, speed,
   when the writing starts inside the 2-second window, shaky hands.
3. Physics turns the path into sensor readings:
     acceleration = how fast the pen's velocity changes  (2nd derivative)
                    + gravity, which the accelerometer always feels
     rotation     = the wrist turns as the pen tip moves (velocity / arm length)
4. Convert to the raw integers the MPU6050 would give us (int16), add noise.

Output: X with shape (N, T, 6) int16 and labels y with shape (N,).
"""
import numpy as np
from config import (T, SAMPLE_RATE_HZ, WINDOW_S, ACCEL_LSB_PER_G,
                    GYRO_LSB_PER_DPS, G)

# Pen paths in a 1 x 1 box: x = right, y = up. One continuous stroke each.
_ELLIPSE = [(0.45 + 0.4 * np.cos(a), 0.5 + 0.5 * np.sin(a))
            for a in np.deg2rad(np.arange(90, 90 + 380, 20))]
TEMPLATES = {
    0: _ELLIPSE,
    1: [(0.3, 0.8), (0.5, 1.0), (0.5, 0.0)],
    2: [(0.1, 0.75), (0.3, 0.97), (0.65, 0.97), (0.8, 0.75), (0.7, 0.5), (0.0, 0.0), (0.85, 0.0)],
    3: [(0.1, 0.9), (0.4, 1.0), (0.75, 0.9), (0.75, 0.65), (0.4, 0.52), (0.8, 0.4),
        (0.8, 0.1), (0.4, 0.0), (0.05, 0.1)],
    4: [(0.55, 1.0), (0.0, 0.35), (0.85, 0.35), (0.62, 0.8), (0.62, 0.0)],
    5: [(0.8, 1.0), (0.15, 1.0), (0.1, 0.55), (0.5, 0.62), (0.8, 0.45), (0.8, 0.15),
        (0.5, 0.0), (0.1, 0.08)],
    6: [(0.75, 0.95), (0.4, 0.9), (0.12, 0.5), (0.15, 0.15), (0.45, 0.0), (0.75, 0.15),
        (0.75, 0.4), (0.45, 0.52), (0.15, 0.35)],
    7: [(0.0, 1.0), (0.85, 1.0), (0.3, 0.0)],
    8: [(0.75, 0.88), (0.45, 1.0), (0.15, 0.85), (0.2, 0.6), (0.5, 0.5), (0.8, 0.3),
        (0.75, 0.05), (0.45, 0.0), (0.15, 0.1), (0.2, 0.35), (0.5, 0.5), (0.75, 0.65),
        (0.75, 0.88)],
    9: [(0.75, 0.8), (0.45, 1.0), (0.15, 0.85), (0.2, 0.55), (0.5, 0.5), (0.75, 0.65),
        (0.75, 0.95), (0.72, 0.0)],
}

FINE_HZ = 1000  # simulate physics at 1 kHz, then sample at 50 Hz like the sensor


def _smooth(x, sigma):
    """Gaussian blur along time (rounds off sharp corners like a real hand)."""
    r = int(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    xp = np.pad(x, ((r, r),) + ((0, 0),) * (x.ndim - 1), mode="edge")
    return np.stack([np.convolve(xp[:, i], k, mode="valid") for i in range(x.shape[1])], 1)


def _pen_path(digit, rng):
    """Randomised 2-D path for one digit, as 400 evenly spaced points (metres)."""
    p = np.array(TEMPLATES[digit], float)
    p += rng.normal(0, 0.03, p.shape)                       # each person's own shape
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    s = np.linspace(0, seg[-1], 400)
    path = np.stack([np.interp(s, seg, p[:, 0]), np.interp(s, seg, p[:, 1])], 1)
    path = _smooth(path, sigma=6)
    h = rng.uniform(0.10, 0.25)                             # 10-25 cm tall
    w = rng.uniform(0.7, 1.2)                               # narrow or wide
    slant = rng.uniform(-0.25, 0.25)
    rot = np.deg2rad(rng.uniform(-15, 15))
    path = (path - 0.5) * [w * h, h]
    path[:, 0] += slant * path[:, 1]
    c, s_ = np.cos(rot), np.sin(rot)
    return path @ np.array([[c, s_], [-s_, c]])


def make_recording(digit, rng):
    n_fine = int(WINDOW_S * FINE_HZ)
    dur = rng.uniform(0.8, 1.6)                             # seconds spent writing
    t0 = rng.uniform(0.1, WINDOW_S - dur - 0.1)             # when writing starts
    path = _pen_path(digit, rng)

    # Real hands slow down in tight curves ("two-thirds power law": speed ~ curvature^-1/3).
    # Work out how much of the writing TIME each bit of the path takes.
    d = np.gradient(path, axis=0)
    ds = np.linalg.norm(d, axis=1) + 1e-9
    theta = np.unwrap(np.arctan2(d[:, 1], d[:, 0]))
    curv = np.abs(np.gradient(theta)) / ds                  # 1 / radius, in 1/m
    speed = (_smooth(curv[:, None], sigma=3)[:, 0] + 5.0) ** (-1 / 3)
    time_frac = np.r_[0, np.cumsum((ds / speed)[1:])]
    time_frac /= time_frac[-1]

    # Position over time: still -> write (smooth start/stop) -> still.
    t = np.arange(n_fine) / FINE_HZ
    tau = np.clip((t - t0) / dur, 0, 1)
    warp = tau + 0.05 * np.sin(2 * np.pi * tau * rng.uniform(1, 3)) * tau * (1 - tau)
    prog = np.clip(10 * warp**3 - 15 * warp**4 + 6 * warp**5, 0, 1)   # minimum-jerk start/stop
    idx = np.interp(prog, time_frac, np.arange(len(path)))
    pos = np.stack([np.interp(idx, np.arange(len(path)), path[:, k]) for k in range(2)], 1)
    pos = _smooth(pos, sigma=15)                            # muscles can't jerk instantly
    depth = 0.01 * np.sin(2 * np.pi * rng.uniform(0.3, 1.0) * t + rng.uniform(0, 6))
    pos = np.c_[pos, depth]                                 # x right, y up, z depth
    pos += _smooth(rng.normal(0, 0.002, pos.shape), sigma=40)   # hand tremor (~mm)

    vel = np.gradient(pos, 1 / FINE_HZ, axis=0)
    acc = np.gradient(vel, 1 / FINE_HZ, axis=0)

    # Wrist rotation: tip moves right -> wrist turns about the vertical axis, etc.
    arm = rng.uniform(0.12, 0.30)                           # wrist-to-tip distance (m)
    gyro = np.stack([-vel[:, 1] / arm, vel[:, 0] / arm, 0.2 * vel[:, 0] / arm], 1)
    pitch = np.cumsum(gyro[:, 0]) / FINE_HZ                 # tilting changes how gravity looks
    grav = np.stack([np.zeros(n_fine), G * np.cos(pitch), G * np.sin(pitch)], 1)
    accel = acc + grav                                      # what an accelerometer feels

    # The sensor isn't perfectly lined up with the writing plane.
    ang = np.deg2rad(rng.uniform(-20, 20, 3))
    R = _rotation(*ang)
    accel, gyro = accel @ R.T, gyro @ R.T

    # Sample at 50 Hz (average each 20 ms slot, like the sensor's low-pass filter).
    step = FINE_HZ // SAMPLE_RATE_HZ
    accel = accel[: T * step].reshape(T, step, 3).mean(1)
    gyro = gyro[: T * step].reshape(T, step, 3).mean(1)

    a_raw = accel / G * ACCEL_LSB_PER_G
    g_raw = np.rad2deg(gyro) * GYRO_LSB_PER_DPS
    a_raw += rng.normal(0, 0.05, 3) * ACCEL_LSB_PER_G + rng.normal(0, 0.01 * ACCEL_LSB_PER_G, (T, 3))
    g_raw += rng.normal(0, 3, 3) * GYRO_LSB_PER_DPS + rng.normal(0, 0.5 * GYRO_LSB_PER_DPS, (T, 3))
    return np.clip(np.round(np.c_[a_raw, g_raw]), -32768, 32767).astype(np.int16)


def _rotation(a, b, c):
    ca, sa, cb, sb, cc, sc = np.cos(a), np.sin(a), np.cos(b), np.sin(b), np.cos(c), np.sin(c)
    Rx = np.array([[1, 0, 0], [0, ca, -sa], [0, sa, ca]])
    Ry = np.array([[cb, 0, sb], [0, 1, 0], [-sb, 0, cb]])
    Rz = np.array([[cc, -sc, 0], [sc, cc, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


def make_dataset(n_per_digit, seed=0):
    rng = np.random.default_rng(seed)
    X, y = [], []
    for d in range(10):
        for _ in range(n_per_digit):
            X.append(make_recording(d, rng))
            y.append(d)
    X, y = np.array(X), np.array(y)
    order = rng.permutation(len(y))
    return X[order], y[order]


if __name__ == "__main__":
    import os
    os.makedirs("data", exist_ok=True)
    Xtr, ytr = make_dataset(300, seed=1)
    Xte, yte = make_dataset(60, seed=2)
    np.savez_compressed("data/synthetic.npz", Xtr=Xtr, ytr=ytr, Xte=Xte, yte=yte)
    print("train", Xtr.shape, "test", Xte.shape, "-> data/synthetic.npz")
