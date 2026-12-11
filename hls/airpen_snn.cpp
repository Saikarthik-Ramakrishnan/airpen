// airpen_snn.cpp -- the AirPen spiking neural network core for the FPGA.
//
// Written in plain C++ so it runs on a laptop (g++) for testing, and Vitis HLS
// turns the same file into hardware. Lines starting with "#pragma HLS" are
// instructions to HLS only; g++ ignores them.
//
// WHAT ONE CALL DOES
//   0. (only if CTRL bit 0 is set) copy the weights into on-chip registers.
//      They stay there between calls, like a loaded program.
//   1. Copy the recording (NSTEPS x 6 sensor readings) into on-chip memory.
//   2. For each time step:
//        encode the 6 readings into spikes ->
//        hidden layer: leak, add, fire ->
//        output layer: leak, add, fire, count.
//   3. Write the spike counts + stats + spike rasters back to DDR.
//   The ARM then picks the class whose output neuron spiked the most.
//
// WHY IT'S "EVENT-DRIVEN"
// Every time step we make a short LIST of the inputs that actually spiked and
// only loop over that list. No spikes = no work. Each spike updates all the
// hidden neurons in the SAME clock cycle (one adder per neuron, side by side).
//
// Must match sw/golden.py bit for bit: tb_airpen_snn.cpp and
// sw/test_core.py check that.

#include "airpen_snn.h"

