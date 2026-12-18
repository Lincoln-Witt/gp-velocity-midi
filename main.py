"""Desktop GUI for GP Velocity MIDI.

Run with ``python main.py``. Processing happens on a background thread so the
window stays responsive. When the app is frozen with PyInstaller, settings are
stored next to the executable rather than in the one-file unpack folder. See
the README for the full Windows one-file build command.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import customtkinter as ctk
except ImportError:
    sys.stderr.write(
        "customtkinter is not installed. Run: pip install -r requirements.txt\n"
    )
    raise SystemExit(1)

try:
    import processor
except ImportError as exc:
    sys.stderr.write(
        f"Missing dependency ({exc}). Run: pip install -r requirements.txt\n"
    )
    raise SystemExit(1)

DEFAULT_PM_VELOCITY = 70
DEFAULT_NORMAL_VELOCITY = 100
APP_TITLE = "GP Velocity MIDI"


def config_path() -> Path:
    """Return the settings file path, writable in both source and frozen runs."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "config.json"
    return Path(__file__).resolve().parent / "config.json"


def output_path_for(source: Path) -> Path:
    """Write ``song.mid`` beside ``song.gp5``. The Guitar Pro file stays put."""
    return source.with_suffix(".mid")


def format_file_report(result: dict) -> str:
    """Build the per-file log block from a ``process_file`` summary."""
    if result.get("error"):
        return f"  ERROR: {result['error']}"

    lines: list[str] = []
    title = result.get("title") or ""
    if title:
        lines.append(f"  Title: {title}")
    names = result.get("track_names") or []
    track_list = ", ".join(names) if names else "(no tracks)"
    lines.append(f"  Tracks ({result.get('tracks', 0)}): {track_list}")

    changed = result.get("notes_changed", 0)
    pm_changed = result.get("palm_mute_changed", 0)
    normal_changed = result.get("normal_changed", 0)
    if result.get("written"):
        destination = Path(result["output_path"]).name
        lines.append(
            f"  Exported {changed} notes "
            f"({pm_changed} palm mute, {normal_changed} normal)."
        )
        lines.append(f"  MIDI exported to {destination}")
    else:
        lines.append("  No MIDI file was written.")
    return "\n".join(lines)


