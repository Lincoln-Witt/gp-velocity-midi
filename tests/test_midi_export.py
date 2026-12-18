"""Quick checks for MIDI export pitch and note separation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import guitarpro
import mido
from guitarpro import Beat, BeatStatus, Note, NoteType

import processor


def _note_ons(midi: mido.MidiFile) -> list[int]:
    pitches: list[int] = []
    for track in midi.tracks:
        for message in track:
            if message.type == "note_on" and message.velocity > 0:
                pitches.append(message.note)
    return pitches


def _count_note_ons_at_pitch(midi: mido.MidiFile, pitch: int) -> int:
    count = 0
    for track in midi.tracks:
        for message in track:
            if message.type == "note_on" and message.velocity > 0 and message.note == pitch:
                count += 1
    return count


class MidiExportTests(unittest.TestCase):
    def test_repeated_open_a_stays_separate_gp5(self) -> None:
        root = Path(tempfile.mkdtemp())
        src = root / "chug.gp5"
        out = root / "chug.mid"
        song = guitarpro.Song()
        voice = song.tracks[0].measures[0].voices[0]
        cursor = 0
        eighth = processor.TICKS_PER_QUARTER // 2
        for _ in range(4):
            beat = Beat(voice)
            beat.status = BeatStatus.normal
            beat.start = cursor
            beat.duration = guitarpro.Duration(value=guitarpro.Duration.eighth)
            beat.notes.append(
                Note(beat, value=0, string=5, type=NoteType.normal),
            )
            voice.beats.append(beat)
            cursor += eighth
        guitarpro.write(song, src)
        result = processor.process_file(str(src), str(out), 70, 100)
        self.assertIsNone(result["error"])
        self.assertTrue(result["written"])
        midi = mido.MidiFile(str(out))
        self.assertEqual(_count_note_ons_at_pitch(midi, 45), 4)
        self.assertEqual(_note_ons(midi).count(45), 4)

    def test_open_string_pitches_gp5(self) -> None:
        root = Path(tempfile.mkdtemp())
        src = root / "tuning.gp5"
        out = root / "tuning.mid"
        song = guitarpro.Song()
        expected = [(6, 0, 40), (5, 0, 45), (1, 0, 64)]
        voice = song.tracks[0].measures[0].voices[0]
        cursor = 0
        quarter = processor.TICKS_PER_QUARTER
        for string_num, fret, pitch in expected:
            beat = Beat(voice)
            beat.status = BeatStatus.normal
            beat.start = cursor
            beat.duration = guitarpro.Duration(value=guitarpro.Duration.quarter)
            beat.notes.append(
                Note(beat, value=fret, string=string_num, type=NoteType.normal),
            )
            voice.beats.append(beat)
            cursor += quarter
        guitarpro.write(song, src)
        result = processor.process_file(str(src), str(out), 70, 100)
        self.assertIsNone(result["error"])
        midi = mido.MidiFile(str(out))
        pitches = _note_ons(midi)
        for _, _, pitch in expected:
            self.assertIn(pitch, pitches)

    def test_apollo_transposed_midi_pitch_is_lowered(self) -> None:
        from types import SimpleNamespace

        track = SimpleNamespace(strings=(64, 59, 55, 50, 45, 40), capo=0)
        # GPIF transposed notation is an octave above concert (A3 midi 57 sounds as A2 / 45).
        note = SimpleNamespace(
            is_percussion=False,
            string=None,
            fret=None,
            midi_pitch=57,
        )
        self.assertEqual(processor._apollo_pitch(note, track), 45)

    def test_apollo_prefers_string_tuning_over_transposed_midi_pitch(self) -> None:
        from types import SimpleNamespace

        track = SimpleNamespace(strings=(64, 59, 55, 50, 45, 40), capo=0)
        note = SimpleNamespace(
            is_percussion=False,
            string=4,
            fret=0,
            midi_pitch=69,
        )
        self.assertEqual(processor._apollo_pitch(note, track), 45)


if __name__ == "__main__":
    unittest.main()