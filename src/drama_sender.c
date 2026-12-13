#define _GNU_SOURCE
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sched.h>
#include <x86intrin.h>

static inline uint64_t rdtscp_ordered(void) {
    unsigned int aux;
    uint64_t t = __rdtscp(&aux);
    _mm_lfence();
    return t;
}

static inline uint64_t get_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static double calibrate_tsc_ghz(void) {
    uint64_t ns0 = get_ns(), c0 = rdtscp_ordered();
    struct timespec req = {0, 100000000};
    nanosleep(&req, NULL);
    uint64_t c1 = rdtscp_ordered(), ns1 = get_ns();
    return (double)(c1 - c0) / (double)(ns1 - ns0);
}

static int cmp_u64(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

static double measure_pair_ns(volatile uint64_t *a, volatile uint64_t *b, double ghz) {
    uint64_t s[128];
    uint64_t sink = 0;
    for (int i = 0; i < 128; i++) {
        _mm_clflush((const void *)a);
        _mm_clflush((const void *)b);
        _mm_mfence();
        uint64_t t0 = rdtscp_ordered();
        uint64_t va = *a, vb = *b;
        sink ^= (va + vb);
        asm volatile("" : "+r"(sink) :: "memory");
        _mm_lfence();
        s[i] = rdtscp_ordered() - t0;
    }
    qsort(s, 128, sizeof(uint64_t), cmp_u64);
    if (sink == 0xdeadbeefULL) fprintf(stderr, ".");
    return s[64] / ghz;
}

static void sleep_until_ns(uint64_t target_ns) {
    while (1) {
        uint64_t now = get_ns();
        if (now >= target_ns) break;
        uint64_t rem = target_ns - now;
        if (rem > 2000000ULL) {
            struct timespec req;
            uint64_t slp = rem - 1000000ULL;
            req.tv_sec = slp / 1000000000ULL;
            req.tv_nsec = slp % 1000000000ULL;
            nanosleep(&req, NULL);
        } else {
            _mm_pause();
        }
    }
}

typedef struct {
    char magic[4];
    uint32_t width;
    uint32_t height;
    uint32_t start_frame;
    uint32_t num_frames;
} baba_hdr_t;

int main(int argc, char **argv) {
    int cpu = 0;
    const char *in_path = NULL;
    uint64_t data_start_ns = 0;
    uint64_t bit_us = 14;
    uint64_t frame_gap_us = 2000;
    int pause_start = -1, pause_end = -1;
    uint64_t cal_half_ms = 50;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--cpu") == 0 && i + 1 < argc) cpu = atoi(argv[++i]);
        else if (strcmp(argv[i], "--input") == 0 && i + 1 < argc) in_path = argv[++i];
        else if (strcmp(argv[i], "--start-ns") == 0 && i + 1 < argc) data_start_ns = strtoull(argv[++i], NULL, 10);
        else if (strcmp(argv[i], "--bit-us") == 0 && i + 1 < argc) bit_us = strtoull(argv[++i], NULL, 10);
        else if (strcmp(argv[i], "--frame-gap-us") == 0 && i + 1 < argc) frame_gap_us = strtoull(argv[++i], NULL, 10);
        else if (strcmp(argv[i], "--pause-start") == 0 && i + 1 < argc) pause_start = atoi(argv[++i]);
        else if (strcmp(argv[i], "--pause-end") == 0 && i + 1 < argc) pause_end = atoi(argv[++i]);
        else if (strcmp(argv[i], "--cal-half-ms") == 0 && i + 1 < argc) cal_half_ms = strtoull(argv[++i], NULL, 10);
    }
    if (!in_path || data_start_ns == 0) {
        fprintf(stderr, "Usage: %s --input <frames.baba> --start-ns <mono_raw_ns> [--cpu 0] [--bit-us 14] [--frame-gap-us 2000] [--pause-start F0 --pause-end F1]\n", argv[0]);
        return 1;
    }

    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    sched_setaffinity(0, sizeof(set), &set);

    FILE *fp = fopen(in_path, "rb");
    if (!fp) { perror("fopen input"); return 1; }
    baba_hdr_t hdr;
    if (fread(&hdr, sizeof(hdr), 1, fp) != 1 || memcmp(hdr.magic, "BABA", 4) != 0) {
        fprintf(stderr, "[Sender] invalid input header\n");
        fclose(fp);
        return 1;
    }
    uint32_t n_pix = hdr.width * hdr.height;
    uint32_t frame_bytes = (n_pix + 7) / 8;
    size_t total_bytes = (size_t)hdr.num_frames * frame_bytes;
    uint8_t *frames = malloc(total_bytes);
    if (!frames || fread(frames, 1, total_bytes, fp) != total_bytes) {
        fprintf(stderr, "[Sender] failed reading frame payload\n");
        fclose(fp);
        return 1;
    }
    fclose(fp);

    double ghz = calibrate_tsc_ghz();

    // Allocate Sender's private anonymous memory (zero sharing with Receiver)
    size_t sz = 128ULL * 1024 * 1024;
    uint8_t *buf = mmap(NULL, sz, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (buf == MAP_FAILED) { perror("mmap"); return 1; }
    madvise(buf, sz, MADV_HUGEPAGE);
    for (size_t off = 0; off < sz; off += 4096) buf[off] = (uint8_t)(off >> 12);

    // Self-discover a pair of private addresses in the SAME physical DRAM bank, DIFFERENT rows
    // Require 3 consecutive median measurements > 142 ns (~148-152 ns true DDR4 row-conflict pair)
    volatile uint64_t *sa = (volatile uint64_t *)(buf + (4ULL << 20));
    volatile uint64_t *sb = NULL;
    double pair_med = 0.0;
    for (int k = 1; k < 2048; k++) {
        volatile uint64_t *cand = (volatile uint64_t *)(buf + (4ULL << 20) + (size_t)k * 65536ULL);
        double p1 = measure_pair_ns(sa, cand, ghz);
        if (p1 > 142.0) {
            double p2 = measure_pair_ns(sa, cand, ghz);
            double p3 = measure_pair_ns(sa, cand, ghz);
            if (p2 > 142.0 && p3 > 142.0) {
                sb = cand;
                pair_med = (p1 + p2 + p3) / 3.0;
                break;
            }
        }
    }
    if (!sb) {
        fprintf(stderr, "[Sender] failed to find self-conflict same-bank pair\n");
        return 1;
    }

    fprintf(stderr, "[Sender pid=%d cpu=%d] TSC=%.6f GHz, pair_med=%.1f ns, frames=%u (%ux%u, start=%u), bit=%luus, pause=[%d,%d)\n",
            getpid(), cpu, ghz, pair_med, hdr.num_frames, hdr.width, hdr.height, hdr.start_frame, bit_us, pause_start, pause_end);
    fflush(stderr);

    // Phase 1: Calibration square wave (50ms ON / 50ms OFF) until data_start_ns - 200ms
    uint64_t cal_end_ns = data_start_ns - 200000000ULL;
    uint64_t half_ns = cal_half_ms * 1000000ULL;
    uint64_t sink = 0x123456789abcdef0ULL;

    while (1) {
        uint64_t now = get_ns();
        if (now >= cal_end_ns) break;
        uint64_t slot = now / half_ns;
        if ((slot & 1ULL) == 0) {
            for (int k = 0; k < 64; k++) {
                _mm_clflushopt((void *)sa);
                _mm_clflushopt((void *)sb);
                _mm_mfence();
                sink ^= *sa;
                sink ^= *sb;
                asm volatile("" : "+r"(sink) :: "memory");
            }
        } else {
            // Keep Core 0 P-state steady with pure register ALU ops, ZERO DRAM access
            for (int k = 0; k < 256; k++) {
                sink = sink * 6364136223846793005ULL + 1442695040888963407ULL;
                asm volatile("" : "+r"(sink));
            }
        }
    }

    // Brief pre-data quiet guard (200 ms)
    sleep_until_ns(data_start_ns);

    // Phase 2: Transmit Bad Apple frames bit-by-bit via DRAM Row Buffer Conflicts
    uint64_t bit_ns = bit_us * 1000ULL;
    uint64_t frame_ns = (uint64_t)n_pix * bit_ns + frame_gap_us * 1000ULL;

    for (uint32_t f = 0; f < hdr.num_frames; f++) {
        uint64_t f_start = data_start_ns + (uint64_t)f * frame_ns;
        uint64_t f_end = f_start + frame_ns;

        // Genuine negative-control transmission pause: sleep completely, zero DRAM activity!
        if (pause_start >= 0 && (int)f >= pause_start && (int)f < pause_end) {
            if ((int)f == pause_start) {
                fprintf(stderr, "[Sender] entering genuine PAUSE (negative control) at frame %u..%d\n", f, pause_end - 1);
                fflush(stderr);
            }
            sleep_until_ns(f_end);
            if ((int)f == pause_end - 1) {
                fprintf(stderr, "[Sender] resuming transmission at frame %u\n", f + 1);
                fflush(stderr);
            }
            continue;
        }

        const uint8_t *fbuf = frames + (size_t)f * frame_bytes;
        for (uint32_t p = 0; p < n_pix; p++) {
            uint64_t t_end = f_start + (uint64_t)(p + 1) * bit_ns;
            uint8_t bit = (fbuf[p >> 3] >> (p & 7)) & 1;

            if (bit) {
                // Bit 1 (White): hammer same-bank pair (sa, sb) continuously -> Row Conflict
                while (get_ns() < t_end) {
                    _mm_clflushopt((void *)sa);
                    _mm_clflushopt((void *)sb);
                    _mm_mfence();
                    sink ^= *sa;
                    sink ^= *sb;
                    asm volatile("" : "+r"(sink) :: "memory");
                }
            } else {
                // Bit 0 (Black): zero DRAM access, pure register spin keeps P-state steady
                while (get_ns() < t_end) {
                    for (int k = 0; k < 32; k++) {
                        sink = sink * 6364136223846793005ULL + 1442695040888963407ULL;
                        asm volatile("" : "+r"(sink));
                    }
                }
            }
        }
        // Frame gap: keep P-state steady until next frame boundary
        while (get_ns() < f_end) {
            sink = sink * 6364136223846793005ULL + 1442695040888963407ULL;
            asm volatile("" : "+r"(sink));
        }

        if ((f + 1) % 100 == 0 || f + 1 == hdr.num_frames) {
            fprintf(stderr, "[Sender] transmitted %u / %u frames\n", f + 1, hdr.num_frames);
            fflush(stderr);
        }
    }

    if (sink == 0xdeadbeefULL) fprintf(stderr, ".");
    fprintf(stderr, "[Sender] complete.\n");
    free(frames);
    return 0;
}
