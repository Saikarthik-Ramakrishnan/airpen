"""
mpu6050.py -- read the MPU6050 motion sensor from the PYNQ-Z2 (runs ON the board).

The sensor talks I2C: a 2-wire bus (SCL = clock, SDA = data). Every chip on
the bus has an address: the MPU6050's is 0x68 (0x69 if its AD0 pin is high).
To talk to it we
  - WRITE a register number, then a value  (to change a setting), or
  - WRITE a register number, then READ bytes (to get data).
Its 14 data bytes start at register 0x3B: ax, ay, az, temperature, gx, gy, gz,
each a signed 16-bit number, high byte first.

Two ways to reach the I2C pins, depending on which overlay is loaded:
  "axi_iic": our airpen overlay, with an AXI IIC block in the FPGA (final demo)
  "base"   : the stock PYNQ base overlay, through the Arduino-header
             microcontroller (works before our bitstream exists)
The class tries the likely options by itself (both addresses, several I2C
ports) and says clearly what it found.

Quick test:  bash run.sh mpu6050.py            (uses airpen.bit if present, else base)
"""
import os
import struct
import time

from config import ACCEL_LSB_PER_G

ADDRESSES = (0x68, 0x69)
PWR_MGMT_1, SMPLRT_DIV, CONFIG, GYRO_CONFIG, ACCEL_CONFIG, WHO_AM_I = 0x6B, 0x19, 0x1A, 0x1B, 0x1C, 0x75
DATA_START = 0x3B
# Cheap "MPU6050" boards often carry a compatible cousin chip; all share the data registers.
KNOWN_IDS = {0x68: "MPU6050", 0x70: "MPU6500", 0x71: "MPU9250", 0x73: "MPU9255",
             0x98: "ICM20689", 0x12: "ICM20602", 0x19: "MPU6886"}


class _RegPort:
    """I2C by driving the AXI IIC block's registers directly ("dynamic mode", Xilinx PG090).

    PYNQ's own AxiIIC driver is known to fail with "Could not send I2C data" on PYNQ-Z2
    Arduino pins even when the wiring is right (we saw exactly that, while PYNQ's base
    design could see the sensor). Talking to the registers ourselves avoids that driver."""

    ISR, SOFTR, CR, SR, TXF, RXF, RXPIRQ = 0x20, 0x40, 0x100, 0x104, 0x108, 0x10C, 0x120
    BB, RX_EMPTY, TX_EMPTY = 0x04, 0x40, 0x80          # status bits
    NACK, ARB_LOST = 0x02, 0x01                        # interrupt-status bits
    START, STOP = 0x100, 0x200                         # TX FIFO control bits

    def __init__(self, overlay):
        from pynq import MMIO
        names = [k for k in overlay.ip_dict if "iic" in k.lower()]
        if not names:
            raise RuntimeError("no AXI IIC block in this overlay")
        d = overlay.ip_dict[names[0]]
        self.m = MMIO(d["phys_addr"], d.get("addr_range", 0x10000) or 0x10000)
        self.name = f"AXI IIC registers ({names[0]})"
        self.reset()

    def reset(self):
        m = self.m
        m.write(self.SOFTR, 0xA)                      # soft reset
        time.sleep(0.001)
        m.write(self.RXPIRQ, 0x0F)
        m.write(self.CR, 0x02)                        # reset TX FIFO
        m.write(self.CR, 0x01)                        # enable, dynamic mode
        time.sleep(0.0005)

    def _sr(self):
        return self.m.read(self.SR)

    def _clear_isr(self):
        v = self.m.read(self.ISR)
        if v:
            self.m.write(self.ISR, v)                 # bits clear by writing 1 (toggle-on-write)

    def _wait(self, cond, what, timeout=0.03, nack_is_error=True):
        end = time.perf_counter() + timeout
        while not cond():
            if nack_is_error and self.m.read(self.ISR) & (self.NACK | self.ARB_LOST):
                self.reset()
                raise RuntimeError("no ACK from the device (%s)" % what)
            if time.perf_counter() > end:
                self.reset()
                raise RuntimeError("I2C timeout (%s)" % what)

    def _start(self):
        if self._sr() & self.BB or not self._sr() & self.TX_EMPTY:
            self.reset()
        self._clear_isr()

    def write(self, addr, data):
        data = list(data)
        self._start()
        self.m.write(self.TXF, self.START | (addr << 1))
        for b in data[:-1]:
            self.m.write(self.TXF, b & 0xFF)
        self.m.write(self.TXF, self.STOP | (data[-1] & 0xFF))
        self._wait(lambda: (self._sr() & self.TX_EMPTY) and not (self._sr() & self.BB), "write")
        if self.m.read(self.ISR) & self.NACK:
            self.reset()
            raise RuntimeError("no ACK from the device (write)")

    def read(self, addr, n):
        self._start()
        self.m.write(self.TXF, self.START | (addr << 1) | 1)
        self.m.write(self.TXF, self.STOP | n)
        out = bytearray()
        while len(out) < n:
            # Bit 1 of the interrupt status means "no ACK" only before the first byte (the
            # address); at the end of a read the master itself NACKs the last byte, which
            # sets the same bit. So only treat it as an error while waiting for byte 1.
            self._wait(lambda: not (self._sr() & self.RX_EMPTY), "read", nack_is_error=not out)
            out.append(self.m.read(self.RXF) & 0xFF)
        self._wait(lambda: not (self._sr() & self.BB), "read stop", nack_is_error=False)
        return bytes(out)

    def scan(self):
        found = []
        for addr in range(0x08, 0x78):
            try:
                self.read(addr, 1)
                found.append(addr)
            except RuntimeError:
                pass
        return found


