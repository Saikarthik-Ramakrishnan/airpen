"""
golden.py -- the 8-bit, integer-only AirPen network. THE reference.

"Golden model" means: this is the answer key. The FPGA must produce exactly
the same spike counts as this file, bit for bit. If hardware and golden
ever disagree, the hardware has a bug.

It uses only integers (adds, compares, bit shifts), because that is all the
FPGA core does. It needs only numpy, so the same file also runs on the
PYNQ board's ARM processor as our *software baseline*: "how fast is this
without the FPGA?"

Integer LIF neuron, per time step:
    mem = mem - (mem >> LEAK_SHIFT)          # leak: lose 1/16
    mem = mem + (w << FRAC_BITS)             # for every input that spiked
    if mem > THETA:  spike, mem = mem - THETA

Why FRAC_BITS? The membrane is kept 16x "zoomed in" (4 extra binary
places), so the 1/16 leak doesn't round away to nothing for small values.
"""
import numpy as np
from config import LEAK_SHIFT, FRAC_BITS
from encoder import encode


def lif_layer_int(spk_in, W, theta):
    """spk_in: (N, T, n_in) 0/1;  W: (n_out, n_in) int8;  theta: int.
    Returns output spikes (N, T, n_out) and the largest |membrane| seen."""
    N, T, _ = spk_in.shape
    Wl = W.astype(np.int64) << FRAC_BITS
    mem = np.zeros((N, W.shape[0]), np.int64)
    out = np.zeros((N, T, W.shape[0]), np.uint8)
    peak = 0
    for t in range(T):
        mem = mem - (mem >> LEAK_SHIFT)
        mem = mem + spk_in[:, t, :].astype(np.int64) @ Wl.T
        peak = max(peak, int(np.abs(mem).max()))
        fire = mem > theta
        mem = mem - fire * theta
        out[:, t, :] = fire
    return out, peak


def run(X, q):
    """X: (N, T, 6) int16 raw sensor data; q: dict from quantize.py.
    Returns output spike counts (N, 10), predictions (N,), and a stats dict."""
    s_in = encode(X, q.get("ENC_THRESH"))
    s_hid, p1 = lif_layer_int(s_in, q["W1"], int(q["THETA1"]))
    s_out, p2 = lif_layer_int(s_hid, q["W2"], int(q["THETA2"]))
    counts = s_out.sum(1).astype(np.int32)
    n_hid, n_in = q["W1"].shape
    n_out = q["W2"].shape[0]
    T = X.shape[1]
    # Work counting: event-driven only touches weights of wires that spiked.
    event_ops = s_in.sum((1, 2)) * n_hid + s_hid.sum((1, 2)) * n_out
    dense_ops = T * (n_in * n_hid + n_hid * n_out)
    stats = dict(in_spikes=s_in.sum((1, 2)), hid_spikes=s_hid.sum((1, 2)),
                 event_ops=event_ops, dense_ops=dense_ops, mem_peak=max(p1, p2),
                 in_raster=s_in, hid_raster=s_hid, out_raster=s_out)
    return counts, counts.argmax(1), stats
