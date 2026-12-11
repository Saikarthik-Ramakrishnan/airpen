"""
bench.py -- the numbers for the report (runs ON the board, needs airpen.bit).

    bash run.sh bench.py

Runs every recording in test_vectors.npz through the FPGA core AND through
the software model (golden.py) on the ARM, checks they agree exactly
(counts AND every internal spike), then prints accuracy, time per character
on each, speed-up and % work skipped. Send the whole output to Claude.
"""
import os
import time

import numpy as np
from overlay_loader import load_overlay

import golden
from airpen_core import AirPenCore
from config import N_IN

HERE = os.path.dirname(os.path.abspath(__file__))
ol = load_overlay(os.path.join(HERE, "airpen.bit"))
core = AirPenCore(ol, os.path.join(HERE, "airpen_weights.npz"))
d = np.load(os.path.join(HERE, "test_vectors.npz"))
X, y = d["Xte"], d["yte"]
q = core.q

# software reference on the ARM, one recording at a time (fair comparison)
sw, t_sw = [], 0.0
for x in X:
    t0 = time.perf_counter()
    c, p, st = golden.run(x[None], q)
    t_sw += time.perf_counter() - t0
    sw.append((c[0], st))

core.classify(X[0])          # first call also loads the weights onto the chip; not timed
hw, t_total, t_core = [], 0.0, 0.0
for x in X:
    t0 = time.perf_counter()
    r = core.classify(x)
    t_total += time.perf_counter() - t0
    t_core += r["core_ms"] / 1e3
    hw.append(r)

bad = 0
for r, (c, st) in zip(hw, sw):
    same = (np.array_equal(r["counts"], c) and np.array_equal(r["in_raster"], st["in_raster"][0])
            and np.array_equal(r["hid_raster"], st["hid_raster"][0])
            and np.array_equal(r["out_raster"], st["out_raster"][0]))
    bad += not same
n = len(X)
pred = np.array([r["digit"] for r in hw])
acc = 100 * np.mean(pred == y)
ev = np.mean([r["in_spikes"] * core.n_hid + r["hid_spikes"] * core.n_out for r in hw])
dense = core.T * (N_IN * core.n_hid + core.n_hid * core.n_out)
print(f"\n{n} recordings, {core.n_out} classes, {core.n_hid} hidden neurons, {core.T} steps")
print(f"FPGA vs software mismatches: {bad}  ->  {'PASS' if bad == 0 else 'FAIL'}")
print(f"accuracy (FPGA): {acc:.1f}%")
print(f"time per recording: FPGA core {t_core / n * 1e3:.3f} ms | FPGA incl. Python {t_total / n * 1e3:.3f} ms"
      f" | ARM software {t_sw / n * 1e3:.2f} ms")
print(f"speed-up (FPGA core vs ARM software): {t_sw / t_core:.0f}x")
print(f"work skipped by event-driven processing: {100 * (1 - ev / dense):.1f}%")
labels = core.labels
print("\nconfusion matrix (rows = true, columns = predicted):")
print("     " + " ".join(f"{l:>3s}" for l in labels))
for i, l in enumerate(labels):
    row = [np.sum((y == i) & (pred == j)) for j in range(len(labels))]
    print(f"{l:>4s} " + " ".join(f"{v:3d}" for v in row))
