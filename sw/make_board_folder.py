"""make_board_folder.py -- assemble ../board/: everything the PYNQ board needs, in one folder."""
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
OUT = os.path.join(ROOT, "board")
shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT)
for f in os.listdir(os.path.join(ROOT, "pynq")):
    if f.endswith((".py", ".html", ".sh")):
        shutil.copy(os.path.join(ROOT, "pynq", f), OUT)
for f in ["config.py", "encoder.py", "golden.py", "pack.py", "synth_data.py"]:
    shutil.copy(os.path.join(HERE, f), OUT)
for f in ["airpen_weights.npz", "test_vectors.npz"]:
    shutil.copy(os.path.join(HERE, "data", f), OUT)
print("board/ contains:", sorted(os.listdir(OUT)))

# board.zip: the same files at the top level, for Jupyter's Upload button + "python3 -m zipfile -e board.zip airpen"
import zipfile
with zipfile.ZipFile(os.path.join(ROOT, "board.zip"), "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted(os.listdir(OUT)):
        z.write(os.path.join(OUT, f), f)
print("board.zip written")
