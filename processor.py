"""Export Guitar Pro files to MIDI.

.gp3, .gp4, and .gp5 are read with PyGuitarPro. .gp (Guitar Pro 7 and 8) and
.gpx are read with ApolloTab. Palm-muted notes and every other playable note
are written with the velocities the caller supplies. Timing uses 960 ticks per
quarter note. Bends, slides, and other playback effects are not rendered.
"""

from __future__ import annotations

import os
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import guitarpro
import mido

# Guitar Pro and this exporter both use 960 ticks per quarter note, so beat
# durations can be copied into the MIDI file without scaling.
TICKS_PER_QUARTER = guitarpro.Duration.quarterTime

# Kept for callers that still want Guitar Pro's eight stored dynamics.
# MIDI itself can hold any velocity from 1 to 127, so export uses the exact
# requested value unless snap_dynamics=True.
GP_VELOCITY_LEVELS: tuple[int, ...] = (15, 31, 47, 63, 79, 95, 111, 127)

_DYNAMIC_NAMES: dict[int, str] = {
    15: "pianississimo",
    31: "pianissimo",
    47: "piano",
    63: "mezzo-piano",
    79: "mezzo-forte",
    95: "forte",
    111: "fortissimo",
    127: "fortississimo",
}

PYGUITARPRO_EXTENSIONS: frozenset[str] = frozenset({".gp3", ".gp4", ".gp5"})
# .gp is Guitar Pro 7/8. .gpx is read by ApolloTab's own parser dispatch.
APOLLO_EXTENSIONS: frozenset[str] = frozenset({".gp", ".gpx"})
SUPPORTED_EXTENSIONS: frozenset[str] = PYGUITARPRO_EXTENSIONS | APOLLO_EXTENSIONS
MIDI_EXTENSIONS: frozenset[str] = frozenset({".mid", ".midi"})
_TIME_SIGNATURE_DENOMINATORS: frozenset[int] = frozenset({1, 2, 4, 8, 16, 32})

# Concert MIDI for standard guitar (6th string open E2=40, 5th A2=45, 1st E4=64).
# PyGuitarPro ``realValue`` and ApolloTab string tunings already use these numbers.
# GPIF transposed notation (common on .gp/.gpx) is 12 semitones higher when
# only ``midi_pitch`` is available and string data cannot be used.
_GPIF_TRANSPOSED_NOTATION_OFFSET = 12


def stored_velocity(velocity: int) -> int:
    """Map a velocity onto the eight dynamics a Guitar Pro file can store.

    Ties resolve to the lower level so the mapping never flips between runs.
    MIDI export does not use this unless ``snap_dynamics`` is set.
    """
    clamped = max(0, min(127, velocity))
    return min(GP_VELOCITY_LEVELS, key=lambda level: (abs(level - clamped), level))


def dynamic_name(velocity: int) -> str:
    """Return the dynamic name for a stored Guitar Pro velocity."""
    return _DYNAMIC_NAMES.get(velocity, "custom")


def midi_velocity(velocity: int, *, snap_dynamics: bool = False) -> int:
    """Return the velocity that will be written on a MIDI note-on.

    Velocity 0 is reserved for note-off, so a request of 0 is written as 1.
    """
    if snap_dynamics:
        velocity = stored_velocity(velocity)
    return max(1, min(127, velocity))


def list_track_names(input_path: str) -> list[str]:
    """Return track names in file order.

    Raises:
        ValueError: the extension is not a supported Guitar Pro file.
        guitarpro.GPException: a .gp3, .gp4, or .gp5 file is corrupt.
        OSError: the file cannot be read.
    """
    _ensure_supported(input_path)
    if Path(input_path).suffix.lower() in APOLLO_EXTENSIONS:
        return _apollo_track_names(_parse_apollotab(input_path))
    song = guitarpro.parse(input_path)
    return _track_names(song)


