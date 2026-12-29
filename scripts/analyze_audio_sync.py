#!/usr/bin/env python3
"""Measure exact 44.1kHz downbeat timestamps and tempo grid for Guitar Pro 8 audio sync (cross-platform)."""

import argparse
import os
import platform
import shutil
import subprocess
import tempfile
import wave
import numpy as np
from scipy.signal import butter, filtfilt

SR = 44100


def decode_audio_mono(mp3_path: str) -> tuple[np.ndarray, str]:
    """Decode MP3 at 44.1kHz mono. Uses macOS afconvert (CoreAudio) when available, else ffmpeg."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = tf.name
    try:
        decoder = "ffmpeg"
        if platform.system() == "Darwin" and shutil.which("afconvert"):
            decoder = "CoreAudio (afconvert)"
            subprocess.run(
                ["afconvert", "-f", "WAVE", "-d", f"LEI16@{SR}", "-c", "1", mp3_path, wav_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise RuntimeError("ffmpeg not found on PATH")
            subprocess.run(
                [ffmpeg, "-y", "-i", mp3_path, "-ac", "1", "-ar", str(SR), wav_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        with wave.open(wav_path, "rb") as w:
            raw = w.readframes(w.getnframes())
            return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0, decoder
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def refine_transient_ms(audio: np.ndarray, est_sec: float, window_ms: int = 40) -> tuple[float, float]:
    """Locate sharpest 4ms RMS jump within +-window_ms of est_sec."""
    best_ms, best_jump = est_sec * 1000.0, -1.0
    prev_r = None
    start_ms = max(0, int(est_sec * 1000) - window_ms)
    end_ms = min(int(len(audio) / SR * 1000) - 5, int(est_sec * 1000) + window_ms)
    for ms in range(start_ms, end_ms + 1, 2):
        i = int(ms * SR / 1000.0)
        r = float(np.sqrt(np.mean(audio[i : i + 176] ** 2)))
        if prev_r is not None and (r - prev_r) > best_jump:
            best_jump = r - prev_r
            best_ms = float(ms)
        prev_r = r
    return best_ms / 1000.0, best_jump


def main():
    parser = argparse.ArgumentParser(description="Analyze exact audio bar downbeats for GP8 sync.")
    parser.add_argument("mp3", help="Path to 44.1kHz MP3 audio file")
    parser.add_argument("--bars", type=int, required=True, help="Number of main music bars (excluding intro)")
    parser.add_argument("--bpm-hint", type=float, default=100.0, help="Approximate BPM printed on sheet")
    parser.add_argument("--beats-per-bar", type=float, default=4.0, help="Quarter-note beats per bar (default 4)")
    parser.add_argument("--intro-bars", type=int, default=0, help="Number of intro/count-in bars before Bar 1")
    parser.add_argument("--search-start", type=float, default=None, help="Earliest possible time (s) for main Bar 1")
    parser.add_argument("--search-end", type=float, default=None, help="Latest possible time (s) for main Bar 1")
    args = parser.parse_args()

    audio, decoder = decode_audio_mono(args.mp3)
    dur = len(audio) / SR
    print(f"Decoded ({decoder}): {len(audio)} samples ({dur:.4f}s @ {SR} Hz)")

    first_idx = int(np.where(np.abs(audio) > 0.03)[0][0])
    first_sec = first_idx / SR
    print(f"First sound (>0.03 amp): sample {first_idx} ({first_sec:.4f}s)")

    b, a = butter(4, 150 / (SR / 2), btype="low")
    low = filtfilt(b, a, audio)
    hop = 44  # ~1ms
    win = 882  # 20ms
    n_frames = (len(audio) - win) // hop
    env_full = np.sqrt(np.array([np.mean(audio[i * hop : i * hop + win] ** 2) for i in range(n_frames)]))
    env_low = np.sqrt(np.array([np.mean(low[i * hop : i * hop + win] ** 2) for i in range(n_frames)]))
    onset = np.maximum(0, np.diff(env_full, prepend=env_full[0])) + 2.0 * np.maximum(
        0, np.diff(env_low, prepend=env_low[0])
    )
    dt = hop / SR

    hint_bar = args.beats_per_bar * 60.0 / args.bpm_hint
    lo_bar = hint_bar * 0.88
    hi_bar = hint_bar * 1.12

    default_start = max(0.0, first_sec + (args.intro_bars - 0.25) * lo_bar)
    default_end = min(dur - args.bars * lo_bar * 0.5, first_sec + (args.intro_bars + 0.25) * hi_bar)
    search_start = args.search_start if args.search_start is not None else default_start
    search_end = args.search_end if args.search_end is not None else max(search_start + 0.5, default_end)

    best_sc, best_pair = -1.0, (search_start, hint_bar)
    for bar_dur in np.linspace(lo_bar, hi_bar, 121):
        for t_start in np.linspace(search_start, search_end, 161):
            bar_times = t_start + np.arange(args.bars) * bar_dur
            idx = np.round(bar_times / dt).astype(int)
            idx = idx[(idx >= 0) & (idx < len(onset))]
            if len(idx) < max(4, args.bars // 2):
                continue
            sc = float(sum(onset[max(0, i - 10) : min(len(onset), i + 11)].max() for i in idx))
            if sc > best_sc:
                best_sc = sc
                best_pair = (t_start, bar_dur)

    t_rough, bd_rough = best_pair
    for bar_dur in np.linspace(bd_rough - 0.02, bd_rough + 0.02, 201):
        for t_start in np.linspace(max(0.0, t_rough - 0.08), t_rough + 0.08, 81):
            bar_times = t_start + np.arange(args.bars) * bar_dur
            idx = np.round(bar_times / dt).astype(int)
            idx = idx[(idx >= 0) & (idx < len(onset))]
            sc = float(sum(onset[max(0, i - 6) : min(len(onset), i + 7)].max() for i in idx))
            if sc > best_sc:
                best_sc = sc
                best_pair = (t_start, bar_dur)

    t_main, bar_dur = best_pair
    bpm = args.beats_per_bar * 60.0 / bar_dur
    print(f"\nBest global grid: Main Bar 1 = {t_main:.4f}s, bar_dur = {bar_dur:.5f}s, BPM = {bpm:.3f}")

    if args.intro_bars > 0:
        t_intro_est = max(0.0, t_main - args.intro_bars * bar_dur)
        t_intro_ref, jmp = refine_transient_ms(audio, t_intro_est, window_ms=60)
        print(f"Intro Bar 0 est = {t_intro_est:.4f}s -> refined sharp transient = {t_intro_ref:.4f}s (jump={jmp:.3f})")

    print("\nPer-bar transient alignment check:")
    deltas = []
    for k in range(args.bars):
        est = t_main + k * bar_dur
        if est >= dur - 0.1:
            break
        ref, _ = refine_transient_ms(audio, est, window_ms=40)
        delta_ms = (ref - est) * 1000.0
        deltas.append(abs(delta_ms))
        print(
            f"  Main Bar {k+1:02d} (score idx {k+args.intro_bars:02d}): "
            f"grid={est:7.3f}s  transient={ref:7.3f}s  delta={delta_ms:+6.1f}ms"
        )

    if deltas:
        med = float(np.median(deltas))
        p90 = float(np.percentile(deltas, 90))
        print(f"\nMedian |delta| = {med:.1f}ms, P90 |delta| = {p90:.1f}ms")
        if p90 <= 15.0:
            print("Verdict: CLICK-LOCKED track -> sparse section SyncPoints give <5ms precision.")
        else:
            print("Verdict: HUMAN/DRIFTING tempo -> place SyncPoints every 2-4 bars using measured transients.")


if __name__ == "__main__":
    main()
