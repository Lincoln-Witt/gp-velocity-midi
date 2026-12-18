# GP Velocity MIDI

**GP Velocity MIDI** exports [Guitar Pro](https://www.guitar-pro.com/) tablature to standard MIDI files. Set one velocity for palm-muted notes and another for everything else; your `.gp` / `.gp5` sources are never modified.

## Download

| Option | Where |
| --- | --- |
| **Windows .exe** | [GitHub Releases](https://github.com/Lincoln-Witt/gp-velocity-midi/releases) — download `GP-Velocity-MIDI.exe` from the latest tag |
| **From source** | Clone this repo, install dependencies, run `python main.py` (below) |

If no release is tagged yet, build the executable locally with [PyInstaller](#windows-executable-one-file) or run from source.

## What it does

- Reads Guitar Pro **3, 4, 5** (`.gp3`, `.gp4`, `.gp5`) via [PyGuitarPro](https://github.com/Perlence/PyGuitarPro)
- Reads **Guitar Pro 7/8** (`.gp`) and `.gpx` via [ApolloTab](https://github.com/Zhuwenqian/ApolloTab)
- Writes a `.mid` file next to each input (`song.gp5` → `song.mid`)
- Applies your **palm mute** and **normal** MIDI velocities (defaults 70 and 100)
- Keeps timing, tracks, and concert pitches suited for guitar (e.g. open A = MIDI 45)
- Runs exports on a background thread so the window stays responsive

MIDI velocity is stored as you enter it (1–127). A setting of **0** is written as **1**, because MIDI uses velocity 0 for note-off.

## Features

- Batch export: add multiple files, one **Export MIDI** run
- Per-file log: tracks, note counts, errors
- Remembers last velocities in `config.json` (beside the app or executable)
- MIT licensed; no Guitar Pro account required

## Requirements

- **Python 3.11+** (required for ApolloTab / `.gp` support)
- Windows, macOS, or Linux for the Python UI; the documented **.exe** build targets Windows

## Installation

```bash
git clone https://github.com/Lincoln-Witt/gp-velocity-midi.git
cd gp-velocity-midi
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate
pip install -r requirements.txt
```

## How to run

```bash
python main.py
```

1. Click **Add files** and select `.gp`, `.gpx`, `.gp3`, `.gp4`, or `.gp5` files.
2. Set **Palm mute velocity** and **Normal velocity**.
3. Click **Export MIDI**.

Existing `.mid` files with the same name are replaced. Unsupported extensions are reported in the log and do not stop the batch.

### Command line / library

```python
import processor

result = processor.process_file("song.gp5", "song.mid", pm_velocity=70, normal_velocity=100)
print(result["output_path"], result["notes_changed"], result["error"])
```

`processor.list_track_names(path)` returns track names for a supported file.

## Windows executable (one-file)

From the project folder, with dependencies installed (including `pyinstaller`):

```powershell
python -m PyInstaller --windowed --noconfirm --onefile --name GP-Velocity-MIDI --collect-all customtkinter main.py
```

On cmd.exe you can split across lines with `^` after each argument except the last.

Output: `dist\GP-Velocity-MIDI.exe`. Settings are saved as `config.json` next to the executable.

Optional icon: add `assets/gp-velocity-midi.ico` and pass `--icon assets/gp-velocity-midi.ico` (see [assets/ICON.md](assets/ICON.md)).

## Tests

```bash
python -m unittest tests.test_midi_export -v
python -c "import processor, main; print('imports ok')"
```

## Limitations

The exporter favors clear, DAW-friendly MIDI over a full Guitar Pro playback engine.

- Repeats and alternate endings export once, in score order
- Bends, slides, vibrato, harmonics, grace notes, let-ring, and swing feel are not rendered
- Dead notes export as short muted attacks; palm mute only changes velocity
- Each Guitar Pro track becomes one MIDI track (both tab voices on that track)
- Tempo and time signature are included; mid-score tempo changes on `.gp3`–`.gp5`; opening tempo only on `.gp` / `.gpx`
- Guitar Pro 7/8 multi-voice bars are aligned in the same measure window

## Supported formats

| Extension | Reader |
| --- | --- |
| `.gp3`, `.gp4`, `.gp5` | PyGuitarPro |
| `.gp` (Guitar Pro 7/8), `.gpx` | ApolloTab |

## Project layout

```
gp-velocity-midi/
├── main.py           # GUI (window title: GP Velocity MIDI)
├── processor.py      # Parse Guitar Pro, write MIDI
├── requirements.txt
├── LICENSE
├── assets/           # Icon placeholder notes
└── tests/
```

## License

MIT — see [LICENSE](LICENSE).