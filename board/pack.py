"""
pack.py -- put data into the FPGA core's buffers and read its answers back.

The core reads ONE input buffer and writes ONE output buffer, both simple
lists of 32-bit numbers. This file is the "address book" of what sits where.
It mirrors hls/airpen_snn.h exactly -- if one changes, the other must too.

The hardware has fixed LIMITS (up to 150 time steps, 128 hidden neurons,
16 output classes). A trained network can be smaller: unused neurons are
filled with zero weights, so they never fire and change nothing.

numpy-only, so it runs on the laptop (tests) and on the board (live demo).
"""
import numpy as np

# ---- hardware limits (must match airpen_snn.h) ----
T_MAX, N_AXES, N_IN, N_HID_MAX, N_OUT_MAX = 150, 6, 12, 128, 16
HID_WORDS = N_HID_MAX // 32

# ---- input buffer (int32) ----
IN_CTRL, IN_NSTEPS, IN_NHID, IN_THETA1, IN_THETA2, IN_ENC = 0, 1, 2, 3, 4, 5
IN_W1 = 16
IN_W2 = IN_W1 + N_IN * N_HID_MAX            # 1552
IN_SAMPLES = IN_W2 + N_HID_MAX * N_OUT_MAX  # 3600
IN_WORDS = IN_SAMPLES + T_MAX * N_AXES      # 4500

# ---- output buffer (uint32) ----
OUT_COUNTS = 0
OUT_STATS = N_OUT_MAX                       # 16
OUT_IN_R = OUT_STATS + 3                    # 19
OUT_HID_R = OUT_IN_R + T_MAX                # 169
OUT_OUT_R = OUT_HID_R + HID_WORDS * T_MAX   # 769
OUT_WORDS = OUT_OUT_R + T_MAX               # 919


def check_fits(q):
    """Raise a clear error if a trained network is bigger than the hardware."""
    n_hid, n_in = q["W1"].shape
    n_out = q["W2"].shape[0]
    T = int(q["T"]) if "T" in q else 100
    problems = []
    if n_in != N_IN:
        problems.append(f"{n_in} inputs (hardware has exactly {N_IN})")
    if n_hid > N_HID_MAX:
        problems.append(f"{n_hid} hidden neurons (max {N_HID_MAX})")
    if n_out > N_OUT_MAX:
        problems.append(f"{n_out} classes (max {N_OUT_MAX})")
    if T > T_MAX:
        problems.append(f"{T} time steps (max {T_MAX})")
    if int(q["THETA1"]) <= 0 or int(q["THETA2"]) <= 0:
        problems.append("thresholds must be positive")
    if problems:
        raise ValueError("network does not fit the FPGA core: " + ", ".join(problems))
    return n_hid, n_out, T


def pack_params(q, reload=True):
    """Weights + settings -> the first IN_SAMPLES words of the input buffer.
    q is the dict saved by quantize.py (airpen_weights.npz)."""
    n_hid, n_out, T = check_fits(q)
    p = np.zeros(IN_SAMPLES, np.int32)
    p[IN_CTRL] = 1 if reload else 0
    p[IN_NSTEPS] = T
    p[IN_NHID] = n_hid
    p[IN_THETA1] = int(q["THETA1"])
    p[IN_THETA2] = int(q["THETA2"])
    p[IN_ENC:IN_ENC + N_AXES] = q["ENC_THRESH"]
    W1T = np.zeros((N_IN, N_HID_MAX), np.int32)     # row = one input wire
    W1T[:, :n_hid] = q["W1"].T
    W2T = np.zeros((N_HID_MAX, N_OUT_MAX), np.int32)  # row = one hidden neuron
    W2T[:n_hid, :n_out] = q["W2"].T
    p[IN_W1:IN_W2] = W1T.reshape(-1)
    p[IN_W2:IN_SAMPLES] = W2T.reshape(-1)
    return p


def pack_samples(recording):
    """(T, 6) raw readings -> the sample part of the input buffer (zero-padded to T_MAX)."""
    s = np.zeros(T_MAX * N_AXES, np.int32)
    r = np.asarray(recording, np.int32).reshape(-1)
    s[:len(r)] = r
    return s


def _bits(words, n):
    """(T,) uint32 bitmasks -> (T, n) 0/1 array."""
    w = np.asarray(words, np.uint64)
    return ((w[:, None] >> np.arange(n, dtype=np.uint64)) & 1).astype(np.uint8)


def unpack_out(out, T, n_hid, n_out):
    """Output buffer -> readable dict (counts, stats, and the three spike rasters)."""
    out = np.asarray(out, np.uint32)
    hid_words = out[OUT_HID_R:OUT_HID_R + T * HID_WORDS].reshape(T, HID_WORDS)
    hid = np.concatenate([_bits(hid_words[:, k], 32) for k in range(HID_WORDS)], 1)
    return dict(
        counts=out[OUT_COUNTS:OUT_COUNTS + n_out].astype(int),
        counts_all=out[OUT_COUNTS:OUT_COUNTS + N_OUT_MAX].astype(int),  # padded part must stay 0
        in_spikes=int(out[OUT_STATS]),
        hid_spikes=int(out[OUT_STATS + 1]),
        out_spikes=int(out[OUT_STATS + 2]),
        in_raster=_bits(out[OUT_IN_R:OUT_IN_R + T], N_IN),            # (T, 12)
        hid_raster=hid[:, :n_hid],                                     # (T, n_hid)
        hid_raster_pad=hid[:, n_hid:],                                 # must stay all 0
        out_raster=_bits(out[OUT_OUT_R:OUT_OUT_R + T], n_out),         # (T, n_out)
    )
