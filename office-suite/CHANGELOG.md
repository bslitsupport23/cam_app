# Changelog

All notable changes to Office Lite. Versions follow [Semantic Versioning](https://semver.org/).
The version is shown on the home screen and in the exe's file properties.

## 1.3.0 — 2026-12-15

### Added — Excel works much more like Microsoft Excel
- **Selection box with a fill handle** (the small square at the bottom-right corner). Drag it to
  continue a series (1, 2, 3…; dates; Item1, Item2…; Jan, Feb…; Monday…) or copy formulas with
  adjusted references; hold **Ctrl** to switch between copy and series; double-click it to fill
  down as far as the data next to it.
- Mouse: drag to select, click column/row headers (drag for several), the corner button selects
  all, drag a row header's bottom edge to change row height, double-click to auto-fit.
- **Right-click menu** (also Shift+F10 / Menu key): cut, copy, paste, paste values, insert/delete
  rows and columns, clear, merge, wrap, format painter, sort, filter, freeze, row height,
  column width.
- Ribbon groups like Excel's Home tab: font and size, strikethrough, **borders**, fill and font
  colour, **wrap text**, **merge & center**, number formats, ₹ / % / comma, **increase / decrease
  decimals**, insert / delete, **freeze panes**, AutoSum, **fx Insert function** dialog (search,
  category, description), sort, **filter** (▾ in the header row with a value checklist), clear,
  find & replace, **format painter**.
- Formula editing: **click or drag cells to insert references**, coloured boxes around the
  references, **function suggestions** as you type (Tab accepts), argument tooltip, **F4** toggles
  `$`, Ctrl+Enter fills the whole selection, Ctrl+; date, Ctrl+Shift+; time.
- Keyboard: Ctrl+arrows, Ctrl+Shift+arrows, Ctrl+Space / Shift+Space, Ctrl+A (current region,
  then all), Ctrl+Home / Ctrl+End, Ctrl+PageUp/PageDown between sheets, Ctrl+5 strikethrough,
  Ctrl+Shift+L filter, Esc clears the copy marquee.
- About 100 more functions, including SUMIFS, COUNTIFS, AVERAGEIFS, MAXIFS, MINIFS, IFS, SWITCH,
  IFNA, XLOOKUP, INDEX, MATCH, CHOOSE, DATE, EDATE, EOMONTH, DATEDIF, NETWORKDAYS, WEEKDAY,
  TEXT with format codes, TEXTJOIN, SUBSTITUTE, FIND, SEARCH, LARGE, SMALL, RANK, STDEV, VAR,
  SUMPRODUCT, PMT, FV, PV, ROW, COLUMN, ROWS, COLUMNS, IS… functions.
- Saved in `.xlsx` and `.ods`: merged cells, borders, wrap text, font name/size, strikethrough,
  decimals, row heights, frozen panes and the filter range. Copy, clear and fill skip rows hidden
  by a filter, as in Excel.

### Changed
- Developer: **BSL IT Support** (home screen, exe properties, `LICENSE`, SBOM supplier).
- New app icon: an original steel design (brushed-steel plate, molten-steel slab, "BSL"), at
  16–256 px so the taskbar icon is sharp; the same icon is the window icon.

### Not yet supported
- Charts, conditional formatting, hiding columns, data validation, and saving the filter's
  chosen values (the filter buttons are saved, the selection is not).

## 1.2.0 — 2026-12-14

### Added
- **Open files directly from Windows**: `OfficeLite.exe <file>` ("Open with", double-click after
  choosing Office Lite as the app, or dragging a file onto the exe) opens that document. Only
  `.odt .ods .odp .docx .xlsx .xlsm .pptx .csv .txt` up to 100 MB are accepted.
- **＋ New** button in the title bar (and **Ctrl+Alt+N**) to start a blank document, workbook or
  presentation without going back to the home screen.

## 1.1.0 — 2026-12-12

### Added
- **OpenDocument (ODF 1.2, ISO/IEC 26300)**: open and save `.odt`, `.ods`, `.odp`. ODF is the
  default save format (switchable on the home screen to `.docx/.xlsx/.pptx`), in line with
  the Government of India *Policy on Open Standards for e-Governance*.
- **Hindi interface** (हिन्दी): switch on the home screen or with the अ/A button. Only the
  interface is translated; document contents are never changed.
- **Accessibility (WCAG 2.1 AA work)**: accessible names for every icon button, dialogs with
  focus trap, Esc and focus return, keyboard access to slide thumbnails and slide objects
  (Tab / Shift+Tab / Enter), screen-reader announcements for the selected cell and object,
  visible focus outline, higher-contrast text, reduced-motion support.
- Version line, privacy note and keyboard hint on the home screen.
- `LICENSE` (MIT), `PRIVACY.md`, `ACCESSIBILITY.md`, `docs/COMPLIANCE.md`, and an SPDX SBOM
  (`sbom.spdx.json`) generated with every build.
- CI: optional Authenticode code-signing step (runs when signing secrets are configured).
- Build gate: the build fails if the app script contains any network API.

### Security
- ODF import accepts images only from inside the document package; external links, macros
  and scripts in ODF files are ignored; password-protected ODF files are refused with a message.
- Risky spreadsheet formulas (external links, `HYPERLINK`, `WEBSERVICE`, DDE) are saved as text
  in `.ods` too, as already done for `.xlsx`.

### Fixed
- Switching the interface from Hindi back to English now restores every label.

## 1.0.0 — 2026-12-12

- First release: offline Word, Excel and PowerPoint editor (`.docx`, `.xlsx`, `.pptx`, `.csv`,
  `.txt`, PDF export through printing) in one self-contained HTML file, plus `OfficeLite.exe`
  launcher built on GitHub Actions.
- Strict offline mode (CSP with hash-pinned script, no network access) and hardening against
  malicious documents (see `docs/REVIEW-GUIDE.md`).
