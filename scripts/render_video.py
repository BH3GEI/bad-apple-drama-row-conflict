#!/usr/bin/env python3
"""
Render 4K (3840x2160, 30fps, BT.709 limited, -14 LUFS) Bad Apple video from real DRAMA hardware captures,
plus 4K 3x3 contact sheet and optional 720p preview MP4.

Key principles:
- Strictly global fixed absolute differential scale: 0 ns (Row Hit baseline) .. +60 ns (Row Conflict).
  Zero per-frame AGC or normalization, so paused negative-control frames faithfully drop to the dark
  low-latency baseline noise matching the colorbar and telemetry HUD.
- Truthful acquisition rate & playback speedup disclosure (55.6 kbps / ~5.1 fps actual capture,
  30 fps offline frame-aligned playback at ~5.9x time acceleration).
- Supports continuous 6,570-frame main video (219s) + optional appended real pause negative-control chapter (15s).
"""
import argparse
import os
import struct
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_ZH = "/System/Library/Fonts/Hiragino Sans GB.ttc"
FONT_MONO = "/System/Library/Fonts/Menlo.ttc"


def build_colormap_lut() -> np.ndarray:
    """
    256x3 uint8 colormap: restrained physical instrument palette (deep obsidian -> warm amber -> crisp white).
    Linearly calibrated 1:1 to global fixed differential window [0 ns .. +60 ns].
    """
    stops = [
        (0.00, (7, 9, 14)),       # Deep obsidian (0 ns, DRAM Row Hit baseline)
        (0.22, (20, 26, 40)),     # Dark slate (+13 ns)
        (0.45, (128, 62, 22)),    # Deep amber (+27 ns)
        (0.72, (242, 162, 58)),   # Bright amber (+43 ns)
        (0.90, (255, 228, 178)),  # Warm ivory (+54 ns)
        (1.00, (255, 250, 242)),  # Crisp warm white (>= +60 ns, Strong Row Conflict)
    ]
    lut = np.zeros((256, 3), dtype=np.uint8)
    for i in range(256):
        t = i / 255.0
        for k in range(len(stops) - 1):
            t0, c0 = stops[k]
            t1, c1 = stops[k + 1]
            if t0 <= t <= t1:
                u = (t - t0) / max(t1 - t0, 1e-6)
                lut[i] = [int(round(c0[c] + u * (c1[c] - c0[c]))) for c in range(3)]
                break
    return lut


