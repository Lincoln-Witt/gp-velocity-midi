# Application icon

GP Velocity MIDI does not ship a custom icon yet. Windows builds use the default
PyInstaller executable icon.

To add one later:

1. Add a `.ico` file here, for example `assets/gp-velocity-midi.ico` (256×256
   recommended, with smaller sizes embedded).
2. Append `--icon assets/gp-velocity-midi.ico` to the PyInstaller command in the
   README **Windows executable** section.