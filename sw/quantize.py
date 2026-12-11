"""
quantize.py -- shrink the trained network to 8-bit integers for the FPGA.

WHAT HAPPENS
1. Load the float weights from train.py.
2. For each layer, pick a scale so the biggest weight becomes 127, then round
   every weight to a whole number between -127 and 127 (int8).
3. Scale the firing threshold (1.0 in training) by the same amount, so the
   neuron behaves the same: if every weight gets 100x bigger, the threshold
   must too.
4. Run the integer golden model and compare its accuracy with the float model.
   (A small drop is normal. A big drop means something is wrong.)
5. Export:
     data/airpen_weights.npz   -- THE file the board loads (weights + settings).
                                  Retraining = copy this one file to the board.
     data/test_vectors.npz     -- held-out recordings for the on-board benchmark
     ../hls/weights_packed.txt -- same weights in the FPGA's buffer layout (HLS testbench)
     ../hls/tv_input.txt       -- test recordings (raw sensor ints)
     ../hls/tv_expected.txt    -- the spike counts the core MUST output for them

    python quantize.py                         # after train.py on simulated data
    python quantize.py --data data/real.npz    # after training on real data
"""
import argparse
import datetime
import os

import numpy as np
import torch

import golden
from encoder import encode
from model import AirPenSNN, evaluate, to_tensor, quantize_layer
from pack import pack_params, check_fits

HERE = os.path.dirname(os.path.abspath(__file__))
HLS = os.path.join(HERE, "..", "hls")


def quantize_checkpoint(ck):
    net = AirPenSNN(ck["n_hid"], ck["n_out"])
    net.load_state_dict(ck["state"])
    W1q, th1 = quantize_layer(net.hidden.fc.weight.detach().numpy())   # (n_hid, 12)
    W2q, th2 = quantize_layer(net.output.fc.weight.detach().numpy())   # (n_out, n_hid)
    q = dict(W1=W1q, W2=W2q, THETA1=th1, THETA2=th2,
             ENC_THRESH=np.array(ck["thresh"], np.int32), T=int(ck["T"]),
             labels=np.array(ck["labels"]))
    check_fits(q)
    return net, q


def export(net, q, Xte, yte, out_dir, note="", n_vectors=200, write_hls=True):
    """Check the int8 model, then write every file the board and the HLS testbench need."""
    thresh = q["ENC_THRESH"]
    acc_f, _ = evaluate(net, to_tensor(encode(Xte, thresh)), torch.tensor(yte).long())
    counts, pred, st = golden.run(Xte, q)
    acc_i = 100 * (pred == yte).mean()
    saved = 100 * (1 - st["event_ops"].mean() / st["dense_ops"])
    print(f"float accuracy {acc_f:.1f}%   int8 accuracy {acc_i:.1f}%")
    print(f"THETA1={q['THETA1']}  THETA2={q['THETA2']}  largest |membrane| = {st['mem_peak']} "
          f"(fits in {int(st['mem_peak']).bit_length() + 1}-bit signed)")
    print(f"avg input spikes/rec {st['in_spikes'].mean():.0f}, "
          f"hidden spikes/rec {st['hid_spikes'].mean():.0f}, work skipped {saved:.1f}%")

    meta = dict(float_acc=acc_f, int8_acc=acc_i, work_skipped=saved,
                created=datetime.datetime.now().isoformat(timespec="seconds"), note=note)
    os.makedirs(out_dir, exist_ok=True)
    np.savez(os.path.join(out_dir, "airpen_weights.npz"), **q,
             **{k: np.array(v) for k, v in meta.items()})
    np.savez(os.path.join(out_dir, "test_vectors.npz"), Xte=Xte, yte=yte, labels=q["labels"])

    if write_hls:
        n = min(n_vectors, len(yte))
        np.savetxt(os.path.join(HLS, "weights_packed.txt"), pack_params(q), fmt="%d")
        np.savetxt(os.path.join(HLS, "tv_input.txt"), Xte[:n].reshape(n, -1), fmt="%d")
        with open(os.path.join(HLS, "tv_expected.txt"), "w") as f:
            f.write(f"{counts.shape[1]}\n")                # first line = number of classes
            np.savetxt(f, np.c_[counts[:n], yte[:n]], fmt="%d")
        print(f"wrote {n} HLS test vectors to ../hls/")
    print(f"wrote {out_dir}/airpen_weights.npz and test_vectors.npz")
    return meta


def main(args):
    d = np.load(args.data)
    ck = torch.load(args.model, weights_only=False)
    net, q = quantize_checkpoint(ck)
    export(net, q, d["Xte"], d["yte"], args.out_dir, note=args.data)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/synthetic.npz")
    ap.add_argument("--model", default="data/airpen_float.pt")
    ap.add_argument("--out_dir", default="data")
    main(ap.parse_args())