def make_static_canvas(lut: np.ndarray, bit_us: int, fgap_us: int, w_src: int, h_src: int):
    """Pre-render the 3840x2160 static left/right sidebars (mobile-landscape readable Chinese academic labels)."""
    W, H = 3840, 2160
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    f_title = ImageFont.truetype(FONT_ZH, 60)
    f_sub = ImageFont.truetype(FONT_ZH, 38)
    f_body = ImageFont.truetype(FONT_ZH, 34)
    f_small = ImageFont.truetype(FONT_ZH, 26)
    f_cb_title = ImageFont.truetype(FONT_ZH, 48)
    f_cb_tick = ImageFont.truetype(FONT_ZH, 38)

    AMBER = (242, 162, 58)
    TXT = (238, 242, 248)
    MUTED = (166, 174, 188)
    BLUE_HINT = (120, 188, 255)

    rate_kbps = 1000.0 / bit_us
    cap_fps = 1e6 / (w_src * h_src * bit_us + fgap_us)
    speedup = 30.0 / cap_fps

    # ===== LEFT SIDEBAR (x = 0 .. 480) =====
    lx = 34
    draw.text((lx, 74), "DRAM 行冲突", font=f_title, fill=AMBER)
    draw.text((lx, 158), "物理内存行缓冲区", font=f_sub, fill=TXT)
    draw.text((lx, 210), "跨核隔离实采", font=f_sub, fill=MUTED)

    y = 320
    draw.text((lx, y), "黑色区域", font=f_sub, fill=TXT)
    draw.text((lx, y + 50), "= 行命中 (Row Hit)", font=f_body, fill=MUTED)
    draw.text((lx, y + 94), "基线延迟约 94 ns", font=f_body, fill=MUTED)

    y = 510
    draw.text((lx, y), "亮白 / 琥珀", font=f_sub, fill=AMBER)
    draw.text((lx, y + 50), "= 行冲突 (Conflict)", font=f_body, fill=TXT)
    draw.text((lx, y + 94), "冲突延迟约 167 ns", font=f_body, fill=MUTED)

    y = 700
    draw.text((lx, y), "物理机制", font=f_sub, fill=BLUE_HINT)
    draw.text((lx, y + 50), "清空缓存 (clflush)", font=f_body, fill=TXT)
    draw.text((lx, y + 94), "L1 / L2 / L3 全清", font=f_body, fill=MUTED)
    draw.text((lx, y + 138), "访存直达 DDR4", font=f_body, fill=MUTED)
    draw.text((lx, y + 182), "同 Bank 异 Row 争用", font=f_body, fill=MUTED)

    # Bottom hardware & isolation boundary footnote
    draw.text((lx, 1930), "Intel i5-8265U · DDR4-2400", font=f_small, fill=MUTED)
    draw.text((lx, 1970), "48 物理 Bank · 盲锁同 Bank", font=f_small, fill=MUTED)
    draw.text((lx, 2010), "WSL2 Hyper-V + unshare", font=f_small, fill=MUTED)
    draw.text((lx, 2050), "Core 0/2 隔离 · 零共享内存", font=f_small, fill=MUTED)

    # ===== RIGHT SIDEBAR (x = 3360 .. 3840) =====
    rx = 3396
    draw.text((rx, 82), "行冲突延迟差", font=f_cb_title, fill=TXT)
    draw.text((rx, 146), "全局固定色标 (不拉伸)", font=f_small, fill=MUTED)
    draw.text((rx, 180), "Δt = 目标 - 异Bank", font=f_small, fill=MUTED)

    # Colorbar gradient (vertical, top=high +60ns, bottom=low 0ns)
    cb_x0, cb_y0, cb_w, cb_h = 3408, 250, 74, 1440
    grad_idx = np.linspace(255, 0, cb_h).astype(np.uint8)
    cb_rgb = np.repeat(lut[grad_idx][:, None, :], cb_w, axis=1)
    canvas.paste(Image.fromarray(cb_rgb), (cb_x0, cb_y0))
    draw.rectangle([cb_x0, cb_y0, cb_x0 + cb_w, cb_y0 + cb_h], outline=(110, 118, 134), width=2)

    ticks = [
        (0.00, "≥ +60 ns", "行冲突峰"),
        (0.25, "+45 ns", ""),
        (0.50, "+30 ns", "中位区间"),
        (0.75, "+15 ns", ""),
        (1.00, "  0 ns", "行命中基线"),
    ]
    tx = cb_x0 + cb_w + 18
    for frac, main_t, sub_t in ticks:
        ty = int(cb_y0 + frac * cb_h)
        draw.line([(cb_x0 + cb_w, ty), (cb_x0 + cb_w + 12, ty)], fill=TXT, width=3)
        draw.text((tx, ty - 22), main_t, font=f_cb_tick, fill=TXT)
        if sub_t:
            draw.text((tx, ty + 26), sub_t, font=f_small, fill=MUTED)

    # Acquisition parameters at bottom-right (truthful acquisition rate & speedup)
    draw.text((rx, 1785), f"分辨率 {w_src}×{h_src}（无压缩）", font=f_body, fill=TXT)
    draw.text((rx, 1835), f"实采 {rate_kbps:.1f} kbps ({cap_fps:.1f} fps)", font=f_body, fill=TXT)
    draw.text((rx, 1885), f"30 fps 回放（约 {speedup:.1f}× 加速）", font=f_small, fill=AMBER)
    draw.text((rx, 1930), "离线按帧对齐原曲音轨", font=f_small, fill=MUTED)
    draw.text((rx, 1970), "主信道 + 异Bank对照", font=f_small, fill=MUTED)
    draw.text((rx, 2010), "主动隐蔽信道硬件实测", font=f_small, fill=MUTED)

    return np.array(canvas)


