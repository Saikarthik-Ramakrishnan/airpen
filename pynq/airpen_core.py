"""
airpen_core.py -- Python driver for the AirPen FPGA core (runs ON the board).

How the ARM uses the core, step by step:
  1. Reserve two buffers in shared DDR memory (pynq.allocate):
       in_buf  = settings + weights + one recording
       out_buf = spike counts + stats + spike rasters
  2. Write both buffer addresses into the core's control registers, once.
  3. Per recording: copy it into in_buf, flush() it out of the ARM cache so
     the core can see it, write 1 to register 0x00 (start), wait until the
     core says it is finished, invalidate() so the ARM re-reads fresh memory,
     then read out_buf.

The weights travel to the chip only with the first recording after
load_weights() (CTRL bit 0). After that they stay on chip, so each call only
moves the recording. A retrained network is just a new airpen_weights.npz:
call load_weights() again. No new bitstream needed.
"""
import time

import numpy as np
from pynq import allocate

from pack import (IN_SAMPLES, IN_WORDS, IN_CTRL, OUT_WORDS, check_fits, pack_params,
                  pack_samples, unpack_out)

# Fallback register offsets (Vitis HLS layout: 0x00 control, 0x10/0x14 = in_buf
# address low/high, 0x1C/0x20 = out_buf address low/high). Only used if the
# register map from the .hwh doesn't name the registers.
_FALLBACK = {"in_buf": 0x10, "out_buf": 0x1C}
AP_START, AP_DONE, AP_IDLE = 0x1, 0x2, 0x4


def _addr(buf):
    a = getattr(buf, "device_address", None)        # PYNQ v2.7+
    return a if a is not None else buf.physical_address


class AirPenCore:
    def __init__(self, overlay, weights="airpen_weights.npz"):
        names = sorted(k for k in overlay.ip_dict if k.startswith("airpen_snn"))
        if not names:
            raise RuntimeError(f"no airpen_snn block in this overlay; it has {list(overlay.ip_dict)}")
        self.ip = getattr(overlay, names[0])
        self.in_buf = allocate(shape=(IN_WORDS,), dtype=np.int32)
        self.out_buf = allocate(shape=(OUT_WORDS,), dtype=np.uint32)
        self.reg_style = None
        self._set_addr("in_buf", _addr(self.in_buf))
        self._set_addr("out_buf", _addr(self.out_buf))
        self.load_weights(weights)

    def _set_addr(self, name, addr):
        regs = []
        try:
            rm = self.ip.register_map
            regs = [r for r in dir(rm) if r.startswith(name)]
        except Exception:
            rm = None
        if name + "_1" in regs:            # address split into low / high 32-bit halves
            setattr(rm, name + "_1", addr & 0xFFFFFFFF)
            setattr(rm, name + "_2", addr >> 32)
            self.reg_style = "register_map (_1/_2)"
        elif name in regs:                 # one 64-bit register
            setattr(rm, name, addr)
            self.reg_style = "register_map (64-bit)"
        else:                              # raw offsets from the HLS driver header
            off = _FALLBACK[name]
            self.ip.write(off, addr & 0xFFFFFFFF)
            self.ip.write(off + 4, addr >> 32)
            self.reg_style = "raw offsets"

    def load_weights(self, weights):
        q = dict(np.load(weights)) if isinstance(weights, str) else dict(weights)
        self.n_hid, self.n_out, self.T = check_fits(q)
        self.q = q
        self.labels = [str(l) for l in q["labels"]] if "labels" in q else [str(i) for i in range(self.n_out)]
        self.in_buf[:IN_SAMPLES] = pack_params(q, reload=True)
        self._reload_pending = True

    def classify(self, recording):
        """recording: (T, 6) raw ints -> dict with digit/label, counts, rasters, timing."""
        rec = np.asarray(recording)
        if rec.shape != (self.T, 6):
            raise ValueError(f"recording has shape {rec.shape}, this network expects ({self.T}, 6)")
        self.in_buf[IN_SAMPLES:] = pack_samples(rec)
        self.in_buf[IN_CTRL] = 1 if self._reload_pending else 0
        self.in_buf.flush()                          # ARM cache -> DDR, so the core sees it
        t0 = time.perf_counter()
        self.ip.write(0x00, AP_START)
        while True:
            v = self.ip.read(0x00)
            # finished = "done" flag, or start accepted (bit 0 cleared) and idle again
            if (v & AP_DONE) or ((v & AP_START) == 0 and (v & AP_IDLE)):
                break
            if time.perf_counter() - t0 > 1.0:
                raise TimeoutError(f"core did not finish within 1 s (control register = {v:#x})")
        t1 = time.perf_counter()
        self._reload_pending = False
        self.out_buf.invalidate()                    # make the ARM read fresh DDR
        r = unpack_out(self.out_buf, self.T, self.n_hid, self.n_out)
        r["digit"] = int(np.argmax(r["counts"]))
        r["label"] = self.labels[r["digit"]]
        r["core_ms"] = (t1 - t0) * 1e3               # includes Python's polling overhead
        return r