def process_file(
    input_path: str,
    output_path: str,
    pm_velocity: int,
    normal_velocity: int,
    *,
    snap_dynamics: bool = False,
) -> dict:
    """Read a Guitar Pro file and write a MIDI file with the given velocities.

    Palm-muted notes receive ``pm_velocity``. Every other playable note receives
    ``normal_velocity``. Rests produce no events. A tie extends the previous
    note on that string instead of starting a new one. The Guitar Pro file is
    only read.

    Returns:
        A summary with ``notes_changed``, ``tracks``, and ``error``. ``error``
        is ``None`` when the export succeeds. ``output_path`` is the MIDI file
        that was written. ``applied_pm_velocity`` and ``applied_normal_velocity``
        are the velocities actually stored in the file.
    """
    summary = _empty_summary()
    try:
        pm_velocity = _require_velocity(pm_velocity, "Palm mute velocity")
        normal_velocity = _require_velocity(normal_velocity, "Normal velocity")
        _ensure_supported(input_path)
        source = Path(input_path)
        if not source.is_file():
            summary["error"] = f"File not found: {input_path}"
            return summary

        destination = Path(output_path)
        if destination.suffix.lower() not in MIDI_EXTENSIONS:
            summary["error"] = "Output must use a .mid or .midi extension."
            return summary

        applied_pm = midi_velocity(pm_velocity, snap_dynamics=snap_dynamics)
        applied_normal = midi_velocity(normal_velocity, snap_dynamics=snap_dynamics)
        summary["applied_pm_velocity"] = applied_pm
        summary["applied_normal_velocity"] = applied_normal

        try:
            if source.suffix.lower() in APOLLO_EXTENSIONS:
                song = _parse_apollotab(str(source))
                summary["tracks"] = len(song.tracks)
                summary["track_names"] = _apollo_track_names(song)
                summary["title"] = (getattr(song, "title", "") or "").strip()
                midi, palm_count, normal_count = _build_midi_from_apollotab(
                    song, applied_pm, applied_normal
                )
            else:
                try:
                    song = guitarpro.parse(str(source))
                except guitarpro.GPException as exc:
                    summary["error"] = _format_read_error(exc)
                    return summary
                summary["tracks"] = len(song.tracks)
                summary["track_names"] = _track_names(song)
                summary["title"] = (song.title or "").strip()
                midi, palm_count, normal_count = _build_midi(
                    song, applied_pm, applied_normal
                )
        except ValueError:
            raise
        except Exception as exc:
            if source.suffix.lower() not in APOLLO_EXTENSIONS:
                raise
            summary["error"] = _format_apollo_error(source.suffix.lower(), exc)
            return summary
        summary["palm_mute_changed"] = palm_count
        summary["normal_changed"] = normal_count
        summary["notes_changed"] = palm_count + normal_count

        _write_midi(midi, destination)
        summary["output_path"] = str(destination)
        summary["written"] = True
    except ValueError as exc:
        summary["error"] = str(exc)
    except OSError as exc:
        summary["error"] = f"Could not read or write the file: {exc}"
    except Exception as exc:
        summary["error"] = f"Unexpected error ({type(exc).__name__}): {exc}"
    return summary


def _format_read_error(exc: guitarpro.GPException) -> str:
    # PyGuitarPro reports a bad header as an "unsupported version" whose text
    # is whatever bytes it managed to read. That string is not useful in the UI.
    if "unsupported version" in str(exc).lower():
        return (
            "This file is not a Guitar Pro 3, 4, or 5 file. "
            "It may be damaged, or it may be a newer Guitar Pro format."
        )
    return f"This file is not a readable Guitar Pro 3, 4, or 5 file ({exc})."


def _empty_summary() -> dict:
    return {
        "notes_changed": 0,
        "tracks": 0,
        "error": None,
        "track_names": [],
        "title": "",
        "palm_mute_changed": 0,
        "normal_changed": 0,
        "notes_unchanged": 0,
        "applied_pm_velocity": None,
        "applied_normal_velocity": None,
        "output_path": None,
        "written": False,
    }


def _require_velocity(value: int, label: str) -> int:
    # bool is a subclass of int; reject it so True is not treated as velocity 1.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer from 0 to 127.")
    if value < 0 or value > 127:
        raise ValueError(f"{label} must be an integer from 0 to 127.")
    return value


