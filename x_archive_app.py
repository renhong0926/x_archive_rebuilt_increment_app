#!/usr/bin/env python3
"""Small GUI for building a local X/Twitter bookmark archive."""

from __future__ import annotations

import queue
import threading
import traceback
import webbrowser
from pathlib import Path
from tkinter import BooleanVar, StringVar, Tk, filedialog, messagebox
from tkinter import ttk

from x_archive_builder import build_archive


class XArchiveApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title("X Archive Builder")
        self.root.geometry("760x430")
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()

        default_root = Path.home() / "X_archive"
        self.source = StringVar(value=str(default_root / "twitter-Bookmarks-1780176973447.json"))
        self.media_dir = StringVar(value=str(default_root / "X_media"))
        self.output_dir = StringVar(value=str(default_root / "rebuilt_archive"))
        self.limit = StringVar(value="")
        self.clean = BooleanVar(value=False)

        self.build_ui()
        self.root.after(100, self.poll_events)

    def build_ui(self) -> None:
        frame = ttk.Frame(self.root, padding=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        title = ttk.Label(frame, text="X Archive Builder", font=("TkDefaultFont", 18, "bold"))
        title.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        subtitle = ttk.Label(
            frame,
            text="Build a searchable local archive from prinsss/twitter-web-exporter JSON or CSV exports.",
        )
        subtitle.grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 16))

        self.path_row(frame, 2, "Export JSON/CSV", self.source, self.pick_source)
        self.path_row(frame, 3, "Media Folder", self.media_dir, self.pick_media_dir)
        self.path_row(frame, 4, "Output Folder", self.output_dir, self.pick_output_dir)

        ttk.Label(frame, text="Limit records").grid(row=5, column=0, sticky="w", pady=8)
        ttk.Entry(frame, textvariable=self.limit, width=12).grid(row=5, column=1, sticky="w", pady=8)
        ttk.Checkbutton(frame, text="Clean output folder before building", variable=self.clean).grid(
            row=6, column=1, sticky="w", pady=4
        )

        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(16, 10))
        ttk.Button(buttons, text="Build Archive", command=self.start_build).pack(side="left")
        ttk.Button(buttons, text="Open Output Index", command=self.open_index).pack(side="left", padx=8)

        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(4, 10))

        self.log = ttk.Label(frame, text="Ready.", foreground="#445")
        self.log.grid(row=9, column=0, columnspan=3, sticky="w")

    def path_row(self, frame: ttk.Frame, row: int, label: str, var: StringVar, command) -> None:
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=8)
        ttk.Entry(frame, textvariable=var).grid(row=row, column=1, sticky="ew", padx=8, pady=8)
        ttk.Button(frame, text="Choose...", command=command).grid(row=row, column=2, sticky="e", pady=8)

    def pick_source(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose twitter-web-exporter JSON or CSV",
            filetypes=[("Twitter exports", "*.json *.csv"), ("All files", "*.*")],
        )
        if path:
            self.source.set(path)

    def pick_media_dir(self) -> None:
        path = filedialog.askdirectory(title="Choose X_media folder")
        if path:
            self.media_dir.set(path)

    def pick_output_dir(self) -> None:
        path = filedialog.askdirectory(title="Choose output folder")
        if path:
            self.output_dir.set(path)

    def start_build(self) -> None:
        source = Path(self.source.get()).expanduser()
        media_dir = Path(self.media_dir.get()).expanduser()
        output_dir = Path(self.output_dir.get()).expanduser()

        if not source.exists():
            messagebox.showerror("Missing export", "Choose an existing JSON or CSV export file.")
            return
        if not media_dir.exists():
            messagebox.showerror("Missing media folder", "Choose the X_media folder.")
            return

        limit_text = self.limit.get().strip()
        try:
            limit = int(limit_text) if limit_text else None
        except ValueError:
            messagebox.showerror("Invalid limit", "Limit must be empty or a whole number.")
            return

        if self.clean.get() and output_dir.exists():
            if not messagebox.askyesno("Clean output", f"Delete existing output folder?\n\n{output_dir}"):
                return

        self.progress.start(10)
        self.log.configure(text="Building archive...")
        thread = threading.Thread(
            target=self.run_build,
            args=(source, media_dir, output_dir, limit, self.clean.get()),
            daemon=True,
        )
        thread.start()

    def run_build(self, source: Path, media_dir: Path, output_dir: Path, limit: int | None, clean: bool) -> None:
        try:
            if clean and output_dir.exists():
                import shutil

                shutil.rmtree(output_dir)
            build_archive(source, media_dir, output_dir, limit)
        except Exception:
            self.events.put(("error", traceback.format_exc()))
        else:
            self.events.put(("done", str(output_dir / "index.html")))

    def poll_events(self) -> None:
        try:
            kind, payload = self.events.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll_events)
            return

        self.progress.stop()
        if kind == "done":
            self.log.configure(text=f"Archive built: {payload}")
            if messagebox.askyesno("Archive built", "Open the generated index page now?"):
                webbrowser.open(Path(payload).as_uri())
        else:
            self.log.configure(text="Build failed.")
            messagebox.showerror("Build failed", payload[-3000:])

        self.root.after(100, self.poll_events)

    def open_index(self) -> None:
        index = Path(self.output_dir.get()).expanduser() / "index.html"
        if index.exists():
            webbrowser.open(index.as_uri())
        else:
            messagebox.showinfo("No index yet", "Build the archive first.")


def main() -> None:
    root = Tk()
    XArchiveApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
