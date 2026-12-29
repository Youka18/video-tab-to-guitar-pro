#!/usr/bin/env python3
"""Extract deduplicated, letterbox-cropped TAB pages and exact scene-change timestamps from a video."""

import argparse
import glob
import os
import subprocess
import tempfile
import numpy as np
from PIL import Image


def main():
    parser = argparse.ArgumentParser(description="Extract unique TAB pages and page-switch timestamps.")
    parser.add_argument("video", help="Path to downloaded video (.mp4)")
    parser.add_argument("out_dir", help="Output directory for cropped TAB page PNGs")
    parser.add_argument("--fps", type=float, default=1.0, help="Sampling rate in fps (default: 1.0)")
    parser.add_argument("--diff-threshold", type=float, default=2.0, help="Mean grayscale diff to mark a new page")
    parser.add_argument("--scene-threshold", type=float, default=0.05, help="ffmpeg scene change threshold")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="tab_frames_") as tmp_dir:
        subprocess.run(
            ["ffmpeg", "-y", "-i", args.video, "-vf", f"fps={args.fps}", os.path.join(tmp_dir, "f_%04d.png")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        files = sorted(glob.glob(os.path.join(tmp_dir, "f_*.png")))
        pages = []
        prev = None
        for idx, f in enumerate(files):
            im = Image.open(f).convert("L").resize((320, 180))
            arr = np.array(im, dtype=np.float32)
            if prev is None or np.mean(np.abs(arr - prev)) > args.diff_threshold:
                pages.append((idx / args.fps, f))
                prev = arr

        print(f"Extracted {len(pages)} distinct pages (from {len(files)} frames at {args.fps} fps):")
        for i, (sec, f) in enumerate(pages, 1):
            im = Image.open(f)
            arr = np.array(im.convert("L"))
            row_means = arr.mean(axis=1)
            non_black = np.where(row_means > 10)[0]
            if len(non_black) > 0:
                y0 = max(0, int(non_black[0]) - 5)
                y1 = min(im.height, int(non_black[-1]) + 5)
                crop = im.crop((0, y0, im.width, y1))
            else:
                crop = im
            out = os.path.join(args.out_dir, f"page_{i:02d}_t{int(round(sec)):03d}s.png")
            crop.save(out)
            print(f"  Page {i:02d} (t={sec:6.1f}s): {out} ({crop.width}x{crop.height})")

    # Exact ffmpeg scene-change timestamps
    p = subprocess.run(
        ["ffmpeg", "-i", args.video, "-vf", f"select=gt(scene\\,{args.scene_threshold}),showinfo", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    print("\nExact video scene-change timestamps:")
    for line in p.stderr.splitlines():
        if "pts_time:" in line:
            pts = float(line.split("pts_time:")[1].split()[0])
            print(f"  scene_change = {pts:7.3f}s")


if __name__ == "__main__":
    main()