def _ensure_supported(input_path: str) -> None:
    extension = Path(input_path).suffix.lower()
    if extension in SUPPORTED_EXTENSIONS:
        return
    shown = extension or "(no extension)"
    raise ValueError(
        f"Unsupported format {shown}. Supported files are .gp3, .gp4, .gp5, "
        ".gpx, and .gp (Guitar Pro 7 and 8)."
    )


def _track_names(song: guitarpro.Song) -> list[str]:
    names: list[str] = []
    for index, track in enumerate(song.tracks, start=1):
        name = (track.name or "").strip() or f"Track {index}"
        names.append(name)
    return names


def _is_palm_muted(note: guitarpro.Note) -> bool:
    effect = getattr(note, "effect", None)
    return bool(getattr(effect, "palmMute", False))


@dataclass
class _MidiNote:
    start: int
    end: int
    pitch: int
    velocity: int
    palm_muted: bool


def _build_midi(
    song: guitarpro.Song,
    pm_velocity: int,
    normal_velocity: int,
) -> tuple[mido.MidiFile, int, int]:
    """Create a type-1 MIDI file with one track per Guitar Pro track."""
    origin = song.measureHeaders[0].start if song.measureHeaders else 0
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_QUARTER)
    tempo_events = _tempo_events(song, origin)
    time_events = _time_signature_events(song, origin)

    palm_count = 0
    normal_count = 0
    gp_tracks = list(song.tracks) or []
    if not gp_tracks:
        midi.tracks.append(_render_track(_conductor_events(tempo_events, time_events, "MIDI")))
        return midi, 0, 0

    for index, gp_track in enumerate(gp_tracks):
        notes = _collect_notes(gp_track, origin, pm_velocity, normal_velocity)
        for note in notes:
            if note.palm_muted:
                palm_count += 1
            else:
                normal_count += 1

        name = (gp_track.name or "").strip() or f"Track {index + 1}"
        events: list[tuple[int, int, mido.Message]] = []
        if index == 0:
            events.extend(_conductor_events(tempo_events, time_events, name))
        else:
            events.append((0, 0, mido.MetaMessage("track_name", name=name)))
        events.extend(_instrument_events(gp_track))
        channel = _midi_channel(gp_track)
        for note in notes:
            events.append(
                (
                    note.start,
                    2,
                    mido.Message(
                        "note_on",
                        channel=channel,
                        note=note.pitch,
                        velocity=note.velocity,
                    ),
                )
            )
            events.append(
                (
                    note.end,
                    1,
                    mido.Message(
                        "note_off",
                        channel=channel,
                        note=note.pitch,
                        velocity=0,
                    ),
                )
            )
        midi.tracks.append(_render_track(events))
    return midi, palm_count, normal_count


def _conductor_events(
    tempo_events: list[tuple[int, int]],
    time_events: list[tuple[int, int, int]],
    track_name: str,
) -> list[tuple[int, int, mido.Message]]:
    events: list[tuple[int, int, mido.Message]] = [
        (0, 0, mido.MetaMessage("track_name", name=track_name))
    ]
    for tick, bpm in tempo_events:
        events.append(
            (
                tick,
                0,
                mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm)),
            )
        )
    for tick, numerator, denominator in time_events:
        events.append(
            (
                tick,
                0,
                mido.MetaMessage(
                    "time_signature",
                    numerator=numerator,
                    denominator=denominator,
                ),
            )
        )
    return events


def _instrument_events(track: guitarpro.Track) -> list[tuple[int, int, mido.Message]]:
    if getattr(track, "isPercussionTrack", False):
        return []
    channel = _midi_channel(track)
    midi_channel = getattr(track, "channel", None)
    instrument = 0
    volume = 104
    balance = 64
    if midi_channel is not None:
        instrument = _clamp_int(getattr(midi_channel, "instrument", 0), 0, 127, default=0)
        volume = _clamp_int(getattr(midi_channel, "volume", 104), 0, 127, default=104)
        balance = _clamp_int(getattr(midi_channel, "balance", 64), 0, 127, default=64)
    return [
        (0, 0, mido.Message("program_change", channel=channel, program=instrument)),
        (0, 0, mido.Message("control_change", channel=channel, control=7, value=volume)),
        (0, 0, mido.Message("control_change", channel=channel, control=10, value=balance)),
    ]