class IntStepper(ctk.CTkFrame):
    """Whole-number field with step buttons, styled like the rest of the window."""

    def __init__(
        self,
        master,
        initial: int,
        minimum: int = 0,
        maximum: int = 127,
        on_change=None,
    ):
        super().__init__(master, fg_color="transparent")
        self.minimum = minimum
        self.maximum = maximum
        self._on_change = on_change

        self.entry = ctk.CTkEntry(self, width=72, justify="center")
        self.entry.grid(row=0, column=0, padx=(0, 6))
        self.entry.insert(0, str(initial))
        self.entry.bind("<KeyRelease>", lambda _event: self._notify())
        self.entry.bind("<FocusOut>", lambda _event: self._notify())

        ctk.CTkButton(self, text="−", width=32, command=lambda: self._step(-1)).grid(
            row=0, column=1, padx=2
        )
        ctk.CTkButton(self, text="+", width=32, command=lambda: self._step(1)).grid(
            row=0, column=2, padx=(2, 0)
        )

    def get(self) -> int:
        text = self.entry.get().strip()
        if not text or not _is_int_text(text):
            raise ValueError(f"Enter a whole number from {self.minimum} to {self.maximum}.")
        value = int(text)
        if value < self.minimum or value > self.maximum:
            raise ValueError(
                f"Enter a whole number from {self.minimum} to {self.maximum}."
            )
        return value

    def set(self, value: int) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, str(value))

    def _step(self, delta: int) -> None:
        try:
            current = self.get()
        except ValueError:
            current = self.minimum
        self.set(max(self.minimum, min(self.maximum, current + delta)))
        self._notify()

    def _notify(self) -> None:
        if self._on_change is not None:
            self._on_change()


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("860x740")
        self.minsize(680, 560)

        self.files: list[Path] = []
        self._busy = False
        self._config_warning: str | None = None
        # Worker threads only push events. The UI thread drains this queue.
        self._events: queue.Queue = queue.Queue()
        saved = self._load_config()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(5, weight=2)

        self._build_header()
        self._build_files()
        self._build_velocities(saved)
        self._build_export_note()
        self._build_actions()
        self._build_log()

        self._refresh_velocity_hint()
        self._log("Add one or more .gp, .gpx, .gp3, .gp4, or .gp5 files, then export MIDI.")
        if self._config_warning:
            self._log(self._config_warning)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(50, self._poll_events)

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        ctk.CTkLabel(
            header,
            text=APP_TITLE,
            font=ctk.CTkFont(size=22, weight="bold"),
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            header,
            text="Turn Guitar Pro tabs into MIDI with separate palm-mute and normal velocities.",
            anchor="w",
            text_color=("gray30", "gray70"),
        ).pack(anchor="w", pady=(2, 0))

    def _build_files(self) -> None:
        frame = ctk.CTkFrame(self)
        frame.grid(row=1, column=0, sticky="nsew", padx=16, pady=8)
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(frame, text="Files", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 6)
        )

        buttons = ctk.CTkFrame(frame, fg_color="transparent")
        buttons.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        ctk.CTkButton(buttons, text="Add files", width=110, command=self._add_files).pack(
            side="left"
        )
        ctk.CTkButton(
            buttons, text="Remove", width=90, command=self._remove_selected
        ).pack(side="left", padx=8)
        ctk.CTkButton(buttons, text="Clear", width=80, command=self._clear_files).pack(
            side="left"
        )

        list_frame = ctk.CTkFrame(frame, fg_color="transparent")
        list_frame.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 12))
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_rowconfigure(0, weight=1)

        # customtkinter has no multi-select list, so a styled tk Listbox is used.
        self.file_list = tk_listbox(list_frame)
        self.file_list.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.file_list.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.file_list.configure(yscrollcommand=scroll.set)

    def _build_velocities(self, saved: dict) -> None:
        frame = ctk.CTkFrame(self)
        frame.grid(row=2, column=0, sticky="ew", padx=16, pady=8)
        frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            frame, text="Velocities", font=ctk.CTkFont(size=15, weight="bold")
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(12, 8))

        ctk.CTkLabel(frame, text="Palm mute velocity").grid(
            row=1, column=0, sticky="w", padx=12, pady=4
        )
        self.pm_velocity = IntStepper(
            frame,
            initial=_saved_velocity(saved, "pm_velocity", DEFAULT_PM_VELOCITY),
            on_change=self._refresh_velocity_hint,
        )
        self.pm_velocity.grid(row=1, column=1, sticky="w", padx=12, pady=4)

        ctk.CTkLabel(frame, text="Normal velocity").grid(
            row=2, column=0, sticky="w", padx=12, pady=4
        )
        self.normal_velocity = IntStepper(
            frame,
            initial=_saved_velocity(saved, "normal_velocity", DEFAULT_NORMAL_VELOCITY),
            on_change=self._refresh_velocity_hint,
        )
        self.normal_velocity.grid(row=2, column=1, sticky="w", padx=12, pady=4)

        self.velocity_hint = ctk.CTkLabel(
            frame,
            text="",
            anchor="w",
            justify="left",
            text_color=("gray30", "gray70"),
            wraplength=780,
        )
        self.velocity_hint.grid(
            row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(4, 12)
        )

    def _build_actions(self) -> None:
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.grid(row=4, column=0, sticky="ew", padx=16, pady=(4, 4))
        frame.grid_columnconfigure(0, weight=1)

        self.process_button = ctk.CTkButton(
            frame, text="Export MIDI", height=36, command=self._start_processing
        )
        self.process_button.grid(row=0, column=0, sticky="ew")

        self.progress = ctk.CTkProgressBar(frame)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(10, 4))
        self.progress.set(0)

        self.status = ctk.CTkLabel(frame, text="Ready", anchor="w")
        self.status.grid(row=2, column=0, sticky="ew", pady=(0, 4))

    def _build_log(self) -> None:
        frame = ctk.CTkFrame(self)
        frame.grid(row=5, column=0, sticky="nsew", padx=16, pady=(4, 16))
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(frame, text="Log", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 6)
        )
        self.log_box = ctk.CTkTextbox(frame, wrap="word", activate_scrollbars=True)
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.log_box.configure(state="disabled")

    def _load_config(self) -> dict:
        path = config_path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._config_warning = "config.json could not be read. Using the default velocities."
            return {}
        if not isinstance(data, dict):
            self._config_warning = "config.json was not a settings object. Using the defaults."
            return {}
        return data

    def _save_config(self) -> None:
        try:
            payload = {
                "pm_velocity": self.pm_velocity.get(),
                "normal_velocity": self.normal_velocity.get(),
            }
        except ValueError:
            return
        try:
            config_path().write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            self._log(f"Could not save settings: {exc}")

    def _add_files(self) -> None:
        if self._busy:
            return
        selected = filedialog.askopenfilenames(
            title="Select Guitar Pro files",
            filetypes=[
                ("Guitar Pro", "*.gp *.gpx *.gp3 *.gp4 *.gp5"),
                ("Guitar Pro 7/8", "*.gp"),
                ("Guitar Pro 3/4/5", "*.gp3 *.gp4 *.gp5"),
                ("All files", "*.*"),
            ],
        )
        added = 0
        for raw in selected:
            path = Path(raw)
            if path in self.files:
                continue
            self.files.append(path)
            self.file_list.insert("end", str(path))
            added += 1
            if path.suffix.lower() not in processor.SUPPORTED_EXTENSIONS:
                self._log(
                    f"Warning: {path.name} is not a .gp, .gpx, .gp3, .gp4, or .gp5 file. "
                    "It will be reported as unsupported when you export."
                )
        if added:
            self._set_status(f"{len(self.files)} file(s) selected")

    def _remove_selected(self) -> None:
        if self._busy:
            return
        for index in reversed(self.file_list.curselection()):
            del self.files[index]
            self.file_list.delete(index)
        self._set_status(f"{len(self.files)} file(s) selected" if self.files else "Ready")

    def _clear_files(self) -> None:
        if self._busy:
            return
        self.files.clear()
        self.file_list.delete(0, "end")
        self._set_status("Ready")

    def _refresh_velocity_hint(self) -> None:
        try:
            pm = self.pm_velocity.get()
            normal = self.normal_velocity.get()
        except ValueError:
            self.velocity_hint.configure(text="Enter whole numbers from 0 to 127.")
            return
        stored_pm = processor.midi_velocity(pm)
        stored_normal = processor.midi_velocity(normal)
        text = f"MIDI will use palm mute {stored_pm} and normal {stored_normal}."
        if pm == 0 or normal == 0:
            text += " Velocity 0 is written as 1, because MIDI treats 0 as note-off."
        self.velocity_hint.configure(text=text)

    def _build_export_note(self) -> None:
        frame = ctk.CTkFrame(self)
        frame.grid(row=3, column=0, sticky="ew", padx=16, pady=8)
        frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            frame,
            text=(
                "Guitar Pro files are left unchanged. Each export is written beside "
                "the source as a .mid file (song.gp5 becomes song.mid). "
                "An existing MIDI file with that name is replaced."
            ),
            anchor="w",
            justify="left",
            wraplength=780,
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=12)

    def _start_processing(self) -> None:
        if self._busy:
            return
        if not self.files:
            self._set_status("Add at least one file")
            self._log("Nothing to do. Add at least one file first.")
            return
        try:
            pm = self.pm_velocity.get()
            normal = self.normal_velocity.get()
        except ValueError as exc:
            self._set_status("Check the velocity values")
            self._log(f"ERROR: {exc}")
            return

        jobs = list(self.files)
        self._save_config()
        self._set_busy(True)
        self.progress.set(0)
        self.status.configure(text=f"Exporting 1 of {len(jobs)}…")
        self._log("")
        stored_pm = processor.midi_velocity(pm)
        stored_normal = processor.midi_velocity(normal)
        self._log(f"Palm mute velocity {stored_pm}; normal velocity {stored_normal}.")

        worker = threading.Thread(
            target=self._process_worker,
            args=(jobs, pm, normal),
            daemon=True,
            name="gp-velocity",
        )
        worker.start()

    def _process_worker(
        self,
        jobs: list[Path],
        pm: int,
        normal: int,
    ) -> None:
        succeeded = 0
        failed = 0
        total_notes = 0
        try:
            total = len(jobs)
            for index, path in enumerate(jobs, start=1):
                self._emit("status", f"Exporting {index} of {total}: {path.name}")
                self._emit("progress", (index - 1) / total)
                destination = output_path_for(path)
                result = processor.process_file(str(path), str(destination), pm, normal)
                self._emit("log", f"{path.name}\n{format_file_report(result)}")
                if result.get("error"):
                    failed += 1
                else:
                    succeeded += 1
                    total_notes += result.get("notes_changed", 0)
                self._emit("progress", index / total)
        except Exception as exc:
            failed += 1
            self._emit("log", f"ERROR: Unexpected failure ({type(exc).__name__}): {exc}")
        self._emit(
            "done",
            {
                "succeeded": succeeded,
                "failed": failed,
                "total_notes": total_notes,
                "file_count": len(jobs),
            },
        )

    def _finish(self, succeeded: int, failed: int, total_notes: int, file_count: int) -> None:
        self.progress.set(1)
        self._set_busy(False)
        if failed:
            status = f"Finished with errors. {succeeded} MIDI file(s) exported, {failed} failed."
        else:
            status = f"Finished. {succeeded} MIDI file(s) exported, {total_notes} notes."
        self._set_status(status)
        self._log("—" * 48)
        self._log(
            f"Report: {file_count} file(s), {succeeded} succeeded, {failed} failed, "
            f"{total_notes} notes exported to MIDI."
        )

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.process_button.configure(
            state="disabled" if busy else "normal",
            text="Exporting…" if busy else "Export MIDI",
        )

    def _emit(self, kind: str, payload) -> None:
        self._events.put((kind, payload))

    def _poll_events(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                try:
                    self._apply_event(kind, payload)
                except Exception as exc:
                    # A bad UI update must not stop the queue or freeze the window.
                    try:
                        self.status.configure(text=f"Could not update the window: {exc}")
                    except Exception:
                        pass
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(50, self._poll_events)

    def _apply_event(self, kind: str, payload) -> None:
        if kind == "log":
            self._log(payload)
        elif kind == "status":
            self.status.configure(text=payload)
        elif kind == "progress":
            self.progress.set(max(0.0, min(1.0, payload)))
        elif kind == "done":
            self._finish(
                payload["succeeded"],
                payload["failed"],
                payload["total_notes"],
                payload["file_count"],
            )

    def _set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def _log(self, message: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", message + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _on_close(self) -> None:
        if self._busy:
            messagebox.showinfo(APP_TITLE, "Wait for processing to finish before closing.")
            return
        self._save_config()
        self.destroy()


def tk_listbox(master):
    """Dark listbox that matches the customtkinter theme."""
    return tk.Listbox(
        master,
        selectmode=tk.EXTENDED,
        activestyle="none",
        bg="#2b2b2b",
        fg="#dce4ee",
        selectbackground="#1f6aa5",
        selectforeground="#ffffff",
        highlightthickness=0,
        borderwidth=0,
        font=("Segoe UI", 11),
    )


def _saved_velocity(saved: dict, key: str, default: int) -> int:
    try:
        value = saved.get(key, default)
        if isinstance(value, bool):
            return default
        value = int(value)
    except (TypeError, ValueError):
        return default
    if value < 0 or value > 127:
        return default
    return value


def _is_int_text(text: str) -> bool:
    if text.startswith("-"):
        return False
    return text.isdigit()


def main() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    try:
        app = App()
        app.mainloop()
    except Exception as exc:
        try:
            messagebox.showerror(APP_TITLE, f"The application could not start.\n\n{exc}")
        except Exception:
            sys.stderr.write(f"The application could not start: {exc}\n")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
