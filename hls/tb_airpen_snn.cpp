// tb_airpen_snn.cpp -- testbench: does the C++ core agree with the Python golden model?
//
// Loads the packed weights (weights_packed.txt), then feeds every test recording
// from tv_input.txt into airpen_snn() and checks the output spike counts against
// tv_expected.txt. All three files are written by sw/quantize.py.
//
// The weights are sent only with the FIRST recording (CTRL = 1). After that
// CTRL = 0, so this also proves the weights really stay on chip between calls.
//
// One mismatch = a bug in the core. Prints PASS or FAIL and the accuracy.
//   Laptop:     g++ -O2 -std=c++17 -o tb airpen_snn.cpp tb_airpen_snn.cpp && ./tb
//   Vitis HLS:  this same file is the C-simulation testbench (run_hls.tcl).

#include <cstdio>
#include "airpen_snn.h"

static int32_t in_buf[IN_WORDS];
static uint32_t out_buf[OUT_WORDS];

int main() {
    FILE *fw = fopen("weights_packed.txt", "r");
    FILE *fin = fopen("tv_input.txt", "r");
    FILE *fexp = fopen("tv_expected.txt", "r");
    if (!fw || !fin || !fexp) {
        printf("Run this from the hls/ folder (needs weights_packed.txt, tv_input.txt, tv_expected.txt)\n");
        return 1;
    }
    for (int i = 0; i < IN_SAMPLES; i++) {
        if (fscanf(fw, "%d", &in_buf[i]) != 1) { printf("weights_packed.txt too short\n"); return 1; }
    }
    const int n_steps = in_buf[IN_NSTEPS];
    int n_out = 0;   // number of classes = columns in tv_expected.txt minus the label
    if (fscanf(fexp, "%d", &n_out) != 1) { printf("tv_expected.txt is empty\n"); return 1; }

    int n = 0, mismatches = 0, correct = 0;
    unsigned long in_spk = 0, hid_spk = 0;
    while (true) {
        bool ok = true;
        for (int i = 0; i < n_steps * N_AXES; i++) {
            if (fscanf(fin, "%d", &in_buf[IN_SAMPLES + i]) != 1) { ok = false; break; }
        }
        if (!ok) break;
        int expected[N_OUT_MAX], label;
        for (int o = 0; o < n_out; o++) fscanf(fexp, "%d", &expected[o]);
        fscanf(fexp, "%d", &label);

        in_buf[IN_CTRL] = (n == 0) ? 1 : 0;   // send weights only once
        airpen_snn(in_buf, out_buf);

        int best = 0;
        for (int o = 0; o < N_OUT_MAX; o++) {
            int got = (int)out_buf[OUT_COUNTS + o];
            int want = (o < n_out) ? expected[o] : 0;   // unused classes must never fire
            if (got != want) {
                if (mismatches < 5)
                    printf("MISMATCH recording %d class %d: core %d, golden %d\n", n, o, got, want);
                mismatches++;
            }
            if (o < n_out && got > (int)out_buf[OUT_COUNTS + best]) best = o;
        }
        correct += (best == label);
        in_spk += out_buf[OUT_STATS + 0];
        hid_spk += out_buf[OUT_STATS + 1];
        n++;
    }
    printf("%d recordings tested, %d count mismatches vs golden model\n", n, mismatches);
    printf("accuracy %.1f%%, avg input spikes %.0f, avg hidden spikes %.0f\n",
           100.0 * correct / n, (double)in_spk / n, (double)hid_spk / n);
    printf(mismatches == 0 ? "PASS: core matches golden model bit-for-bit\n" : "FAIL\n");
    return mismatches != 0;   // Vitis HLS treats non-zero as a failed C-simulation
}
