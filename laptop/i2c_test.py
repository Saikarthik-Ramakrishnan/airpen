"""
i2c_test.py -- is the MPU6050 reachable at all? Uses PYNQ's OWN base design
(not the AirPen bitstream), so it separates "sensor/wiring problem" from
"problem in our FPGA design".   Run:  bash run.sh i2c_test.py
"""
import traceback


def scan(read1):
    found = []
    for addr in range(0x08, 0x78):
        try:
            if read1(addr):
                found.append(addr)
        except Exception:
            pass
    return found


def report(name, found):
    if found:
        print("RESULT %s: devices answering at %s" % (name, ", ".join("%#04x" % a for a in found)))
        if 0x68 in found or 0x69 in found:
            print("RESULT %s: the MPU6050 IS reachable (sensor + wiring are fine)" % name)
    else:
        print("RESULT %s: nothing answered" % name)


print("loading PYNQ base overlay ...", flush=True)
from pynq.overlays.base import BaseOverlay
base = BaseOverlay("base.bit")
print("iic blocks in base overlay:", [k for k in base.ip_dict if "iic" in k.lower()], flush=True)

# 1. Arduino I/O processor (PYNQ's tested route to the shield SCL/SDA pins)
try:
    from pynq.lib import MicroblazeLibrary
    print("compiling the Arduino I2C helper (takes ~30 s) ...", flush=True)
    lib = MicroblazeLibrary(base.ARDUINO, ["i2c"])
    for dev_id in (0, 1):
        try:
            dev = lib.i2c_open_device(dev_id)
        except Exception as e:
            print("i2c device %d: not available (%s)" % (dev_id, e))
            continue

        def read1(addr, dev=dev):
            buf = bytearray(1)
            return dev.read(addr, buf, 1) == 1
        report("Arduino IOP i2c %d" % dev_id, scan(read1))
except Exception:
    print("Arduino IOP test could not run:")
    traceback.print_exc()

# 2. any AXI IIC the ARM can reach directly in the base overlay
try:
    from pynq.lib.iic import AxiIIC
    for k in base.ip_dict:
        if "iic" in k.lower():
            try:
                dev = AxiIIC(base.ip_dict[k])
            except Exception as e:
                print("%s: can't open (%s)" % (k, e))
                continue

            def read1(addr, dev=dev):
                buf = AxiIIC._ffi.new("unsigned char[]", 1)
                dev.receive(addr, buf, 1, 0)
                return True
            report(k, scan(read1))
except Exception:
    traceback.print_exc()
print("I2C TEST FINISHED")
