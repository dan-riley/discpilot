# Third-Party Notices

This file contains notices for the third-party code and materials used in
DiscPilot.

## 1. ShelfRip

**Project:** https://github.com/Shelfrip/ShelfRip  
**Copyright:** (c) 2026 the Shelfrip authors  
**License:** MIT License

### Usage

DiscPilot adapts code from ShelfRip for:
- Disc label parsing (`label_key`, from ShelfRip's `discdb.py`)
- Title classification heuristics (the feature floor and version-window thresholds)
- Disc content fingerprinting (the MD5-over-file-sizes recipe, from ShelfRip's `discdb.py`)
- TheDiscDB GraphQL lookup and title pairing (queries and pairing, mirroring ShelfRip's `discdb.py`)
- Multi-server naming conventions (id/edition tag formats, extras folders and suffixes, the
  single Kodi Extras folder, from ShelfRip's `naming.py`)

### License Text

```
MIT License

Copyright (c) 2026 the Shelfrip authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Adapted Files

The following files in DiscPilot contain code adapted from ShelfRip:
- `src/discpilot/discinfo.py` (`label_key`)
- `src/discpilot/classify.py` (feature-floor and version-window thresholds)
- `src/discpilot/fingerprint.py` (content-hash recipe)
- `src/discpilot/catalog/thediscdb.py` (GraphQL queries and title pairing)
- `src/discpilot/naming.py` (multi-server naming conventions: id/edition tag formats,
  extras folder and suffix maps, Kodi's single Extras folder)

---

## 2. Riplex

**Project:** https://github.com/AnyCredit5518/riplex  
**Copyright:** (c) 2026 AnyCredit5518  
**License:** MIT License

### Usage

DiscPilot adapts code from Riplex for:
- Runtime-based matching algorithms
- Multi-pass matching strategy (label → runtime → classification)
- TMDb and DVDCompare integration patterns
- Modular architecture and data models

### License Text

```
MIT License

Copyright (c) 2026 AnyCredit5518

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Files Informed by Riplex

Riplex is a design reference and no Riplex source is vendored or copied into DiscPilot. The design
influences informed these first-party files:

- `src/discpilot/classify.py` — the duplicate rule follows the thresholds
  Riplex documents (same resolution, identical byte size, runtimes within a
  small slack); the code is a first-party implementation
- `src/discpilot/matcher.py` — the runtime-based matching strategy and the
  multi-pass funnel
- `src/discpilot/catalog/` — the source-interface and cache shape; the
  DVDCompare adapter is covered by section 6

---

## 3. makemkvcon-guiserver (bundled submodule)

DiscPilot bundles the `makemkvcon-guiserver` Python module (a Git submodule) to
communicate with MakeMKV. DiscPilot itself contains no code derived from
MakeMKVKit or any other third-party engine code; the protocol research lives in
the submodule.

The submodule carries its own `LICENSE` (MIT) and `THIRD_PARTY_NOTICES.md`,
which include the full Apache-2.0 text for MakeMKVKit (the source of the
protocol command definitions the submodule uses) and usage notes for MakeMKV.

---

## 4. MakeMKV (External Tool)

**Project:** https://makemkv.com
**Copyright:** (c) 2007-2026 GuinpinSoft inc
**License:** Mixed. The distributed binaries are under GuinpinSoft's EULA,
and some source components are under open-source licenses (see the license
file and Appendix A of the makemkv-oss source package).

### Usage Notes

MakeMKV is a product of GuinpinSoft inc, distributed to end users as binaries
under its own EULA. DiscPilot uses MakeMKV as an external tool via its public
command-line interface (`makemkvcon`).

DiscPilot:
- Invokes `makemkvcon` as a separate process
- Communicates through the bundled `makemkvcon-guiserver` submodule, which
  implements the guiserver protocol from MakeMKVKit (Apache-2.0) and public
  documentation (see the submodule's `THIRD_PARTY_NOTICES.md`)
- Does not link against or include any MakeMKV code
- Does not modify or create derivative works from MakeMKV

### MakeMKV is Required Separately

MakeMKV is NOT included in DiscPilot. Users must:
1. Install MakeMKV separately from https://makemkv.com
2. Agree to MakeMKV's own EULA when installing
3. Obtain their own MakeMKV license/registration key

---

## 5. TMDb (The Movie Database)

**Website:** https://www.themoviedb.org/
**API Documentation:** https://developers.themoviedb.org/3

DiscPilot will use the TMDb API as optional enrichment — canonical title, year,
overview and ids for naming tags. No TMDb call is made today: the settings dialog's
Metadata tab already carries the optional key field, and the app is fully usable without one.

This product uses the TMDb API but is not endorsed or certified by TMDb.

### Requirements

- Users must provide their own TMDb API key (free)
- The attribution sentence above appears in the project README
- TMDb logo (if displayed) must be used according to TMDb's attribution rules

---

## 6. DVDCompare

**Website:** https://www.dvdcompare.net/

DiscPilot retrieves disc-specific content (extras, bonus features, edition information) from DVDCompare.

### dvdcompare-scraper (bundled fork)

DiscPilot talks to DVDCompare through `dvdcompare-scraper`
(https://github.com/AnyCredit5518/dvdcompare-scraper), bundled as the
`dvdcompare-scraper` Git submodule — a fork of v0.1.20 carrying a parser fix
that separates a release header's edition from the studio name. The fork is
interim: the fix is intended to land upstream, after which DiscPilot can
return to the unmodified PyPI package.

The package publishes no license file (re-checked 2026-12-13 at v0.1.20, and
still absent in the fork); DiscPilot uses it under the usage guidance in its
README ("Please use responsibly and respect their servers"), and the fork's
changes are offered upstream rather than claimed as DiscPilot's own.
DiscPilot's own code matches the retrieved data to MakeMKV titles. The
bundled package needs `httpx` and `beautifulsoup4`, declared here directly.

### Usage Notes

- Respect rate limits (3+ seconds between requests)
- Respect DVDCompare's terms of service
- Cache results to minimize server load


---

## 7. PySide6 (Qt for Python)

**License:** LGPL-3.0
**Website:** https://www.qt.io/qt-for-python

PySide6 is used for the GUI. It is an unmodified dependency installed from
PyPI under LGPL-3.0.

---

## 8. Python Dependencies (courtesy list)

| Package | License | Copyright |
|---------|---------|-----------|
| httpx | MIT License | Copyright (c) 2019, Encode OSS Ltd. |
| cachetools | MIT License | Copyright (c) 2014-2022 Thomas Kemmer |
| beautifulsoup4 | MIT License | Copyright (c) Leonard Richardson |

---

**Last Updated:** 2026-12-20