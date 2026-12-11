"""
retrain.py -- real recordings in, a ready-to-copy weights file out. One command.

    python retrain.py airpen_recordings.zip [more.zip or folders ...]
    python retrain.py rec.zip --fast          # skip threshold search (quicker)
    python retrain.py rec.zip --lopo          # also test on each person the model never saw

WHAT IT DOES
 1. Loads every recording (name_label_k.npy) from the zips/folders.
 2. Checks quality and flags bad takes: pen never moved, sensor maxed out,
    writing cut off at the end. Takes where the pen never moved are left out.
 3. Picks the spike-encoder thresholds: tries a few settings (more or fewer
    spikes) and keeps the one that recognises best on held-out recordings.
 4. Trains the SNN with augmentation (shifted / stretched / tilted copies),
    so a few hundred recordings act like many more.
 5. Measures accuracy two ways:
      - "seen people": new recordings from people who are in the training data
      - "new person":  a person whose recordings were NEVER used in training
        (the honest number for a live demo with an examiner)
 6. Shrinks to 8 bits, checks the C++ FPGA core matches bit-for-bit, and
    writes a release folder with airpen_weights.npz (copy THIS to the board),
    test_vectors.npz, a report and figures.
"""
import argparse
import datetime
import glob
import io
import json
import os
import zipfile
from collections import Counter, defaultdict

import numpy as np
import torch

import golden
from augment import augment
from config import THRESH, N_IN
from encoder import encode
from model import train, evaluate, to_tensor
from quantize import quantize_checkpoint, export
from test_core import run_check

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------------ loading
def load_recordings(sources):
    """-> list of (person, label, array, filename), plus info.json contents if found."""
    recs, info = [], {}

    def add(name, data):
        base = os.path.basename(name)
        if base == "info.json":
            info.update(json.loads(data))
            return
        if not base.endswith(".npy"):
            return
        parts = base[:-4].rsplit("_", 2)
        if len(parts) != 3:
            print("  skipping (name not person_label_k):", base)
            return
        a = np.load(io.BytesIO(data)) if isinstance(data, bytes) else np.load(data)
        recs.append((parts[0].lower(), parts[1], a, base))

    for src in sources:
        if src.endswith(".zip"):
            with zipfile.ZipFile(src) as z:
                for n in z.namelist():
                    add(n, z.read(n))
        else:
            for f in sorted(glob.glob(os.path.join(src, "**", "*"), recursive=True)):
                if os.path.isfile(f):
                    add(f, open(f, "rb").read() if f.endswith(".json") else f)
    return recs, info


def fit_length(a, T):
    """Crop or pad (by holding the last reading) a recording to T steps."""
    if len(a) >= T:
        return a[:T]
    return np.concatenate([a, np.repeat(a[-1:], T - len(a), 0)])


def label_order(labels):
    labs = sorted(set(labels))
    return sorted(labs, key=int) if all(l.isdigit() for l in labs) else labs


# ------------------------------------------------------------------ quality
def quality(X, thresh):
    S = encode(X, thresh)
    spikes = S.sum((1, 2))
    sat = (np.abs(X.astype(np.int32)) >= 32760).sum((1, 2))
    late = S[:, -5:].sum((1, 2))
    flags = []
    for k in range(len(X)):
        f = []
        if spikes[k] < 8:
            f.append("pen never moved")
        if sat[k] > 2:
            f.append("sensor maxed out")
        if late[k] >= 4:
            f.append("writing cut off at the end")
        flags.append(f)
    return spikes, flags


# ------------------------------------------------------------------ splits
def split_seen(y, rng, frac=0.2):
    """Random split, same share of every class in the test part."""
    te = np.zeros(len(y), bool)
    for c in np.unique(y):
        idx = rng.permutation(np.where(y == c)[0])
        te[idx[:max(1, int(round(frac * len(idx))))]] = True
    return ~te, te


_PRETRAINED = {}


