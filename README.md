# Bad Apple!! via Physical DRAM Row-Buffer Conflicts (DRAMA)

Hardware microarchitecture experiment reproducing the physical DRAM row-buffer conflict mechanism from Pessl et al., *DRAMA: Exploiting DRAM Addressing for Cross-CPU Attacks* (USENIX Security 2016).

Two isolated processes running on separate physical CPU cores (`Core 0` and `Core 2`) with zero network, zero shared memory, zero shared volumes, and zero IPC transmit and reconstruct all **6,570 frames** of *Bad Apple!!* (`120 × 90`, uncompressed binary bitstream, 70,956,000 bits total) solely through **DDR4 Row Hit vs. Row Conflict** access-latency differences inside a shared physical DRAM bank.

![Hardware Verification Report](docs/badapple-drama-proof.jpg)

---

## 1. Experiment Scope & Disclosure

- **Channel Type**: Active covert channel (the sender intentionally modulates memory accesses to a physical DRAM bank; the receiver measures load latency on its own private memory).
- **Hardware Platform**:
  - CPU: Intel Core i5-8265U (4 physical cores / 8 threads; L1d `4 × 32 KiB`, L2 `4 × 256 KiB`, L3 `6 MiB`)
  - Memory: Samsung DDR4-2400 asymmetric dual-channel (`8 GB 1Rx8 M471A1K43BB1-CTD`, 16 banks + `16 GB 2Rx8 M471A2K43DB1-CTD`, 32 banks; **48 physical DRAM banks** total)
- **Virtualization & Isolation Boundary**:
  - Host OS: Windows 11 (Build 26100)
  - Guest Layer: WSL2 Hyper-V lightweight VM (`Linux 5.15.167.4-microsoft-standard-WSL2`), where guest memory maps via Intel EPT onto the host's shared physical DDR4 DIMMs and memory controller.
  - Process Isolation: Two separate Linux `unshare --net --ipc --pid --uts --mount --fork` containers inside WSL2, each with private `tmpfs` mounts on `/dev/shm` and `/tmp` and mutually hidden working directories via empty bind mounts, pinned via `taskset` to distinct physical cores (`Core 0 / cpu0` vs. `Core 2 / cpu4`, unshared L1/L2 caches).
  - Synchronization: Both containers receive only a future `CLOCK_MONOTONIC_RAW` start timestamp at launch (`+18 s`), with zero runtime IPC.
- **Acquisition Rate & Playback Speed**:
  - Frame resolution: `120 × 90 = 10,800` pixels/frame (uncompressed 1 bit/pixel).
  - Bit period: `18 µs/bit` (`55.6 kbps`), plus `2 ms` inter-frame gap (`0.1964 s/frame`, actual acquisition rate **~5.09 fps**).
  - Video playback: Offline frame-aligned synthesis at `30 fps` (**~5.89×** time acceleration relative to real-time capture).
  - Colormap: Single global fixed differential scale `[0 ns .. +60 ns]` relative to the same-microsecond different-bank Row Hit baseline, with zero per-frame normalization or AGC.

---

## 2. Physical Mechanism & Three Mandatory Proofs

1. **Mandatory Cache Flushing (`clflush + mfence`)**:
   - Measured cache baselines on this platform (including `rdtscp + lfence` serialization overhead): **L1 hit = 16.7 ns**, **L3 hit = 25.0 ns**.
   - Before every single latency measurement, the receiver executes `_mm_clflush` + `_mm_mfence` to evict the target cache line from L1, L2, and L3, forcing every load to reach physical DDR4.
2. **Bimodal Physical DRAM Latency & Different-Bank Negative Control**:
   - During the initial calibration pilot, the receiver scans 56 private-memory candidate pages covering all 48 physical banks without shared memory or address exchange, uniquely locking onto the physical bank contending with the sender (calibration median shift `+88.9 ns` on `Bank[14]` in the 15 s control run).
   - Over `n = 20,000` single-load samples per state (`data/spike450_cal.json`):
     - Same physical bank (`Bank[14]`): **Row Hit p50 = 92 ns** vs. **Row Conflict p50 = 137 ns** (both far above the 25.0 ns L3 ceiling).
     - Different physical bank (`Bank[16]`, interleaved within the same microsecond): **Sender OFF p50 = 93 ns** vs. **Sender ON p50 = 94 ns** (`+1.0 ns` difference), ruling out L3 cache, memory-bus, or CPU/Uncore DVFS crosstalk.
   - Interleaving each target-bank probe with a verified different-bank probe breaks Intel IMC FR-FCFS row-hit starvation and provides a simultaneous Row Hit baseline (`Δt = t_target - t_ctrl`).
3. **Genuine Mid-Transmission Pause Negative Control**:
   - During a 15.0 s control run (`F 1650–2099`, 450 frames), the sender performs a genuine `nanosleep` pause for 5.5 s (`5.0–10.5 s`, zero DRAM accesses).
   - Conflict latency immediately returns to the Row Hit baseline (`Δt = 0.0 ns`), and under the fixed `[0 .. +60 ns]` colormap the reconstructed image drops to dark low-latency baseline noise. Upon resuming transmission (`10.5–15.0 s`), accuracy immediately returns from `PAUSED` to **98.41%**.

