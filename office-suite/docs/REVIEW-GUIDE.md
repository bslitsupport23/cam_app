# Office Lite: technical documentation and code-review guide

This document is for the **person reviewing the code**. It explains what was built, what technology was used, how each part works, what the security model is, how it was tested, and what is known to be missing or risky. Every claim here can be checked against the code. Function names are given so you can search for them; line numbers change as the code is edited.

> **Version 1.1.0** adds OpenDocument, a Hindi interface, accessibility work and compliance documents; see section 12 and `docs/COMPLIANCE.md`.
>
> **Honest status.** This software was written by an AI assistant (Claude). It was reviewed by the assistant and by three independent AI review passes (security, file formats, app logic), and tested as described in section 9. It has **not** been reviewed by a professional security auditor, and it has not been used by real users yet. Treat it as a v1 that needs your human review before it is deployed widely.

---

## 1. What it is

A small office suite (Word, Excel and PowerPoint) for **basic** document work. It is fully offline, and it reads and writes the real Microsoft formats (`.docx`, `.xlsx`, `.pptx`), plus `.txt` and `.csv`.

| Deliverable | What it is |
|---|---|
| `office-suite/OfficeLite.html` | The whole application. One file: HTML + CSS + one inline `<script>` (about 2,400 lines in total). Runs in Edge or Chrome. |
| `OfficeLite.exe` (built by GitHub Actions) | A ~190 KB Windows launcher. It carries `OfficeLite.html` inside, copies it to `%LOCALAPPDATA%\OfficeLite\` and opens it in a locked-down offline Edge window. |
| `Open Office Lite.bat` | The same launcher as a batch file (for use without the exe). |

**Out of scope (by design):** charts, headers/footers, footnotes, comments, track changes, text wrapping around images, SmartArt, animations and transitions, pivot tables, conditional formatting, merged cells, macros, and the old binary formats (`.doc`/`.xls`/`.ppt`).

---

## 2. Everything that was used

### 2.1 In the shipped application (`OfficeLite.html`)

**No third-party code at all.** There are no libraries, frameworks, CDNs, web fonts, npm packages or build step. Everything is hand-written and uses only APIs built into the browser:

| Browser feature | Used for | Where (search for) |
|---|---|---|
| `contenteditable` + `document.execCommand` | Rich-text editing in Word and slide text (bold, lists, alignment, …). `execCommand` is officially "deprecated", but it is still fully supported by Chromium/Edge, and there is no replacement API. | `exec(`, `Mods.word.cmd`, `Mods.ppt.textCmd` |
| `DOMParser` (`application/xml`, `text/html`) | Parsing Office XML parts, and sanitizing HTML in an inert document | `const xml =`, `cleanHtml` |
| `DecompressionStream('deflate-raw')` | Unzipping Office files (they are ZIP archives) | `inflateRaw`, `unzip` |
| `Blob`, `TextEncoder/Decoder`, `DataView` | Building ZIP files byte by byte | `zip(` |
| File System Access API (`showOpenFilePicker`, `showSaveFilePicker`, `createWritable`) | Open/Save dialogs and saving back to the same file. Falls back to `<input type=file>` and a download link when the API is not available. | `openPicker`, `save(` |
| `FileReader`, `Image`, `<canvas>` | Inserting pictures, converting unusual image types to PNG, normalising CSS colours | `pickImage`, `imageForOffice`, `hex(` |
| Clipboard events (`copy`/`cut`/`paste`), `navigator.clipboard` | Copy/paste in Excel. Paste cleaning in Word. Local only. | `Mods.excel.copy/paste`, Word `paste` listener |
| Fullscreen API | PowerPoint slideshow | `Mods.ppt.present` |
| Content-Security-Policy `<meta>` | The offline and anti-injection lock | top of the file |
| `window.print()` + `@media print` CSS | Print / "Save as PDF" | `printDoc`, `#printRoot` |

### 2.2 In the exe and build

| Tool | Used for | Notes |
|---|---|---|
| C# 5 / .NET Framework 4.x, compiled with **`csc.exe` that ships with Windows** | `launcher/OfficeLite.cs` → `OfficeLite.exe` | References only `System`, `System.Windows.Forms` (for an error message box) and `Microsoft.Win32` (to look up Edge in the registry). No NuGet. |
| Windows PowerShell 5.1 + `System.Drawing` | `build-exe.ps1`: safety checks, draws the icon, compiles, writes the SHA-256 checksum | Downloads nothing |
| Microsoft Edge (already on Windows 10/11) | Runs the app at run time | Started with offline flags (section 6) |
| GitHub Actions, `windows-latest` runner | CI build on the `office-lite` branch | Workflow `.github/workflows/office-lite.yml` |
| `actions/checkout` v5, `actions/upload-artifact` v7, `actions/download-artifact` v8 (GitHub-owned) | Checkout, artifact upload, and handing the exe to the release job | Pinned to full commit SHAs in the workflow |
| `softprops/action-gh-release` v3 (third party) | Attach the exe to a GitHub Release, **only when a tag `office-lite-v*` is pushed** | Pinned to a full commit SHA. Runs in its own `release` job, which is the only job with `contents: write` |

### 2.3 Used only during development and testing (not shipped)

* A small PowerShell `HttpListener` server on `localhost`, to load the page in a test browser.
* The Claude preview browser (Chromium), to drive the UI and run round-trip tests in JavaScript.
* **Real Microsoft Word, Excel and PowerPoint 2013, through COM automation**, to open files produced by Office Lite and to create test files for import.
* Headless Edge, to check that the shipped page runs under its own CSP and that a tampered copy is blocked.

---

## 3. Repository layout (branch `office-lite`)

```
.github/workflows/office-lite.yml   CI: builds OfficeLite.exe (only for branch office-lite / tags office-lite-v*)
office-suite/
  OfficeLite.html                   the application (single file)
  Open Office Lite.bat              offline Edge launcher (batch version)
  launcher/OfficeLite.cs            offline Edge launcher (exe version, embeds OfficeLite.html)
  build-exe.ps1                     build script: safety gates + icon + compile + checksum + SBOM
  update-csp-hash.ps1               re-pins the CSP to the script's SHA-256 after code edits
  README.md                         user guide
  CHANGELOG.md                      version history
  LICENSE                           MIT licence (owner to confirm)
  PRIVACY.md                        DPDP Act privacy statement
  ACCESSIBILITY.md                  WCAG 2.1 AA / GIGW accessibility statement
  docs/REVIEW-GUIDE.md              this file
  docs/COMPLIANCE.md                Indian government guidelines -> code -> evidence, and official steps still needed
  .gitattributes                    keeps OfficeLite.html with LF line endings
  .gitignore                        dist/ and obj/ build output
```

The Meeting Recorder code (`app/`, `main.py`, `.github/workflows/build.yml`) is **not changed**. Its workflow runs only on `main`, so pushing `office-lite` never triggers it.

---

## 4. Architecture of `OfficeLite.html`

One page, three "modules" (`Mods.word`, `Mods.excel`, `Mods.ppt`). Each implements the same interface:
`create()`, `open(data, ext)`, `export(fmt) → Blob`, `printInto(el)`, `unmount()`.
The **app shell** shows the home screen, title bar and ribbon. It also handles open, save and print, and calls the active module.

### 4.1 Code map (in file order)

| Section (comment banner) | Main functions | Purpose |
|---|---|---|
| `<head>` | CSP `<meta>`, `<style>` | Security policy and all CSS |
| Utilities | `escX`, `escH`, `hex`, `b64`, `dataUrlBytes`, `imageForOffice` | Escaping for XML/HTML, colour normalisation, image bytes |
| **Safety** | `cleanHtml`, `safeColor`, `safeFont` | Allowlist HTML sanitizer, and validators for values read from files |
| ZIP | `crc32`, `inflateRaw`, `unzip`, `zip` | Reads ZIP (stored + deflate). Writes ZIP (stored, CRC-32, UTF-8 names) |
| XML helpers | `xml`, `all`, `first`, `kid`, `kids`, `readRels`, `resolvePath`, `relImage` | Namespace-agnostic element lookup, and OOXML relationship resolution |
| Rich text → runs | `fmtOf`, `flowParas` | Turns editor HTML into paragraphs and runs `{text, bold, italic, …}`. Used by the DOCX and PPTX writers. |
| App shell | `startApp`, `openFile`, `openPicker`, `save`, `saveAsDialog`, `printDoc`, `modal`, `askNumbers`, `pickImage` | Screens, file I/O, dialogs |
| Editing helpers | `savedRange` + `selectionchange`, `restoreSel`, `exec`, `applyFontSize`, `bindRibbon` | Keep the text selection while ribbon controls are used |
| WORD | `Mods.word`, `importDocx`, `buildDocx`, `coreXml` | Editor, and DOCX read/write |
| EXCEL formula engine | `tokenize`, `evalFormula`, `FN`, `num`, `str`, `compare`, `matchCrit`, `mapRefs`, `shiftFormula`, `parseLiteral`, `autoFmt`, `fmtValue` | Formula parser/evaluator and value formatting |
| EXCEL UI | `Mods.excel` (`recalc`, `build`, `refresh`, `key`, `startEdit`, `commit`, `copy`, `paste`, `shift`, `sort`, …), `parseCSV`, `importXlsx`, `buildXlsx` | Grid, editing, and XLSX/CSV read/write |
| POWERPOINT | `LAYOUTS`, `Mods.ppt`, `importPptx`, `buildPptx` | Slide editor, slideshow, and PPTX read/write |
| Wiring | event listeners, link blocking, `window.open` override, drag & drop, `window.OfficeLite` | Global behaviour. `window.OfficeLite` only exposes functions for automated tests. |

### 4.2 Data models

* **Word:** the document *is* the editor DOM (`.w-page`). Export walks the DOM (`buildDocx` → `blocks`/`list`/`table`/`para`/`run`).
* **Excel:** `book = { sheets: [ { name, cells: { "A1": { v: "raw text or =formula", s: { b, i, u, color, bg, align, fmt } } }, colW: { colIndex: px } } ] }`.
  Only the **raw** input is stored. Values are recalculated on every change (`recalc`, with a per-pass cache and circular-reference detection → `#CIRC!`).
  Undo/redo stores JSON snapshots of the whole book (max 100).
* **PowerPoint:** `pres = { h: 540, slides: [ { bg, items: [ { id, type: text|rect|ellipse|image, x, y, w, h, html, fs, align, valign, fill, line, color, src } ] } ] }`.
  Slide coordinates are in px on a 960-wide canvas. 1 px = 1 pt = 12,700 EMU, so 960 px = 12,192,000 EMU (standard 16:9 width).

### 4.3 Formula engine

A recursive-descent parser over tokens, with precedence from low to high:
comparison `= <> < > <= >=` → `&` → `+ -` → `* /` → `^` → unary `- +` → postfix `%` → primary (number, "string", TRUE/FALSE, `A1`, `A1:B5`, `Sheet2!A1`, `'My Sheet'!A1`, `FUNC(args)`, `( … )`).
Unary minus binds tighter than `^`, as in Excel (`=-2^2` → 4).
Errors are `FErr` objects (`#DIV/0!`, `#VALUE!`, `#NAME?`, `#REF!`, `#N/A`, `#NUM!`, `#CIRC!`). They propagate like Excel errors.
Functions: see the `FN` table. When saving `.xlsx`, `CONCAT` is written as `CONCATENATE` so that Excel 2013–2016 can read it.

---

## 5. File-format handling

| Format | Import reads | Export writes | Lost when saving again |
|---|---|---|---|
| DOCX | paragraphs, Heading styles (also localised names, via `outlineLvl`), bold/italic/underline/strike, colour, size, font, highlight/shading, alignment, left indent, bullet and numbered lists (nesting), tables (with column span and cell shading), inline images, tabs, line breaks | `document.xml`, `styles.xml` (Normal, Heading1–3, ListParagraph), `numbering.xml`, `core.xml`, images | headers/footers, footnotes, comments, track changes, section and page settings (always A4), floating images, text boxes, fields, hyperlinks (kept as text) |
| XLSX | all sheets, strings (shared + inline + rich text), numbers, booleans, errors, formulas (including shared formulas), bold/italic/underline, font colour, fill, horizontal alignment, number formats (number/currency/percent/date/text), column widths | workbook, sheets (inline strings, formulas with cached values), styles, `core.xml`. Excel recalculates on open (`fullCalcOnLoad`). | merged cells, borders, row heights, charts, conditional formatting, data validation, comments, defined names, pivot tables, macros (never executed, never written) |
| PPTX | slide size, slides in order, text shapes (with placeholder position inheritance from layout/master), runs (size/bold/italic/underline/colour/font), alignment, vertical anchor, rectangles/ellipses with fill/outline, pictures, groups (flattened), tables (as plain text), theme colours, backgrounds | presentation, 1 master, 1 blank layout, theme, slides, images | animations, transitions, speaker notes, master/layout design, gradients/effects, charts, SmartArt, video |
| ODT / ODS / ODP (ODF 1.2) | **ODT:** paragraphs, headings (outline level or heading style), bold/italic/underline/strike, colour, size, font, background, alignment, margin indent, bullet and numbered lists (nesting), tables (spans, repeated/covered cells, cell background), images inside the package, sections and index bodies (as text), tabs and spaces. **ODS:** all sheets, strings, floats, percentage/currency/date/time/boolean values, OpenFormula formulas (`of:=`, `[.A1]`, `[$Sheet2.A1]`, `;`), repeated rows/columns (capped), cell styles (bold/italic/underline/colour/fill/align) and data styles, column widths. **ODP:** page size, slides, backgrounds, text frames, images, rectangles/ellipses/custom shapes with fill and line, groups, rotation-free transforms. | `mimetype` (first, stored), `META-INF/manifest.xml`, `meta.xml`, `styles.xml`, `content.xml`, `Pictures/`. ODT: A4 page, Heading 1â€“3, list styles, tables. ODS: number/currency (INR/USD/EUR/GBP)/percent/date/time styles, cached values, risky formulas as text. ODP: one page layout and master, graphic/paragraph/text styles. | as for the Office formats, plus: ODF change tracking, fields, frames anchored to page, conditional styles, charts and OLE objects, master-page designs, Calc named ranges and validation. Password-protected ODF files are refused. || CSV | `,` `;` and tab delimiters, quoted fields, UTF-8 BOM | UTF-8 with BOM, CRLF, computed values | formulas (CSV only stores values) |

The ZIP writer stores entries **uncompressed**. This is valid, and Office opens such files, but they are larger than files Office itself writes.

---

## 6. Security model

### 6.1 What we protect against

1. **The app talking to the network.** Neither the app, a document, nor pasted content may load or send anything.
2. **Malicious documents.** A crafted `.docx`/`.xlsx`/`.pptx`/`.csv`/`.txt`, or pasted HTML, must not be able to run code inside the app.
3. **Data leaving the PC.** Nothing is uploaded. Files are written only when the user clicks Save.

### 6.2 Layers

| # | Layer | How | Verify yourself |
|---|---|---|---|
| 1 | **CSP: no network** | `default-src 'none'; connect-src 'none'; img-src data: blob:; font-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'; …` | DevTools → Network: only the page itself appears |
| 2 | **CSP: only our script runs** | `script-src 'sha256-…'` = the hash of the one inline script. Any other script, `on…=` handler or `javascript:` URL is refused by the browser. | Change one character of the script without running `update-csp-hash.ps1`: the app stops working |
| 3 | **Sanitizer** | Every HTML string from a file, slide model or clipboard passes `cleanHtml`. It is an allowlist of formatting tags and attributes. Remote images, CSS `url()`, scripts, forms and embeds are dropped. | Paste a web page with images: online images are removed |
| 4 | **Value validation** | Colours (`safeColor`) and font names (`safeFont`) read from files are validated before they are placed into style strings. All text goes through `escH` (HTML) or `escX` (XML). | Section 9.3 test |
| 5 | **No navigation** | Clicks on links are cancelled, and `window.open` is disabled | Click a link in a document |
| 6 | **Launcher lock** | Edge is started with its own profile, `--proxy-server=http://127.0.0.1:9` and `--proxy-bypass-list=<-loopback>` (every request goes to a dead port), and background services, sync, updates and extensions disabled | Process command line in Task Manager → Details |
| 7 | **Build gates** | `build-exe.ps1` fails if the CSP hash is stale, if `unsafe-inline` scripts are allowed, or if any external script/style reference appears | Run the build after breaking one of these |

### 6.3 What is NOT protected (residual risks)

* **The browser itself.** We rely on Edge/Chromium correctly enforcing CSP and sandboxing. Keep Windows/Edge updated. (Edge updates are disabled only for the launcher's private profile; your normal Edge still updates.)
* **Denial of service.** A huge or deliberately malformed file can make the tab slow or crash it. It cannot escape the browser sandbox.
* **Opening the HTML in a browser without the launcher.** Layers 1–5 still apply. Layer 6 (proxy lock for the browser's own background traffic) does not.
* **The exe is not code-signed.** Windows SmartScreen will show "Unknown publisher". Check `SHA256SUMS.txt` to make sure you have the file that CI built.
* **Exported CSV/XLSX opened in Excel.** Excel runs formulas when it opens a file. CSV text that would start a formula gets a leading `'`, and formulas that could reach the network or other programs are saved to `.xlsx` as plain text (findings S2 and S3 in section 11). Ordinary formulas are still saved as formulas, because that is the point of a spreadsheet.
* **The unpacked page can be changed by the user's own account** (finding S15).

---

## 7. The exe launcher (`launcher/OfficeLite.cs`)

1. It reads the embedded resource `OfficeLite.html`.
2. It writes the file to `%LOCALAPPDATA%\OfficeLite\OfficeLite.html`, rewriting it only when the content differs.
3. It finds `msedge.exe` **only under Program Files** (which only administrators can change): first the two standard paths, then the machine-wide (HKLM) `App Paths` registry key, and only if that key points into Program Files. Per-user copies (`%LOCALAPPDATA%`, HKCU) are deliberately ignored, so a normal user account cannot plant a fake Edge.
4. It starts Edge in app mode with the flags listed in section 6.2, layer 6. If Edge is missing it shows an error and stops (since 1.3.1 there is no fallback to another browser, because only Edge can be locked offline).
5. Any exception is shown in a message box. The exe does nothing else: there is no network code, no installer and no registry writes.

## 8. Build and release

* `build-exe.ps1`: normalise line endings to LF → safety gates → draw icon → `csc /target:winexe /resource:OfficeLite.html` → `dist\OfficeLite.exe` + `SHA256SUMS.txt`.
* CI (`office-lite.yml`) runs that script with a read-only token. It then starts headless Edge to prove that the **shipped page runs under its own CSP**, and that a tampered copy is blocked (the build fails if either check fails). Finally it uploads the artifact (kept for 30 days).
* Release: push a tag `office-lite-vX.Y.Z`. A separate `release` job downloads the artifact built above and attaches it to a GitHub Release. Only this job can write to the repository.
* **After any edit to the `<script>`, run `update-csp-hash.ps1`.** Otherwise the build fails (on purpose).

---

## 9. Testing that was done

### 9.1 Round trips with real Microsoft Office 2013 (COM automation)
* **Office Lite → Office:** generated `.docx`, `.xlsx` and `.pptx` opened in Word, Excel and PowerPoint **without a repair prompt**.
  * Word reported the expected paragraph count, 1 table and 2 lists, with the first paragraph styled `Heading 1`.
  * Excel showed the same formula results as Office Lite (SUM, IF, ROUND/AVERAGE, COUNTIF, VLOOKUP, SUMIF, cross-sheet reference, `#DIV/0!`), plus bold and fill styles.
  * PowerPoint reported the exact positions and font sizes.
* **Office → Office Lite:** files created by Word, Excel and PowerPoint opened with headings, bold/italic, bullets, a table, formulas, number formats, fill colour, placeholder positions and an oval shape with red fill.
* Bug found this way and fixed: `CONCAT` showed `#NAME?` in Excel 2013, so it is now saved as `CONCATENATE`.

### 9.2 UI behaviour
* **Excel:** typing, Enter, F2 editing, formula updates, copy/paste with relative-reference shifting, insert row with formula adjustment, undo, Ctrl+B.
* **Word:** ribbon formatting with selection kept (bold, size, font, italic, colour, alignment, lists). Bug found and fixed: font size from the dropdown was being lost.
* **PowerPoint:** click to edit, typing, drag, resize, bold the whole box, undo, slideshow open/close.

### 9.3 Security
* **Booby-trapped `.docx` and `.pptx`:** script hidden in font names, colours and text. **Nothing executed**, and the attack text was shown as plain text.
* **Direct injection:** HTML injected straight into the page with `onerror` and `javascript:` was refused by the CSP.
* **Network attempts:** `fetch`, a remote image, `WebSocket` and `window.open` were all blocked. The network log showed no outside requests.
* **CSP hash under `file://`:** headless Edge ran the page with its CSP. A CRLF copy also ran, and a tampered copy was blocked.

### 9.4 Not tested
* No real users and no large or complex real-world documents.
* Only Office **2013** was used for validation, not 365 or LibreOffice.
* No accessibility testing (screen readers).
* No testing on Windows 10 machines without updates.
* No long-session memory profiling.

---

## 10. Review checklist for the human reviewer

- [ ] Read the CSP `<meta>` at the top of `OfficeLite.html`. Is anything allowed that should not be?
- [ ] Search for `innerHTML`, `insertHTML` and `insertAdjacentHTML`. Every dynamic value must be `escH`-escaped, a number, or `cleanHtml`-sanitized.
- [ ] Read `cleanHtml`: the allowed tags and attributes, and the `src`/`href`/`style` rules.
- [ ] In `importDocx`, `importXlsx` and `importPptx`, check that every value read from XML is escaped or validated before use.
- [ ] Search for `fetch(`, `XMLHttpRequest`, `WebSocket`, `navigator.sendBeacon` and `import(`. There should be none (only `navigator.clipboard`, which is local).
- [ ] Read `launcher/OfficeLite.cs` (about 130 lines). Check the argument quoting and the Edge path search.
- [ ] Read `build-exe.ps1` and `office-lite.yml`. Check that nothing is downloaded, that the permissions are minimal, and that the pinned action SHAs match the versions in the comments.
- [ ] Read `riskyFormula` and decide whether the list of blocked Excel functions fits your use.
- [ ] Go through section 11 and decide whether each **Limitation** is acceptable for your users.
- [ ] Open the DevTools Network tab while using the app. Nothing external should appear.
- [ ] Try your own real documents. Keep the originals, and compare after saving.

---

## 11. Review findings and fixes

Three independent AI review passes (security, file formats, app logic) read the whole code. Their findings are listed below with what was done about each one. **Fixed** means the code was changed, and the fix was re-tested as described in 11.5. **Limitation** means the behaviour is kept on purpose (or is too large for v1), and it is documented here and in the README.

### 11.1 Security

| # | Finding | Status | Where (search for) |
|---|---|---|---|
| S1 | Font names and colours from a file reached inline `style`/HTML unescaped (script injection) | **Fixed**: `safeFont`, `safeColor`, `cleanHtml`, plus the hash-pinned CSP | `safeFont`, `safeColor` |
| S2 | CSV export: text starting with `= + - @` becomes a formula when opened in Excel (CSV injection) | **Fixed**: such text is written with a leading `'` | `CSV formula-injection guard` |
| S3 | `.xlsx` export: Excel recalculates on open (`fullCalcOnLoad`), so a formula like `WEBSERVICE`, `HYPERLINK`, `FILTERXML`, `RTD`, `CALL`, `REGISTER`, `EXEC`, `IMAGE`, a DDE link (`=cmd\|'…'!A1`), an external-workbook link (`[book.xlsx]`) or a file/UNC path could reach the network or start a program **in Excel** | **Fixed**: such formulas are saved as plain text, and a message tells the user how many were affected | `riskyFormula` |
| S4 | Drag & drop of HTML or files could bypass the sanitizer or navigate the window | **Fixed**: every drop is handled by the app (capture phase), and dropped HTML goes through `cleanHtml` | `drop` listener |
| S5 | `style` attributes were kept as written | **Fixed**: an allowlist of CSS properties. Values containing `url`, `expression`, `var(`, `image`, `position`, `\`, quotes, `;`, `{ }` or `< >` are dropped | `cleanStyle`, `SAFE_CSS` |
| S6 | Word "Save as HTML": the exported page had no policy of its own | **Fixed**: the exported file carries `default-src 'none'` CSP and sanitized content | Word `export` |
| S7 | Excel print view put cell styles into HTML unescaped | **Fixed**: `escH(td.style.cssText)` | Excel `printInto` |
| S8 | Zip bomb: a tiny file that inflates to gigabytes | **Fixed**: streaming inflate with a per-part and total limit | `inflateRaw`, `MAX_PART`, `MAX_TOTAL` |
| S9 | Huge spreadsheet makes the tab build millions of DOM cells | **Fixed**: the grid shows at most 3,000 rows × 60 columns (data beyond that is kept and saved, with a message). Import stops above 500,000 cells | `GRID_MAX_R`, `MAX_CELLS` |
| S10 | `COUNTIF`/`SUMIF` wildcards were turned into a `RegExp` (catastrophic backtracking possible) | **Fixed**: a non-regex matcher with linear backtracking | `globMatch` |
| S11 | `MIN`/`MAX` used `Math.min(...array)`, which overflows the stack on very large ranges | **Fixed**: `reduce` | `FN.MIN` |
| S12 | Links in documents, DNS prefetch, `window.open` | **Fixed**: link clicks are cancelled, `window.open` is disabled, `x-dns-prefetch-control: off`, referrer `no-referrer`. Hyperlinks are kept as text only (by design) | wiring section |
| S13 | Launcher trusted any `msedge.exe` it found, including per-user paths (`%LOCALAPPDATA%`, `HKCU`) that a normal user or malware could replace | **Fixed**: only Edge under Program Files (admin-writable) is used; the HKLM App Paths value is used only if it points into Program Files | `FindEdge`, `UnderDir` |
| S14 | CI: actions referenced by movable tags, token persisted in the checkout, `contents: write` for the whole workflow, tampered-CSP check only warned | **Fixed**: every action pinned to a full commit SHA, `persist-credentials: false`, workflow default `contents: read`, a separate `release` job (tags only) holds `contents: write`, and the tampered-copy check now fails the build | `office-lite.yml` |
| S15 | The page is unpacked to `%LOCALAPPDATA%\OfficeLite`, which the user can write. Something running as the user could change the file between the launcher writing it and Edge reading it (time-of-check/time-of-use) | **Limitation**: malware already running as the user can do far worse. The launcher re-writes the file on every start if it differs from the embedded copy | `Main` in `OfficeLite.cs` |
| S16 | The exe is not code-signed | **Limitation**: SmartScreen shows "Unknown publisher". Compare the file with `SHA256SUMS.txt` from the CI run. Signing needs a certificate the owner must buy | section 6.3 |

### 11.2 File formats

| # | Finding | Status |
|---|---|---|
| F1 | DOCX: a table cell that ends with a nested table is invalid (Word requires a final paragraph) | **Fixed** (`cellBody`) |
| F2 | XLSX: a number like `1e999` became `Infinity` and produced a corrupt file | **Fixed**: stays text. A formula result that is not finite is saved as `#NUM!` |
| F3 | XLSX: sheet names starting or ending with `'` are not allowed by Excel | **Fixed**: the quotes are stripped when saving |
| F4 | PPTX: a picture placeholder without its own position was dropped | **Fixed**: position comes from the layout/master; if none, the picture is centred |
| F5 | XLSX: a Text-format cell typed as `'007` was saved with the apostrophe | **Fixed** |
| F6 | XLSX: a text cell whose content really starts with `'` lost that character on import | **Fixed** |
| F7 | PPTX: shapes coloured only through the theme style (`p:style` `fillRef`/`lnRef`) appeared without fill/outline | **Fixed** |
| F8 | XLSX: `$`, `€`, `£` currencies were all shown as `₹` | **Fixed**: new formats Currency ($ / € / £), saved with their own symbol |
| F9 | XLSX: time and date-time formats were shown as dates or plain numbers | **Fixed**: new formats Time and Date & time |
| F10 | XLSX: workbooks using the 1904 date system showed dates 4 years early | **Fixed** for date cells with plain values (+1,462 days). Dates produced by formulas in such workbooks are not shifted (limitation) |
| F11 | DOCX: a nested numbered list did not restart at 1 | **Fixed**: `startOverride` is written for the list's own level |
| F12 | DOCX: text placed directly inside a list (not in a list item) was dropped | **Fixed**: kept as a list paragraph |
| F13 | PPTX: default text sizes were wrong on 4:3 slides | **Fixed**: defaults are converted with the slide's point-to-pixel factor |
| F14 | Hyperlinks are not kept as links | **Limitation (by design)**: text is kept, links never open |
| F15 | Merged cells, row spans (`vMerge`), borders, row heights, defined names, array formulas, conditional formatting, charts | **Limitation**: not supported in v1 and dropped on save (see section 5) |
| F16 | EMF/WMF pictures | **Limitation**: browsers cannot display them; they are skipped |
| F17 | Elapsed-time formats like `[h]:mm` show the time of day (30 hours → `06:00:00`) | **Limitation** |
| F18 | Renaming a sheet while saving (invalid characters, duplicates) does not update formulas that refer to the old name | **Limitation**: avoid `[ ] : * ? / \` in sheet names |
| F19 | Encrypted (password-protected) Office files, ZIP64 archives (> 4 GB) | **Limitation**: they fail to open with an error message |

### 11.3 App logic

| # | Finding | Status |
|---|---|---|
| L1 | Ribbon event listeners were added again on every file open, so buttons fired twice (bold toggled on and off) | **Fixed**: the ribbon and workspace nodes are replaced on mount |
| L2 | `IF` evaluated both branches, so `=IF(B1=0,0,A1/B1)` gave `#DIV/0!` | **Fixed**: lazy evaluation |
| L3 | `IFERROR` did not catch errors raised inside nested functions | **Fixed** |
| L4 | Deleting rows inside a range (`SUM(A5:A10)`, delete row 5) produced `#REF!` instead of shrinking the range | **Fixed** |
| L5 | Sheet-qualified ranges (`Sheet2!A1:B3`) were not adjusted on insert/delete | **Fixed** |
| L6 | Sort moved cells but not the relative references inside their formulas; errors and blanks sorted in the middle | **Fixed** |
| L7 | Formula bar: Enter/Escape left the cell half-edited | **Fixed** |
| L8 | `SUM(A1)` where A1 is text gave `#VALUE!` (Excel ignores text in references) | **Fixed**: a bare reference argument is treated as a range |
| L9 | Word font size with only a caret (no selection) did nothing | **Fixed** |
| L10 | Exporting `.txt`/`.csv`/`.html` marked the document as saved | **Fixed**: only the app's own format clears the "unsaved" flag |
| L11 | Ctrl+S after "Save as" with a new name wrote to the old file | **Fixed** |
| L12 | `MID` with a start below 1 | **Fixed**: `#VALUE!`, as in Excel |
| L13 | Smaller differences from Excel: `TEXT()` only knows %, date and number shapes; comparisons of blank with `FALSE`; criteria on blank cells | **Limitation** |
| L14 | Word "Find" uses the browser's `window.find`, which can also highlight ribbon text; "Replace all" is a single undo step only in the editor's own history | **Limitation** |
| L15 | Very deep formula chains (thousands of cells each referring to the previous one) can hit the JavaScript recursion limit and show an error | **Limitation** |

### 11.4 What a human reviewer should still look at most closely

1. `cleanHtml` / `cleanStyle` (the sanitizer) and every `innerHTML` assignment.
2. `riskyFormula`: decide whether your organisation wants any other functions on that list.
3. The launcher flags (`OfficeLite.cs`) and whether your Edge version still honours each of them.
4. Real documents from your own users, opened and saved, then compared with the originals.

### 11.5 Re-test after the fixes (this round)

* Formula engine in the browser: `IF(B1=0,0,A1/B1)` → 0, `IFERROR(SUM(1/0,2),0)` → 0, `SUM(A5:A10)` after deleting row 5 → `SUM(A5:A9)` = 40, `A5*2` on the deleted row → `#REF!`, sort with formulas correct, `COUNTIF` wildcard with a 26-star pattern → 0 ms.
* XLSX: risky formulas saved as text (and re-opened as text), 1904 workbook, `$`/`€`/time/date-time import and display, `'quoted` text round trip, sheet name `'Data'` → `Data`, `1e999` stays text.
* DOCX: nested table cell ends with `<w:p/>`, nested lists get their own `startOverride`, stray list text kept.
* PPTX: picture placeholder kept, theme-style fill and outline read, 4:3 default size correct.
* Every XML part of generated `.docx`/`.xlsx`/`.pptx` parses as well-formed XML. No console errors. The network log shows only the page itself.
* Build: `update-csp-hash.ps1` and `build-exe.ps1` pass locally, and the launcher compiles.
* **Not repeated this round:** opening the files in real Microsoft Office. Office 2013 was used for this in the first round (section 9.1), but it is no longer installed on the build PC, so the fixes in 11.2 were checked only against the file-format rules and by re-importing. **Please open a few saved files in your Office version before wide use.**

---

## 12. Version 1.1.0: OpenDocument, Hindi, accessibility, compliance

### 12.1 What was added and where

| Feature | Code (search these names in `OfficeLite.html`) |
|---|---|
| ODF helpers | `ODF`, `ODF_MIME`, `ODF_NS`, `oa` (namespaced attribute), `okids`, `odfLen`, `odfColor`, `odfOpen` (checks `mimetype`, refuses `manifest:encryption-data`, collects styles), `odfProp` (follows `style:parent-style-name`), `odfTextCss`, `odfImage` (package-internal paths only; no `..`, no leading `/`, no URL scheme, no SVG), `odfPackage` (writes `mimetype` first, stored) |
| Writer | `importOdt`, `buildOdt`, `odfRuns`, `odfBank` (automatic styles deduplicated) |
| Calc | `importOds`, `buildOds`, `odfToExcelFormula`, `excelToOdfFormula`, `odfSerial`, `odfDuration` |
| Impress | `importOdp`, `buildOdp` |
| Format choice | `OOXML`, `ODFX`, `OWN`, `prefFormat` (`localStorage` key `ol-format`), `NATIVE`, `App.fmt` |
| Hindi | `HI`, `HI_RE`, `T`, `toHi`, `trEl`, `trText`, `trTree`, `setLang` (`ol-lang`), `I18N_SKIP` (document content is never translated) |
| Accessibility | `a11yLabel`, `announce` (`#srLive`), `modal()` (role, focus trap, Esc, focus return), PowerPoint `_kd` (Tab through slide objects), thumbnail keyboard handler, CSS `:focus-visible`, `prefers-reduced-motion` |
| Build/CI | `build-exe.ps1` network-API gate and SBOM step; workflow optional code-signing step |

### 12.2 Security review of the new code

- ODF XML is parsed with `DOMParser` (`application/xml`), which never runs scripts; a parse error stops the import.
- All text from ODF files is inserted through the same escaping (`escH`) and the HTML allow-list sanitizer as DOCX/PPTX. Colours go through `odfColor` (hex only) and font names through the same font filter as DOCX.
- Images: only `Pictures/...`-style paths inside the zip are read; external `xlink:href` (http, file, UNC, `javascript:`) is ignored.
- `office:scripts`, event listeners and macro libraries are ignored (never read). `text:a` links become plain text.
- Repeated rows/columns are capped (256 repeated cells per row run, 1,000 repeated rows, 500,000 cells total) to stop "repeat 1,048,576 times" denial-of-service files.
- Risky formulas are written to `.ods` as text, exactly as for `.xlsx` (`riskyFormula`).
- Translation only edits text nodes and `title`/`aria-label`/`data-ph` attributes, with `nodeValue`/`setAttribute` (no `innerHTML`).

### 12.3 Tests done (in Edge, through the page's own functions)

- **ODT round trip:** headings 1â€“3, alignment, bold/italic/colour/size/font, multiple spaces and tabs, table with colspan and cell background, nested bullet/numbered lists: all came back. `mimetype` is the first entry and stored; every XML part is well-formed.
- **ODS round trip:** `SUM`, cross-sheet reference, `IF` with `;`, currency + bold + fill, date-time, time, percent, text `'007`, column width, second sheet; recalculated values correct; a `WEBSERVICE` formula came back as text.
- **ODP round trip:** slide size 960Ã—540, title text with bold run, slide background, ellipse with fill and line colour, picture: positions, sizes and colours identical.
- **Malicious ODT** (macro event listener, script in font name, CSS injection in colour, `javascript:` link, external image, `<script>` as text): nothing executed; font name stripped of markup characters, colour dropped, link and external image dropped, script shown as text.
- **Hindi:** ribbon titles and accessible names switch to Hindi and back to English; a cell containing "Save" stays "Save". (A bug where switching back to English kept Hindi labels was found and fixed in this round.)
- **Accessibility:** Save-as dialog has `role=dialog`, `aria-modal`, a title, focus inside, Esc closes it; slide thumbnails are focusable buttons; no visible control without an accessible name.
- No console errors; the network log shows only the page itself.

### 12.4 Not tested (do this before deployment)

- ODF files were **not opened in LibreOffice or MS Office** (neither is installed on the development PC). Do this with real department files.
- No screen-reader test (NVDA/JAWS/Narrator) and no independent accessibility audit.
- Hindi strings were not reviewed by a native speaker.
- The code-signing step has not run, because no certificate is configured yet.

---

## 13. Version 1.2.0: open from Windows, New button

### 13.1 How "Open with" works (`launcher/OfficeLite.cs`, `OpenPage`)

The page has no file or network access (by design), so it cannot read a path given on the command line.
The launcher therefore:

1. accepts only the first argument, resolves it with `Path.GetFullPath`, and allows only the extensions
   `.docx .xlsx .xlsm .pptx .odt .ods .odp .csv .txt`, files that exist, and files up to 100 MB;
2. reads the file (shared read, so a file open in another program still works);
3. writes `open-<GUID>.html` in `%LOCALAPPDATA%\OfficeLite`: the embedded app page with
   `<template id="olBoot" data-name="FILE NAME">BASE64</template>` inserted right after `<body>`.
   The file name is HTML-encoded (`WebUtility.HtmlEncode`); the content is base64 (only `A–Z a–z 0–9 + / =`).
   A `<template>` is inert: nothing inside it is parsed as active content or loaded;
4. opens that page in the same locked-down Edge app window, waits 20 s, deletes the page; leftovers older
   than 2 minutes are removed on every start.

The app script is unchanged and still pinned by the CSP hash; the boot code (search `olBoot`) reads the
template once, removes it, decodes the base64 into a `File`, and calls the normal `openFile`, so every
existing limit and sanitizer applies. `history.replaceState` points the address at `OfficeLite.html` so F5
reloads the plain app. Such files have no File System Access handle, so **Save** shows a Save dialog.

**Reviewer notes:** the temporary page contains the document in clear text for about 20 s inside the
user's own profile folder (same protection as the user's documents). If the launcher is killed during the
wait, the copy stays until the next start.

### 13.2 New button

`newDialog()` offers the three blank document types (in the default format); `newDoc()` still asks before
discarding unsaved changes. Shortcut **Ctrl+Alt+N** (Ctrl+N is reserved by Edge for a new window).

### 13.3 Tests done

- Called the compiled exe's `OpenPage` and loaded the result in headless Edge: a CSV with a Hindi and
  `& '` file name and `"`, `&`, `<b>` and a formula in the content opened in Excel mode with the content
  shown as text; a hand-made ODT opened in Word mode with its heading and paragraph; the template was
  gone from the DOM; no console errors or CSP violations.
- `.ps1` file → refused ("cannot open .ps1 files"); missing file → "File not found".
- New button and Ctrl+Alt+N: dialog lists the three types with the right extensions, opens the chosen
  editor; labels translate to Hindi.
- Not tested: an actual double-click from Explorer after setting "Open with" (needs the user's PC), and
  very large files near 100 MB.

## 14. Version 1.3.0: Excel-like grid, more functions, BSL branding

### 14.1 What was added and where (all in `OfficeLite.html`)
| Area | Code |
|---|---|
| Selection box, fill handle, copy marquee, formula reference boxes | `.x-selbox`, `.x-handle`, `.x-ants`, `.x-ref` CSS; `drawSel`, `drawRefs`, `boxOf` |
| Autofill rules | `fillSeries`, `autoFill`, `dragFill`, `fillDownDbl` |
| Mouse, keyboard, right-click menu | `bind`, `key`, `arrow`, `ctrlA`, `menu`, `menuCmd` |
| Merge, borders, wrap, freeze, filter, row height, decimals | `mergeToggle`, `borders`/`borderCss`, `freeze`/`computeFreeze`, `toggleFilter`/`applyFilter`/`filterDialog`, `sh.rowH`, `decimals` |
| Formula editing help | `canPoint`/`pointAt`, `acUpdate` (suggestions), `hintUpdate` (tooltip), `toggleAbs` (F4), `fxDialog`, `FN_HELP` |
| New functions | `Object.assign(FN, {...})` after `FN.IFERROR.lazy`, `fmtCode`/`fmtDate` (TEXT), `ifsMask` |
| File formats | `importXlsx`/`sheetExtras`/`buildXlsx` (fonts, borders, numFmts 169+, row `ht`, `pane`, `autoFilter`, `mergeCells`); `importOds`/`buildOds` (spans + covered cells, `fo:border-*`, `fo:wrap-option`, row styles, `database-range`, `settings.xml` freeze) |
| Branding | `<meta name="author">`, favicon (`<link rel="icon">` data: SVG), `.logo`, `#verLine`; `AssemblyCompany`/`AssemblyCopyright`; `LICENSE`; SBOM supplier; icon drawing in `build-exe.ps1` |

### 14.2 Security review of the new code
* A security review (automated, same threat model as §6: a malicious file or paste) of every
  new code path found **no exploitable issue**. What was checked:
  * Every `innerHTML` with file-derived text (filter list, suggestions, tooltip, menus, dialogs)
    uses `escH`; cell contents use `textContent`.
  * Fonts from files pass `safeFont`, colours `safeColor`/`hex`, sizes are clamped, borders are
    only the letters t/l/b/r, so nothing from a file reaches CSS unchecked.
  * XML written to saved files is rebuilt from numbers (`key()`, clamped sizes) or passes `escX`
    (sheet names, font names, format codes).
  * `riskyFormula` still runs on every formula at export, so formulas created by fill, Ctrl+Enter
    or paste are still checked.
  * The build gate now allows only a `data:` favicon `<link>`. The CSP still blocks any external
    or `data:` stylesheet.
* No new network API was added; the build's network-API gate still passes.

### 14.3 Code review findings (fixed in this version)
| # | Finding | Fix |
|---|---|---|
| C1 | Undo did not undo "AutoFit column width" from the right-click menu | Snapshot taken before the change |
| C2 | Copy / cut / clear / fill / Ctrl+Enter / formatting also changed rows hidden by a filter | Hidden rows are skipped (`shown(r)`); paste keeps each row's own formula offset |
| C3 | Menu key could open the right-click menu twice | The `contextmenu` event is ignored while a menu is open |
| C4 | `TEXT(-0.04,"0.0")` lost the minus sign | Sign taken from the value |
| C5 | Saving `.ods` dropped values that sit under a merged area (possible in Excel files) | Written inside `covered-table-cell` |
| C6 | Frozen panes were not saved in `.ods` | Written to and read from `settings.xml` |

### 14.4 Tests done (Edge, through the page's own functions and real mouse/keyboard events)
* 30 new functions checked against the values Excel gives: SUMIFS, COUNTIFS, XLOOKUP, INDEX,
  MATCH, DATE with day overflow, EOMONTH, DATEDIF, NETWORKDAYS, PMT, TEXT date/number/percent
  codes, STDEV.S, SUMPRODUCT, SEARCH with wildcards, ROW/COLUMN, COUNTBLANK and others.
* Drag-select, fill-handle drag (months, numbers, Item1…, dates, formulas), autocomplete with
  Tab, argument tooltip, click-and-drag to insert a range into a formula, F4, Ctrl+Enter,
  Ctrl+arrows, Shift+Space, Insert-function dialog, filter dialog, right-click menu and Esc.
* Merge, borders, bold/size/wrap, ₹ with 0 decimals, freeze, filter + sort: saved to `.xlsx`
  and `.ods`, read back, and the same properties came back.
* Word and PowerPoint still open; no console errors.

### 14.5 Not tested (do this before deployment)
* Opening the new `.xlsx`/`.ods` files in real Microsoft Excel and LibreOffice (merges, borders,
  frozen panes, filter buttons, custom decimal formats).
* The new icon on a real taskbar (only rendered and viewed as images here).
* Very large sheets with whole-column selections (speed).

## 15. Version 1.3.1: full secure code review (iterated until clean)

### 15.1 Method
Four independent reviewers (each read-only, each given the code and not the previous conclusions)
covered: launcher + CI, DOM/sanitizer, file importers, file writers + formula engine. Every
finding was verified, fixed, tested in Edge with a crafted file, and the fixed code was given to
fresh reviewers again. Rounds: 1 (4 reviewers) → 2 (2) → 3 (2) → 4 (confirmation). References used:
OWASP ASVS 4 (V5 input/output, V12 files, V14 config), OWASP CSV-injection guidance, CWE Top 25,
CERT-In secure software and SBOM guidelines, GitHub Actions hardening guide, SLSA.

### 15.2 Findings and fixes
| # | Area | Finding (CWE) | Severity | Fix |
|---|---|---|---|---|
| 1 | Formulas | Blocklist bypass: `_xlfn.WEBSERVICE`, `COM.MICROSOFT.…`, nested prefixes, quoted sheet names with `"` → live network formula in saved .xlsx/.ods (CWE-1236/184) | High | Allow-list on the app's own tokenizer: only functions Office Lite implements, only sheets of this workbook; old blocklist kept behind it; bounded prefix stripping |
| 2 | Build gate | Commented-out CSP meta, `&#80;` entities, implied `</head>`, hidden markup around the script → page passes gate with a weaker CSP | High | Exact fixed head; strict tag tokenizer outside the script; no comments with `<>`, no `&` in tags, banned raw-text/frame/form elements, case-insensitive URL attributes; CI probe proves the *enforced* CSP in headless Edge |
| 3 | CI | Signing secrets reachable from build code / any branch | Medium | Separate `sign` job, environment `signing`, no repo code, tag must be on `office-lite`, hash handed over from build job, attest signed exe |
| 4 | Clipboard / CSV | Copy to Excel or CSV with `;`/tab could create formulas (CWE-1236) | Medium | Leading `'` + quoting for clipboard; CSV quotes `; \t` |
| 5 | Launcher | DLL planting from Downloads; junction on data folder; rogue listener on dead-proxy port; default-browser fallback without offline lock | Medium/Low | `SetDefaultDllDirectories(System32)`, reparse-point refusal, port check, no fallback |
| 6 | Network lock | Company Edge proxy policy overrides `--proxy-server` | Medium | Documented; DNS resolve-nothing rule + more features off; CSP is the real barrier; firewall/SMB rule in COMPLIANCE Part B |
| 7 | Importers | `<v>` text or empty `<f/>` turned data into formulas | Low | `hasF` guard: cached values always stay text |
| 8 | PowerPoint | Paste and stored/exported slide HTML not sanitized | Low | `cleanHtml` on paste, store and export |
| 9 | DoS (many) | Tiny hostile files freezing/crashing: `ilvl`, `<col min>`, huge refs, merges, nested ODT tables, `<text:s>`, stored zip entries, XML parts, CSV/TXT size, ReDoS in number/transform/style regexes, quadratic `mapRefs`/`stripXlfn`/placeholder lookup/ODS save, huge declared ranges, evaluation storms, wildcard/TEXT blow-up, string growth (CWE-400/770/1333/606) | Medium/Low | Caps at Excel's own limits (1,048,576×16,384 grid, 8,192-char formulas, 32,767-char text, 255-char format codes), per-file budgets, per-recalculation budgets (area, visits, evaluations, 3 s), linear regexes |
| 10 | Hardening | Plain `{}` maps keyed by file names (CWE-1321) | Low | `Object.create(null)` / `Map` / `own()` lookups |
| 11 | Round 4 | Work budget refilled by child cells; two formula regexes still quadratic; time budget measured wall-clock (later lazy evaluation wrongly gave #NUM!) | Medium | Budget shared per top-level formula; lookbehind on all reference regexes; budget counts only evaluation time, with a one-time message |

### 15.3 Deliberate behaviour changes
* A formula using a function Office Lite does not implement is saved **as text** (shown in a
  message). Previously it was kept as a formula.
* On a hostile or extremely heavy sheet, cells beyond the recalculation budget show `#NUM!`
  instead of freezing the app.
* Without Microsoft Edge the exe and the .bat refuse to start (no fallback browser).

### 15.4 Tests done (Edge, crafted files built in the page)
Every exploit from the reviews was rebuilt as a file and opened: all are now refused, capped or
saved as text within milliseconds (worst case ≈3 s for the evaluation-storm sheet). Normal
round trips still work: docx, odt, xlsx, ods, csv, pptx, odp, html, txt; formulas, merges, bold,
fill, colspan, reference shifting on copy/paste. Build gate: 20+ tampered pages rejected,
real page accepted. CSP probe run locally with headless Edge (img/frame/style/media refused).

### 15.5 Not tested
* The CI workflow itself (runs on the next push), the `sign` job (needs the certificate and the
  `signing` environment), the new launcher checks on a real PC (port 9 listener, junction).
* Behaviour under a real company Edge proxy policy.