def _tempo_events(song: guitarpro.Song, origin: int) -> list[tuple[int, int]]:
    events = [(0, _bpm(getattr(song, "tempo", 120)))]
    for track in song.tracks:
        for _voice_index, beat, start, _duration in _iter_timed_beats(track):
            change = getattr(getattr(beat, "effect", None), "mixTableChange", None)
            tempo = getattr(change, "tempo", None) if change is not None else None
            value = getattr(tempo, "value", None) if tempo is not None else None
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                continue
            events.append((max(0, start - origin), _bpm(value)))
    return _dedupe_by_tick(events)


def _time_signature_events(
    song: guitarpro.Song,
    origin: int,
) -> list[tuple[int, int, int]]:
    events: list[tuple[int, int, int]] = []
    previous: tuple[int, int] | None = None
    for header in song.measureHeaders:
        signature = header.timeSignature
        numerator = _clamp_int(getattr(signature, "numerator", 4), 1, 32, default=4)
        denominator = getattr(getattr(signature, "denominator", None), "value", 4)
        if denominator not in _TIME_SIGNATURE_DENOMINATORS:
            denominator = 4
        current = (numerator, int(denominator))
        if current == previous:
            continue
        tick = max(0, int(header.start) - origin)
        events.append((tick, current[0], current[1]))
        previous = current
    if not events:
        events.append((0, 4, 4))
    return events