void airpen_snn(const int32_t in_buf[IN_WORDS], uint32_t out_buf[OUT_WORDS]) {
// m_axi: the core reads/writes these buffers directly in DDR (pynq.allocate)
// s_axilite: control registers (start/done + the two buffer addresses)
#pragma HLS INTERFACE m_axi port = in_buf offset = slave bundle = gmem depth = 4500
#pragma HLS INTERFACE m_axi port = out_buf offset = slave bundle = gmem depth = 919
#pragma HLS INTERFACE s_axilite port = return

    // ---- weights: on-chip, kept between calls ("static") ----
    // Split into separate registers per neuron so a whole row is usable in one cycle.
    static int8_t W1T[N_IN][N_HID_MAX];
    static int8_t W2T[N_HID_MAX][N_OUT_MAX];
#pragma HLS ARRAY_PARTITION variable = W1T complete dim = 2
#pragma HLS ARRAY_PARTITION variable = W2T complete dim = 2

    int32_t enc_th[N_AXES];
    int32_t ref[N_AXES];        // encoder: reading at each axis's last spike
    int32_t mem1[N_HID_MAX];    // hidden neuron membranes (the "buckets")
    int32_t mem2[N_OUT_MAX];    // output neuron membranes
    uint32_t cnt[N_OUT_MAX];    // output spike counts
#pragma HLS ARRAY_PARTITION variable = enc_th complete
#pragma HLS ARRAY_PARTITION variable = ref complete
#pragma HLS ARRAY_PARTITION variable = mem1 complete
#pragma HLS ARRAY_PARTITION variable = mem2 complete
#pragma HLS ARRAY_PARTITION variable = cnt complete

    int16_t samp[T_MAX * N_AXES];                 // the recording, on chip
    uint32_t in_r[T_MAX], out_r[T_MAX];
    uint32_t hid_r[T_MAX][HID_WORDS];
#pragma HLS ARRAY_PARTITION variable = hid_r complete dim = 2

    // ---------- 0. read the small settings ----------
    const int32_t ctrl = in_buf[IN_CTRL];
    int32_t n_steps = in_buf[IN_NSTEPS];
    int32_t n_hid = in_buf[IN_NHID];
    if (n_steps > T_MAX) n_steps = T_MAX;        // never run past the buffers
    if (n_steps < 0) n_steps = 0;
    if (n_hid > N_HID_MAX) n_hid = N_HID_MAX;
    if (n_hid < 0) n_hid = 0;
    const int32_t theta1 = in_buf[IN_THETA1];
    const int32_t theta2 = in_buf[IN_THETA2];
LOAD_ENC:
    for (int a = 0; a < N_AXES; a++) enc_th[a] = in_buf[IN_ENC + a];

    // ---------- 1. (re)load the weights only when asked ----------
    if (ctrl & 1) {
    LOAD_W1:
        for (int i = 0; i < N_IN; i++) {
            for (int n = 0; n < N_HID_MAX; n++) {
#pragma HLS PIPELINE II = 1
                W1T[i][n] = (int8_t)in_buf[IN_W1 + i * N_HID_MAX + n];
            }
        }
    LOAD_W2:
        for (int h = 0; h < N_HID_MAX; h++) {
            for (int o = 0; o < N_OUT_MAX; o++) {
#pragma HLS PIPELINE II = 1
                W2T[h][o] = (int8_t)in_buf[IN_W2 + h * N_OUT_MAX + o];
            }
        }
    }

    // ---------- 2. copy the recording in (one burst) ----------
LOAD_SAMPLES:
    for (int k = 0; k < n_steps * N_AXES; k++) {
#pragma HLS PIPELINE II = 1
#pragma HLS LOOP_TRIPCOUNT min = 600 max = 900 avg = 600
        samp[k] = (int16_t)in_buf[IN_SAMPLES + k];
    }

    uint32_t n_in_spk = 0, n_hid_spk = 0, n_out_spk = 0;
INIT_HID:
    for (int n = 0; n < N_HID_MAX; n++) {
#pragma HLS UNROLL
        mem1[n] = 0;
    }
INIT_OUT:
    for (int o = 0; o < N_OUT_MAX; o++) {
#pragma HLS UNROLL
        mem2[o] = 0;
        cnt[o] = 0;
    }

TIME:
    for (int t = 0; t < n_steps; t++) {
#pragma HLS LOOP_TRIPCOUNT min = 100 max = 150 avg = 100
        // ---------- a. encode one sample into spikes ----------
        uint8_t in_list[N_IN];
        int n_in = 0;
        uint32_t in_mask = 0;
    ENCODE:
        for (int a = 0; a < N_AXES; a++) {
#pragma HLS PIPELINE II = 1
            int32_t x = samp[t * N_AXES + a];
            if (t == 0) {
                ref[a] = x;                            // first sample = starting reference
            } else {
                int32_t diff = x - ref[a];
                if (diff >= enc_th[a]) {               // moved up enough -> UP spike
                    in_list[n_in++] = 2 * a;
                    in_mask |= 1u << (2 * a);
                    ref[a] = x;
                } else if (diff <= -enc_th[a]) {       // moved down enough -> DOWN spike
                    in_list[n_in++] = 2 * a + 1;
                    in_mask |= 1u << (2 * a + 1);
                    ref[a] = x;
                }
            }
        }
        n_in_spk += n_in;
        in_r[t] = in_mask;

        // ---------- b. hidden layer: leak, then add the weights of each input spike ----------
    LEAK_HID:
        for (int n = 0; n < N_HID_MAX; n++) {
#pragma HLS UNROLL
            mem1[n] -= mem1[n] >> LEAK_SHIFT;
        }
    INTEGRATE_HID:
        for (int k = 0; k < n_in; k++) {               // loops ONLY over spikes that happened
#pragma HLS PIPELINE II = 1
#pragma HLS LOOP_TRIPCOUNT min = 0 max = 6 avg = 1
            int i = in_list[k];
            for (int n = 0; n < N_HID_MAX; n++) {      // every hidden neuron at once, one cycle
#pragma HLS UNROLL
                mem1[n] += (int32_t)W1T[i][n] * (1 << FRAC_BITS);
            }
        }

        // ---------- c. hidden neurons that crossed the threshold fire ----------
        uint8_t hid_list[N_HID_MAX];
        int n_hid_fired = 0;
        uint32_t hw[HID_WORDS];
#pragma HLS ARRAY_PARTITION variable = hw complete
    CLEAR_HW:
        for (int w = 0; w < HID_WORDS; w++) {
#pragma HLS UNROLL
            hw[w] = 0;
        }
    FIRE_HID:
        for (int n = 0; n < n_hid; n++) {
#pragma HLS PIPELINE II = 1
#pragma HLS LOOP_TRIPCOUNT min = 64 max = 128 avg = 64
            if (mem1[n] > theta1) {
                mem1[n] -= theta1;                     // reset by subtraction
                hid_list[n_hid_fired++] = n;
                hw[n >> 5] |= 1u << (n & 31);
            }
        }
        n_hid_spk += n_hid_fired;
    STORE_HW:
        for (int w = 0; w < HID_WORDS; w++) {
#pragma HLS UNROLL
            hid_r[t][w] = hw[w];
        }

        // ---------- d. output layer: same thing, fed by the hidden spikes ----------
    LEAK_OUT:
        for (int o = 0; o < N_OUT_MAX; o++) {
#pragma HLS UNROLL
            mem2[o] -= mem2[o] >> LEAK_SHIFT;
        }
    INTEGRATE_OUT:
        for (int k = 0; k < n_hid_fired; k++) {
#pragma HLS PIPELINE II = 1
#pragma HLS LOOP_TRIPCOUNT min = 0 max = 128 avg = 4
            int h = hid_list[k];
            for (int o = 0; o < N_OUT_MAX; o++) {
#pragma HLS UNROLL
                mem2[o] += (int32_t)W2T[h][o] * (1 << FRAC_BITS);
            }
        }
        uint32_t out_mask = 0;
    FIRE_OUT:
        for (int o = 0; o < N_OUT_MAX; o++) {
#pragma HLS UNROLL
            if (mem2[o] > theta2) {
                mem2[o] -= theta2;
                cnt[o]++;
                out_mask |= 1u << o;
            }
        }
        out_r[t] = out_mask;
    }

    // ---------- 3. write everything back for the ARM ----------
WRITE_COUNTS:
    for (int o = 0; o < N_OUT_MAX; o++) {
#pragma HLS PIPELINE II = 1
        out_buf[OUT_COUNTS + o] = cnt[o];
        n_out_spk += cnt[o];
    }
    out_buf[OUT_STATS + 0] = n_in_spk;
    out_buf[OUT_STATS + 1] = n_hid_spk;
    out_buf[OUT_STATS + 2] = n_out_spk;
WRITE_IN_R:
    for (int t = 0; t < n_steps; t++) {
#pragma HLS PIPELINE II = 1
#pragma HLS LOOP_TRIPCOUNT min = 100 max = 150 avg = 100
        out_buf[OUT_IN_R + t] = in_r[t];
    }
WRITE_HID_R:
    for (int t = 0; t < n_steps; t++) {
        for (int w = 0; w < HID_WORDS; w++) {
#pragma HLS PIPELINE II = 1
            out_buf[OUT_HID_R + t * HID_WORDS + w] = hid_r[t][w];
        }
    }
WRITE_OUT_R:
    for (int t = 0; t < n_steps; t++) {
#pragma HLS PIPELINE II = 1
#pragma HLS LOOP_TRIPCOUNT min = 100 max = 150 avg = 100
        out_buf[OUT_OUT_R + t] = out_r[t];
    }
}
