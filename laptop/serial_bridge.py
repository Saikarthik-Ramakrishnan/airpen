"""
serial_bridge.py -- the AirPen dashboard over the micro-USB cable (no Ethernet needed).

Run on the laptop (board on, micro-USB cable plugged in, PuTTY closed):
    python serial_bridge.py
Then the dashboard opens at http://localhost:8000 by itself.

Options:
    --port COM5      use this serial port (normally found by itself)
    --no-sensor      real FPGA, simulated pen (if the sensor isn't wired)

What it does, step by step:
  1. finds the board's USB serial port (the one PuTTY uses) and logs in;
  2. copies serial_agent.py onto the board (so the board always has the latest);
  3. starts it on the board: the board runs the FPGA + sensor as usual;
  4. runs the dashboard web page here on the laptop and carries every request
     over the cable as one line of text.

Needs: Python 3 and pyserial  (pip install pyserial). Nothing else.
"""
import argparse
import base64
import hashlib
import io
import json
import os
import re
import struct
import sys
import threading
import time
import webbrowser
import zlib
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    print("pyserial is missing. Type:  pip install pyserial   and run this again.")
    input("Press Enter to close.")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.path.join(HERE, "recordings")
BOARD_DIR = "/home/xilinx/airpen"
BAUD = 115200


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ------------------------------------------------------------------ serial link
class Link:
    def __init__(self, port):
        self.ser = serial.Serial(port, BAUD, timeout=0.05, write_timeout=5)
        self.text = ""                       # console text (for the login/start-up steps)
        self.tlock = threading.Lock()
        self.pending = {}                    # request id -> [event, reply]
        self.events = deque(maxlen=50)       # unsolicited agent messages (ready, fatal, ...)
        self.wlock = threading.Lock()
        self.next_id = 0
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()

    def write(self, data):
        if isinstance(data, str):
            data = data.encode()
        with self.wlock:
            self.ser.write(data)
            self.ser.flush()

    def _reader(self):
        buf = b""
        while self.alive:
            try:
                chunk = self.ser.read(4096)
            except Exception as e:
                say("serial read failed: %s (is the cable still in?)" % e)
                time.sleep(1)
                continue
            if not chunk:
                continue
            buf += chunk
            with self.tlock:
                self.text = (self.text + chunk.decode("utf-8", "replace"))[-20000:]
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if b"@@" not in line:
                    continue
                msg = unframe(line.strip())
                if msg is None:              # damaged reply: ask the board to send it again
                    m = re.search(rb'"id":(\d+)', line)
                    if m and int(m.group(1)) in self.pending:
                        self.send_frame({"resend": int(m.group(1))})
                    continue
                if "ack" in msg:
                    slot = self.pending.get(msg["ack"])
                    if slot:
                        slot[2].set()
                    continue
                rid = msg.get("id")
                if rid is not None and rid in self.pending:
                    self.pending[rid][1] = msg
                    self.pending[rid][0].set()
                else:
                    self.events.append(msg)
            if len(buf) > 2_000_000:
                buf = b""

    # --- console helpers (before the agent runs)
    def clear(self):
        with self.tlock:
            self.text = ""

    def wait_for(self, patterns, timeout):
        end = time.time() + timeout
        while time.time() < end:
            with self.tlock:
                t = self.text
            for p in patterns:
                if p in t:
                    return p
            time.sleep(0.05)
        return None

    def run(self, cmd, timeout=10):
        """Run a shell command on the board and wait until it has finished."""
        tag = "AP%d" % (int(time.time() * 1000) % 100000)
        self.clear()
        # $((40+2)) is only expanded in the OUTPUT, so the echoed command can't match early
        self.write("%s; echo %s_$((40+2))\r" % (cmd, tag))
        return self.wait_for([tag + "_42"], timeout) is not None

    # --- agent requests
    def send_frame(self, obj):
        try:
            self.write(frame(obj))
        except Exception:
            pass

    def request(self, method, path, body=None, timeout=20, **extra):
        """Send one request to the board and wait for its answer. The board's serial port
        can drop a character, so: every line carries a checksum, the board confirms
        ("ack") each request it got intact, and anything lost is sent again."""
        with self.wlock:
            self.next_id += 1
            rid = self.next_id
        slot = [threading.Event(), None, threading.Event()]   # reply, reply data, ack
        self.pending[rid] = slot
        msg = dict(id=rid, m=method, p=path, **extra)
        if body is not None:
            msg["b"] = body
        try:
            for attempt in range(8):
                self.send_frame(msg)
                if slot[2].wait(0.5) or slot[0].is_set():
                    break
            else:
                return 504, {"error": "the board did not answer (cable?)"}
            end = time.time() + timeout
            while not slot[0].wait(min(2.0, max(0.05, end - time.time()))):
                if time.time() >= end:
                    return 504, {"error": "the board did not answer in time"}
                self.send_frame({"resend": rid})   # in case the answer was lost
            reply = slot[1]
            if "b64" in reply:
                return reply["s"], base64.b64decode(reply["b64"])
            return reply["s"], unpack(reply.get("j"))
        finally:
            self.pending.pop(rid, None)


