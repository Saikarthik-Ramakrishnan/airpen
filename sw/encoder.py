"""
encoder.py -- turn raw sensor numbers into spikes (delta modulation).

THE IDEA, SIMPLY
Each of the 6 axes has a "reference" value: what it read the last time it
fired a spike. Every new sample we ask:
  - has the reading gone UP by at least THRESH since the reference?   -> UP spike
  - has it gone DOWN by at least THRESH?                              -> DOWN spike
  - neither?                                                          -> silence
When a spike fires, the reference jumps to the current reading.

So a still pen (readings barely change) makes NO spikes, and constant things
like gravity or sensor offset are ignored automatically -- only *changes* count.

6 axes x (UP, DOWN) = 12 input wires into the network.
Wire order: [ax_up, ax_dn, ay_up, ay_dn, ..., gz_up, gz_dn].

This function uses only integer adds and compares, exactly what the FPGA does,
so the hardware must produce the identical spikes.
"""
import numpy as np
from config import THRESH, N_AXES


def encode(X, thresh=None):
    """X: (N, T, 6) int16 raw samples  ->  spikes: (N, T, 12) uint8 (0 or 1).
    thresh: per-axis thresholds (defaults to config.THRESH)."""
    X = X.astype(np.int32)
    N, T, _ = X.shape
    th = np.array(THRESH if thresh is None else thresh, np.int32)
    ref = X[:, 0, :].copy()                  # first sample = starting reference
    spikes = np.zeros((N, T, 2 * N_AXES), np.uint8)
    for t in range(1, T):
        diff = X[:, t, :] - ref
        up = diff >= th
        dn = diff <= -th
        spikes[:, t, 0::2] = up
        spikes[:, t, 1::2] = dn
        fired = up | dn
        ref = np.where(fired, X[:, t, :], ref)
    return spikes


if __name__ == "__main__":
    d = np.load("data/synthetic.npz")
    s = encode(d["Xtr"][:500])
    print("spikes per recording (mean):", s.sum((1, 2)).mean())
    print("fraction of (time, wire) slots that are silent: %.1f%%" % (100 * (1 - s.mean())))
