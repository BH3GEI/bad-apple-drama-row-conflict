#!/usr/bin/env python3
"""Pack Bad Apple binary silhouette PNG frames (s_0000.png .. s_6569.png) into a compact bitstream."""
import argparse
import os
import struct
import numpy as np
from PIL import Image


def pack_frames(sil_dir: str, start_frame: int, num_frames: int, width: int, height: int, out_path: str):
    n_pix = width * height
    n_bytes = (n_pix + 7) // 8
    header = struct.pack("<4sIIII", b"BABA", width, height, start_frame, num_frames)
    with open(out_path, "wb") as f:
        f.write(header)
        for i in range(num_frames):
            idx = start_frame + i
            p = os.path.join(sil_dir, f"s_{idx:04d}.png")
            im = Image.open(p).convert("L").resize((width, height), Image.Resampling.BILINEAR)
            arr = (np.array(im) >= 128).astype(np.uint8).reshape(-1)
            packed = np.packbits(arr, bitorder="little")
            assert len(packed) == n_bytes
            f.write(packed.tobytes())
    print(f"Packed {num_frames} frames ({start_frame}..{start_frame + num_frames - 1}) at {width}x{height} -> {out_path} ({os.path.getsize(out_path)} bytes)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sil-dir", required=True, help="Directory containing s_0000.png .. s_6569.png")
    ap.add_argument("--start", type=int, required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--width", type=int, default=120)
    ap.add_argument("--height", type=int, default=90)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    pack_frames(args.sil_dir, args.start, args.count, args.width, args.height, args.out)
