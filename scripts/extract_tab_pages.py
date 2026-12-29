#!/usr/bin/env python3
"""Smart TAB extractor (v1.1.0): handles static page-flip, split-screen/transparent overlays,
and continuously scrolling horizontal GTP/Soundslice/Songsterr videos.

Key capabilities (pure numpy + Pillow, zero extra dependencies):
1. Thin-ridge horizontal staff-line detector automatically locates the exact 5-line staff +
   6-line TAB Region of Interest (ROI) and ink polarity (dark_on_light vs light_on_dark)
   with zero false positives on letterbox bars or live video backgrounds.
2. Auto-skips non-TAB intro/outro logo frames.
3. Auto-distinguishes static/block-jump pages vs continuous horizontal scrolling via 1D FFT
   phase correlation on note-ink masks (with staff lines masked out):
   - Static / block-jump pages: deduplicates strictly on TAB note ink (ignoring moving
     guitarists and thin playhead cursors). For transparent overlays over live video, applies
     temporal background-erasure (percentile composite) to erase moving hands & playhead!
   - Continuous horizontal scroll: accumulates horizontal pixel shift and captures clean,
     native-res TAB strips every ~72% width advance (preserving ~28% overlap so no measure
     is ever split across edges without appearing intact).
"""

import argparse
import glob
import os
import subprocess
import tempfile
import numpy as np
from PIL import Image, ImageOps


def find_staff_lines(luma: np.ndarray, polarity: str, ridge_thresh: float = 20.0, width_frac: float = 0.35) -> np.ndarray:
    """Detect exact y-rows of thin 1-3px horizontal staff/TAB lines using vertical thin-ridge response."""
    up = np.roll(luma, 3, axis=0)
    dn = np.roll(luma, -3, axis=0)
    if polarity == "light_on_dark":
        ridge = np.minimum(luma - up, luma - dn)
    else:
        ridge = np.minimum(up - luma, dn - luma)
    ridge[:4, :] = 0
    ridge[-4:, :] = 0
    cov = (ridge > ridge_thresh).mean(axis=1)
    return np.where(cov > width_frac)[0]


def count_line_groups(rows: np.ndarray) -> int:
    """Count distinct horizontal lines by clustering adjacent row indices (1-3px thick lines)."""
    if len(rows) == 0:
        return 0
    return 1 + int(np.sum(np.diff(rows) > 3))


def extract_note_mask(rgb: np.ndarray, polarity: str, is_overlay: bool = False) -> np.ndarray:
    """Return binary float32 mask of pure neutral notation ink inside the TAB ROI."""
    mx = rgb.max(axis=2)
    mn = rgb.min(axis=2)
    chroma = mx - mn
    if polarity == "light_on_dark":
        # Strict neutral-white ink rejects colored guitar/skin reflections behind transparent overlays
        thresh = 195 if is_overlay else 175
        cmax = 35 if is_overlay else 45
        return ((mn > thresh) & (chroma < cmax)).astype(np.float32)
    return ((mx < 130) & (chroma < 55)).astype(np.float32)


def detect_roi_and_polarity(files: list[str], tab_region_arg: str | None) -> tuple[int, int, str, bool]:
    """Sample frames across the video to detect (y0, y1, polarity, is_transparent_overlay)."""
    n = len(files)
    if n == 0:
        raise RuntimeError("No frames extracted from video.")

    i_start = int(n * 0.08)
    i_end = max(i_start + 1, int(n * 0.92))
    sample_indices = np.linspace(i_start, i_end - 1, min(16, max(1, i_end - i_start))).astype(int)
    samples_rgb = [np.array(Image.open(files[i]).convert("RGB")) for i in sample_indices]
    samples_luma = [s.mean(axis=2).astype(np.float32) for s in samples_rgb]
    h, w, _ = samples_rgb[0].shape

    # Accumulate thin-ridge detections across sampled frames for both polarities
    light_hits = np.zeros(h, dtype=np.float32)
    dark_hits = np.zeros(h, dtype=np.float32)
    for luma in samples_luma:
        lr = find_staff_lines(luma, "light_on_dark")
        dr = find_staff_lines(luma, "dark_on_light")
        light_hits[lr] += 1
        dark_hits[dr] += 1

    min_frames = max(2, int(len(samples_luma) * 0.30))
    light_rows = np.where(light_hits >= min_frames)[0]
    dark_rows = np.where(dark_hits >= min_frames)[0]
    n_light = count_line_groups(light_rows)
    n_dark = count_line_groups(dark_rows)

    if n_light > n_dark and n_light >= 4:
        polarity = "light_on_dark"
        staff_rows = light_rows
    elif n_dark >= 4:
        polarity = "dark_on_light"
        staff_rows = dark_rows
    else:
        med_luma = float(np.median([l.mean() for l in samples_luma]))
        polarity = "dark_on_light" if med_luma > 120 else "light_on_dark"
        staff_rows = dark_rows if polarity == "dark_on_light" else light_rows

    if tab_region_arg:
        p0, p1 = [float(x) for x in tab_region_arg.split(",")]
        y0 = max(0, int(round(h * p0)))
        y1 = min(h, int(round(h * p1)))
    elif len(staff_rows) >= 4:
        span = int(staff_rows[-1] - staff_rows[0])
        pad_top = max(int(h * 0.13), int(span * 0.38))
        pad_bot = max(int(h * 0.04), int(span * 0.12))
        y0 = max(0, int(staff_rows[0]) - pad_top)
        y1 = min(h, int(staff_rows[-1]) + pad_bot)
    else:
        y0, y1 = 0, h

    # Detect transparent live-video overlay vs clean opaque sheet background
    roi_stack = np.stack([s[y0:y1:4, ::4, :].astype(np.float32) for s in samples_rgb], axis=0)
    chroma_mean = float(np.mean(roi_stack.max(axis=3) - roi_stack.min(axis=3)))
    bg_diff = float(np.median(np.abs(np.diff(roi_stack, axis=0)).mean(axis=(1, 2, 3))))
    is_transparent_overlay = (polarity == "light_on_dark" and chroma_mean > 6.0) or (
        chroma_mean > 12.0 and bg_diff > 4.0
    )

    return y0, y1, polarity, is_transparent_overlay


