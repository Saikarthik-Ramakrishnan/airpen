"""
dashboard_server.py -- the AirPen live dashboard (runs ON the board, or a laptop in mock mode).

Start it, then open the page in a browser on the laptop:
    bash run.sh dashboard_server.py --mode airpen   # final demo: sensor + FPGA core
    bash run.sh dashboard_server.py --mode base     # stock overlay: sensor + ARM software model
    python3 dashboard_server.py --mode mock         # no hardware: simulated pen (rehearsal)
    -> open http://192.168.2.99:8000  (or http://localhost:8000 in mock mode)

What it does:
  - A background thread reads the sensor 50 times a second, so the page can
    draw the live sensor waves.
  - "Write" (button or SPACE) takes the next window of samples, classifies it
    and returns everything the page draws: the answer, spike counts, and the
    input / hidden / output spike rasters straight from the FPGA.
  - Hands-free mode: the server watches for the pen to start moving (the
    same "did it change enough?" test as the spike encoder) and records by
    itself -- no button needed.
  - Replay: runs a stored recording through the FPGA (a safety net if the
    sensor misbehaves during the presentation).
  - Collect mode saves each recording with its label, for training.
    "Download recordings" gives one zip to send for retraining.

Uses only the Python standard library + numpy, so nothing needs installing.
"""
import argparse
import io
import json
import os
import random
import threading
import time
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

import golden
from config import SAMPLE_RATE_HZ, N_IN, ACCEL_LSB_PER_G, GYRO_LSB_PER_DPS

HERE = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.path.join(HERE, "recordings")


# ---------------------------------------------------------------- sensors
class MockSensor:
    """Pretends to be the pen: resting noise, then a simulated digit when recording."""

    def __init__(self):
        import synth_data
        self._synth = synth_data
        self._rng = np.random.default_rng()
        self._tape = deque()
        self._rest = np.array([0, ACCEL_LSB_PER_G, 0, 0, 0, 0])   # pen held still: gravity on y
        self._base = self._rest.copy()
        self.auto = False                                # hands-free: "write" every few seconds
        self._next_auto = time.time() + 2

    def _start_digit(self, digit):
        rec = self._synth.make_recording(digit, self._rng).astype(int)
        rec = np.clip(rec - rec[0] + self._base, -32768, 32767)   # start where the pen is now
        self._tape = deque(rec)

    def on_capture_start(self, label):
        if not self._tape:
            self._start_digit(label if isinstance(label, int) and 0 <= label <= 9 else random.randrange(10))

    def read(self):
        if not self._tape and self.auto and time.time() > self._next_auto:
            self._start_digit(random.randrange(10))
            self._next_auto = time.time() + 5
        if self._tape:
            s = self._tape.popleft()
            if not self._tape:
                self._base = s                     # stay where the writing ended
            return tuple(int(v) for v in s)
        self._base = 0.97 * self._base + 0.03 * self._rest   # drift back to resting position
        noise = self._rng.normal(0, [75, 75, 75, 30, 30, 30])
        return tuple(int(v) for v in np.clip(self._base + noise, -32768, 32767))


