#!/usr/bin/env python3
"""
serial_agent.py -- runs ON the board when there is no Ethernet.

The laptop program (serial_bridge.py) starts this through the USB serial cable
(the same cable PuTTY uses). This file then:
  1. starts the normal AirPen dashboard server, but only inside the board
     (on 127.0.0.1, so it needs no network);
  2. reads requests that arrive over the serial cable, one line each:
         @@{"id": 7, "m": "POST", "p": "/api/record", "b": {...}}
  3. passes each request to that server and writes the answer back:
         @@{"id": 7, "s": 200, "j": {...}}
So the laptop shows exactly the same dashboard, just carried over USB.

You never run this by hand: serial_bridge.py copies it to the board and starts it.
To stop it: Ctrl+C in the bridge window (or press Ctrl+C in PuTTY).
"""
import argparse
import base64
import json
import os
import sys
import termios
import threading
import time
import tty
import urllib.error
import urllib.request
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# ---- the serial line carries ONLY our protocol: everything else goes to a log file
_proto_fd = os.dup(1)                     # the real serial console
_in_fd = sys.stdin.fileno()
_log = open(os.path.join(HERE, "serial_agent.log"), "a", buffering=1)
os.dup2(_log.fileno(), 1)
os.dup2(_log.fileno(), 2)
sys.stdout = sys.stderr = _log
_wlock = threading.Lock()


_cache = {}                               # request id -> reply line (for resends)


def frame(obj):
    """One line: @@<json>#<crc32>. The checksum lets each side spot a damaged line."""
    body = json.dumps(obj, separators=(",", ":")).encode()
    return b"@@" + body + b"#%08x\n" % (zlib.crc32(body) & 0xffffffff)


def unframe(line):
    """The JSON object in a line, or None if the line is damaged."""
    i, j = line.find(b"@@"), line.rfind(b"#")
    if i < 0 or j < i:
        return None
    body = line[i + 2:j]
    try:
        if int(line[j + 1:j + 9], 16) != zlib.crc32(body) & 0xffffffff:
            return None
        return json.loads(body)
    except ValueError:
        return None


def send(obj):
    data = frame(obj)
    if "id" in obj and "s" in obj:
        _cache[obj["id"]] = data
        for k in sorted(_cache)[:-60]:
            _cache.pop(k, None)
    write_raw(data)


def write_raw(data):
    with _wlock:
        view = memoryview(data)
        while view:
            n = os.write(_proto_fd, view)
            view = view[n:]


def pack_raster(r):
    """A list of 0/1 rows -> short hex strings (about 8x less to send over the cable)."""
    if not (isinstance(r, list) and r and isinstance(r[0], list)):
        return r
    n = len(r[0])
    if any(v not in (0, 1) for row in r for v in row):
        return r
    width = (n + 3) // 4
    rows = []
    for row in r:
        v = 0
        for i, b in enumerate(row):
            if b:
                v |= 1 << i
        rows.append(format(v, "0%dx" % width))
    return {"_bits": n, "rows": rows}


def pack(j):
    if isinstance(j, dict):
        for k in ("in_raster", "hid_raster", "out_raster"):
            if k in j:
                j[k] = pack_raster(j[k])
    return j


class Agent:
    def __init__(self, port):
        self.base = "http://127.0.0.1:%d" % port
        self.quit = threading.Event()
        self.seen = set()

    def fetch(self, method, path, body):
        data = json.dumps(body or {}).encode() if method == "POST" else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Content-Type", "")

    def handle(self, req):
        rid = req.get("id")
        try:
            code, raw, ctype = self.fetch(req.get("m", "GET"), req["p"], req.get("b"))
            if "json" not in ctype:
                return send({"id": rid, "s": code, "b64": base64.b64encode(raw).decode()})
            j = json.loads(raw or b"{}")
            if req["p"] == "/api/live" and isinstance(j, dict):
                # only the samples the laptop hasn't seen yet
                new = max(0, int(j.get("count", 0)) - int(req.get("since", 0)))
                j["samples"] = j["samples"][-new:] if new else []
            send({"id": rid, "s": code, "j": pack(j)})
        except Exception as e:
            send({"id": rid, "s": 500, "j": {"error": "agent: %s" % e}})

    def serve(self):
        buf = b""
        while not self.quit.is_set():
            try:
                chunk = os.read(_in_fd, 4096)
            except OSError:
                break
            if not chunk or b"\x03" in chunk:          # Ctrl+C from the bridge or PuTTY
                break
            buf += chunk.replace(b"\r", b"\n")
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                req = unframe(line.strip())
                if req is None:
                    continue                    # damaged: the laptop sends it again
                if req.get("quit"):
                    return
                if req.get("ping"):
                    send({"pong": req["ping"]})
                    continue
                if "resend" in req:             # the laptop got a damaged reply
                    if req["resend"] in _cache:
                        write_raw(_cache[req["resend"]])
                    continue
                rid = req.get("id")
                send({"ack": rid})
                if rid in self.seen:            # a repeat of a request already running
                    continue
                self.seen.add(rid)
                threading.Thread(target=self.handle, args=(req,), daemon=True).start()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["airpen", "base", "mock"], default="airpen")
    ap.add_argument("--no-sensor", action="store_true")
    ap.add_argument("--weights", default="airpen_weights.npz")
    ap.add_argument("--trigger", type=int, default=4)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--power-pin", type=int, default=None)
    args = ap.parse_args()
    if args.power_pin is not None:          # read by mpu6050.py when it is imported
        os.environ["AIRPEN_POWER_PIN"] = str(args.power_pin)

    old_tty = termios.tcgetattr(_in_fd) if os.isatty(_in_fd) else None
    printk = None
    try:
        if old_tty is not None:
            tty.setraw(_in_fd)                  # no echo, no line editing: a clean data line
        try:                                    # keep kernel messages off the cable
            printk = open("/proc/sys/kernel/printk").read()
            open("/proc/sys/kernel/printk", "w").write("1")
        except Exception:
            printk = None
        send({"status": "starting"})
        # Watchdog: if start-up hangs, write where every thread is stuck into the log and quit,
        # so the board never stays blocked and the laptop can show the reason.
        import faulthandler
        print("=== start", time.strftime("%H:%M:%S"), sys.argv, flush=True)
        faulthandler.dump_traceback_later(170, exit=True, file=_log)
        try:
            import dashboard_server as ds
            from http.server import ThreadingHTTPServer
            app = ds.App(argparse.Namespace(mode=args.mode, no_sensor=args.no_sensor,
                                            weights=args.weights, trigger=args.trigger,
                                            seconds=args.seconds))
            httpd = ThreadingHTTPServer(("127.0.0.1", args.port), ds.make_handler(app))
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
        except Exception as e:
            import traceback
            traceback.print_exc()
            send({"fatal": "%s: %s" % (type(e).__name__, e)})
            time.sleep(0.5)
            return
        agent = Agent(args.port)
        code, raw, _ = agent.fetch("GET", "/api/info", None)
        faulthandler.cancel_dump_traceback_later()
        print("=== ready", time.strftime("%H:%M:%S"), flush=True)
        send({"ready": True})
        agent.serve()
    finally:
        if printk:
            try:
                open("/proc/sys/kernel/printk", "w").write(printk.split()[0])
            except Exception:
                pass
        if old_tty is not None:
            termios.tcsetattr(_in_fd, termios.TCSADRAIN, old_tty)
        os.write(_proto_fd, b"\r\nAirPen serial agent stopped.\r\n")
        os._exit(0)


if __name__ == "__main__":
    main()
