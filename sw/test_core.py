"""
test_core.py -- strict laptop test: the real C++ core vs the golden model, spike by spike.

The HLS testbench only compares the final spike counts. This test compiles
hls/airpen_snn.cpp into a small library and checks EVERYTHING it outputs
(counts, totals, all three spike rasters, and that unused neurons stay
silent) on every test recording -- going through pack.py exactly like the
board does, including sending the weights only once.

    python test_core.py                       # data/airpen_weights.npz + data/test_vectors.npz
    python test_core.py --dir release_xyz     # check a retrained release
"""
import argparse
import ctypes
import os
import subprocess
import tempfile

import numpy as np

import golden
from pack import IN_SAMPLES, IN_WORDS, IN_CTRL, OUT_WORDS, pack_params, pack_samples, unpack_out

HLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hls")


def build_lib():
    tmp = tempfile.mkdtemp()
    wrap = os.path.join(tmp, "wrap.cpp")
    with open(wrap, "w") as f:
        f.write('#include "airpen_snn.h"\nextern "C" void run(const int32_t* a, uint32_t* b)'
                '{ airpen_snn(a, b); }\n')
    so = os.path.join(tmp, "core.so")
    subprocess.check_call(["g++", "-O2", "-std=c++17", "-w", "-shared", "-fPIC", "-I", HLS,
                           os.path.join(HLS, "airpen_snn.cpp"), wrap, "-o", so])
    return ctypes.CDLL(so)


def run_check(weights, vectors, verbose=True):
    lib = build_lib()
    q = dict(np.load(weights))
    d = np.load(vectors)
    X, y = d["Xte"], d["yte"]
    T, n_hid, n_out = X.shape[1], q["W1"].shape[0], q["W2"].shape[0]
    counts_g, pred_g, st = golden.run(X, q)

    in_buf = np.zeros(IN_WORDS, np.int32)
    in_buf[:IN_SAMPLES] = pack_params(q, reload=True)
    out_buf = np.zeros(OUT_WORDS, np.uint32)
    bad = 0
    for k in range(len(X)):
        in_buf[IN_SAMPLES:] = pack_samples(X[k])
        out_buf[:] = 0xDEADBEEF                       # garbage, so stale data can't pass
        lib.run(in_buf.ctypes.data_as(ctypes.c_void_p), out_buf.ctypes.data_as(ctypes.c_void_p))
        in_buf[IN_CTRL] = 0                           # weights stay on chip after the first call
        r = unpack_out(out_buf, T, n_hid, n_out)
        same = (np.array_equal(r["counts"], counts_g[k])
                and not r["counts_all"][n_out:].any()
                and np.array_equal(r["in_raster"], st["in_raster"][k])
                and np.array_equal(r["hid_raster"], st["hid_raster"][k])
                and not r["hid_raster_pad"].any()
                and np.array_equal(r["out_raster"], st["out_raster"][k])
                and r["in_spikes"] == st["in_spikes"][k]
                and r["hid_spikes"] == st["hid_spikes"][k])
        if not same and bad < 3 and verbose:
            print("  first difference at recording", k)
        bad += not same
    acc = 100 * (pred_g == y).mean()
    if verbose:
        print(f"{len(X)} recordings ({T} steps, {n_hid} hidden, {n_out} classes): "
              f"{bad} differ from golden (counts + all rasters). accuracy {acc:.1f}%")
        print("PASS" if bad == 0 else "FAIL")
    return bad == 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="data")
    a = ap.parse_args()
    ok = run_check(os.path.join(a.dir, "airpen_weights.npz"), os.path.join(a.dir, "test_vectors.npz"))
    raise SystemExit(0 if ok else 1)
