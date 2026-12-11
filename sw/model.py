"""
model.py -- the spiking network and how it is trained (laptop side).

THE NETWORK
  12 input wires (spikes from encoder.py)
     -> N hidden LIF neurons (64 by default, the FPGA allows up to 128)
     -> one output LIF neuron per class (10 digits, the FPGA allows up to 16)
  Answer = the output neuron that fired the most spikes in the window.

ONE LIF NEURON, EACH TIME STEP (exactly what the FPGA does):
  1. leak:      mem = mem - mem/16           (the bucket slowly drains)
  2. integrate: mem = mem + weights of every input that spiked this step
  3. fire:      if mem > threshold: send a spike, and mem = mem - threshold

HOW IT LEARNS
A spike is a yes/no jump with no slope, but gradient descent needs a slope.
snnTorch's "surrogate gradient" pretends the jump is a smooth S-curve only
while learning. The forward pass always uses real spikes.
"""
import copy

import numpy as np
import torch
import torch.nn as nn
from snntorch import surrogate

from config import N_IN, BETA, THRESH
from encoder import encode

spike_fn = surrogate.fast_sigmoid(slope=10)


def fake_quant(W):
    """Round weights to the int8 grid the FPGA uses, but let gradients pass straight through
    (quantization-aware training: the network learns to work with rounded weights)."""
    s = 127.0 / W.detach().abs().max().clamp_min(1e-8)
    return W + (torch.round(W * s) / s - W).detach()


class LIFLayer(nn.Module):
    """A fully connected layer of leaky integrate-and-fire neurons (threshold = 1.0)."""

    def __init__(self, n_in, n_out):
        super().__init__()
        self.fc = nn.Linear(n_in, n_out, bias=False)   # no bias: silence in -> silence out
        self.qat = False                               # True = use int8-rounded weights

    def forward(self, spk_in_seq):                     # (T, B, n_in)
        W = fake_quant(self.fc.weight) if self.qat else self.fc.weight
        mem = torch.zeros(spk_in_seq.shape[1], self.fc.out_features)
        out = []
        for s in spk_in_seq:
            mem = BETA * mem + s @ W.T                 # leak + integrate
            spk = spike_fn(mem - 1.0)                  # fire if mem > 1.0
            mem = mem - spk * 1.0                      # reset by subtraction
            out.append(spk)
        return torch.stack(out)


class AirPenSNN(nn.Module):
    def __init__(self, n_hid=64, n_out=10):
        super().__init__()
        self.hidden = LIFLayer(N_IN, n_hid)
        self.output = LIFLayer(n_hid, n_out)

    def forward(self, spikes):                         # (B, T, 12)
        h = self.hidden(spikes.transpose(0, 1))
        o = self.output(h)
        return o.sum(0), h                             # output spike counts, hidden spikes


def to_tensor(S):
    return torch.tensor(S, dtype=torch.float32)


def quantize_layer(W):
    """float weights -> (int8 weights, threshold in membrane units). Same rule as the FPGA export."""
    from config import WEIGHT_BITS, FRAC_BITS
    qmax = 2 ** (WEIGHT_BITS - 1) - 1
    scale = qmax / np.abs(W).max()
    Wq = np.clip(np.round(W * scale), -qmax, qmax).astype(np.int8)
    return Wq, int(round(1.0 * scale * 2 ** FRAC_BITS))


def to_int8(net, thresh):
    W1q, th1 = quantize_layer(net.hidden.fc.weight.detach().numpy())
    W2q, th2 = quantize_layer(net.output.fc.weight.detach().numpy())
    return dict(W1=W1q, W2=W2q, THETA1=th1, THETA2=th2, ENC_THRESH=np.asarray(thresh, np.int32))


def int8_accuracy(net, X, y, thresh):
    """Accuracy of the exact integer model the FPGA runs (golden.py)."""
    import golden
    _, pred, _ = golden.run(X, to_int8(net, thresh))
    return 100 * float((pred == np.asarray(y)).mean())


@torch.no_grad()
def evaluate(net, S, y):
    """Accuracy (%) and average hidden spikes per recording."""
    net.eval()
    accs, hid = [], []
    for i in range(0, len(y), 256):
        counts, h = net(S[i:i + 256])
        accs.append((counts.argmax(1) == y[i:i + 256]).float())
        hid.append(h.sum((0, 2)))
    return 100 * torch.cat(accs).mean().item(), torch.cat(hid).mean().item()


def train(Xtr, ytr, Xval=None, yval=None, thresh=None, n_hid=64, n_out=10, epochs=30,
          augment=None, seed=0, lr=2e-3, verbose=True, init=None, qat_frac=0.25):
    """Train on raw recordings Xtr (N, T, 6) int16.
    augment: function(X, rng) -> new X, applied fresh every epoch (before encoding,
             so the encoder sees realistic variations, like the FPGA would).
    init:    optional state_dict to start from (fine-tuning).
    qat_frac: the last part of training uses int8-rounded weights (quantization-aware).
    With validation data, the epoch kept is the one whose 8-bit (FPGA) accuracy is best.
    Returns that network (or the last one without validation data)."""
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    net = AirPenSNN(n_hid, n_out)
    if init is not None:
        net.load_state_dict(init)
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs)
    lossf = nn.CrossEntropyLoss()
    ytr_t = torch.tensor(ytr).long()
    Sval = to_tensor(encode(Xval, thresh)) if Xval is not None else None
    yval_t = torch.tensor(yval).long() if yval is not None else None
    S_fixed = None if augment else to_tensor(encode(Xtr, thresh))

    best, best_acc, history = None, -1.0, []
    qat_from = int(round(epochs * (1 - qat_frac)))
    for ep in range(epochs):
        S = to_tensor(encode(augment(Xtr, rng), thresh)) if augment else S_fixed
        net.hidden.qat = net.output.qat = ep >= qat_from
        net.train()
        perm = torch.randperm(len(ytr_t))
        tot = 0.0
        for i in range(0, len(perm), 64):
            b = perm[i:i + 64]
            counts, h = net(S[b])
            # spike counts act as scores; a small penalty keeps hidden spikes sparse
            loss = lossf(counts * 0.5, ytr_t[b]) + 1e-4 * h.sum() / len(b)
            opt.zero_grad()
            loss.backward()
            opt.step()
            tot += loss.item() * len(b)
        sched.step()
        if Sval is not None:
            acc, hid = evaluate(net, Sval, yval_t)
            acc8 = int8_accuracy(net, Xval, yval, thresh if thresh is not None else THRESH)
            history.append(acc8)
            if acc8 >= best_acc:
                best_acc, best = acc8, copy.deepcopy(net.state_dict())
            if verbose:
                print(f"  epoch {ep + 1:3d}  loss {tot / len(ytr_t):.3f}  val acc {acc:5.1f}% "
                      f"(8-bit {acc8:5.1f}%)  hidden spikes/rec {hid:.0f}{'  [int8-aware]' if net.hidden.qat else ''}")
        elif verbose:
            print(f"  epoch {ep + 1:3d}  loss {tot / len(ytr_t):.3f}")
    if best is not None:
        net.load_state_dict(best)
    net.hidden.qat = net.output.qat = False
    net.history = history
    return net