def pretrained(thresh, n_hid, n_out):
    """A network first trained on the simulated digits (same thresholds), as a head start."""
    key = (tuple(int(t) for t in thresh), n_hid)
    if n_out != 10:
        return None                      # simulated data only has digits 0-9
    if key not in _PRETRAINED:
        syn = os.path.join(HERE, "data", "synthetic.npz")
        if not os.path.exists(syn):
            import synth_data
            Xs, ys = synth_data.make_dataset(300, seed=1)
            os.makedirs(os.path.dirname(syn), exist_ok=True)
            np.savez_compressed(syn, Xtr=Xs, ytr=ys, Xte=Xs[:10], yte=ys[:10])
        d = np.load(syn)
        net = train(d["Xtr"], d["ytr"], thresh=thresh, n_hid=n_hid, n_out=10, epochs=15, verbose=False)
        _PRETRAINED[key] = net.state_dict()
    return _PRETRAINED[key]


def run_training(Xtr, ytr, Xval, yval, thresh, args, n_out, epochs, verbose=False, init=None):
    return train(Xtr, ytr, Xval, yval, thresh=thresh, n_hid=args.hidden, n_out=n_out,
                 epochs=epochs, augment=augment, seed=args.seed, verbose=verbose,
                 init=init, lr=1e-3 if init is not None else 2e-3)


def acc_of(net, X, y, thresh):
    return evaluate(net, to_tensor(encode(X, thresh)), torch.tensor(y).long())[0]


# ------------------------------------------------------------------ figures
def save_figures(out, q, Xte, yte, labels):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    counts, pred, st = golden.run(Xte, q)
    n = len(labels)
    cm = np.zeros((n, n), int)
    for t, p in zip(yte, pred):
        cm[t, p] += 1
    fig, ax = plt.subplots(figsize=(5.2, 4.6), dpi=150)
    ax.imshow(cm, cmap="Blues")
    ax.set_xticks(range(n), labels)
    ax.set_yticks(range(n), labels)
    ax.set_xlabel("predicted")
    ax.set_ylabel("true")
    for i in range(n):
        for j in range(n):
            if cm[i, j]:
                ax.text(j, i, cm[i, j], ha="center", va="center", fontsize=8,
                        color="white" if cm[i, j] > cm.max() / 2 else "black")
    ax.set_title(f"8-bit SNN, held-out recordings ({100 * (pred == yte).mean():.1f}%)")
    fig.tight_layout()
    fig.savefig(os.path.join(out, "confusion.png"))
    plt.close(fig)

    k = int(np.argmax(st["hid_spikes"]))          # a busy example, for a raster figure
    fig, axs = plt.subplots(3, 1, figsize=(7, 5), dpi=150, sharex=True,
                            gridspec_kw=dict(height_ratios=[12, 30, 10]))
    for ax, R, name, col in zip(axs, [st["in_raster"][k], st["hid_raster"][k], st["out_raster"][k]],
                                ["input", "hidden", "output"], ["tab:green", "tab:purple", "tab:orange"]):
        t, r = np.nonzero(R)
        ax.scatter(t / 50, r, s=4, c=col, marker="s")
        ax.set_ylabel(name)
        ax.set_ylim(-1, R.shape[1])
    axs[2].set_yticks(range(n), labels, fontsize=6)
    axs[2].set_xlabel("time (s)")
    axs[0].set_title(f"spikes for one '{labels[yte[k]]}' (predicted '{labels[pred[k]]}')")
    fig.tight_layout()
    fig.savefig(os.path.join(out, "spike_raster.png"))
    plt.close(fig)


