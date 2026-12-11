"""
augment.py -- make extra, slightly different copies of each recording while training.

WHY
We'll only have a few hundred real recordings. If the network sees the exact
same recordings every time, it memorises them and fails on a new person.
So every training round, each recording is changed a little, the way real
writing naturally varies:
  - time shift:  started writing a bit earlier or later
  - time warp:   wrote a bit faster or slower
  - size:        wrote bigger or smaller (bigger motions = bigger readings)
  - grip:        held the pen tilted slightly differently (rotate the 3 axes)
  - noise:       a slightly shakier hand / noisier sensor
The changes are applied to the raw sensor numbers, before the spike
encoder, so the encoder sees realistic variations just like on the FPGA.
"""
import numpy as np

from config import ACCEL_LSB_PER_G, GYRO_LSB_PER_DPS


def _rotation(rng, max_deg):
    a, b, c = np.deg2rad(rng.uniform(-max_deg, max_deg, 3))
    Rx = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    Ry = np.array([[np.cos(b), 0, np.sin(b)], [0, 1, 0], [-np.sin(b), 0, np.cos(b)]])
    Rz = np.array([[np.cos(c), -np.sin(c), 0], [np.sin(c), np.cos(c), 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


def augment_one(x, rng, shift=12, warp=0.15, scale=0.25, rot_deg=12, noise=1.0):
    x = x.astype(np.float64)
    T = len(x)
    # time warp + shift: read the recording on a stretched, moved time axis
    f = rng.uniform(1 - warp, 1 + warp)
    s = rng.integers(-shift, shift + 1)
    src = (np.arange(T) - T / 2) * f + T / 2 - s
    src = np.clip(src, 0, T - 1)
    x = np.stack([np.interp(src, np.arange(T), x[:, k]) for k in range(6)], 1)
    # size: scale the motion around the starting position (gravity part stays)
    x0 = x[:1]
    x = x0 + (x - x0) * rng.uniform(1 - scale, 1 + scale)
    # grip: rotate accel and gyro by the same small rotation
    R = _rotation(rng, rot_deg)
    x[:, :3] = x[:, :3] @ R.T
    x[:, 3:] = x[:, 3:] @ R.T
    # noise
    x[:, :3] += rng.normal(0, 0.004 * ACCEL_LSB_PER_G * noise, (T, 3))
    x[:, 3:] += rng.normal(0, 0.3 * GYRO_LSB_PER_DPS * noise, (T, 3))
    return np.clip(np.round(x), -32768, 32767).astype(np.int16)


def augment(X, rng, **kw):
    return np.stack([augment_one(x, rng, **kw) for x in X])