def render_frame_rgb(base_canvas: np.ndarray, lut: np.ndarray,
                     tgt_f: np.ndarray, ctl_f: np.ndarray, gt_f: np.ndarray | None,
                     frame_idx_source: int, video_frame_idx: int, local_idx: int,
                     font_hud, font_status, font_status_sub,
                     pause_start: int, pause_end: int,
                     rate_kbps: float, cap_fps: float, speedup: float,
                     is_appendix: bool = False) -> np.ndarray:
    """
    Render one 3840x2160 RGB frame strictly from real hardware latency data.
    Uses a SINGLE GLOBAL FIXED differential colormap [0 ns .. +60 ns] with ZERO per-frame stretching.
    """
    valid = (tgt_f > 0) & (ctl_f > 0)
    diff = tgt_f - ctl_f

    v_diff = diff[valid]
    if len(v_diff) > 0:
        med_all = float(np.median(v_diff))
        p05 = float(np.percentile(v_diff, 5))
        p95 = float(np.percentile(v_diff, 95))
    else:
        med_all, p05, p95 = 0.0, -2.0, 2.0

    # Fill rare OS-preemption missed slots (~2%) with frame median of valid diff (never uses GT!)
    diff_clean = diff.copy()
    if not valid.all():
        diff_clean[~valid] = med_all

    span = p95 - p05
    is_paused = (pause_start >= 0 and pause_start <= local_idx < pause_end)

    # Global fixed differential mapping: [0 ns .. +60 ns] -> [0.0 .. 1.0], 1:1 with vertical colorbar.
    # No per-frame normalization or AGC! When sender pauses (diff ~ 0 ns), frame naturally drops to dark baseline.
    norm = np.clip(diff_clean / 60.0, 0.0, 1.0)

    idx_img = np.clip((norm * 255.0).astype(np.int32), 0, 255).astype(np.uint8)
    rgb_small = lut[idx_img]  # (90, 120, 3)

    # Exact 24x24 integer upscale -> (2160, 2880, 3)
    rgb_center = np.repeat(np.repeat(rgb_small, 24, axis=0), 24, axis=1)

    frame = base_canvas.copy()
    frame[:, 480:3360, :] = rgb_center

    im = Image.fromarray(frame)
    draw = ImageDraw.Draw(im)

    # Dynamic status block on left sidebar (y = 1040 .. 1380)
    lx = 34
    if is_paused:
        draw.rounded_rectangle([lx - 6, 1040, 456, 1345], radius=12, fill=(58, 18, 18), outline=(255, 96, 84), width=3)
        draw.text((lx + 10, 1064), "阴性对照：停发", font=font_status, fill=(255, 116, 104))
        draw.text((lx + 10, 1128), "发送端暂停访存 5.5 s", font=font_status_sub, fill=(245, 220, 218))
        draw.text((lx + 10, 1174), "行冲突消失 Δt≈0.0 ns", font=font_status_sub, fill=(245, 220, 218))
        draw.text((lx + 10, 1220), "全局固定色标不拉伸", font=font_status_sub, fill=(255, 180, 168))
        draw.text((lx + 10, 1266), "画面回落至行命中暗底", font=font_status_sub, fill=(255, 168, 156))
    elif is_appendix:
        draw.rounded_rectangle([lx - 6, 1040, 456, 1345], radius=12, fill=(26, 28, 42), outline=(120, 188, 255), width=3)
        draw.text((lx + 10, 1064), "片尾停发对照", font=font_status, fill=(138, 202, 255))
        draw.text((lx + 10, 1128), "发送端：恢复/运行中", font=font_status_sub, fill=(224, 236, 248))
        draw.text((lx + 10, 1174), "验证行冲突因果关系", font=font_status_sub, fill=(210, 226, 242))
        draw.text((lx + 10, 1220), f"实采 {rate_kbps:.1f} kbps ({cap_fps:.1f} fps)", font=font_status_sub, fill=(190, 210, 232))
        draw.text((lx + 10, 1266), f"30 fps 回放 ({speedup:.1f}× 加速)", font=font_status_sub, fill=(190, 210, 232))
    else:
        draw.rounded_rectangle([lx - 6, 1040, 456, 1345], radius=12, fill=(18, 28, 24), outline=(72, 196, 148), width=2)
        draw.text((lx + 10, 1064), "发送端：运行中", font=font_status, fill=(98, 228, 178))
        draw.text((lx + 10, 1128), "跨核行冲突调制中", font=font_status_sub, fill=(215, 232, 226))
        draw.text((lx + 10, 1174), f"实采 {rate_kbps:.1f} kbps ({cap_fps:.1f} fps)", font=font_status_sub, fill=(215, 232, 226))
        draw.text((lx + 10, 1220), f"30 fps 回放 ({speedup:.1f}× 加速)", font=font_status_sub, fill=(215, 232, 226))
        draw.text((lx + 10, 1266), "全片 6,570 帧真机实采", font=font_status_sub, fill=(176, 204, 194))

    # Frame physical telemetry metrics (computed strictly from measured data)
    if len(v_diff) > 0:
        if (not is_paused) and span >= 14.0:
            hit_mask = valid & (diff < 10.0)
            hit_est = float(np.median(tgt_f[hit_mask])) if hit_mask.any() else float(np.median(ctl_f[valid]))
            conf_mask = valid & (diff >= 10.0)
            conf_est = float(np.median(tgt_f[conf_mask])) if conf_mask.sum() > 80 else np.nan
            delta_est = (conf_est - hit_est) if not np.isnan(conf_est) else float(np.median(v_diff))
        else:
            hit_est = float(np.median(tgt_f[valid]))
            conf_est = np.nan
            delta_est = float(np.median(v_diff))
    else:
        hit_est, conf_est, delta_est = 0.0, np.nan, 0.0

    ber_str = "   --  "
    if (not is_paused) and gt_f is not None and valid.any():
        pred = (diff[valid] >= 10.0).astype(np.uint8)
        ber = (pred != gt_f[valid]).mean() * 100.0
        ber_str = f"{ber:6.2f} %"
    elif is_paused:
        ber_str = " PAUSED"

    # Semi-transparent HUD box at bottom-right of center frame
    hx0, hy0, hx1, hy1 = 2590, 1790, 3330, 2130
    hud_overlay = Image.new("RGBA", (hx1 - hx0, hy1 - hy0), (8, 10, 14, 195))
    im.paste(hud_overlay, (hx0, hy0), hud_overlay)
    draw = ImageDraw.Draw(im)
    draw.rectangle([hx0, hy0, hx1, hy1], outline=(78, 86, 102), width=2)

    conf_str = f"{conf_est:6.1f} ns" if not np.isnan(conf_est) else "    --   "
    f_label = f"C {frame_idx_source:04d}   t {video_frame_idx / 30.0:6.2f} s" if is_appendix else f"F {frame_idx_source:04d}   t {video_frame_idx / 30.0:6.2f} s"
    lines = [
        f"Row Hit    {hit_est:6.1f} ns",
        f"Conflict   {conf_str}",
        f"Delta      {delta_est:+6.1f} ns",
        f"BER        {ber_str}",
        f_label,
    ]
    for li, text in enumerate(lines):
        col = (242, 196, 128) if li == 2 and delta_est > 15.0 else (232, 238, 246)
        if is_paused and li in (1, 2, 3):
            col = (255, 130, 120)
        draw.text((hx0 + 28, hy0 + 22 + li * 60), text, font=font_hud, fill=col)

    return np.array(im)