class _AxiPort:
    """I2C through our AXI IIC block (PYNQ's AxiIIC driver, polled, no interrupts).

    The polled driver can find the bus still marked "busy" right after a read (it then
    gives up with "Could not send I2C data"). So every transfer is retried: wait a moment,
    reset the IIC block if it is stuck, and try again."""

    SOFTR, CR, SR = 0x40, 0x100, 0x104          # AXI IIC registers (PG090)

    def __init__(self, overlay):
        from pynq.lib.iic import AxiIIC
        names = [k for k in overlay.ip_dict if "iic" in k.lower()]
        if not names:
            raise RuntimeError("no AXI IIC block in this overlay")
        self.dev = AxiIIC(overlay.ip_dict[names[0]])
        self.ffi = getattr(AxiIIC, "_ffi", None)     # the driver's own C-buffer maker
        self.name = f"AXI IIC ({names[0]})"
        self.resets = 0
        self._reset()

    def _reg(self, off, val=None):
        try:
            if val is None:
                return self.dev.read(off)
            self.dev.write(off, val)
        except Exception:
            return None

    def _reset(self):
        """Soft-reset the IIC block and switch it back on (empties its FIFOs, frees the bus)."""
        self._reg(self.SOFTR, 0xA)
        time.sleep(0.001)
        self._reg(self.CR, 0x03)                    # enable + reset the transmit FIFO
        self._reg(self.CR, 0x01)                    # enable
        time.sleep(0.001)

    def _retry(self, what, fn):
        last = None
        for attempt in range(6):
            try:
                out = fn()
                time.sleep(0.0003)                  # let the STOP finish before the next transfer
                return out
            except RuntimeError as e:
                last = e
                time.sleep(0.002 * (attempt + 1))
                if attempt >= 1:
                    self._reset()
                    self.resets += 1
        sr = self._reg(self.SR)
        raise RuntimeError("%s failed after 6 tries (%s; IIC status 0x%s)"
                           % (what, last, "%02x" % sr if sr is not None else "?"))

    def scan(self):
        """Every I2C address (0x08-0x77) that answers a 1-byte read (a read reliably reports 'no answer')."""
        found = []
        for addr in range(0x08, 0x78):
            try:
                buf = self.ffi.new("unsigned char[]", 1) if self.ffi else bytearray(1)
                self.dev.receive(addr, buf, 1, 0)
                found.append(addr)
            except RuntimeError:
                self._reset()
        return found

    def write(self, addr, data):
        def go():
            buf = self.ffi.new("unsigned char[]", bytes(data)) if self.ffi else bytes(data)
            self.dev.send(addr, buf, len(data), 0)
        self._retry("I2C write", go)

    def read(self, addr, n):
        def go():
            if self.ffi:
                buf = self.ffi.new("unsigned char[]", n)
                self.dev.receive(addr, buf, n, 0)
                return bytes(self.ffi.buffer(buf, n))
            buf = bytearray(n)
            self.dev.receive(addr, buf, n, 0)
            return bytes(buf)
        return self._retry("I2C read", go)


