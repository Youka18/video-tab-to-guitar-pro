#!/usr/bin/env python3
"""Embed an MP3 audio track and millisecond-accurate SyncPoints into a native Guitar Pro 8 (.gp) file."""

import argparse
import hashlib
import json
import os
import re
import shutil
import zipfile
import xml.etree.ElementTree as ET

SR = 44100


def parse_sync_spec(spec: str) -> list[tuple[int, float]]:
    """Parse '0:0.588,1:2.882,13:30.662,...' into sorted [(bar_idx, time_sec), ...]."""
    pts = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        b_str, t_str = item.split(":")
        pts.append((int(b_str), float(t_str)))
    pts.sort(key=lambda x: x[0])
    if not pts or pts[0][0] != 0:
        raise ValueError("Sync spec must include bar_idx 0 (first bar of the score), e.g. '0:0.588,1:2.882,...'")
    return pts


def strip_existing_audio_blocks(gpif: str) -> str:
    """Remove any prior SyncPoint automations, BackingTrack, or Assets blocks to allow clean re-runs."""
    gpif = re.sub(r"<Automation>\s*<Type>SyncPoint</Type>.*?</Automation>\s*", "", gpif, flags=re.S)
    gpif = re.sub(r"<BackingTrack>.*?</BackingTrack>\s*", "", gpif, flags=re.S)
    gpif = re.sub(r"<Assets>.*?</Assets>\s*", "", gpif, flags=re.S)
    return gpif


