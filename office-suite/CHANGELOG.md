# Changelog

All notable changes to Office Lite. Versions follow [Semantic Versioning](https://semver.org/).
The version is shown on the home screen and in the exe's file properties.

## 1.3.1 — 2026-12-16 (security release)

Three rounds of independent secure code review (OWASP ASVS / CWE / CERT-In style), every finding
fixed and re-reviewed. No new features. Details: `docs/REVIEW-GUIDE.md` §15.

### Security — files you open
- Saved `.xlsx`/`.ods` can no longer carry a live network formula. Risky-formula detection is
  now an **allow-list**: every function must be one Office Lite itself implements and every
  `Sheet!` reference must name a sheet of the workbook (the `_xlfn.` / `COM.MICROSOFT.` prefix
  tricks and quoted-sheet-name tricks no longer get past it). Anything else is saved as text.
- Copying cells to the clipboard: text that Excel would read as a formula gets a leading `'`,
  and tabs/newlines inside a cell are quoted. CSV export also quotes `;` and tab.
- A cached value or shared string that starts with `=` always stays text.
- PowerPoint paste goes through the same HTML sanitizer as Word; slide HTML is sanitized again
  when stored and when saved.
- Limits so a small hostile file cannot freeze or crash the app: list levels, column ranges,
  cell references (Excel's own grid size), merged areas, nested ODT tables and spacing, stored
  (uncompressed) zip entries, XML part size (40 MB), CSV fields and cells, paste size, formula
  length (8,192), text results (32,767), date format codes, and a size/visit/time budget for
  every recalculation. Several regular expressions rewritten so they cannot backtrack.
- Lookup tables keyed by names from a file can no longer return built-in members such as
  `constructor`.

### Security — exe, launcher and build
- Launcher: DLLs are loaded only from System32 (no DLL planting from Downloads); it refuses a
  data folder that is a junction/link; it does not start if a program is listening on its dead
  proxy port; the document copy is removed on every path; the wait before deleting it grows with
  the file size; Edge gets a "resolve nothing" DNS rule and more online features switched off.
- Build gate checks the page the way a browser parses it: fixed head with the exact strict CSP,
  no comments/character references/frames/objects/forms/external URLs that could hide or weaken
  it. CI now also proves in headless Edge that the CSP the browser really enforces refuses image,
  frame, stylesheet and media loads.
- CI: signing in its own job behind the protected `signing` environment (no repository code
  runs there), only for tags that are on the `office-lite` branch, with the exe hash handed over
  from the build job; provenance attestation for the built and the signed exe; all actions
  pinned to commit SHAs; Dependabot for action updates.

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
