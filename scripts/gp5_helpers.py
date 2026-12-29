"""Reusable helpers for building and auditing native Guitar Pro 5 (.gp5) scores."""

from guitarpro.models import (
    Song, Track, TrackSettings, MeasureHeader, Measure, Voice, Beat,
    BeatEffect, BeatStatus, Note, NoteType, NoteEffect, GraceEffect,
    GraceEffectTransition, SlideType, Chord, KeySignature, TimeSignature,
    Duration, Tuplet, MidiChannel, Color, LineBreak, HeaderFooterElements,
    GuitarString, PitchClass, ChordType, ChordExtension, Barre
)

# Standard guitar tuning sounding MIDI pitches (string 1 = high E4 .. string 6 = low E2)
STANDARD_TUNING = [
    (1, 64),  # E4
    (2, 59),  # B3
    (3, 55),  # G3
    (4, 50),  # D3
    (5, 45),  # A2
    (6, 40),  # E2
]

STEP_SEMITONES = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}


def parse_written_midi(pitch_str: str) -> int:
    """Convert written treble-clef pitch like 'F#5', 'Bb4', 'C#6' to written MIDI number."""
    step = pitch_str[0]
    rest = pitch_str[1:]
    alter = 0
    if rest.startswith('#'):
        alter = 1
        rest = rest[1:]
    elif rest.startswith('b'):
        alter = -1
        rest = rest[1:]
    octave = int(rest)
    return (octave + 1) * 12 + STEP_SEMITONES[step] + alter


def verify_pitch_fret(
    pitch_str: str,
    string: int,
    fret: int,
    tuning_map: dict[int, int] | None = None,
    max_fret: int = 24,
) -> None:
    """Assert that (string, fret) produces the exact sounding pitch of written guitar pitch_str."""
    tmap = tuning_map or dict(STANDARD_TUNING)
    sounding_midi = parse_written_midi(pitch_str) - 12
    actual_midi = tmap[string] + fret
    assert sounding_midi == actual_midi, (
        f"Pitch/Fret mismatch: {pitch_str} (sounding MIDI {sounding_midi}) "
        f"!= string {string} fret {fret} (MIDI {actual_midi})"
    )
    assert 0 <= fret <= max_fret, f"Fret {fret} out of range 0..{max_fret}"


def make_duration(dur_key: str) -> Duration:
    """Create a GP5 Duration from shorthand like 'whole', 'quarter.', '16th', '8th_3', '16th_6'."""
    table = {
        'whole': Duration(value=1),
        'half.': Duration(value=2, isDotted=True),
        'half': Duration(value=2),
        'quarter.': Duration(value=4, isDotted=True),
        'quarter': Duration(value=4),
        'eighth.': Duration(value=8, isDotted=True),
        'eighth': Duration(value=8),
        '16th.': Duration(value=16, isDotted=True),
        '16th': Duration(value=16),
        '32nd': Duration(value=32),
        '8th_3': Duration(value=8, tuplet=Tuplet(enters=3, times=2)),
        '16th_3': Duration(value=16, tuplet=Tuplet(enters=3, times=2)),
        '16th_6': Duration(value=16, tuplet=Tuplet(enters=6, times=4)),
    }
    if dur_key not in table:
        raise ValueError(f"Unsupported duration key: {dur_key}")
    return table[dur_key]


def create_clean_song(
    title: str,
    subtitle: str = '',
    tempo: int = 90,
    key: KeySignature = KeySignature.CMajor,
    num_measures: int = 8,
    time_sig: tuple[int, int] = (4, 4),
    double_bar_indices: set[int] | None = None,
) -> Song:
    """Initialize a Song with clean studio header styling and uniform headers."""
    song = Song()
    song.title = title
    song.subtitle = subtitle
    song.artist = ''
    song.tempo = tempo
    song.tempoName = ''
    song.key = key
    song.pageSetup.headerAndFooter = (
        HeaderFooterElements.title | HeaderFooterElements.subtitle
    )
    song.pageSetup.copyright = '\n'
    song.pageSetup.words = ''
    song.pageSetup.music = ''
    song.pageSetup.wordsAndMusic = ''

    num, den = time_sig
    bar_ticks = int(num * 960 * (4 / den))
    dbars = double_bar_indices or set()

    headers = []
    start_tick = 960
    for i in range(num_measures):
        headers.append(
            MeasureHeader(
                number=i + 1,
                start=start_tick,
                hasDoubleBar=(i in dbars),
                keySignature=key,
                timeSignature=TimeSignature(numerator=num, denominator=Duration(value=den)),
            )
        )
        start_tick += bar_ticks
    song.measureHeaders = headers
    return song


def create_guitar_track(
    song: Song,
    number: int,
    name: str,
    instrument: int = 27,  # 27 = Clean Electric Guitar
    channel: int = 0,
    volume: int = 100,
    balance: int = 64,
    indicate_tuning: bool = False,
    color: tuple[int, int, int] = (52, 120, 200),
    tuning: list[tuple[int, int]] | None = None,
) -> Track:
    """Create a 6-string guitar track with Standard Notation + TAB enabled and no cluttering chord wall."""
    t_list = tuning or STANDARD_TUNING
    track = Track(
        song=song,
        number=number,
        name=name,
        strings=[GuitarString(s, midi) for s, midi in t_list],
        channel=MidiChannel(
            channel=channel,
            effectChannel=channel + 1,
            instrument=instrument,
            volume=volume,
            balance=balance,
        ),
        color=Color(*color),
        indicateTuning=indicate_tuning,
        isVisible=True,
        useRSE=True,
        settings=TrackSettings(
            tablature=True,
            notation=True,
            diagramList=False,
            diagramsInScore=False,
        ),
    )
    track.measures = [Measure(track, h) for h in song.measureHeaders]
    return track


def audit_track_playability(track: Track, max_span_low: int = 4, max_span_high: int = 5) -> list[str]:
    """Scan a Track for suspicious fret spans, cross-string slides, or large position jumps."""
    warnings = []
    prev_center = None
    for m_idx, m in enumerate(track.measures, start=1):
        for b_idx, b in enumerate(m.voices[0].beats, start=1):
            if not b.notes:
                prev_center = None
                continue
            fretted = [n.value for n in b.notes if n.value > 0 and n.type != NoteType.dead]
            if fretted:
                lo, hi = min(fretted), max(fretted)
                span = hi - lo
                limit = max_span_low if lo <= 5 else max_span_high
                if span > limit:
                    warnings.append(
                        f"[{track.name}] Bar {m_idx} Beat {b_idx}: wide fret span {lo}..{hi} (span={span})"
                    )
                center = (lo + hi) / 2.0
                if prev_center is not None and abs(center - prev_center) >= 6:
                    warnings.append(
                        f"[{track.name}] Bar {m_idx} Beat {b_idx}: large jump {prev_center:.1f} -> {center:.1f}"
                    )
                prev_center = center
    return warnings