class SensorStream:
    """Reads the sensor as fast as it can (aiming at 50 Hz) forever; hands out windows; watches for motion.

    Every sample is stored with the time it was read. A recording is the next 2.0 s of
    REAL time, re-sampled to exactly 100 evenly spaced samples. So if the sensor path is
    slower than 50 Hz (e.g. through PYNQ's base design), recordings still cover the right
    2 seconds instead of timing out."""

    def __init__(self, sensor, enc_thresh):
        self.sensor = sensor
        self.th = np.asarray(enc_thresh, np.int64)
        self.live = deque(maxlen=400)
        self.live_t = deque(maxlen=400)
        self.lock = threading.Lock()
        self.capture = None                         # list of (t, sample) while recording
        self.capture_t0, self.capture_dur = 0.0, 0.0
        self.done = threading.Event()
        self.ref = None
        self.recent_spikes = deque(maxlen=10)       # spikes in the last ~0.2 s (for hands-free)
        self.errors = 0
        self.last_error = ""
        self.fails_in_row = 0
        self.count = 0                              # samples read so far (lets the page spot new ones)
        self.rate = float(SAMPLE_RATE_HZ)           # measured samples per second
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        period = 1.0 / SAMPLE_RATE_HZ
        t_next = time.perf_counter()
        last = None
        while True:
            try:
                s = self.sensor.read()
                self.fails_in_row = 0
            except Exception as e:        # a loose wire shouldn't kill the server
                self.errors += 1
                self.fails_in_row += 1
                self.last_error = str(e)[:120]
                if self.errors % 50 == 1:
                    print("sensor read failed:", e, flush=True)
                if self.fails_in_row >= 3:
                    self.last_error = "sensor frozen. Pull its VCC wire out for 3 s and push it back in"
                    if hasattr(self.sensor, "recover"):
                        try:              # cheap: works as soon as the sensor has been re-powered
                            self.sensor.recover()
                            self.last_error = "sensor back"
                            print("sensor: back after re-power", flush=True)
                            self.fails_in_row = 0
                        except Exception:
                            pass
                    time.sleep(1.0)       # check again every second, without loading the board
                time.sleep(0.05)
                t_next = time.perf_counter()
                continue
            now = time.perf_counter()
            if last is not None:
                self.rate = 0.9 * self.rate + 0.1 / max(1e-3, now - last)
            last = now
            x = np.asarray(s, np.int64)
            if self.ref is None:
                self.ref = x
            fired = np.abs(x - self.ref) >= self.th          # same rule as the spike encoder
            self.ref = np.where(fired, x, self.ref)
            with self.lock:
                self.live.append(s)
                self.live_t.append(now)
                self.count += 1
                self.recent_spikes.append(int(fired.sum()))
                if self.capture is not None:
                    self.capture.append((now, s))
                    if now - self.capture_t0 >= self.capture_dur:
                        self.done.set()
            t_next += period
            delay = t_next - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                t_next = time.perf_counter()

    def record(self, n, label=None, preroll=0):
        """The next n/50 seconds of motion as n evenly spaced samples
        (optionally starting `preroll` samples' worth of time in the past)."""
        dur = n / SAMPLE_RATE_HZ
        with self.lock:
            t0 = time.perf_counter() - preroll / SAMPLE_RATE_HZ
            past = [(t, s) for t, s in zip(self.live_t, self.live) if t >= t0 - 0.1] if preroll else []
            self.capture = past
            self.capture_t0, self.capture_dur = t0, dur
            self.done.clear()
            if hasattr(self.sensor, "on_capture_start"):
                self.sensor.on_capture_start(label)
        self.done.wait(timeout=dur + 5)
        with self.lock:
            data, self.capture = self.capture, None
        if len(data) < max(8, n // 5):
            raise RuntimeError("sensor too slow or disconnected (%d readings in %.1f s)" % (len(data), dur))
        ts = np.array([t for t, _ in data]) - t0
        xs = np.array([s for _, s in data], np.float64)
        grid = (np.arange(n) + 0.5) * (dur / n)
        out = np.empty((n, xs.shape[1]))
        for k in range(xs.shape[1]):
            out[:, k] = np.interp(grid, ts, xs[:, k])
        return np.clip(np.round(out), -32768, 32767).astype(np.int16)

    def snapshot(self):
        with self.lock:
            prog = None if self.capture is None else \
                min(1.0, (time.perf_counter() - self.capture_t0) / self.capture_dur)
            return list(self.live)[-150:], prog, sum(self.recent_spikes), self.count


# ---------------------------------------------------------------- classifier
class Classifier:
    def __init__(self, mode, overlay, weights_path):
        self.q = dict(np.load(weights_path))
        self.core = None
        if mode == "airpen":
            from airpen_core import AirPenCore
            self.core = AirPenCore(overlay, self.q)
            self.engine = "FPGA"
        elif mode == "base":
            self.engine = "ARM software"
        else:
            self.engine = "Simulated (laptop)"
        self.n_hid, self.n_out = self.q["W1"].shape[0], self.q["W2"].shape[0]
        self.T = int(self.q["T"]) if "T" in self.q else 100
        self.labels = [str(l) for l in self.q["labels"]] if "labels" in self.q else \
            [str(i) for i in range(self.n_out)]
        self.dense_ops = self.T * (N_IN * self.n_hid + self.n_hid * self.n_out)

    def meta(self):
        g = lambda k: (self.q[k].item() if k in self.q else None)
        return dict(classes=self.labels, n_hid=self.n_hid, T=self.T, seconds=self.T / SAMPLE_RATE_HZ,
                    int8_acc=g("int8_acc"), created=g("created"), note=g("note"))

    def run(self, rec):
        t0 = time.perf_counter()
        counts, pred, st = golden.run(rec[None], self.q)       # software reference on the ARM
        arm_ms = (time.perf_counter() - t0) * 1e3
        sw = dict(counts=counts[0], in_raster=st["in_raster"][0], hid_raster=st["hid_raster"][0],
                  out_raster=st["out_raster"][0], in_spikes=int(st["in_spikes"][0]),
                  hid_spikes=int(st["hid_spikes"][0]))
        if self.core is None:
            r, core_ms, agree = sw, None, None
        else:
            r = self.core.classify(rec)
            core_ms = r["core_ms"]
            agree = bool(np.array_equal(r["counts"], sw["counts"]) and
                         np.array_equal(r["hid_raster"], sw["hid_raster"]))
        counts = np.asarray(r["counts"])
        event_ops = r["in_spikes"] * self.n_hid + r["hid_spikes"] * self.n_out
        k = int(counts.argmax())
        return dict(
            digit=k, label_name=self.labels[k], counts=counts.tolist(),
            in_raster=np.asarray(r["in_raster"]).tolist(),
            hid_raster=np.asarray(r["hid_raster"]).tolist(),
            out_raster=np.asarray(r["out_raster"]).tolist(),
            in_spikes=int(r["in_spikes"]), hid_spikes=int(r["hid_spikes"]),
            event_ops=int(event_ops), dense_ops=self.dense_ops,
            skipped_pct=100.0 * (1 - event_ops / self.dense_ops),
            engine=self.engine, core_ms=core_ms, arm_ms=arm_ms, agree=agree)


# ---------------------------------------------------------------- recordings
def saved_counts(labels):
    counts = {l: 0 for l in labels}
    if os.path.isdir(REC_DIR):
        for f in os.listdir(REC_DIR):
            if f.endswith(".npy"):
                parts = f[:-4].rsplit("_", 2)
                if len(parts) == 3 and parts[1] in counts:
                    counts[parts[1]] += 1
    return [counts[l] for l in labels]


def save_recording(rec, name, label_name):
    os.makedirs(REC_DIR, exist_ok=True)
    k = 0
    while os.path.exists(os.path.join(REC_DIR, f"{name}_{label_name}_{k}.npy")):
        k += 1
    fname = f"{name}_{label_name}_{k}.npy"
    np.save(os.path.join(REC_DIR, fname), rec)
    return fname


def stored_recordings(T):
    """(recording, true label name, source) for Replay: own recordings first, else test vectors."""
    out = []
    if os.path.isdir(REC_DIR):
        for f in sorted(os.listdir(REC_DIR)):
            if f.endswith(".npy"):
                a = np.load(os.path.join(REC_DIR, f))
                if a.shape == (T, 6):
                    out.append((a, f[:-4].rsplit("_", 2)[1], f))
    tv = os.path.join(HERE, "test_vectors.npz")
    if not out and os.path.exists(tv):
        d = np.load(tv)
        labels = [str(l) for l in d["labels"]] if "labels" in d else None
        for x, y in zip(d["Xte"], d["yte"]):
            if x.shape == (T, 6):
                out.append((x, labels[y] if labels else str(y), "test set"))
    return out


# ---------------------------------------------------------------- app
class App:
    def __init__(self, args):
        overlay, sensor = None, None
        if args.mode == "mock":
            sensor = MockSensor()
        else:
            from mpu6050 import MPU6050
            if args.mode == "airpen":
                from overlay_loader import load_overlay
                overlay = load_overlay(os.path.join(HERE, "airpen.bit"))
                # --no-sensor: real FPGA, simulated pen (for testing before the sensor arrives)
                sensor = MockSensor() if args.no_sensor else MPU6050(overlay, backend="axi_iic")
            else:
                from pynq.overlays.base import BaseOverlay
                overlay = BaseOverlay("base.bit")
                sensor = MPU6050(overlay, backend="base")
        self.mode = args.mode
        self.sensor = sensor
        self.clf = Classifier(args.mode, overlay, os.path.join(HERE, args.weights))
        secs = getattr(args, "seconds", None)
        if secs:                                  # longer window (the FPGA allows up to 150 steps = 3 s)
            self.clf.T = max(20, min(150, int(round(secs * SAMPLE_RATE_HZ))))
            self.clf.dense_ops = self.clf.T * (N_IN * self.clf.n_hid + self.clf.n_hid * self.clf.n_out)
        self.stream = SensorStream(sensor, self.clf.q["ENC_THRESH"])
        self.busy = threading.Lock()
        self.last_saved = None
        self.auto = False
        self.result, self.result_id = None, 0
        self.trigger = args.trigger
        W2 = self.clf.q["W2"]                   # which class each hidden neuron helps most
        pref = W2.argmax(0)
        self.hid_order = np.lexsort((-W2.max(0), pref)).tolist()
        self.hid_pref = pref.tolist()
        W1 = self.clf.q["W1"]                   # (n_hid, 12): the hidden neurons each input pushes hardest
        self.in_targets = [np.argsort(-W1[:, i])[:6].tolist() for i in range(W1.shape[1])]
        threading.Thread(target=self._auto_loop, daemon=True).start()

    def info(self):
        return dict(mode=self.mode, engine=self.clf.engine, hid_order=self.hid_order,
                    hid_pref=self.hid_pref, in_targets=self.in_targets,
                    enc_thresh=np.asarray(self.clf.q["ENC_THRESH"]).tolist(),
                    labels=self.clf.labels, saved=saved_counts(self.clf.labels),
                    model=self.clf.meta(), auto=self.auto,
                    sensor=dict(accel_lsb_per_g=ACCEL_LSB_PER_G, gyro_lsb_per_dps=GYRO_LSB_PER_DPS))

    def wait_for_motion(self, timeout=15.0):
        """Block until the pen starts moving (same test as hands-free). True if it did."""
        end = time.time() + timeout
        self.waiting = True
        try:
            while time.time() < end:
                _, prog, recent, _ = self.stream.snapshot()
                if recent >= self.trigger:
                    return True
                time.sleep(0.02)
            return False
        finally:
            self.waiting = False

    def capture_and_classify(self, label=None, save=False, name="anon", preroll=0, wait_motion=False):
        if wait_motion:
            if isinstance(self.sensor, MockSensor):   # rehearsal: the simulated pen starts writing now
                self.sensor.on_capture_start(label)
            if not self.wait_for_motion():
                raise RuntimeError("no pen movement within 15 s")
            preroll = max(preroll, 10)            # keep 0.2 s from just before the movement started
        rec = self.stream.record(self.clf.T, label, preroll)
        res = self.clf.run(rec)
        res["samples"] = rec.tolist()
        res["label"] = label
        if save and label is not None:
            res["saved_as"] = self.last_saved = save_recording(rec, name, self.clf.labels[label])
        res["saved"] = saved_counts(self.clf.labels)
        return res

    def publish(self, res):
        self.result, self.result_id = res, self.result_id + 1
        res["id"] = self.result_id

    def _auto_loop(self):
        """Hands-free: when the pen starts moving, record and classify by itself."""
        cooldown_until = 0
        while True:
            time.sleep(0.05)
            if not self.auto or time.time() < cooldown_until:
                continue
            _, prog, recent, _ = self.stream.snapshot()
            if prog is None and recent >= self.trigger and self.busy.acquire(blocking=False):
                try:
                    res = self.capture_and_classify(preroll=10)   # include 0.2 s before the trigger
                    res["auto"] = True
                    self.publish(res)
                except Exception as e:
                    print("hands-free capture failed:", e)
                finally:
                    self.busy.release()
                cooldown_until = time.time() + 1.0


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif self.path == "/api/info":
                self._send(200, app.info())
            elif self.path == "/api/live":
                live, prog, recent, count = app.stream.snapshot()
                self._send(200, dict(samples=live, progress=prog, auto=app.auto, count=count,
                                     waiting=getattr(app, "waiting", False),
                                     sensor_error=app.stream.last_error,
                                     result_id=app.result_id, sensor_errors=app.stream.errors))
            elif self.path == "/api/result":
                self._send(200, app.result or {})
            elif self.path == "/api/recordings.zip":
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    if os.path.isdir(REC_DIR):
                        for f in sorted(os.listdir(REC_DIR)):
                            z.write(os.path.join(REC_DIR, f), "recordings/" + f)
                    z.writestr("recordings/info.json", json.dumps(dict(
                        rate_hz=SAMPLE_RATE_HZ, T=app.clf.T, labels=app.clf.labels)))
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", 'attachment; filename="airpen_recordings.zip"')
                self.send_header("Content-Length", str(buf.tell()))
                self.end_headers()
                self.wfile.write(buf.getvalue())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0) or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                body = {}
            if self.path in ("/api/record", "/api/replay"):
                if not app.busy.acquire(blocking=False):
                    return self._send(409, {"error": "busy (already recording)"})
                try:
                    if self.path == "/api/record":
                        label = body.get("label")
                        label = int(label) if label is not None else None
                        name = "".join(c for c in str(body.get("name") or "anon").lower() if c.isalnum())
                        res = app.capture_and_classify(label, bool(body.get("save")), name or "anon",
                                                       wait_motion=bool(body.get("wait_motion")))
                    else:
                        pool = [p for p in stored_recordings(app.clf.T) if p[1] in app.clf.labels]
                        if not pool:
                            return self._send(400, {"error": "no stored recordings to replay"})
                        rec, true_name, src = random.choice(pool)
                        res = app.clf.run(rec)
                        res.update(samples=rec.tolist(), replay=True, true_label=true_name, source=src,
                                   saved=saved_counts(app.clf.labels))
                    app.publish(res)
                    self._send(200, res)
                except Exception as e:
                    self._send(500, {"error": str(e)})
                finally:
                    app.busy.release()
            elif self.path == "/api/auto":
                app.auto = bool(body.get("on"))
                if hasattr(app.sensor, "auto"):
                    app.sensor.auto = app.auto
                self._send(200, {"auto": app.auto})
            elif self.path == "/api/undo":
                if app.last_saved and os.path.exists(os.path.join(REC_DIR, app.last_saved)):
                    os.remove(os.path.join(REC_DIR, app.last_saved))
                    removed, app.last_saved = app.last_saved, None
                else:
                    removed = None
                self._send(200, {"removed": removed, "saved": saved_counts(app.clf.labels)})
            else:
                self._send(404, {"error": "not found"})

    return H


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["airpen", "base", "mock"], default="airpen")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--weights", default="airpen_weights.npz")
    ap.add_argument("--no-sensor", action="store_true",
                    help="airpen mode with a simulated pen: tests the FPGA before the sensor is wired")
    ap.add_argument("--seconds", type=float, default=None, help="recording window in seconds (max 3)")
    ap.add_argument("--trigger", type=int, default=4,
                    help="hands-free: input spikes in 0.2 s that count as 'pen started moving'")
    args = ap.parse_args()
    app = App(args)
    m = app.clf.meta()
    print(f"AirPen dashboard -- engine: {app.clf.engine}, {len(m['classes'])} classes, "
          f"{m['n_hid']} hidden, {m['seconds']:.1f} s window")
    print(f"open http://<board-ip>:{args.port}  (Ctrl+C to stop)")
    import signal
    # Ctrl+C (or a stop from the web terminal) ends the program at once, even while
    # a background thread is busy talking to the sensor or the FPGA.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: (print("\nstopped"), os._exit(0)))
    ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(app)).serve_forever()