def load_cap(path: str):
    with open(path, "rb") as f:
        hdr = f.read(40)
        m, w, h, sf, nf, bit_us, fgap, pad, ghz = struct.unpack("<4sIIIIIIId", hdr)
        assert m == b"DRMA", f"Bad magic: {m}"
        raw = np.frombuffer(f.read(), dtype=np.uint16).reshape(nf, h, w, 2)
    return (w, h, sf, nf, bit_us, fgap, ghz), raw


def load_baba(path: str | None):
    if not path or not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        bm, bw, bh, bsf, bnf = struct.unpack("<4sIIII", f.read(20))
        gt = np.unpackbits(np.frombuffer(f.read(), dtype=np.uint8), bitorder="little").reshape(bnf, -1)[:, :bw * bh].reshape(bnf, bh, bw)
    return gt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap", required=True)
    ap.add_argument("--baba", default=None)
    ap.add_argument("--appendix-cap", default=None, help="Optional appended pause-control .bin capture (played after main video)")
    ap.add_argument("--appendix-baba", default=None)
    ap.add_argument("--appendix-pause-start", type=int, default=150)
    ap.add_argument("--appendix-pause-end", type=int, default=315)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out-4k", required=True)
    ap.add_argument("--out-tg", default=None)
    ap.add_argument("--out-3x3", default=None)
    ap.add_argument("--pause-start", type=int, default=-1)
    ap.add_argument("--pause-end", type=int, default=-1)
    ap.add_argument("--crf", type=int, default=16)
    args = ap.parse_args()

    (w, h, sf, nf, bit_us, fgap, ghz), raw = load_cap(args.cap)
    gt_all = load_baba(args.baba)

    app_raw = None
    app_gt = None
    app_sf = 0
    app_nf = 0
    if args.appendix_cap:
        (aw, ah, app_sf, app_nf, _, _, _), app_raw = load_cap(args.appendix_cap)
        assert aw == w and ah == h
        app_gt = load_baba(args.appendix_baba)

    total_frames = nf + app_nf
    rate_kbps = 1000.0 / bit_us
    cap_fps = 1e6 / (w * h * bit_us + fgap)
    speedup = 30.0 / cap_fps

    lut = build_colormap_lut()
    base_canvas = make_static_canvas(lut, bit_us, fgap, w, h)
    font_hud = ImageFont.truetype(FONT_MONO, 40)
    font_status = ImageFont.truetype(FONT_ZH, 42)
    font_status_sub = ImageFont.truetype(FONT_ZH, 29)

    # Choose 9 representative frames for 3x3 contact sheet
    grid_indices = []
    if args.out_3x3:
        if args.appendix_cap:
            # 6 iconic frames across main 6,570 video + 3 frames from appendix (active / paused / resumed)
            main_picks = [int(nf * f) for f in (0.08, 0.22, 0.38, 0.54, 0.70, 0.86)]
            app_picks = [
                nf + 60,
                nf + (args.appendix_pause_start + args.appendix_pause_end) // 2,
                nf + args.appendix_pause_end + 60,
            ]
            grid_indices = main_picks + app_picks
        elif args.pause_start >= 0 and args.pause_end > args.pause_start:
            g1 = np.linspace(15, args.pause_start - 15, 3, dtype=int).tolist()
            g2 = np.linspace(args.pause_start + 20, args.pause_end - 20, 3, dtype=int).tolist()
            g3 = np.linspace(args.pause_end + 15, nf - 15, 3, dtype=int).tolist()
            grid_indices = g1 + g2 + g3
        else:
            grid_indices = np.linspace(int(nf * 0.05), int(nf * 0.95), 9, dtype=int).tolist()
    grid_frames = {}

    # Audio pipeline:
    # Normalize main video audio to -14 LUFS FIRST, then pad with silence during the appended pause-control chapter (if any).
    t_start = sf / 30.0
    main_dur = nf / 30.0
    total_dur = total_frames / 30.0
    if app_nf > 0:
        af_str = f"loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st={main_dur - 0.25:.3f}:d=0.25,apad=whole_dur={total_dur:.4f}"
    else:
        af_str = "loudnorm=I=-14:TP=-1.5:LRA=11"

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "3840x2160", "-r", "30", "-i", "pipe:0",
        "-ss", f"{t_start:.4f}", "-t", f"{main_dur:.4f}", "-i", args.audio,
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=limited",
        "-c:v", "libx264", "-threads", "8", "-preset", "medium", "-crf", str(args.crf),
        "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-af", af_str,
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
        "-t", f"{total_dur:.4f}",
        "-movflags", "+faststart",
        args.out_4k,
    ]
    print(f"Launching ffmpeg 4K pipeline (total={total_frames} frames = {total_dur:.2f}s, main={nf}, appendix={app_nf})...", flush=True)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    # Render main frames
    for i in range(nf):
        tgt_f = raw[i, :, :, 0].astype(np.float32) / 10.0
        ctl_f = raw[i, :, :, 1].astype(np.float32) / 10.0
        gt_f = gt_all[i] if gt_all is not None else None
        rgb = render_frame_rgb(
            base_canvas, lut, tgt_f, ctl_f, gt_f,
            sf + i, i, i, font_hud, font_status, font_status_sub,
            args.pause_start, args.pause_end,
            rate_kbps, cap_fps, speedup, is_appendix=False
        )
        proc.stdin.write(rgb.tobytes())
        if i in grid_indices:
            grid_frames[i] = Image.fromarray(rgb).resize((1280, 720), Image.Resampling.LANCZOS)
        if (i + 1) % 300 == 0 or i + 1 == nf:
            print(f"Rendered main {i + 1}/{nf} frames", flush=True)

    # Render appended pause-control chapter (if provided)
    if app_raw is not None:
        for j in range(app_nf):
            v_idx = nf + j
            tgt_f = app_raw[j, :, :, 0].astype(np.float32) / 10.0
            ctl_f = app_raw[j, :, :, 1].astype(np.float32) / 10.0
            gt_f = app_gt[j] if app_gt is not None else None
            rgb = render_frame_rgb(
                base_canvas, lut, tgt_f, ctl_f, gt_f,
                app_sf + j, v_idx, j, font_hud, font_status, font_status_sub,
                args.appendix_pause_start, args.appendix_pause_end,
                rate_kbps, cap_fps, speedup, is_appendix=True
            )
            proc.stdin.write(rgb.tobytes())
            if v_idx in grid_indices:
                grid_frames[v_idx] = Image.fromarray(rgb).resize((1280, 720), Image.Resampling.LANCZOS)
            if (j + 1) % 150 == 0 or j + 1 == app_nf:
                print(f"Rendered appendix {j + 1}/{app_nf} frames", flush=True)

    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed with rc={rc}")
    print(f"Saved 4K video -> {args.out_4k} ({os.path.getsize(args.out_4k) / 1e6:.2f} MB)", flush=True)

    # Save 4K 3x3 contact sheet
    if args.out_3x3 and len(grid_indices) == 9:
        sheet = Image.new("RGB", (3840, 2160), (0, 0, 0))
        for pos, idx in enumerate(grid_indices):
            r, c = divmod(pos, 3)
            sheet.paste(grid_frames[idx], (c * 1280, r * 720))
        sheet.save(args.out_3x3, quality=93)
        print(f"Saved 4K 3x3 contact sheet -> {args.out_3x3}", flush=True)

    # Optional 720p Telegram MP4
    if args.out_tg:
        tg_cmd = [
            "ffmpeg", "-y", "-i", args.out_4k,
            "-vf", "scale=1280:720:flags=lanczos,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=limited",
            "-c:v", "libx264", "-threads", "6", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p",
            "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            args.out_tg,
        ]
        subprocess.run(tg_cmd, check=True)
        print(f"Saved Telegram preview -> {args.out_tg} ({os.path.getsize(args.out_tg) / 1e6:.2f} MB)", flush=True)


if __name__ == "__main__":
    main()
