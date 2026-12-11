"""
train.py -- train the spiking network on a dataset file (runs on a laptop).

    python train.py                                  # simulated data (data/synthetic.npz)
    python train.py --data data/real.npz --augment   # real recordings, with augmentation
    python train.py --hidden 64                      # smaller hidden layer (default 128, the FPGA maximum)

The dataset file holds Xtr, ytr, Xte, yte (raw sensor recordings + labels),
and optionally 'labels' (the class names). The trained float network is saved
to data/airpen_float.pt together with the settings quantize.py needs.
For real recordings, retrain.py does everything in one go.
"""
import argparse

import numpy as np
import torch

from augment import augment
from config import THRESH
from model import train, evaluate, to_tensor
from encoder import encode


def main(args):
    d = np.load(args.data)
    Xtr, ytr, Xte, yte = d["Xtr"], d["ytr"], d["Xte"], d["yte"]
    labels = [str(l) for l in d["labels"]] if "labels" in d else [str(i) for i in range(10)]
    thresh = np.array(THRESH, np.int32) * args.thresh_scale
    print(f"train {len(ytr)}  test {len(yte)}  classes {labels}  window {Xtr.shape[1]} steps")
    # keep 10% of the training recordings aside to pick the best epoch (by 8-bit accuracy),
    # so the test set stays untouched until the final score
    perm = np.random.default_rng(0).permutation(len(ytr))
    va, tr = perm[:len(ytr) // 10], perm[len(ytr) // 10:]
    net = train(Xtr[tr], ytr[tr], Xtr[va], ytr[va], thresh=thresh.astype(np.int32), n_hid=args.hidden,
                n_out=len(labels), epochs=args.epochs, augment=augment if args.augment else None)
    acc, hid = evaluate(net, to_tensor(encode(Xte, thresh)), torch.tensor(yte).long())
    print(f"final test accuracy {acc:.1f}%, hidden spikes per recording {hid:.0f}")
    torch.save(dict(state=net.state_dict(), n_hid=args.hidden, n_out=len(labels),
                    T=int(Xtr.shape[1]), thresh=thresh.astype(np.int32).tolist(), labels=labels,
                    float_acc=acc), args.out)
    print("saved", args.out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/synthetic.npz")
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--hidden", type=int, default=128)
    ap.add_argument("--augment", action="store_true")
    ap.add_argument("--thresh_scale", type=float, default=1.0)
    ap.add_argument("--out", default="data/airpen_float.pt")
    main(ap.parse_args())