def main():
    parser = argparse.ArgumentParser(description="Embed MP3 + SyncPoints into a GP8 .gp file.")
    parser.add_argument("--gp", required=True, help="Target Guitar Pro 8 (.gp) file (modified in place)")
    parser.add_argument("--mp3", required=True, help="Source 44.1kHz MP3 audio file")
    parser.add_argument("--original-tempo", type=float, required=True, help="Score nominal BPM (from Tempo automation)")
    parser.add_argument("--beats-per-bar", type=float, default=4.0, help="Quarter-note beats per bar (default 4.0)")
    parser.add_argument(
        "--sync",
        required=True,
        help="Comma-separated 0-based bar_idx:audio_seconds pairs (must start with 0:<t0>), e.g. '0:0.588,1:2.882,37:86.221'",
    )
    parser.add_argument(
        "--playback-state",
        choices=["Default", "Solo", "Mute"],
        default="Default",
        help="BackingTrack PlaybackState (default: Default)",
    )
    parser.add_argument("--frames-per-pixel", type=int, default=600, help="Initial waveform horizontal zoom")
    parser.add_argument("--backup", help="Optional backup path for original .gp before modification")
    args = parser.parse_args()

    sync_pts = parse_sync_spec(args.sync)
    if len(sync_pts) < 2:
        raise ValueError("Provide at least 2 sync points (e.g. bar 0 and a later bar) to compute ModifiedTempo.")

    if args.backup:
        shutil.copy2(args.gp, args.backup)

    mp3_bytes = open(args.mp3, "rb").read()
    h = hashlib.sha1(mp3_bytes).hexdigest()
    asset_uuid = f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
    embedded_rel = f"Content/Assets/{asset_uuid}.mp3"

    t0 = sync_pts[0][1]
    frame_padding = -round(t0 * SR)

    # Compute exact FrameOffset and ModifiedTempo for each sync point
    resolved = []
    for i, (b_idx, t_sec) in enumerate(sync_pts):
        f_off = round((t_sec - t0) * SR)
        if i + 1 < len(sync_pts):
            next_b, next_t = sync_pts[i + 1]
            span_bars = next_b - b_idx
            mod_bpm = (span_bars * args.beats_per_bar * 60.0) / (next_t - t_sec)
        else:
            mod_bpm = resolved[-1][2]
        resolved.append((b_idx, f_off, mod_bpm, t_sec))

    sp_xml = ""
    for b_idx, f_off, mod_bpm, _ in resolved:
        sp_xml += (
            "<Automation>\n"
            "<Type>SyncPoint</Type>\n"
            "<Linear>false</Linear>\n"
            f"<Bar>{b_idx}</Bar>\n"
            "<Position>0</Position>\n"
            "<Visible>true</Visible>\n"
            "<Value>\n"
            f"<BarIndex>{b_idx}</BarIndex>\n"
            "<BarOccurrence>0</BarOccurrence>\n"
            f"<ModifiedTempo>{mod_bpm:.6f}</ModifiedTempo>\n"
            f"<OriginalTempo>{int(round(args.original_tempo))}</OriginalTempo>\n"
            f"<FrameOffset>{f_off}</FrameOffset>\n"
            "</Value>\n"
            "</Automation>\n"
        )

    backing_xml = (
        "<BackingTrack>\n"
        "<IconId>21</IconId>\n"
        "<Color>0 0 0</Color>\n"
        "<Name><![CDATA[Audio Track]]></Name>\n"
        "<ShortName><![CDATA[a.track]]></ShortName>\n"
        f"<PlaybackState>{args.playback_state}</PlaybackState>\n"
        "<ChannelStrip>\n"
        "<Parameters>0.500000 0.500000 0.500000 0.500000 0.500000 0.500000 0.500000 0.500000 "
        "0.500000 0.000000 0.500000 0.500000 0.800000 0.500000 0.500000 0.500000</Parameters>\n"
        "</ChannelStrip>\n"
        "<Enabled>true</Enabled>\n"
        "<Source>Local</Source>\n"
        "<AssetId>0</AssetId>\n"
        "<YouTubeVideoUrl></YouTubeVideoUrl>\n"
        "<Filter>6</Filter>\n"
        f"<FramesPerPixel>{args.frames_per_pixel}</FramesPerPixel>\n"
        f"<FramePadding>{frame_padding}</FramePadding>\n"
        "<Semitones>0</Semitones>\n"
        "<Cents>0</Cents>\n"
        "</BackingTrack>\n"
    )

    assets_xml = (
        "<Assets>\n"
        '<Asset id="0">\n'
        f"<OriginalFilePath><![CDATA[{os.path.abspath(args.mp3)}]]></OriginalFilePath>\n"
        f"<OriginalFileSha1><![CDATA[{asset_uuid}]]></OriginalFileSha1>\n"
        f"<EmbeddedFilePath><![CDATA[{embedded_rel}]]></EmbeddedFilePath>\n"
        "</Asset>\n"
        "</Assets>\n"
    )

    tmp_gp = args.gp + ".tmp"
    with zipfile.ZipFile(args.gp, "r") as zin, zipfile.ZipFile(tmp_gp, "w") as zout:
        for item in zin.infolist():
            if item.filename.startswith("Content/Assets/"):
                continue
            data = zin.read(item.filename)
            if item.filename == "Content/score.gpif":
                gpif = strip_existing_audio_blocks(data.decode("utf-8"))

                mt_start = gpif.find("<MasterTrack>")
                auto_end = gpif.find("</Automations>", mt_start)
                assert mt_start != -1 and auto_end != -1, "Could not locate <MasterTrack><Automations>"
                gpif = gpif[:auto_end] + sp_xml + gpif[auto_end:]

                mt_end = gpif.find("</MasterTrack>") + len("</MasterTrack>")
                gpif = gpif[:mt_end] + "\n" + backing_xml + gpif[mt_end:]

                sv_idx = gpif.find("<ScoreViews>")
                assert sv_idx != -1, "Could not locate <ScoreViews>"
                gpif = gpif[:sv_idx] + assets_xml + gpif[sv_idx:]

                ET.fromstring(gpif.encode("utf-8"))
                zout.writestr(item, gpif.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
            elif item.filename == "Content/Preferences.json":
                prefs = json.loads(data.decode("utf-8"))
                prefs.setdefault("view", {})
                prefs["view"]["backingTrackVisible"] = True
                prefs["view"]["backingTrackHeight"] = 240
                zout.writestr(item, json.dumps(prefs, separators=(",", ":")).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
            else:
                zout.writestr(item, data, compress_type=item.compress_type)

        zout.writestr("Content/Assets/", b"", compress_type=zipfile.ZIP_STORED)
        zout.writestr(embedded_rel, mp3_bytes, compress_type=zipfile.ZIP_STORED)

    os.replace(tmp_gp, args.gp)
    print(f"Embedded audio into: {args.gp}")
    print(f"  Asset: {embedded_rel} ({len(mp3_bytes)/1024/1024:.2f} MB)")
    print(f"  FramePadding: {frame_padding} ({t0:.4f}s @ {SR} Hz)")
    for b_idx, f_off, mod_bpm, t_sec in resolved:
        print(f"  Bar {b_idx+1:02d} (idx {b_idx:2d}): FrameOffset={f_off:8d} -> t={t_sec:7.3f}s (BPM={mod_bpm:.3f})")


if __name__ == "__main__":
    main()
