# Guitar Pro Velocity Tool

A desktop utility for adjusting note velocities in Guitar Pro tablature files. Built with Python and CustomTkinter for a modern, simple GUI.

## Features (planned)

- Open and save Guitar Pro files (GP3, GP4, GP5)
- Batch or selective velocity adjustment (e.g., scale, offset, normalize)
- Preview changes before writing output
- Preserve track, tuning, and non-velocity metadata where possible
- Optional export of modified files with a clear naming convention

## Installation

1. **Python 3.10+** is recommended.
2. Clone or download this repository.
3. Create and activate a virtual environment (optional but recommended):

   ```bash
   python -m venv .venv
   # Windows
   .venv\Scripts\activate
   # macOS / Linux
   source .venv/bin/activate
   ```

4. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

## How to run

Application logic is not implemented yet. When ready:

```bash
python main.py
```

## Supported formats

This tool targets **Guitar Pro 3, 4, and 5** files (`.gp3`, `.gp4`, `.gp5`) via [PyGuitarPro](https://github.com/Perlence/PyGuitarPro).

**GPX / GP6+** and other formats are **not** supported in the initial scope.

## Future plans

- GUI for per-track velocity rules and presets
- Undo-safe workflow and backup-friendly defaults
- Standalone Windows build with PyInstaller
- Automated tests for parsing and velocity transforms
- Optional CLI mode for scripting batch jobs

## Project layout

```
guitar-pro-velocity/
├── main.py           # GUI entry point
├── processor.py      # Core Guitar Pro processing logic
├── src/              # Shared modules (as the app grows)
└── tests/            # Test suite
```

## License

TBD — add a license before public distribution.