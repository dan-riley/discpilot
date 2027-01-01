# DiscPilot

DiscPilot is a Windows-first desktop frontend for MakeMKV. It provides a
review-first workflow for scanning a source, automatically naming titles, choosing titles,
and ripping them to an output folder. MakeMKV does the disc reading and ripping; DiscPilot
uses the `makemkvcon-guiserver` Python library to communicate with it.

DiscPilot is a work in progress, not a feature-complete replacement for the
MakeMKV GUI (yet). It is not affiliated with or endorsed by MakeMKV.

## What it does

- Scans a MakeMKV source (physical drive, `iso:`, or `file:`) and displays the
  title tree the way the stock MakeMKV GUI does: titles collapse to one row,
  tracks expand under them, and derived streams (DTS cores, forced subtitles)
  nest one level deeper. Every scan starts with everything collapsed.
- Shows track facts inline (kind icon, codec/language label, type annotations
  like "Core audio" and "Forced") plus a Details panel with the stock info
  pane's fields for the selected title or track.
- Single-click the Name area of a title or track row to rename it; the rip
  plan picks the edits up, and title names also derive the output filename.
- Select or deselect titles and individual tracks (the mandatory main video
  track is always included); select all / select none.
- Rips selected titles together to a chosen output folder.
- Shows MakeMKV messages and progress, and lets you request cancellation.

Automatic naming suggestions from dvdcompare and other data, and other
advanced controls, are not implemented yet.

## Run the portable Windows release

The portable ZIP contains the DiscPilot application and its Python/Qt runtime.
You do not need to install Python or Conda to run it. MakeMKV must be installed
separately. DiscPilot keeps its settings and catalog cache in a `data` folder
next to the executable, so the extracted folder is the whole app: deleting it
deletes everything DiscPilot wrote. MakeMKV's own settings are separate and not
covered by that. To update, extract a new archive over the same folder: the
program files are replaced and `data` is left alone.

1. Extract `DiscPilot-windows-x64.zip`.
2. Open the extracted `DiscPilot` folder and run `DiscPilot.exe`.
3. If DiscPilot cannot find MakeMKV, set the `MAKEMKVCON` environment variable
   to the full path of `makemkvcon64.exe` and restart the app.

The archive also includes the standalone command-line client at
`tools\makemkvcon-guiserver.exe`. For example, from PowerShell in the
`DiscPilot` folder:

```powershell
.\tools\makemkvcon-guiserver.exe info disc:0
.\tools\makemkvcon-guiserver.exe mkv disc:0 2,5 D:\rips
```

It forwards regular MakeMKV commands and supports the guiserver wrapper's
multi-title `mkv` command. MakeMKV must still be installed separately.

The source field accepts `disc:N`, `iso:PATH`, `file:PATH`, and `dev:DEVICE`
forms supported by the guiserver API. In MakeMKV, `iso:` is an image file and
`file:` is a **folder** of disc files on a hard drive, such as an unwrapped
Blu-ray; both have been used against real MakeMKV, `iso:` also on a machine with
no optical drive installed. `dev:` has not. The guiserver refuses to overwrite
output files that already exist.

## Build from source on Windows

PyInstaller does not cross-compile Windows applications from Linux or macOS.
If you develop on Linux and do not clone the repository on Windows, first
create a source bundle from your working copy:

```sh
python3 scripts/package_windows_source.py
```

This creates `dist/DiscPilot-windows-source.zip`. It includes the DiscPilot
source and the `makemkvcon-guiserver` and `dvdcompare-scraper` working files,
but excludes Git metadata, local Python environments, and generated build
output. Copy that ZIP to Windows and extract it. It is a snapshot, not a Git
checkout; generate a fresh bundle on Linux whenever you need to transfer
later changes.

On Windows, build the portable app from the extracted source bundle:

1. Install 64-bit Python 3.12 for Windows, including the Python Launcher.
2. Open a terminal in the extracted `DiscPilot` folder and run:

   ```powershell
   .\build_windows.bat
   ```

