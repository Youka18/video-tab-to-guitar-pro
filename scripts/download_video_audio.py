#!/usr/bin/env python3
"""Cross-platform video downloader & 44.1kHz 320kbps MP3 extractor for Guitar Pro 8."""

import argparse
import os
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(
        description="Download a TAB video (YouTube/Bilibili/etc.) or use a local video and extract a 44.1kHz MP3."
    )
    parser.add_argument("source", help="Video URL (YouTube, Bilibili, etc.) or path to a local video file")
    parser.add_argument("out_mp4", help="Destination path for video (.mp4)")
    parser.add_argument("out_mp3", help="Destination path for extracted 44.1kHz 320k stereo MP3")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.out_mp4)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_mp3)), exist_ok=True)

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("Error: ffmpeg not found on PATH. Install ffmpeg first (e.g. brew install ffmpeg / winget install Gyan.FFmpeg).")

    # Handle local video file directly
    if os.path.isfile(args.source):
        print(f"[1/2] Using local video: {args.source}")
        if os.path.abspath(args.source) != os.path.abspath(args.out_mp4):
            shutil.copy2(args.source, args.out_mp4)
    else:
        print(f"[1/2] Downloading video with yt-dlp: {args.source}")
        env = os.environ.copy()
        try:
            import certifi
            env["SSL_CERT_FILE"] = certifi.where()
        except ImportError:
            pass

        cmd = [sys.executable, "-m", "yt_dlp"]
        node_bin = shutil.which("node")
        if node_bin:
            cmd += ["--js-runtimes", f"node:{node_bin}", "--remote-components", "ejs:github"]

        cmd += [
            "--print", "%(title)s | %(channel)s | %(duration)ss",
            "--no-simulate",
            "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--merge-output-format", "mp4",
            "-o", args.out_mp4,
            args.source,
        ]
        subprocess.run(cmd, env=env, check=True)

    print("[2/2] Extracting 44.1kHz 320kbps stereo MP3...")
    subprocess.run(
        [ffmpeg, "-y", "-i", args.out_mp4, "-vn", "-ar", "44100", "-ac", "2", "-b:a", "320k", args.out_mp3, "-loglevel", "error"],
        check=True,
    )

    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration",
                "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate",
                args.out_mp4,
            ],
            check=False,
        )

    print(f"Done!\n  Video: {args.out_mp4} ({os.path.getsize(args.out_mp4)/1024/1024:.2f} MB)")
    print(f"  Audio: {args.out_mp3} ({os.path.getsize(args.out_mp3)/1024/1024:.2f} MB)")


if __name__ == "__main__":
    main()