def frame(obj):
    body = json.dumps(obj, separators=(",", ":")).encode()
    return b"@@" + body + b"#%08x\n" % (zlib.crc32(body) & 0xffffffff)


def unframe(line):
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


def unpack(j):
    if isinstance(j, dict):
        for k in ("in_raster", "hid_raster", "out_raster"):
            v = j.get(k)
            if isinstance(v, dict) and "_bits" in v:
                n = v["_bits"]
                rows = []
                for h in v["rows"]:
                    x = int(h, 16)
                    rows.append([(x >> i) & 1 for i in range(n)])
                j[k] = rows
    return j


# ------------------------------------------------------------------ start-up on the board
def find_port(given):
    if given:
        return [given]
    ports = list(serial.tools.list_ports.comports())
    ftdi = [p.device for p in ports if p.vid == 0x0403 or "USB Serial" in (p.description or "")]
    others = [p.device for p in ports if p.device not in ftdi]
    return ftdi + others


def connect(ports):
    for port in ports:
        say("Trying %s ..." % port)
        try:
            link = Link(port)
        except Exception as e:
            say("  can't open %s: %s" % (port, "in use (close PuTTY)" if "ermission" in str(e) or "ccess" in str(e) else e))
            continue
        for attempt in range(4):
            link.write(b"\x03")                   # stop anything still running (an old agent, a command)
            time.sleep(0.5)
            link.write(b"\r")
            time.sleep(0.3)
            if link.run("true", timeout=3):
                link.run("stty sane", 3)
                return link
            if link.wait_for(["login:"], 1):
                say("  logging in")
                link.clear()
                link.write("xilinx\r")
                if link.wait_for(["assword"], 5):
                    link.write("xilinx\r")
                time.sleep(2)
        say("  no answer on %s" % port)
        link.alive = False
        link.ser.close()
    return None


HEX32 = re.compile(r"\b([0-9a-f]{32})\b")


def board_md5(link, path):
    """md5 of a file on the board (asks again if the answer got damaged)."""
    for _ in range(6):
        link.clear()
        link.write("md5sum %s\r" % path)
        end = time.time() + 3
        while time.time() < end:
            with link.tlock:
                m = HEX32.search(link.text)
                missing = ("%s: No such file" % path) in link.text
            if m:
                return m.group(1)
            if missing:
                return "missing"
            time.sleep(0.05)
        link.write(b"\x03")
        time.sleep(0.3)
    return None