The script creates a local `.venv` if needed, installs PyInstaller, installs
DiscPilot and its runtime dependencies, and builds the application. You do not
need to activate the environment or install Conda on Windows.

The portable ZIP is written to `dist\DiscPilot-windows-x64.zip`. The script
builds a windowed, one-directory application, includes the guiserver package,
adds license/third-party notices, and archives only the application output.
It does not include the source checkout or `.venv`.

## Develop and test

For Linux development, use the Conda environment:

```sh
conda env create -f environment.yml
conda activate discpilot-dev
python -m pip install -e .
python -m discpilot.main
```

Run the automated tests with `pytest`. On Windows, the build script installs
the project into its local `.venv` and creates the release archive. The Conda
environment is for Linux development; neither environment is included in the
portable ZIP.

## MakeMKV and the guiserver

MakeMKV is an external prerequisite and is not included in the portable
package. The guiserver searches for `makemkvcon` automatically. If it cannot
find the executable, set `MAKEMKVCON` to its full path. In PowerShell, for
example:

```powershell
$env:MAKEMKVCON = "C:\Program Files (x86)\MakeMKV\makemkvcon64.exe"
.\dist\DiscPilot\DiscPilot.exe
```

DiscPilot bundles the `makemkvcon_guiserver` Python module from
`makemkvcon-guiserver` and the `dvdcompare` module from the
`dvdcompare-scraper` fork; separate Python package installations are not
needed. Both are Git submodules. Clone DiscPilot with
`git clone --recurse-submodules`, or run `git submodule update --init
--recursive` after cloning without submodules.

## Credits

DiscPilot is based on the MakeMKV open-source GUI in makemkv-oss (https://makemkv.com).

### Code Adapted From

Automatic title naming functionality in DiscPilot is adapted from the following
projects:

- **ShelfRip** (https://github.com/Shelfrip/ShelfRip)
  - Copyright (c) 2026 the Shelfrip authors
  - Licensed under MIT License
  - Adapted: disc label parsing, multi-server naming conventions, and title
    classification heuristics

- **Riplex** (https://github.com/AnyCredit5518/riplex)
  - Copyright (c) 2026 AnyCredit5518
  - Licensed under MIT License
  - Adapted: runtime-based matching algorithms, TMDb/DVDCompare integration
    patterns, and modular architecture

For full license texts, copyright lines, and per-file attribution, see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

### Engine and Submodule

DiscPilot drives MakeMKV through the bundled `makemkvcon-guiserver` submodule,
which builds on protocol research from
[MakeMKVKit](https://github.com/project-smd/MakeMKVKit) (Apache-2.0). The
submodule ships its own `LICENSE` and `THIRD_PARTY_NOTICES.md`, which are
included in the portable package.

MakeMKV itself is a product of GuinpinSoft inc, distributed under a
proprietary EULA (some of its source components are under open-source
licenses). It is not included in DiscPilot; users must install it separately
and agree to its own license. DiscPilot contains no code from MakeMKV.

### Community Data Sources

When the user enables it (off by default), DiscPilot consults a community-maintained
Google Spreadsheet listing releases whose subtitles carry forced content and what to
do about each — flag the forced track, select a separate track, or ignore burned-in
(hardcoded) subtitles:
https://docs.google.com/spreadsheets/d/1nAMVVnmk3vSaUiuFXcN7D0R69FHIP4tfIkTdThTkXEk

The sheet is a community resource, not part of DiscPilot or MakeMKV. DiscPilot reads
a cached copy and matches releases by title; it never writes to the sheet, and it is
not affiliated with or endorsed by the sheet's maintainers.

This product uses the TMDb API but is not endorsed or certified by TMDb.

Developed with the assistance of Claude Sonnet 5.5 and Qwen 3.8/4.0.

## License

DiscPilot's original materials are licensed under the MIT License; see
[LICENSE](LICENSE).

Third-party licenses and attribution information are documented in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). MakeMKV is not bundled.
Review third-party license terms and notices before redistributing a combined
application.