def estimate_dx(mask_a: np.ndarray, mask_b: np.ndarray) -> tuple[int, float]:
    """Estimate horizontal shift dx (negative = scrolled left) via 1D FFT correlation on note rows."""
    row_keep = (mask_a.mean(axis=1) < 0.30) & (mask_b.mean(axis=1) < 0.30)
    if row_keep.sum() < 10:
        row_keep = np.ones(mask_a.shape[0], dtype=bool)
    ca = mask_a[row_keep].sum(axis=0)
    cb = mask_b[row_keep].sum(axis=0)
    ca = ca - ca.mean()
    cb = cb - cb.mean()
    if ca.std() < 1e-4 or cb.std() < 1e-4:
        return 0, 0.0
    corr = np.fft.irfft(np.fft.rfft(ca) * np.conj(np.fft.rfft(cb)), n=len(ca))
    peak_idx = int(np.argmax(corr))
    snr = float((corr[peak_idx] - corr.mean()) / (corr.std() + 1e-6))
    w = len(ca)
    dx = peak_idx - w if peak_idx > w // 2 else peak_idx
    return dx, snr


def note_iou(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    """Compute IoU strictly on note/digit rows (excluding horizontal staff lines)."""
    row_keep = (mask_a.mean(axis=1) < 0.30) & (mask_b.mean(axis=1) < 0.30)
    if row_keep.sum() < 10:
        row_keep = np.ones(mask_a.shape[0], dtype=bool)
    an, bn = mask_a[row_keep], mask_b[row_keep]
    inter = float(np.sum(an * bn))
    union = float(np.sum(np.maximum(an, bn))) + 1e-6
    return inter / union


def crop_opaque_page(im: Image.Image, y0: int, y1: int) -> Image.Image:
    """For clean opaque pages (e.g. white sheet with black letterbox), keep full non-black sheet (incl. title)."""
    arr = np.array(im.convert("L"))
    non_black = np.where(arr.mean(axis=1) > 12)[0]
    if len(non_black) > 0:
        nb0, nb1 = max(0, int(non_black[0]) - 5), min(im.height, int(non_black[-1]) + 5)
        # If non-black region is mostly bright white paper, preserve the entire page (including title on page 1)
        if arr[nb0:nb1].mean() > 190:
            return im.crop((0, nb0, im.width, nb1))
    return im.crop((0, y0, im.width, y1))


def compose_clean_page(
    frame_paths: list[str], y0: int, y1: int, polarity: str, is_overlay: bool, denoise: bool, invert_dark: bool
) -> Image.Image:
    """Composite a static TAB page; on transparent overlays with >=3 frames, erase moving hands & playhead."""
    if not is_overlay:
        im = Image.open(frame_paths[len(frame_paths) // 2]).convert("RGB")
        crop = crop_opaque_page(im, y0, y1)
        if polarity == "light_on_dark" and invert_dark:
            crop = ImageOps.invert(crop)
        return crop

    if not denoise or len(frame_paths) < 3:
        im = Image.open(frame_paths[len(frame_paths) // 2]).convert("RGB")
        crop = im.crop((0, y0, im.width, y1))
        if polarity == "light_on_dark" and invert_dark:
            crop = ImageOps.invert(crop)
        return crop

    # Sample up to 9 evenly-spaced frames from this page cluster
    idxs = np.linspace(0, len(frame_paths) - 1, min(9, len(frame_paths))).astype(int)
    crops = [np.array(Image.open(frame_paths[i]).convert("RGB").crop((0, y0, Image.open(frame_paths[i]).width, y1)), dtype=np.uint8) for i in idxs]
    stack = np.stack(crops, axis=0)

    if polarity == "light_on_dark":
        # Crisp white TAB ink stays bright on ALL frames; moving hands and 1-frame vertical playhead drop out at P15!
        clean = np.percentile(stack, 15, axis=0).astype(np.uint8)
        out = Image.fromarray(clean)
        if invert_dark:
            out = ImageOps.invert(out)
        return out
    clean = np.percentile(stack, 85, axis=0).astype(np.uint8)
    return Image.fromarray(clean)


def main():
    parser = argparse.ArgumentParser(
        description="Extract clean TAB pages or scroll strips from static, overlay, or scrolling TAB videos."
    )
    parser.add_argument("video", help="Path to downloaded video (.mp4)")
    parser.add_argument("out_dir", help="Output directory for cropped TAB PNGs")
    parser.add_argument("--fps", type=float, default=1.0, help="Sampling rate in fps (default: 1.0)")
    parser.add_argument(
        "--mode",
        choices=["auto", "page", "scroll"],
        default="auto",
        help="Extraction mode: auto-detect (default), page-flip, or continuous scroll",
    )
    parser.add_argument(
        "--tab-region",
        default=None,
        help="Optional manual vertical TAB ROI as normalized y0,y1 (e.g. '0.55,1.0')",
    )
    parser.add_argument(
        "--scroll-advance",
        type=float,
        default=0.72,
        help="Fraction of screen width scrolled before capturing next strip in scroll mode (default: 0.72)",
    )
    parser.add_argument(
        "--no-denoise",
        action="store_true",
        help="Disable temporal background-erasure on multi-frame transparent overlays",
    )
    parser.add_argument(
        "--invert-dark",
        action="store_true",
        help="Invert light-on-dark overlays to black-on-white sheet music",
    )
    parser.add_argument("--scene-threshold", type=float, default=0.05, help="ffmpeg scene change threshold (static videos)")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(args.out_dir, "page_*.png")) + glob.glob(os.path.join(args.out_dir, "strip_*.png")):
        os.remove(old)

    with tempfile.TemporaryDirectory(prefix="tab_frames_") as tmp_dir:
        subprocess.run(
            ["ffmpeg", "-y", "-i", args.video, "-vf", f"fps={args.fps}", os.path.join(tmp_dir, "f_%05d.png")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        files = sorted(glob.glob(os.path.join(tmp_dir, "f_%05d.png").replace("%05d", "*")))
        y0, y1, polarity, is_overlay = detect_roi_and_polarity(files, args.tab_region)
        w, h = Image.open(files[0]).size
        print(
            f"Detected ROI: y={y0}..{y1} ({y0/h:.2f}..{y1/h:.2f} of {w}x{h}), "
            f"polarity={polarity}, transparent_overlay={is_overlay}"
        )

        # Build downsampled note-ink masks AND check per-frame staff line presence
        ds = 2
        masks = []
        valid_flags = []
        for f in files:
            rgb_full = np.array(Image.open(f).convert("RGB"))
            roi_rgb = rgb_full[y0:y1, :, :]
            roi_luma = roi_rgb.mean(axis=2).astype(np.float32)
            lines = find_staff_lines(roi_luma, polarity)
            valid_flags.append(count_line_groups(lines) >= 4)
            masks.append(extract_note_mask(roi_rgb[::ds, ::ds, :], polarity, is_overlay=is_overlay))

        valid_indices = [i for i, v in enumerate(valid_flags) if v]
        if not valid_indices:
            valid_indices = list(range(len(files)))
            print("Warning: strict staff-line check matched 0 frames; falling back to all frames.")
        else:
            print(
                f"TAB visible on {len(valid_indices)}/{len(files)} frames "
                f"(t={valid_indices[0]/args.fps:.1f}s .. {valid_indices[-1]/args.fps:.1f}s)"
            )

        step_metrics = []
        for k in range(1, len(valid_indices)):
            i_prev, i_cur = valid_indices[k - 1], valid_indices[k]
            if i_cur - i_prev > max(2, int(args.fps * 2)):
                step_metrics.append((i_cur, 0.0, 0, 0.0))
                continue
            a, b = masks[i_prev], masks[i_cur]
            iou = note_iou(a, b)
            dx_ds, snr = estimate_dx(a, b)
            step_metrics.append((i_cur, iou, dx_ds * ds, snr))

        if args.mode == "auto":
            smooth_scroll_steps = sum(
                1 for _, iou, dx_px, snr in step_metrics if 8 <= abs(dx_px) <= int(w * 0.35) and snr >= 3.5
            )
            static_steps = sum(1 for _, iou, dx_px, _ in step_metrics if abs(dx_px) < 8 and iou >= 0.45)
            mode = "scroll" if smooth_scroll_steps > static_steps and smooth_scroll_steps >= 5 else "page"
        else:
            mode = args.mode
        print(f"Extraction mode: {mode} (auto-detected from {len(step_metrics)} frame transitions)")

        denoise = is_overlay and (not args.no_denoise)

        if mode == "page":
            # For clean opaque sheets, use stricter IoU threshold (0.78); for live transparent overlays, 0.45
            iou_thresh = 0.45 if is_overlay else 0.78
            clusters: list[list[int]] = [[valid_indices[0]]]
            for i_cur, iou, dx_px, snr in step_metrics:
                prev_idx = clusters[-1][-1]
                gap = i_cur - prev_idx
                iou_anchor = note_iou(masks[clusters[-1][0]], masks[i_cur])
                is_new_page = (
                    gap > max(2, int(args.fps * 2))
                    or (iou < iou_thresh and iou_anchor < iou_thresh)
                    or (abs(dx_px) >= 40 and snr >= 4.0 and iou < 0.65)
                )
                if is_new_page:
                    clusters.append([i_cur])
                else:
                    clusters[-1].append(i_cur)

            # Drop isolated 1-frame mid-transition glitches ONLY when adjacent clusters cover contiguous seconds
            clean_clusters = []
            for idx_c, c in enumerate(clusters):
                if len(c) == 1 and 0 < idx_c < len(clusters) - 1:
                    prev_end = clusters[idx_c - 1][-1]
                    next_start = clusters[idx_c + 1][0]
                    if next_start - prev_end <= 2 and len(clusters[idx_c - 1]) >= 2 and len(clusters[idx_c + 1]) >= 2:
                        continue
                clean_clusters.append(c)

            print(f"\nExtracted {len(clean_clusters)} unique TAB pages (temporal_denoise={denoise}):")
            for p_num, c in enumerate(clean_clusters, 1):
                t_start = c[0] / args.fps
                t_end = c[-1] / args.fps
                paths = [files[i] for i in c]
                img = compose_clean_page(
                    paths, y0, y1, polarity, is_overlay=is_overlay, denoise=denoise, invert_dark=args.invert_dark
                )
                out = os.path.join(args.out_dir, f"page_{p_num:02d}_t{int(round(t_start)):03d}s.png")
                img.save(out)
                print(
                    f"  Page {p_num:02d}: t={t_start:5.1f}s..{t_end:5.1f}s ({len(c):2d} frames) -> "
                    f"{os.path.basename(out)} ({img.width}x{img.height})"
                )
        else:
            selected = [valid_indices[0]]
            cum_dx = 0.0
            target_px = args.scroll_advance * w
            for i_cur, iou, dx_px, snr in step_metrics:
                if abs(dx_px) > 0 and snr >= 3.0:
                    cum_dx += abs(dx_px)
                elif iou < 0.30:
                    cum_dx += target_px * 0.5
                if cum_dx >= target_px:
                    selected.append(i_cur)
                    cum_dx = 0.0
            if selected[-1] != valid_indices[-1] and cum_dx >= target_px * 0.25:
                selected.append(valid_indices[-1])

            print(f"\nExtracted {len(selected)} scrolling TAB strips (advance={args.scroll_advance:.0%} width):")
            for s_num, idx in enumerate(selected, 1):
                t_sec = idx / args.fps
                im = Image.open(files[idx]).convert("RGB").crop((0, y0, w, y1))
                if polarity == "light_on_dark" and args.invert_dark:
                    im = ImageOps.invert(im)
                out = os.path.join(args.out_dir, f"strip_{s_num:02d}_t{int(round(t_sec)):03d}s.png")
                im.save(out)
                print(f"  Strip {s_num:02d}: t={t_sec:5.1f}s -> {os.path.basename(out)} ({im.width}x{im.height})")

    if not is_overlay:
        p = subprocess.run(
            [
                "ffmpeg",
                "-i",
                args.video,
                "-vf",
                f"select=gt(scene\\,{args.scene_threshold}),showinfo",
                "-f",
                "null",
                "-",
            ],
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
