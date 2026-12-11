#pragma once
#include <stdint.h>

// ======================================================================
// Hardware LIMITS, built into the bitstream. Everything below the limits
// is chosen at run time by the weights file, so retraining with a
// different window length, hidden size or number of classes needs NO
// new Vivado build. (Unused neurons get zero weights: they never fire.)
// Mirrors sw/pack.py -- change both together.
// ======================================================================
#define T_MAX      150   // up to 3 s at 50 Hz
#define N_AXES     6
#define N_IN       12    // 6 axes x (UP, DOWN)
#define N_HID_MAX  128
#define N_OUT_MAX  16
#define HID_WORDS  (N_HID_MAX / 32)   // 4 x 32-bit words per hidden raster row
#define LEAK_SHIFT 4                  // fixed: leak = mem >> 4 (keeps 15/16)
#define FRAC_BITS  4                  // fixed: membrane keeps 4 fraction bits

// ---------------- input buffer layout (int32 words) ----------------
//   [0]  CTRL    bit 0 = 1: copy the weights below into the chip this call.
//                Weights then STAY on chip, so later calls can send 0 and
//                skip reloading (only the recording changes per call).
//   [1]  NSTEPS  time steps in this recording (<= T_MAX)
//   [2]  NHID    hidden neurons in use (<= N_HID_MAX)
//   [3]  THETA1  hidden firing threshold      [4] THETA2 output firing threshold
//   [5..10]      encoder threshold for each of the 6 axes
//   [16..]       W1T[N_IN][N_HID_MAX]      input -> hidden (row = one input wire)
//   [..]         W2T[N_HID_MAX][N_OUT_MAX] hidden -> output (row = one hidden neuron)
//   [..]         samples[T_MAX][N_AXES]    raw sensor readings
#define IN_CTRL     0
#define IN_NSTEPS   1
#define IN_NHID     2
#define IN_THETA1   3
#define IN_THETA2   4
#define IN_ENC      5
#define IN_W1       16
#define IN_W2       (IN_W1 + N_IN * N_HID_MAX)          // 1552
#define IN_SAMPLES  (IN_W2 + N_HID_MAX * N_OUT_MAX)     // 3600
#define IN_WORDS    (IN_SAMPLES + T_MAX * N_AXES)       // 4500

// ---------------- output buffer layout (uint32 words) ----------------
//   [0..15]   spike count of each output neuron (answer = biggest)
//   [16..18]  total input spikes, hidden spikes, output spikes
//   [19..]    input raster:  one word per step, bit i = input wire i spiked
//   [..]      hidden raster: HID_WORDS words per step (neurons 0-31, 32-63, ...)
//   [..]      output raster: one word per step, bit o = output neuron o spiked
// Only the first NSTEPS rows of each raster are written.
#define OUT_COUNTS  0
#define OUT_STATS   N_OUT_MAX                           // 16
#define OUT_IN_R    (OUT_STATS + 3)                     // 19
#define OUT_HID_R   (OUT_IN_R + T_MAX)                  // 169
#define OUT_OUT_R   (OUT_HID_R + HID_WORDS * T_MAX)     // 769
#define OUT_WORDS   (OUT_OUT_R + T_MAX)                 // 919

void airpen_snn(const int32_t in_buf[IN_WORDS], uint32_t out_buf[OUT_WORDS]);