def copy_to_board(link, name):
    """Send one file to the board over the cable.
    The board's serial port can drop a character when it is busy, so:
      - the file goes in small numbered pieces, each into its own file on the board;
      - the board prints each piece's md5; a damaged piece is just written again;
      - only then are the pieces joined, decoded and the whole file checked.
    Nothing that was checked is ever touched again, so a dropped character can only
    cost a retry, never damage what is already there."""
    data = open(os.path.join(HERE, name), "rb").read()
    full = hashlib.md5(data).hexdigest()
    dst = "%s/%s" % (BOARD_DIR, name)
    if board_md5(link, dst) == full:
        say("  %s: already up to date" % name)
        return
    b64 = base64.b64encode(data).decode()
    pieces = [b64[i:i + 128] for i in range(0, len(b64), 128)]
    d = "/tmp/apx%d" % (int(time.time() * 1000) % 10**8)
    for _ in range(5):
        link.clear()
        link.write("mkdir -p %s && echo MK$((40+2))\r" % d)
        if link.wait_for(["MK42"], 3):
            break
    else:
        raise RuntimeError("could not make a folder on the board")
    for k, piece in enumerate(pieces):
        want = hashlib.md5(piece.encode()).hexdigest()
        for attempt in range(12):
            link.clear()
            link.write("printf %%s %s > %s/p%04d; md5sum %s/p%04d\r" % (piece, d, k, d, k))
            got, end = None, time.time() + 3
            while time.time() < end and got is None:      # any md5 printed = the board answered
                time.sleep(0.02)
                with link.tlock:
                    m = HEX32.search(link.text)
                    if m or "No such file" in link.text:
                        got = m.group(1) if m else "missing"
            if got == want:
                break
            if got is None:                     # the line itself got cut: clear it
                link.write(b"\x03")
                time.sleep(0.3)
        else:
            raise RuntimeError("piece %d of %s keeps arriving damaged" % (k, name))
        if k % 20 == 0:
            say("  %s: %d%%" % (name, 100 * k // len(pieces)))
    for _ in range(6):                          # join + decode inside /tmp (safe to repeat)
        link.write("cat %s/p[0-9][0-9][0-9][0-9] > %s/all; base64 -d %s/all > %s/out\r" % (d, d, d, d))
        time.sleep(0.6)
        if board_md5(link, d + "/out") == full:
            break
    else:
        raise RuntimeError("the pieces of %s did not join up correctly" % name)
    # The airpen folder may belong to root (it was unzipped from Jupyter, which runs as
    # root), while the serial console logs in as xilinx: so put the file in place with sudo.
    for _ in range(6):
        link.clear()
        link.write("sudo cp -f %s/out %s\r" % (d, dst))
        if link.wait_for(["assword"], 1.0):
            link.write("xilinx\r")
        time.sleep(0.5)
        if board_md5(link, dst) == full:
            say("  %s: copied" % name)
            return
    raise RuntimeError("could not put %s in place on the board (permission?)" % name)


def start_agent(link, args):
    for _ in range(5):
        link.clear()
        link.write("ls %s/ru*.sh\r" % BOARD_DIR)      # the reply says run.sh; the typed line says ru*.sh
        got = link.wait_for(["%s/run.sh" % BOARD_DIR, "No such file"], 3)
        if got:
            break
    if got != "%s/run.sh" % BOARD_DIR:
        raise RuntimeError("the board has no %s folder with run.sh. Unzip board.zip there first." % BOARD_DIR)

    say("Getting admin rights on the board ...")
    for attempt in range(5):
        tag = "SU%d" % (int(time.time() * 1000) % 100000)
        link.clear()
        link.write("sudo -v; echo %s_$((40+2))\r" % tag)
        got = link.wait_for(["assword", tag + "_42"], 6)
        if got == "assword":
            link.write("xilinx\r")
            got = tag + "_42" if link.wait_for([tag + "_42"], 6) else None
        if got == tag + "_42":
            break
        link.write(b"\x03")
        time.sleep(0.5)
    else:
        raise RuntimeError("could not get admin rights (sudo) on the board")

    if getattr(args, "i2c_test", False):
        say("Copying the I2C test ...")
        copy_to_board(link, "i2c_test.py")
        say("Running the I2C test with PYNQ's own base design (up to ~2 min) ...")
        link.clear()
        link.write("bash %s/run.sh i2c_test.py 2>&1 | grep -v Warning; echo I2CT_$((40+2))\r" % BOARD_DIR)
        shown, end = 0, time.time() + 240
        while time.time() < end:
            time.sleep(0.5)
            with link.tlock:
                t = link.text
            if len(t) > shown:
                sys.stdout.write(t[shown:])
                sys.stdout.flush()
                shown = len(t)
            if "I2CT_42" in t:
                break
        raise SystemExit(0)

    say("Copying the latest board programs over the cable ...")
    copy_to_board(link, "serial_agent.py")
    copy_to_board(link, "mpu6050.py")          # sensor driver with I2C retries
    copy_to_board(link, "dashboard_server.py")   # skipped automatically when already up to date
    if os.path.exists(os.path.join(HERE, "airpen_weights.npz")):
        copy_to_board(link, "airpen_weights.npz")  # the trained network (skipped when already there)

    extra = " --no-sensor" if args.no_sensor else ""
    extra += " --mode %s" % args.mode
    if args.seconds:
        extra += " --seconds %g" % args.seconds
    if args.power_pin is not None:
        extra += " --power-pin %d" % args.power_pin
    say("Starting AirPen on the board (10-20 s; up to 1 min in --mode base) ...")
    for attempt in range(4):
        link.events.clear()
        link.clear()
        link.write("bash %s/run.sh serial_agent.py%s\r" % (BOARD_DIR, extra))
        started = False
        end = time.time() + 190
        while time.time() < end:
            while link.events:
                ev = link.events.popleft()
                if ev.get("fatal"):
                    raise RuntimeError("the board said: " + ev["fatal"])
                if ev.get("status") or ev.get("ready"):
                    started = True
                if ev.get("ready"):
                    code, info = link.request("GET", "/api/info", timeout=15)
                    if code == 200:
                        return info
                    raise RuntimeError("the board started but /api/info failed: %s" % info)
            if not started and time.time() > end - 180:    # nothing after 10 s: the command got damaged
                break
            time.sleep(0.1)
        if started:
            break
        link.write(b"\x03")
        time.sleep(0.5)
    # Show the board program's own log (it records where start-up got stuck)
    say("The board program didn't start in time. Reading its log ...")
    time.sleep(3)
    for _ in range(3):
        link.write(b"\x03")
        time.sleep(0.5)
    link.run("stty sane", 4)
    link.clear()
    link.write("tail -n 40 %s/serial_agent.log | cut -c1-160\r" % BOARD_DIR)
    time.sleep(4)
    with link.tlock:
        log_tail = link.text
    raise RuntimeError("the board program didn't start. Its log says:\n" + log_tail[-4000:])


# ------------------------------------------------------------------ local recordings (.npy)
def save_npy(path, rows):
    rows = [list(map(int, r)) for r in rows]
    shape = (len(rows), len(rows[0]) if rows else 0)
    header = "{'descr': '<i2', 'fortran_order': False, 'shape': (%d, %d), }" % shape
    pad = 16 - (10 + len(header) + 1) % 16
    header = header + " " * (pad % 16) + "\n"
    flat = [max(-32768, min(32767, v)) for r in rows for v in r]
    with open(path, "wb") as f:
        f.write(b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header.encode("latin1"))
        f.write(struct.pack("<%dh" % len(flat), *flat))


# ------------------------------------------------------------------ the local web page
class State:
    def __init__(self, link, info):
        self.link = link
        self.info = info
        self.samples = deque(maxlen=150)
        self.count = 0
        self.live = dict(samples=[], progress=None, auto=False, count=0, result_id=0, sensor_errors=0)
        self.ok = True
        threading.Thread(target=self._poll, daemon=True).start()

    def _poll(self):
        fails = 0
        while True:
            code, j = self.link.request("GET", "/api/live", timeout=3, since=self.count)
            if code == 200 and isinstance(j, dict):
                fails = 0
                if not self.ok:
                    say("Board answering again.")
                self.ok = True
                self.samples.extend(j.get("samples", []))
                self.count = j.get("count", self.count)
                self.live = dict(j, samples=list(self.samples))
            else:
                fails += 1
                if fails == 3:
                    say("Board not answering over the cable ...")
                    self.ok = False
            time.sleep(0.08)


def make_handler(st):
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
            p = self.path
            if p in ("/", "/index.html"):
                with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if p == "/api/live":
                if not st.ok:
                    return self._send(503, {"error": "board not answering"})
                return self._send(200, st.live)
            if p == "/api/recordings.zip":
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    if os.path.isdir(REC_DIR):
                        for f in sorted(os.listdir(REC_DIR)):
                            z.write(os.path.join(REC_DIR, f), "recordings/" + f)
                    m = st.info.get("model", {})
                    z.writestr("recordings/info.json", json.dumps(dict(
                        rate_hz=50, T=m.get("T", 100), labels=st.info.get("labels"))))
                body = buf.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", 'attachment; filename="airpen_recordings.zip"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            code, j = st.link.request("GET", p, timeout=10)
            if p == "/api/info" and code == 200:
                st.info = j
            self._send(code, j)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0) or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                body = {}
            code, j = st.link.request("POST", self.path, body, timeout=40)   # record may wait for the pen
            if code == 200 and isinstance(j, dict):
                if self.path == "/api/record" and j.get("saved_as") and j.get("samples"):
                    os.makedirs(REC_DIR, exist_ok=True)
                    save_npy(os.path.join(REC_DIR, j["saved_as"]), j["samples"])
                if self.path == "/api/undo" and j.get("removed"):
                    try:
                        os.remove(os.path.join(REC_DIR, j["removed"]))
                    except OSError:
                        pass
            self._send(code, j)

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", help="serial port, e.g. COM5 (found automatically if left out)")
    ap.add_argument("--no-sensor", action="store_true", help="real FPGA, simulated pen")
    ap.add_argument("--mode", default="airpen", choices=["airpen", "base", "mock"])
    ap.add_argument("--web-port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--i2c-test", action="store_true", help="only test the sensor with PYNQ's base design")
    ap.add_argument("--seconds", type=float, default=None, help="recording window in seconds (max 3)")
    ap.add_argument("--power-pin", type=int, default=None,
                    help="Arduino digital pin powering the sensor (base mode): lets the board power-cycle it")
    args = ap.parse_args()

    ports = find_port(args.port)
    if not ports:
        say("No serial port found. Is the micro-USB cable plugged into PROG UART, and the board on?")
        return 1
    link = connect(ports)
    if link is None:
        say("The board didn't answer. Check: board ON, LD0-LD3 lit, PuTTY CLOSED, cable in PROG UART.")
        return 1
    say("Connected on %s." % link.ser.port)
    try:
        info = start_agent(link, args)
    except Exception as e:
        say("Problem: %s" % e)
        link.write(b"\x03")
        return 1
    say("Board ready. Engine: %s" % info.get("engine"))
    st = State(link, info)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.web_port), make_handler(st))
    url = "http://localhost:%d" % args.web_port
    say("Dashboard: %s   (keep this window open; Ctrl+C here to stop)" % url)
    say("Recordings you collect are also saved here: %s" % REC_DIR)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        say("Stopping the board program ...")
        try:
            link.write(b"\x03")
            time.sleep(0.5)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