class _BasePort:
    """I2C through the base overlay's Arduino microcontroller."""

    def __init__(self, dev, name):
        self.dev, self.name = dev, name

    def write(self, addr, data):
        r = self.dev.write(addr, bytearray(data), len(data))
        if isinstance(r, int) and r != len(data):
            raise RuntimeError("I2C write failed (sent %d of %d bytes)" % (r, len(data)))

    def read(self, addr, n):
        buf = bytearray(n)
        r = self.dev.read(addr, buf, n)
        if isinstance(r, int) and r != n:
            raise RuntimeError("I2C read failed (got %d of %d bytes)" % (r, n))
        return bytes(buf)


def _axi_ports(overlay):
    """Our own register-level driver first, PYNQ's AxiIIC driver as a fallback."""
    for make in (_RegPort, _AxiPort):
        try:
            yield make(overlay)
        except Exception as e:
            print(f"  ({make.__name__} not available: {e})")


POWER_PIN = int(os.environ.get("AIRPEN_POWER_PIN", "-1"))   # Arduino D-pin feeding sensor VCC (-1 = 3.3V pin)
_power = {}


def _sensor_power(lib, on):
    """Switch the sensor's supply when its VCC wire is on an Arduino digital pin (POWER_PIN).
    Turning it off and on again un-sticks an MPU6050 that is holding the I2C bus."""
    if POWER_PIN < 0:
        return False
    g = _power.get("pin")
    if g is None:
        g = _power["pin"] = lib.gpio_open(POWER_PIN)
        g.set_direction(0)                  # 0 = output
    g.write(1 if on else 0)
    return True


def _base_ports(overlay):
    from pynq.lib import MicroblazeLibrary
    _power.clear()
    lib = MicroblazeLibrary(overlay.ARDUINO, ["i2c", "gpio"] if POWER_PIN >= 0 else ["i2c"])
    _power["lib"] = lib
    if POWER_PIN >= 0:
        _sensor_power(lib, False)           # a clean power-up every time we (re)connect
        time.sleep(0.3)
        _sensor_power(lib, True)
        time.sleep(0.15)
        print(f"  sensor power from Arduino pin D{POWER_PIN}: cycled", flush=True)
    tries = [("i2c_open_device(0)", lambda: lib.i2c_open_device(0)),
             ("i2c_open_device(1)", lambda: lib.i2c_open_device(1)),
             ("i2c_open(A4=SDA, A5=SCL)", lambda: lib.i2c_open(18, 19))]
    for name, make in tries:
        try:
            yield _BasePort(make(), "base overlay " + name)
        except Exception as e:
            print(f"  ({name} not available: {e})")


