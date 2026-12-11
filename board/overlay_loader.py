"""
overlay_loader.py -- load airpen.bit, with a safety net.

Normally PYNQ's Overlay() reads airpen.hwh (Vivado's description of the
design) and sets everything up. Our Vivado (2025) is newer than the one the
PYNQ-Z2 image was built with. If PYNQ ever can't digest the .hwh, this falls
back to "raw mode": it loads the bitstream directly, sets the FPGA clock
(read from the .hwh, 50 MHz by default), and finds each block's address in the .hwh itself. Our drivers only
need those addresses, so everything keeps working.
"""
import os
import xml.etree.ElementTree as ET


def hwh_blocks(hwh_path):
    """{instance name: {"phys_addr", "addr_range", "type"}} for every register block in the .hwh."""
    root = ET.parse(hwh_path).getroot()
    vlnv = {m.get("INSTANCE"): m.get("VLNV") for m in root.iter("MODULE")}
    blocks = {}
    for r in root.iter("MEMRANGE"):
        inst, kind = r.get("INSTANCE"), r.get("MEMTYPE", "")
        if not inst or kind.upper() != "REGISTER":
            continue
        base, high = int(r.get("BASEVALUE"), 16), int(r.get("HIGHVALUE"), 16)
        blocks[inst] = dict(phys_addr=base, addr_range=high - base + 1, type=vlnv.get(inst, ""),
                            fullpath=inst)
    return blocks


def hwh_fclk0(hwh, default=50.0):
    """The PL clock (MHz) the design was built for, read from the .hwh."""
    try:
        for p in ET.parse(hwh).iter("PARAMETER"):
            if p.get("NAME") == "PCW_FPGA0_PERIPHERAL_FREQMHZ":
                return float(p.get("VALUE"))
    except Exception:
        pass
    return default


class RawOverlay:
    def __init__(self, bitpath):
        from pynq import Bitstream, Clocks, DefaultIP
        Bitstream(bitpath).download()
        try:
            Clocks.fclk0_mhz = hwh_fclk0(os.path.splitext(bitpath)[0] + ".hwh")
        except Exception as e:
            print("note: could not set the FPGA clock:", e)
        self.ip_dict = hwh_blocks(os.path.splitext(bitpath)[0] + ".hwh")
        for name, desc in self.ip_dict.items():
            if name.startswith("airpen_snn"):
                setattr(self, name, DefaultIP(desc))
        print("raw mode: blocks found:", {k: hex(v["phys_addr"]) for k, v in self.ip_dict.items()})


def load_overlay(bitpath):
    from pynq import Overlay
    try:
        return Overlay(bitpath)
    except Exception as e:
        print(f"note: PYNQ could not use the .hwh ({type(e).__name__}: {e}); switching to raw mode")
        return RawOverlay(bitpath)
