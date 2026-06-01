# X Archive Builder

X Archive Builder turns exports from
[prinsss/twitter-web-exporter](https://github.com/prinsss/twitter-web-exporter)
into a local searchable archive.

It does not download from X/Twitter. It rebuilds your existing exported records
and media into local HTML pages.

## Input

Expected folder shape:

```text
X_archive/
  X_media/
    HJl7MeBWMAc1RBq
    IPBqgpIDRLtui1m6.mp4
    ...
  twitter-Bookmarks-....json
  twitter-Bookmarks-....csv
  twitter-Bookmarks-....html
```

Use the JSON export when available. CSV is also supported. The HTML export is
useful for visual inspection, but JSON/CSV is better for rebuilding records.

## Output

The generated archive looks like this:

```text
rebuilt_archive/
  index.html
  archive-data.json
  assets/
    archive.css
    archive-data.js
    index.js
  records/
    one HTML file per tweet
```

Media files stay in `X_media`. The generated pages link back to that folder, so
you do not need to copy media into `rebuilt_archive`.

## macOS App

Open:

```text
dist/X Archive Builder.app
```

Choose:

- Export JSON/CSV: your `twitter-Bookmarks-....json` or `.csv`
- Media Folder: your `X_media` folder
- Output Folder: where `rebuilt_archive` should be created

Click **Build Archive**. When it finishes, open `index.html`.

## Command Line

Build from JSON:

```bash
python3 x_archive_builder.py \
  --source "/Users/renhongwu/X_archive/twitter-Bookmarks-1780176973447.json" \
  --media-dir "/Users/renhongwu/X_archive/X_media" \
  --output "/Users/renhongwu/X_archive/rebuilt_archive"
```

Build from CSV:

```bash
python3 x_archive_builder.py \
  --source "/Users/renhongwu/X_archive/twitter-Bookmarks-1780177168227.csv" \
  --media-dir "/Users/renhongwu/X_archive/X_media" \
  --output "/Users/renhongwu/X_archive/rebuilt_archive"
```

Test only the first 20 records:

```bash
python3 x_archive_builder.py \
  --source "/Users/renhongwu/X_archive/twitter-Bookmarks-1780176973447.json" \
  --media-dir "/Users/renhongwu/X_archive/X_media" \
  --output "/Users/renhongwu/X_archive/rebuilt_archive_test" \
  --limit 20
```

## Add New Bookmarks Incrementally

If you later run `twitter-web-exporter` again and get a new JSON/CSV file plus
new media files, you do not need to rebuild everything from scratch.

Use:

```bash
python3 x_archive_incremental.py \
  --source "/Users/renhongwu/X_archive/new-twitter-Bookmarks.json" \
  --media-dir "/Users/renhongwu/X_archive/X_media" \
  --archive-dir "/Users/renhongwu/X_archive/rebuilt_archive"
```

The incremental updater:

- reads the new JSON/CSV export
- checks existing IDs in `rebuilt_archive/archive-data.json`
- skips records already present
- creates missing `records/*.html` files
- refreshes `archive-data.json`
- refreshes `assets/archive-data.js` so `index.html` can find the new records

By default it backs up the old index data to:

```text
archive-data.json.bak-before-incremental
```

To regenerate existing records too:

```bash
python3 x_archive_incremental.py \
  --source "/Users/renhongwu/X_archive/new-twitter-Bookmarks.json" \
  --media-dir "/Users/renhongwu/X_archive/X_media" \
  --archive-dir "/Users/renhongwu/X_archive/rebuilt_archive" \
  --replace
```

## Build Packages

macOS `.app`:

```bash
python3 -m pip install pyinstaller
chmod +x build_macos_app.sh
./build_macos_app.sh
```

Windows `.exe` must be built on Windows:

```powershell
.\build_windows_exe.ps1
```

PyInstaller does not reliably cross-compile a Windows `.exe` from macOS. Use a
Windows PC or a Windows virtual machine, copy these files there, then run the
PowerShell build script:

- `x_archive_app.py`
- `x_archive_builder.py`
- `build_windows_exe.ps1`

## Notes

- Search works in `index.html`.
- Each tweet also has its own standalone page under `records/`.
- Local images and videos are embedded when the media file exists in `X_media`.
- Missing media is shown as a warning on the record page.