class MPU6050:
    def __init__(self, overlay, backend="axi_iic", verbose=True):
        self.overlay, self.backend, self.verbose = overlay, backend, verbose
        self.recoveries = 0
        self._connect()

    def recover(self):
        """Cheap re-start after the sensor froze and was re-powered: write its settings again
        over the EXISTING I2C link (an MPU6050 wakes up asleep after power returns).
        Deliberately no reconnect: rebuilding PYNQ's I2C helper takes ~30 s of full CPU,
        which made the whole board stop answering."""
        self.recoveries += 1
        self._setup()
        self.read()                                # raises if it still isn't answering

    def _connect(self):
        overlay, backend, verbose = self.overlay, self.backend, self.verbose
        ports = _axi_ports(overlay) if backend == "axi_iic" else _base_ports(overlay)
        self.port = self.addr = None
        for port in ports:
            for addr in ADDRESSES:
                try:
                    # A 2-byte write first: unlike a 1-byte one, the AXI IIC driver reliably
                    # reports "nobody answered" for it. (Writing 0 to PWR_MGMT_1 = wake up.)
                    port.write(addr, [PWR_MGMT_1, 0x00])
                    who = self._who(port, addr)
                except Exception:
                    continue
                if who in (0x00, 0xFF):       # nobody answering: the bus just floats
                    continue
                self.port, self.addr, self.who = port, addr, who
                break
            if self.port:
                break
        if not self.port:
            scan = ""
            if backend == "axi_iic":
                try:
                    found = _RegPort(overlay).scan()
                    scan = (" I2C scan: nothing answered at any address (so no device is reachable on SCL/SDA)."
                            if not found else " I2C scan: devices answering at " +
                            ", ".join("%#04x" % a for a in found) + ".")
                except Exception as e:
                    scan = " (I2C scan failed: %s)" % e
            raise RuntimeError("MPU6050 not answering on I2C (tried 0x68 and 0x69). Check: sensor VCC -> board 3.3V "
                               "(not RST), GND -> GND, SCL -> SCL, SDA -> SDA, and that the board was off while wiring." + scan)
        chip = KNOWN_IDS.get(self.who, "unknown chip (will still try)")
        if verbose:
            print(f"sensor found: {chip}, WHO_AM_I={self.who:#04x}, address {self.addr:#04x}, via {self.port.name}")
        self._setup()

    def _setup(self):
        self.write_reg(PWR_MGMT_1, 0x00)    # wake up (it powers on asleep)
        time.sleep(0.1)
        self.write_reg(CONFIG, 0x03)        # internal low-pass filter ~44 Hz (smooths noise)
        self.write_reg(SMPLRT_DIV, 19)      # 1000 Hz / (1 + 19) = 50 Hz
        self.write_reg(GYRO_CONFIG, 0x08)   # +-500 deg/s (65.5 counts per deg/s) -- fast strokes don't clip
        self.write_reg(ACCEL_CONFIG, 0x08)  # +-4 g       (8192 counts per g)   -- must match sw/config.py
        time.sleep(0.05)

    @staticmethod
    def _who(port, addr):
        port.write(addr, [WHO_AM_I])
        return port.read(addr, 1)[0]

    def write_reg(self, reg, value):
        self.port.write(self.addr, [reg, value])

    def read_reg(self, reg, n):
        self.port.write(self.addr, [reg])
        return self.port.read(self.addr, n)

    def read(self):
        """One sample: (ax, ay, az, gx, gy, gz) as raw signed ints."""
        raw = self.read_reg(DATA_START, 14)
        if raw.count(raw[0]) == len(raw):          # all 0x00 / all 0xFF: nobody really answered
            raise RuntimeError("sensor returned no data (all bytes %#04x)" % raw[0])
        ax, ay, az, _temp, gx, gy, gz = struct.unpack(">7h", raw)
        return ax, ay, az, gx, gy, gz

    def record(self, seconds=2.0, rate_hz=50):
        """Record a window at a steady rate. Returns a list of 6-tuples."""
        n = int(round(seconds * rate_hz))
        period = 1.0 / rate_hz
        out = []
        t_next = time.perf_counter()
        for _ in range(n):
            out.append(self.read())
            t_next += period
            delay = t_next - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
        return out


def selftest(imu, seconds=3.0):
    """Hold still, then move: checks noise, range and the achieved sample rate."""
    import numpy as np
    print("Hold the pen STILL for 3 seconds...")
    t0 = time.perf_counter()
    still = np.array(imu.record(seconds, 50))
    rate = len(still) / (time.perf_counter() - t0)
    acc_g = np.linalg.norm(still[:, :3].mean(0)) / ACCEL_LSB_PER_G
    noise = still.std(0)
    print(f"  sample rate {rate:.1f} Hz (want ~50)")
    print(f"  gravity {acc_g:.2f} g (want ~1.0)")
    print("  noise (raw counts, std):", noise.round(0).astype(int).tolist())
    print("Now MOVE the pen around for 3 seconds...")
    moving = np.array(imu.record(seconds, 50))
    span = moving.max(0) - moving.min(0)
    print("  movement range (raw counts):", span.astype(int).tolist())
    problems = []
    if not 45 <= rate <= 55:
        problems.append(f"sample rate {rate:.0f} Hz instead of 50 (I2C too slow?)")
    if not 0.8 <= acc_g <= 1.2:
        problems.append(f"gravity reads {acc_g:.2f} g instead of ~1 (pen moved, or wrong sensor range)")
    if span.max() <= 2000:
        problems.append("hardly any change while moving (was the pen moved? loose wire?)")
    for p in problems:
        print("  problem:", p)
    print("SENSOR SELFTEST:", "PASS" if not problems else "CHECK (send this output)")
    return not problems


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.exists(os.path.join(here, "airpen.bit")):
        from overlay_loader import load_overlay
        ol, backend = load_overlay(os.path.join(here, "airpen.bit")), "axi_iic"
    else:
        from pynq.overlays.base import BaseOverlay
        ol, backend = BaseOverlay("base.bit"), "base"
    imu = MPU6050(ol, backend=backend)
    selftest(imu)
    print("Live values (Ctrl+C to stop):")
    while True:
        print("ax %6d ay %6d az %6d | gx %6d gy %6d gz %6d" % imu.read())
        time.sleep(0.2)