def _dedupe_by_tick(events: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Keep the last tempo requested at each tick."""
    by_tick: dict[int, int] = {}
    for tick, value in events:
        by_tick[max(0, tick)] = value
    return sorted(by_tick.items())


def _collect_notes(
    track: guitarpro.Track,
    origin: int,
    pm_velocity: int,
    normal_velocity: int,
) -> list[_MidiNote]:
    """Turn one Guitar Pro track into pitched notes on a shared timeline.

    ``active`` remembers the latest note on each voice and string so a tie can
    lengthen it. A later note on that same string cuts the previous one so
    two attacks on one string do not stack.
    """
    active: dict[tuple[int, int], _MidiNote] = {}
    finished: list[_MidiNote] = []

    def close_at(key: tuple[int, int], tick: int) -> None:
        note = active.pop(key, None)
        if note is None:
            return
        note.end = min(note.end, tick)
        if note.end > note.start:
            finished.append(note)

    for voice_index, beat, start, duration in _iter_timed_beats(track):
        if beat.status in (guitarpro.BeatStatus.rest, guitarpro.BeatStatus.empty):
            continue
        for gp_note in beat.notes:
            if gp_note.type == guitarpro.NoteType.rest:
                continue
            pitch = _pitch(gp_note)
            if pitch is None:
                continue
            tick = max(0, start - origin)
            length = _note_length(gp_note, duration)
            end = tick + length
            key = (voice_index, int(getattr(gp_note, "string", 0) or 0))
            if gp_note.type == guitarpro.NoteType.tie and key in active:
                previous = active[key]
                # A tie continues the open note. A gap means the tie is broken.
                if previous.pitch == pitch and previous.end >= tick:
                    previous.end = max(previous.end, end)
                    continue
            if key in active:
                close_at(key, tick)
            palm_muted = _is_palm_muted(gp_note)
            active[key] = _MidiNote(
                start=tick,
                end=end,
                pitch=pitch,
                velocity=pm_velocity if palm_muted else normal_velocity,
                palm_muted=palm_muted,
            )

    for key in list(active):
        note = active.pop(key)
        if note.end > note.start:
            finished.append(note)
    return finished


def _iter_timed_beats(track: guitarpro.Track):
    """Yield ``(voice index, beat, absolute start, duration in ticks)``."""
    for measure in track.measures:
        measure_start = int(getattr(measure, "start", 0) or 0)
        for voice_index, voice in enumerate(measure.voices):
            beats = list(voice.beats)
            if beats and all(beat.start is not None for beat in beats):
                beats.sort(key=lambda beat: int(beat.start))
            cursor = measure_start
            for beat in beats:
                duration = _beat_duration(beat)
                start = int(beat.start) if beat.start is not None else cursor
                yield voice_index, beat, start, duration
                if beat.status != guitarpro.BeatStatus.empty:
                    cursor = start + duration


def _beat_duration(beat: guitarpro.Beat) -> int:
    if beat.status == guitarpro.BeatStatus.empty:
        return 0
    try:
        ticks = int(round(float(beat.duration.time)))
    except (TypeError, ValueError, AttributeError):
        ticks = TICKS_PER_QUARTER
    return max(0, ticks)


def _note_length(note: guitarpro.Note, beat_ticks: int) -> int:
    # Dead notes are muted attacks. A short fixed length is closer than letting
    # them ring for the whole written value. Other effects are left unrendered.
    if note.type == guitarpro.NoteType.dead:
        return max(1, min(beat_ticks, TICKS_PER_QUARTER // 8))
    percent = getattr(note, "durationPercent", 1.0) or 1.0
    try:
        percent = float(percent)
    except (TypeError, ValueError):
        percent = 1.0
    if percent <= 0:
        percent = 1.0
    return max(1, int(round(beat_ticks * percent)))


def _export_midi_pitch(pitch: int, *, from_transposed_notation: bool = False) -> int | None:
    """Map a source pitch to the concert MIDI note written in the file."""
    if from_transposed_notation:
        pitch -= _GPIF_TRANSPOSED_NOTATION_OFFSET
    if pitch < 0 or pitch > 127:
        return None
    return pitch


def _pitch(note: guitarpro.Note) -> int | None:
    track = note.beat.voice.measure.track
    string_num = int(getattr(note, "string", 0) or 0)
    strings = track.strings
    if string_num < 1 or string_num > len(strings):
        try:
            return _export_midi_pitch(int(note.realValue))
        except (TypeError, ValueError, IndexError, AttributeError):
            return None
    try:
        fret = int(note.value)
    except (TypeError, ValueError):
        return None
    if fret < 0:
        return None
    capo = _clamp_int(getattr(track, "offset", 0), 0, 24, default=0)
    from_fretboard = _fretboard_midi(strings[string_num - 1].value, fret, capo)
    try:
        raw = int(note.realValue)
    except (TypeError, ValueError, IndexError, AttributeError):
        return from_fretboard
    if from_fretboard is not None:
        compared = raw + capo
        if compared == from_fretboard or compared - from_fretboard in (12, 24):
            return from_fretboard
    return _export_midi_pitch(raw + capo)


def _fretboard_midi(open_string_midi: int, fret: int, capo: int = 0) -> int | None:
    return _export_midi_pitch(open_string_midi + fret + capo)


def _midi_channel(track: guitarpro.Track) -> int:
    if getattr(track, "isPercussionTrack", False):
        return 9
    midi_channel = getattr(track, "channel", None)
    number = getattr(midi_channel, "channel", 0) if midi_channel is not None else 0
    return _clamp_int(number, 0, 15, default=0)


def _clamp_int(value, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        try:
            value = int(value)
        except (TypeError, ValueError):
            return default
    return max(low, min(high, value))


def _bpm(value) -> int:
    bpm = _clamp_int(value, 1, 999, default=120)
    return bpm if bpm > 0 else 120


def _render_track(events: list[tuple[int, int, mido.Message]]) -> mido.MidiTrack:
    """Sort absolute events and store MIDI delta times.

    At one tick, tempo and time signature come first, then note-offs, then
    note-ons. That order lets a note end and another begin on the same pitch
    without the new note being silenced immediately.
    """
    track = mido.MidiTrack()
    last_tick = 0
    for tick, _order, message in sorted(events, key=lambda item: (item[0], item[1])):
        message.time = max(0, tick - last_tick)
        track.append(message)
        last_tick = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track


def _format_apollo_error(extension: str, exc: Exception) -> str:
    kind = "Guitar Pro 7/8 file" if extension == ".gp" else "Guitar Pro file"
    if isinstance(exc, zipfile.BadZipFile) or "zip file" in str(exc).lower():
        return (
            f"This is not a readable {kind}. "
            "It may be damaged, or the extension may not match the contents."
        )
    if isinstance(exc, KeyError):
        return f"This {kind} is missing the score data needed to export MIDI."
    return f"Could not read this {kind} ({type(exc).__name__}: {exc})."


def _parse_apollotab(input_path: str):
    """Read a .gp or .gpx file with ApolloTab's ``parse_score``.

    ApolloTab's package import also loads a PyQt tablature viewer. Parsing does
    not need that viewer, so a missing PyQt5 still leaves ``parse_score`` usable.
    """
    parse_score = _load_parse_score()
    return parse_score(input_path)


def _load_parse_score():
    try:
        from ApolloTab import parse_score
    except ModuleNotFoundError as exc:
        if "PyQt5" not in str(exc):
            raise ImportError(
                "ApolloTab is required for .gp and .gpx files. "
                "Install dependencies with: pip install -r requirements.txt"
            ) from exc
        # The parser module is imported before the Qt viewer fails.
        parser = sys.modules.get("ApolloTab.parser")
        parse_score = getattr(parser, "parse_score", None)
        if parse_score is None:
            raise ImportError(
                "ApolloTab's parser could not be loaded. "
                "Install dependencies with: pip install -r requirements.txt"
            ) from exc
    return parse_score


def _apollo_track_names(song) -> list[str]:
    names: list[str] = []
    for index, track in enumerate(getattr(song, "tracks", []) or [], start=1):
        name = (getattr(track, "name", "") or "").strip() or f"Track {index}"
        names.append(name)
    return names


def _build_midi_from_apollotab(
    song,
    pm_velocity: int,
    normal_velocity: int,
) -> tuple[mido.MidiFile, int, int]:
    """Turn an ApolloTab song into the same kind of MIDI file as the GP3/4/5 path."""
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_QUARTER)
    tempo_events = [(0, _bpm(getattr(song, "tempo", 120)))]
    time_events = _apollo_time_events(song)
    tracks = list(getattr(song, "tracks", []) or [])
    palm_count = 0
    normal_count = 0
    if not tracks:
        midi.tracks.append(_render_track(_conductor_events(tempo_events, time_events, "MIDI")))
        return midi, 0, 0

    for index, gp_track in enumerate(tracks):
        notes = _collect_apollo_notes(gp_track, pm_velocity, normal_velocity)
        for note in notes:
            if note.palm_muted:
                palm_count += 1
            else:
                normal_count += 1

        name = (getattr(gp_track, "name", "") or "").strip() or f"Track {index + 1}"
        events: list[tuple[int, int, mido.Message]] = []
        if index == 0:
            events.extend(_conductor_events(tempo_events, time_events, name))
        else:
            events.append((0, 0, mido.MetaMessage("track_name", name=name)))
        channel = _apollo_channel(gp_track, index)
        if not getattr(gp_track, "is_percussion", False):
            events.extend(_apollo_instrument_events(gp_track, channel))
        for note in notes:
            events.append(
                (
                    note.start,
                    2,
                    mido.Message(
                        "note_on",
                        channel=channel,
                        note=note.pitch,
                        velocity=note.velocity,
                    ),
                )
            )
            events.append(
                (
                    note.end,
                    1,
                    mido.Message(
                        "note_off",
                        channel=channel,
                        note=note.pitch,
                        velocity=0,
                    ),
                )
            )
        midi.tracks.append(_render_track(events))
    return midi, palm_count, normal_count


def _apollo_channel(track, index: int) -> int:
    if getattr(track, "is_percussion", False):
        return 9
    channel = index % 16
    if channel == 9:
        channel = 10 % 16
    return channel


def _apollo_instrument_events(track, channel: int) -> list[tuple[int, int, mido.Message]]:
    program = _clamp_int(getattr(track, "instrument", 0), 0, 127, default=0)
    events: list[tuple[int, int, mido.Message]] = []
    bank_msb = _clamp_int(getattr(track, "midi_bank_msb", 0), 0, 127, default=0)
    bank_lsb = _clamp_int(getattr(track, "midi_bank_lsb", 0), 0, 127, default=0)
    if bank_msb or bank_lsb:
        events.append((0, 0, mido.Message("control_change", channel=channel, control=0, value=bank_msb)))
        events.append((0, 0, mido.Message("control_change", channel=channel, control=32, value=bank_lsb)))
    events.extend(
        [
            (0, 0, mido.Message("program_change", channel=channel, program=program)),
            (0, 0, mido.Message("control_change", channel=channel, control=7, value=104)),
            (0, 0, mido.Message("control_change", channel=channel, control=10, value=64)),
        ]
    )
    return events


def _apollo_time_events(song) -> list[tuple[int, int, int]]:
    tracks = list(getattr(song, "tracks", []) or [])
    measures = list(tracks[0].measures) if tracks else []
    events: list[tuple[int, int, int]] = []
    previous: tuple[int, int] | None = None
    tick = 0
    for measure in measures:
        numerator, denominator = _apollo_signature(measure)
        if (numerator, denominator) != previous:
            events.append((tick, numerator, denominator))
            previous = (numerator, denominator)
        tick += _apollo_measure_span(measure)
    return events or [(0, 4, 4)]


def _apollo_signature(measure) -> tuple[int, int]:
    raw = getattr(measure, "time_signature", (4, 4)) or (4, 4)
    try:
        numerator, denominator = int(raw[0]), int(raw[1])
    except (TypeError, ValueError, IndexError):
        return 4, 4
    if numerator < 1 or numerator > 32 or denominator not in _TIME_SIGNATURE_DENOMINATORS:
        return 4, 4
    return numerator, denominator


def _apollo_measure_span(measure) -> int:
    """Length of a measure on the timeline, in MIDI ticks.

    A pickup bar uses the written beats when they are shorter than the time
    signature. Later bars always advance by the time signature, so a second
    voice stored after the first does not push the next bar later.
    """
    signature = _apollo_signature_ticks(measure)
    if not getattr(measure, "is_anacrusis", False):
        return signature
    content = sum(_apollo_beat_ticks(beat) for beat in getattr(measure, "beats", []) or [])
    if 0 < content < signature:
        return content
    return signature


def _apollo_signature_ticks(measure) -> int:
    numerator, denominator = _apollo_signature(measure)
    return int(round(numerator * TICKS_PER_QUARTER * 4 / denominator))


def _apollo_beat_ticks(beat) -> int:
    try:
        quarters = float(beat.duration_value)
    except (TypeError, ValueError, AttributeError):
        quarters = 1.0
    if quarters < 0:
        return 0
    return int(round(quarters * TICKS_PER_QUARTER))


def _collect_apollo_notes(track, pm_velocity: int, normal_velocity: int) -> list[_MidiNote]:
    """Walk ApolloTab tracks, measures, and beats into MIDI notes.

    ApolloTab stores every voice of a bar in one beat list, voice after voice.
    When the cursor passes the end of the bar, the next beat starts again at
    the bar so the extra voice shares that bar's time.
    """
    active: dict[tuple, _MidiNote] = {}
    finished: list[_MidiNote] = []

    def close_at(key: tuple, tick: int) -> None:
        note = active.pop(key, None)
        if note is None:
            return
        note.end = min(note.end, tick)
        if note.end > note.start:
            finished.append(note)

    timeline = 0
    for measure in getattr(track, "measures", []) or []:
        measure_start = timeline
        measure_end = measure_start + _apollo_measure_span(measure)
        cursor = measure_start
        voice_index = 0
        for beat in getattr(measure, "beats", []) or []:
            duration = _apollo_beat_ticks(beat)
            if cursor >= measure_end and duration > 0:
                voice_index += 1
                cursor = measure_start
            if not (getattr(beat, "is_rest", False) and not beat.notes):
                for gp_note in getattr(beat, "notes", []) or []:
                    if getattr(gp_note, "is_rest", False):
                        continue
                    pitch = _apollo_pitch(gp_note, track)
                    if pitch is None:
                        continue
                    length = _apollo_note_length(gp_note, duration)
                    end = cursor + length
                    string = getattr(gp_note, "string", 0)
                    if getattr(gp_note, "is_percussion", False) or not isinstance(string, int) or string < 0:
                        key = (voice_index, "percussion", pitch)
                    else:
                        key = (voice_index, string)
                    if getattr(gp_note, "is_tie_destination", False) and key in active:
                        previous = active[key]
                        if previous.pitch == pitch and previous.end >= cursor:
                            previous.end = max(previous.end, end)
                            continue
                    if key in active:
                        close_at(key, cursor)
                    palm_muted = _apollo_is_palm_muted(gp_note)
                    active[key] = _MidiNote(
                        start=cursor,
                        end=end,
                        pitch=pitch,
                        velocity=pm_velocity if palm_muted else normal_velocity,
                        palm_muted=palm_muted,
                    )
            cursor += duration
        timeline = measure_end

    for key in list(active):
        note = active.pop(key)
        if note.end > note.start:
            finished.append(note)
    return finished


def _apollo_is_palm_muted(note) -> bool:
    # GP7 stores an explicit flag. GPX notes parsed by ApolloTab only set the
    # technique. Dead notes are also tagged P.M. by that parser, so a dead
    # note without the flag keeps the normal velocity.
    if getattr(note, "is_palm_mute", False):
        return True
    if getattr(note, "is_dead", False):
        return False
    for technique in getattr(note, "techniques", []) or []:
        if getattr(technique, "name", "") == "PALM_MUTE" or getattr(technique, "value", "") == "P.M.":
            return True
    return False


def _apollo_note_length(note, beat_ticks: int) -> int:
    if getattr(note, "is_dead", False):
        return max(1, min(max(beat_ticks, 1), TICKS_PER_QUARTER // 8))
    length = max(beat_ticks, 1)
    staccato = getattr(note, "is_staccato", False)
    if not staccato:
        for technique in getattr(note, "techniques", []) or []:
            if getattr(technique, "name", "") == "STACCATO":
                staccato = True
                break
    if staccato:
        length = max(1, length // 2)
    return length


def _apollo_pitch(note, track) -> int | None:
    if getattr(note, "is_percussion", False):
        index = getattr(note, "percussion_articulation", -1)
        articulations = getattr(track, "percussion_articulations", []) or []
        if isinstance(index, int) and 0 <= index < len(articulations):
            mapped = getattr(articulations[index], "output_midi_number", -1)
            if isinstance(mapped, int) and 0 <= mapped <= 127:
                return mapped
        if isinstance(index, int) and 0 <= index <= 127:
            return index
    capo = _clamp_int(getattr(track, "capo", 0), 0, 24, default=0)
    string = getattr(note, "string", None)
    fret = getattr(note, "fret", None)
    strings = getattr(track, "strings", ()) or ()
    if isinstance(string, int) and isinstance(fret, int) and 0 <= string < len(strings) and fret >= 0:
        computed = _fretboard_midi(int(strings[string]), fret, capo)
        if computed is not None:
            return computed
    pitch = getattr(note, "midi_pitch", None)
    if isinstance(pitch, int) and 1 <= pitch <= 127:
        return _export_midi_pitch(pitch + capo, from_transposed_notation=True)
    return None


def _write_midi(midi: mido.MidiFile, output_path: Path) -> None:
    """Write via a temp file, then replace the destination.

    A failed save leaves any MIDI file that was already there in place.
    The Guitar Pro source is never opened for writing.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".gpvel-",
        suffix=output_path.suffix,
        dir=output_path.parent,
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        midi.save(tmp_path)
        os.replace(tmp_path, output_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
