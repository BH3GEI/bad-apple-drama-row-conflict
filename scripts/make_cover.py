#!/usr/bin/env python3
"""
Generate 16:9 Bilibili cover (1920x1080) strictly from real DRAMA hardware capture data.
Mobile-feed readable typography, restrained academic tone, zero fabricated graphics.
"""
import argparse
import json
import struct
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_ZH = "/System/Library/Fonts/Hiragino Sans GB.ttc"
FONT_MONO = "/System/Library/Fonts/Menlo.ttc"


def build_colormap_lut() -> np.ndarray:
    stops = [
        (0.00, (7, 9, 14)),
        (0.22, (20, 26, 40)),
        (0.45, (128, 62, 22)),
        (0.72, (242, 162, 58)),
        (0.90, (255, 228, 178)),
        (1.00, (255, 250, 242)),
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


def make_cover(cap_path: str, cal_path: str, frame_local_idx: int, out_path: str):
    with open(cap_path, "rb") as f:
        hdr = f.read(40)
        m, w, h, sf, nf, bit_us, fgap, pad, ghz = struct.unpack("<4sIIIIIIId", hdr)
        raw = np.frombuffer(f.read(), dtype=np.uint16).reshape(nf, h, w, 2)
    with open(cal_path, "r") as f:
        cal = json.load(f)

    tgt = raw[frame_local_idx, :, :, 0].astype(np.float32) / 10.0
    ctl = raw[frame_local_idx, :, :, 1].astype(np.float32) / 10.0
    valid = (tgt > 0) & (ctl > 0)
    diff = tgt - ctl
    med = float(np.median(diff[valid])) if valid.any() else 0.0
    diff_clean = diff.copy()
    diff_clean[~valid] = med

    lut = build_colormap_lut()
    norm = np.clip(diff_clean / 60.0, 0.0, 1.0)
    rgb_small = lut[np.clip((norm * 255).astype(np.int32), 0, 255).astype(np.uint8)]

    W, H = 1920, 1080
    BG = (8, 10, 15)
    AMBER = (242, 162, 58)
    TXT = (244, 246, 250)
    MUTED = (176, 184, 198)
    BLUE = (68, 178, 255)
    BORDER = (58, 68, 86)

    img = Image.new("RGB", (W, H), BG)

    # Right side: real measured Bad Apple frame scaled cleanly (960 x 720, integer 8x upscale)
    frame_big = np.repeat(np.repeat(rgb_small, 8, axis=0), 8, axis=1)  # 720x960
    fx0, fy0 = 900, 60
    img.paste(Image.fromarray(frame_big), (fx0, fy0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([fx0 - 2, fy0 - 2, fx0 + 960 + 2, fy0 + 720 + 2], outline=(90, 102, 122), width=3)

    # Bottom-right below frame: real bimodal histogram mini-panel (960 x 220)
    hx0, hy0, hx1, hy1 = 900, 808, 1860, 1028
    draw.rounded_rectangle([hx0, hy0, hx1, hy1], radius=10, fill=(14, 18, 26), outline=BORDER, width=2)
    f_mini = ImageFont.truetype(FONT_ZH, 24)
    f_mono = ImageFont.truetype(FONT_MONO, 22)
    draw.text((hx0 + 22, hy0 + 14), "实测物理 DRAM 延迟双峰（clflush 清空 L1/L2/L3）", font=f_mini, fill=TXT)

    hh = np.array(cal["hist_hit_1ns"], dtype=np.float64)
    hc = np.array(cal["hist_conf_1ns"], dtype=np.float64)
    hh_p = hh / max(hh.sum(), 1) * 100.0
    hc_p = hc / max(hc.sum(), 1) * 100.0
    # 2ns bins from 60..200 ns (70 bins)
    bh = hh_p[60:200].reshape(70, 2).sum(axis=1)
    bc = hc_p[60:200].reshape(70, 2).sum(axis=1)
    ymax = max(bh.max(), bc.max(), 15.0) * 1.15

    gx0, gy0, gx1, gy1 = hx0 + 24, hy0 + 54, hx1 - 24, hy1 - 36
    bw = (gx1 - gx0) / 70.0
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for i in range(70):
        xa = int(gx0 + i * bw)
        xb = max(xa + 1, int(gx0 + (i + 1) * bw) - 1)
        if bh[i] > 0.1:
            yh = int(gy1 - (bh[i] / ymax) * (gy1 - gy0))
            od.rectangle([xa, yh, xb, gy1], fill=(*BLUE, 185))
        if bc[i] > 0.1:
            yc = int(gy1 - (bc[i] / ymax) * (gy1 - gy0))
            od.rectangle([xa, yc, xb, gy1], fill=(*AMBER, 185))
    img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    draw = ImageDraw.Draw(img)
    draw.line([(gx0, gy1), (gx1, gy1)], fill=MUTED, width=2)
    draw.text((gx0 + 60, hy1 - 30), "Row Hit ~92 ns", font=f_mono, fill=BLUE)
    draw.text((gx0 + 440, hy1 - 30), "Row Conflict ~137-167 ns", font=f_mono, fill=AMBER)

    # Left typography panel (x = 64 .. 860)
    lx = 66
    f_pill = ImageFont.truetype(FONT_ZH, 28)
    f_h1 = ImageFont.truetype(FONT_ZH, 96)
    f_h2 = ImageFont.truetype(FONT_ZH, 76)
    f_stat = ImageFont.truetype(FONT_ZH, 36)
    f_foot = ImageFont.truetype(FONT_ZH, 28)

    # Top tag pill
    draw.rounded_rectangle([lx, 72, lx + 650, 128], radius=8, fill=(24, 30, 44), outline=(82, 104, 140), width=2)
    draw.text((lx + 22, 84), "USENIX Security 2016 · DRAMA 机制实测", font=f_pill, fill=(140, 200, 255))

    # Big title
    draw.text((lx, 195), "DRAM 行冲突", font=f_h1, fill=AMBER)
    draw.text((lx, 320), "还原 Bad Apple!!", font=f_h2, fill=TXT)

    # Divider line
    draw.line([(lx, 445), (lx + 760, 445)], fill=(64, 74, 92), width=3)

    # 3 crisp factual bullets
    bullets = [
        ("clflush 清空缓存", "L1/L2/L3 全清，访存直达 DDR4"),
        ("跨核容器隔离", "零网络 · 零共享内存 · 零 IPC"),
        ("6,570 帧真机实采", "120×90 逐像素 · 含片尾停发对照"),
    ]
    by = 495
    for k, v in bullets:
        draw.rectangle([lx, by + 10, lx + 12, by + 84], fill=AMBER)
        draw.text((lx + 30, by), k, font=f_stat, fill=TXT)
        draw.text((lx + 30, by + 48), v, font=f_foot, fill=MUTED)
        by += 135

    # Bottom hardware spec line
    draw.text((lx, 945), "Intel i5-8265U · DDR4-2400 · 48 Banks", font=f_mono, fill=MUTED)
    draw.text((lx, 985), "Win11 WSL2 Hyper-V + unshare (Core 0 / Core 2)", font=f_mono, fill=(130, 140, 158))

    img.save(out_path, quality=95)
    print(f"Saved cover -> {out_path} ({W}x{H})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap", required=True)
    ap.add_argument("--cal", required=True)
    ap.add_argument("--frame-idx", type=int, default=75)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    make_cover(args.cap, args.cal, args.frame_idx, args.out)