# ------------------------------------------------------------------ main
def main(args):
    rng = np.random.default_rng(args.seed)
    recs, info = load_recordings(args.sources)
    if not recs:
        raise SystemExit("no recordings found")
    T = int(info.get("T") or Counter(len(r[2]) for r in recs).most_common(1)[0][0])
    labels = [str(l) for l in info["labels"]] if info.get("labels") else label_order([r[1] for r in recs])
    lab_idx = {l: i for i, l in enumerate(labels)}
    recs = [r for r in recs if r[1] in lab_idx]
    X = np.stack([fit_length(r[2], T) for r in recs]).astype(np.int16)
    y = np.array([lab_idx[r[1]] for r in recs])
    who = np.array([r[0] for r in recs])
    files = [r[3] for r in recs]
    people = sorted(set(who.tolist()))
    print(f"{len(y)} recordings, {len(people)} people {people}, classes {labels}, {T} steps")

    base_th = np.array(THRESH, np.int64)
    spikes, flags = quality(X, base_th)
    bad = np.array(["pen never moved" in f for f in flags])
    lines = [f"{files[k]}: {', '.join(flags[k])}" for k in range(len(y)) if flags[k]]
    print(f"quality: {len(lines)} flagged, {bad.sum()} left out (pen never moved)")
    table = defaultdict(Counter)
    for p, l in zip(who, y):
        table[p][labels[l]] += 1
    X, y, who = X[~bad], y[~bad], who[~bad]

    # ---- 1. threshold search on a held-out split ----
    tr, va = split_seen(y, rng)
    thresh, search = base_th, []
    if not args.fast:
        print("threshold search (accel scale, gyro scale -> held-out accuracy):")
        for sa in (0.4, 0.7, 1.0):
            for sg in (0.4, 0.7, 1.0):
                th = np.array([THRESH[0] * sa] * 3 + [THRESH[3] * sg] * 3, np.int64)
                net = run_training(X[tr], y[tr], X[va], y[va], th, args, len(labels), args.search_epochs)
                a = max(net.history)
                sp = encode(X[va], th).sum((1, 2)).mean()
                search.append((sa, sg, a, sp))
                print(f"  accel x{sa:.1f}  gyro x{sg:.1f}  -> {a:5.1f}%   ({sp:.0f} input spikes/rec)")
        best = max(search, key=lambda s: (round(s[2], 0), -s[3]))   # best accuracy, then fewer spikes
        thresh = np.array([THRESH[0] * best[0]] * 3 + [THRESH[3] * best[1]] * 3, np.int64)
        print(f"chosen thresholds: {thresh.tolist()}")

    # ---- 2. start from scratch, or from the simulated-data network? (keep whichever wins) ----
    init = None
    pre = None if args.no_pretrain else pretrained(thresh, args.hidden, len(labels))
    if pre is not None:
        a_scratch = max(run_training(X[tr], y[tr], X[va], y[va], thresh, args, len(labels),
                                     args.search_epochs * 2).history)
        a_pre = max(run_training(X[tr], y[tr], X[va], y[va], thresh, args, len(labels),
                                 args.search_epochs * 2, init=pre).history)
        print(f"start from scratch: {a_scratch:.1f}%   start from simulated-data network: {a_pre:.1f}%")
        init = pre if a_pre > a_scratch else None
    start = "simulated-data pretraining" if init is not None else "from scratch"

    # ---- 3. "new person" accuracy ----
    lopo = {}
    if len(people) >= 2:
        held = people if args.lopo else [people[-1]]
        for p in held:
            m = who == p
            if m.all() or not m.any():
                continue
            tr2, va2 = split_seen(y[~m], rng, 0.15)
            net = run_training(X[~m][tr2], y[~m][tr2], X[~m][va2], y[~m][va2], thresh, args,
                               len(labels), args.epochs, init=init)
            lopo[p] = acc_of(net, X[m], y[m], thresh)
            print(f"new-person test: trained without '{p}', accuracy on '{p}' = {lopo[p]:.1f}%")

    # ---- 4. final model: everyone, random held-out split ----
    tr, te = split_seen(y, rng, 0.15)
    fit, va = split_seen(y[tr], rng, 0.12)      # epoch picked on 'va'; 'te' stays untouched for the score
    Xtr_, ytr_ = X[tr], y[tr]
    print(f"final training on {fit.sum()} recordings (+ augmentation), {va.sum()} to pick the epoch, "
          f"{te.sum()} held out for the score")
    net = run_training(Xtr_[fit], ytr_[fit], Xtr_[va], ytr_[va], thresh, args, len(labels), args.epochs,
                       verbose=True, init=init)
    ck = dict(state=net.state_dict(), n_hid=args.hidden, n_out=len(labels), T=T,
              thresh=thresh.astype(np.int32).tolist(), labels=labels)
    net, q = quantize_checkpoint(ck)

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    out = args.out or os.path.join(HERE, f"release_{stamp}")
    note = f"{len(y)} real recordings from {', '.join(people)}"
    meta = export(net, q, X[te], y[te], out, note=note, write_hls=True)
    exact = run_check(os.path.join(out, "airpen_weights.npz"), os.path.join(out, "test_vectors.npz"),
                      verbose=False)
    save_figures(out, q, X[te], y[te], labels)
    torch.save(ck, os.path.join(out, "airpen_float.pt"))

    with open(os.path.join(out, "report.md"), "w") as f:
        f.write(f"# AirPen retraining report ({stamp})\n\n")
        f.write(f"- recordings used: {len(y)} ({bad.sum()} left out: pen never moved)\n")
        f.write(f"- people: {', '.join(people)}\n- classes: {' '.join(labels)}\n- window: {T} steps\n")
        f.write(f"- hidden neurons: {args.hidden}\n- encoder thresholds: {thresh.tolist()}\n")
        f.write(f"- training start: {start}\n\n")
        f.write("## Accuracy (8-bit model, exactly what the FPGA computes)\n\n")
        f.write(f"- seen people, held-out recordings: **{meta['int8_acc']:.1f}%**\n")
        for p, a in lopo.items():
            f.write(f"- new person '{p}' (never in training): **{a:.1f}%**\n")
        f.write(f"- work skipped by event-driven processing: {meta['work_skipped']:.1f}%\n")
        f.write(f"- C++ FPGA core matches golden model bit-for-bit: {'yes' if exact else 'NO'}\n\n")
        if search:
            f.write("## Threshold search\n\n| accel | gyro | accuracy | input spikes/rec |\n|---|---|---|---|\n")
            for sa, sg, a, sp in search:
                f.write(f"| x{sa:.1f} | x{sg:.1f} | {a:.1f}% | {sp:.0f} |\n")
            f.write("\n")
        f.write("## Recordings per person\n\n| person | " + " | ".join(labels) + " |\n|---|" +
                "---|" * len(labels) + "\n")
        for p in sorted(table):
            f.write(f"| {p} | " + " | ".join(str(table[p][l]) for l in labels) + " |\n")
        f.write("\n## Flagged recordings\n\n" + ("\n".join(f"- {l}" for l in lines) if lines else "none") + "\n")
    print(f"\nRELEASE: {out}")
    print(f"  seen-people accuracy {meta['int8_acc']:.1f}%" +
          "".join(f" | new person '{p}' {a:.1f}%" for p, a in lopo.items()))
    print(f"  FPGA core bit-exact: {'PASS' if exact else 'FAIL'}")
    print("  copy airpen_weights.npz (and test_vectors.npz) to the board's airpen folder")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs="+", help="recording zips or folders")
    ap.add_argument("--hidden", type=int, default=128, help="hidden neurons (FPGA allows up to 128)")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--search_epochs", type=int, default=20)
    ap.add_argument("--fast", action="store_true", help="skip the threshold search")
    ap.add_argument("--lopo", action="store_true", help="test on every person left out in turn")
    ap.add_argument("--no_pretrain", action="store_true", help="never start from the simulated-data network")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=None)
    main(ap.parse_args())
