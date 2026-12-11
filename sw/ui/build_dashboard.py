"""
build_dashboard.py -- makes pynq/dashboard.html from dashboard_src.html.

The page has to work with no internet (the board and laptop are on a cable),
so the Geist font is pasted into the page itself as base64 text.
Run after editing dashboard_src.html:
    python3 sw/ui/build_dashboard.py
"""
import base64
import os

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "dashboard_src.html"), encoding="utf-8").read()
font = base64.b64encode(open(os.path.join(HERE, "geist.woff2"), "rb").read()).decode()
assert src.count("__GEIST__") == 1
out = os.path.join(HERE, "..", "..", "pynq", "dashboard.html")
with open(out, "w", encoding="utf-8") as f:
    f.write(src.replace("__GEIST__", font))
print("wrote", os.path.normpath(out), f"({os.path.getsize(out) // 1024} KB)")
