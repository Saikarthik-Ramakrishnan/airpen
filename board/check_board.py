"""
check_board.py -- one command that checks EVERYTHING on the board, step by step.

    bash run.sh check_board.py            # full check (needs airpen.bit/.hwh for steps 3-4)
    bash run.sh check_board.py --sensor   # only look for the sensor

Each step prints PASS / FAIL / SKIP and what to do next. When it finishes,
copy the whole output and send it to Claude.
"""
import argparse
import os
import platform
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
results = []


def step(name, fn):
    print(f"\n=== {name} ===")
    try:
        status = fn() or "PASS"
    except Exception as e:
        traceback.print_exc(limit=3)
        status = f"FAIL ({type(e).__name__}: {e})"
    print(f"--> {status}")
    results.append((name, status))
    return status.startswith("PASS")


def env():
    print("python", sys.version.split()[0], "|", platform.machine())
    import numpy
    print("numpy", numpy.__version__)
    import pynq
    print("pynq", getattr(pynq, "__version__", "?"))
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return "FAIL (not root: start it with  bash run.sh check_board.py)"


def files():
    need = ["airpen_core.py", "pack.py", "golden.py", "encoder.py", "config.py", "mpu6050.py",
            "dashboard_server.py", "dashboard.html", "airpen_weights.npz", "test_vectors.npz"]
    missing = [f for f in need if not os.path.exists(os.path.join(HERE, f))]
    if missing:
        return f"FAIL (missing: {', '.join(missing)})"
    import numpy as np
    q = dict(np.load(os.path.join(HERE, "airpen_weights.npz")))
    from pack import check_fits
    n_hid, n_out, T = check_fits(q)
    labels = [str(l) for l in q["labels"]] if "labels" in q else list(range(n_out))
    print(f"weights: {n_out} classes {labels}, {n_hid} hidden, {T} steps")
    for k in ("int8_acc", "created", "note"):
        if k in q:
            print(f"  {k}: {q[k].item()}")
    bit, hwh = (os.path.exists(os.path.join(HERE, f)) for f in ("airpen.bit", "airpen.hwh"))
    print(f"airpen.bit: {'yes' if bit else 'NO'}   airpen.hwh: {'yes' if hwh else 'NO'}")
    if bit != hwh:
        return "FAIL (airpen.bit and airpen.hwh must BOTH be here, same name)"


def overlay_and_core(state):
    def run():
        if not os.path.exists(os.path.join(HERE, "airpen.bit")):
            return "SKIP (no airpen.bit yet: copy it from vivado/out/)"
        from overlay_loader import load_overlay
        t0 = time.time()
        ol = load_overlay(os.path.join(HERE, "airpen.bit"))
        print(f"overlay loaded in {time.time() - t0:.1f} s; blocks: {sorted(ol.ip_dict)}")
        state["ol"] = ol
        from airpen_core import AirPenCore
        core = AirPenCore(ol, os.path.join(HERE, "airpen_weights.npz"))
        print("register access:", core.reg_style)
        try:
            print("core registers:", core.ip.register_map)
        except Exception:
            pass
        import numpy as np
        import golden
        d = np.load(os.path.join(HERE, "test_vectors.npz"))
        X, y = d["Xte"][:50], d["yte"][:50]
        counts, pred, st = golden.run(X, core.q)
        bad, t_core = 0, 0.0
        for k, x in enumerate(X):
            r = core.classify(x)
            t_core += r["core_ms"]
            same = (np.array_equal(r["counts"], counts[k])
                    and np.array_equal(r["hid_raster"], st["hid_raster"][k])
                    and not r["hid_raster_pad"].any())
            if not same and bad < 3:
                print(f"  recording {k}: FPGA counts {r['counts'].tolist()} vs software {counts[k].tolist()}")
            bad += not same
        acc = 100 * np.mean(pred == y)
        print(f"{len(X)} recordings: {bad} differences FPGA vs software; accuracy {acc:.1f}%; "
              f"FPGA {t_core / len(X):.3f} ms per recording")
        if bad:
            return f"FAIL ({bad} recordings differ)"
    return run


def sensor(state):
    def run():
        from mpu6050 import MPU6050, selftest
        if "ol" not in state and os.path.exists(os.path.join(HERE, "airpen.bit")):
            from overlay_loader import load_overlay
            state["ol"] = load_overlay(os.path.join(HERE, "airpen.bit"))
        if "ol" in state:
            imu = MPU6050(state["ol"], backend="axi_iic")
        else:
            from pynq.overlays.base import BaseOverlay
            print("(no airpen overlay loaded: trying the base overlay)")
            imu = MPU6050(BaseOverlay("base.bit"), backend="base")
        print("one reading:", imu.read())
        if not selftest(imu):
            return "CHECK (sensor answers, but the selftest numbers look off)"
    return run


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensor", action="store_true", help="only look for the sensor")
    a = ap.parse_args()
    state = {}
    if not a.sensor:
        step("1. Python environment", env)
        step("2. Files", files)
        step("3. Overlay + FPGA core vs software", overlay_and_core(state))
    step("4. Sensor (MPU6050)", sensor(state))
    print("\n================ SUMMARY (send this to Claude) ================")
    for name, status in results:
        print(f"{name:40s} {status}")