---

## 3. Full 6,570-Frame Acquisition Summary

All 6,570 frames (`70,956,000` raw bits, `283.82 MB` measured raw nanosecond capture) were acquired across 7 consecutive chunks (`~25.0 min` pure acquisition time, `29.0 min` total wall time including chunk verification and one automatic retry on Chunk 6 when attempt 1 locked a weaker same-bank-group delta of `+9.44 ns`). Each chunk independently discovered and locked a distinct physical DDR4 bank through blind cross-container pilot calibration.

| Chunk | Frame Range | Locked Bank | Ctrl Bank | Pilot Δt (ns) | Valid Pixels | Row Hit p50 (ns) | Row Conflict p50 (ns) | Bit 1 Δt (ns) | Pixel Accuracy | BER |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 0 | 0–999 | Bank[42] | Bank[32] | +88.33 | 98.085% | 94.4 | 171.1 | +76.1 | 98.434% | 1.566% |
| 1 | 1000–1999 | Bank[23] | Bank[0] | +88.33 | 98.113% | 93.3 | 170.0 | +75.0 | 98.640% | 1.360% |
| 2 | 2000–2999 | Bank[10] | Bank[0] | +88.89 | 98.192% | 95.0 | 170.0 | +76.1 | 97.564% | 2.436% |
| 3 | 3000–3999 | Bank[41] | Bank[1] | +83.89 | 98.290% | 93.9 | 140.6 | +52.8 | 96.712% | 3.288% |
| 4 | 4000–4999 | Bank[12] | Bank[5] | +46.67 | 98.436% | 94.4 | 163.3 | +67.7 | 97.709% | 2.291% |
| 5 | 5000–5999 | Bank[13] | Bank[3] | +89.45 | 98.312% | 93.9 | 166.7 | +72.3 | 98.469% | 1.531% |
| 6 | 6000–6569 | Bank[26] | Bank[1] | +38.89 | 98.315% | 93.3 | 167.8 | +72.2 | 98.569% | 1.431% |
| **Total** | **0–6569** | **7 banks** | — | — | **98.245%** | **94.4** | **166.7** | **+71.1** | **97.977%** | **2.023%** |

All per-chunk calibration histograms (`data/chunk_00_cal.json` .. `data/chunk_06_cal.json`), the 15 s pause negative-control calibration histogram (`data/spike450_cal.json`), and the aggregated metrics (`data/full6570_summary.json`) are included in this repository.

---

## 4. Repository Layout

```text
.
├── Makefile
├── src/
│   ├── drama_sender.c       # Core 0 isolated container: same-bank pair discovery + OOK row-conflict modulation
│   └── drama_receiver.c     # Core 2 isolated container: blind 48-bank lock + clflush interleaved latency capture
├── scripts/
│   ├── pack_frames.py       # Pack silhouette PNGs into compact .baba bitstream
│   ├── run_capture.sh       # Launch dual unshare containers pinned to Core 0 and Core 2
│   ├── make_proof_fig.py    # Generate 4-panel hardware verification report
│   ├── render_video.py      # Render 4K (3840x2160, BT.709 limited, -14 LUFS) video & 3x3 contact sheet
│   └── make_cover.py        # Generate 1920x1080 cover from real measured capture data
├── data/
│   ├── spike450_cal.json    # Raw 1 ns calibration histograms (n=20,000/state) & 56-candidate bank scan
│   └── full6570_summary.json # Per-chunk and overall 6,570-frame real-hardware statistics
└── docs/
    └── badapple-drama-proof.jpg
```

---

## 5. Reproduction Steps (Linux x86_64 with `clflushopt` + `rdtscp`)

```bash
# 1. Build sender and receiver binaries
make
sudo make install-containers

# 2. Pack binary silhouette frames (s_0000.png .. s_6569.png)
python3 scripts/pack_frames.py --sil-dir /path/to/silhouettes --start 0 --count 6570 --out full6570.baba

# 3. Run isolated cross-core capture (requires root for unshare mount/net/pid/ipc namespaces)
sudo bash scripts/run_capture.sh full6570.baba 0 6570 18 full6570

# Optional: 15 s control run with genuine pause on frames [150, 315)
sudo bash scripts/run_capture.sh spike450.baba 1650 450 18 spike450 150 315

# 4. Generate hardware proof figure and render 4K BT.709 video
python3 scripts/make_proof_fig.py \
  --cal /opt/drama_receiver/spike450_cal.json \
  --cap /opt/drama_receiver/spike450.bin \
  --baba spike450.baba \
  --out badapple-drama-proof.jpg

python3 scripts/render_video.py \
  --cap /opt/drama_receiver/full6570.bin \
  --baba full6570.baba \
  --appendix-cap /opt/drama_receiver/spike450.bin \
  --appendix-baba spike450.baba \
  --audio /path/to/pv_audio.m4a \
  --out-4k badapple-drama-full-4k.mp4 \
  --out-3x3 badapple-drama-full-3x3.jpg
```

---

## References

- Peter Pessl, Daniel Gruss, Clémentine Maurice, Michael Schwarz, and Stefan Mangard. *DRAMA: Exploiting DRAM Addressing for Cross-CPU Attacks*. USENIX Security Symposium, 2016.
