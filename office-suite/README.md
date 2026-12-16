# Office Lite

A small offline office suite in one file. It has Word, Excel and PowerPoint, and it opens and saves **OpenDocument** (`.odt`, `.ods`, `.odp`, the Government of India open standard and the default) and **Microsoft Office** (`.docx`, `.xlsx`, `.pptx`) files. Interface in **English and हिन्दी**. Version 1.3.0 (see [CHANGELOG.md](CHANGELOG.md)). Developed by **BSL IT Support**. You don't install anything, it needs no internet, and it uses no outside libraries.

## 100% offline

* **No libraries, no CDN, no fonts from the web.** All the code is inside `OfficeLite.html`, including the zip and Office-file handling.
* **The browser enforces it.** A strict Content-Security-Policy (`default-src 'none'`, `connect-src 'none'`, images only from `data:`/`blob:`) makes the page unable to load or send anything over the network, even if a document tries to.
* **Content is cleaned.** Online pictures in pasted web content are removed. Linked (online) pictures inside documents are ignored. Links in documents are kept as text but are never opened.
* **The launcher locks Edge too.** `Open Office Lite.bat` runs a separate Edge profile with all traffic sent to a dead proxy (`127.0.0.1:9`), and sync, updates, telemetry and extensions turned off.
* The `http://schemas.openxmlformats.org/...` strings in the code are fixed XML namespace names that every Office file must contain. They are labels, not addresses that get contacted.

## Safe with untrusted files

* **Only the app's own code can run.** The CSP is pinned to the SHA-256 hash of the app's script. The browser refuses any other script, inline event handler or `javascript:` link, even if one gets into a document.
* **Allowlist sanitizer.** All HTML that comes from a file or from pasting is reduced to basic formatting tags and attributes. Font names and colours read from files are checked before they are used. A booby-trapped .docx/.pptx (script in font names, colours and text) was tested, and nothing executed.
* **Macros never run.** `.xlsm` macros are ignored, and only cell values and formulas are read. Saving always writes a macro-free `.xlsx`.
* **The exe only uses a system-wide Edge** (under Program Files), never a per-user copy that another program could have replaced.
* **Files stay local.** Nothing is uploaded. **Save** only writes to the file you opened, and only when you click it.
* Developers: after editing the `<script>` in `OfficeLite.html`, run `update-csp-hash.ps1`. Otherwise the browser will (correctly) refuse to run the changed code.

**Not covered:** the app has not had a professional security audit. Saving a complex Office file drops features it doesn't support (charts, headers, animations…), so keep the original. A huge or malformed file can make the tab slow or crash it, but it cannot break out of the browser.

## Hindi, accessibility, government use

* **हिन्दी interface:** choose हिन्दी on the home screen, or press the **अ/A** button in the title bar. Only menus and messages change; your document text is never touched.
* **Default save format:** OpenDocument (`.odt/.ods/.odp`). Change it on the home screen to Microsoft Office if you exchange files with Office users.
* **Keyboard and screen readers:** every button has a spoken name, dialogs close with Esc, slides and slide objects are reachable with Tab, and the selected cell is announced. See [ACCESSIBILITY.md](ACCESSIBILITY.md) (self-assessed against WCAG 2.1 AA, not yet audited).
* **Compliance documents:** [docs/COMPLIANCE.md](docs/COMPLIANCE.md) (guideline â†’ code â†’ evidence, and the official steps still needed), [PRIVACY.md](PRIVACY.md) (DPDP Act), [LICENSE](LICENSE) (MIT), and an SPDX SBOM (`sbom.spdx.json`) produced by every build.

## Start

Double-click **`OfficeLite.exe`** (or `Open Office Lite.bat`). It opens in its own Edge window. You can also double-click `OfficeLite.html` to open it in any modern browser.

* **New file:** the home screen tiles, or the **＋ New** button at the top while you are working (keyboard: **Ctrl+Alt+N**).
* **Open a file directly:** right-click a `.odt .ods .odp .docx .xlsx .pptx .csv .txt` file → *Open with* → *Choose another app* → *Look for another app on this PC* → pick `OfficeLite.exe` (tick *Always use this app* if you want). Double-clicking such files then opens them straight in Office Lite. Dragging a file onto `OfficeLite.exe` works too.
* A file opened this way is read into Office Lite; **Save** then asks where to save (pick the same file to overwrite it). Only files opened with *Open* inside the app can be saved back silently. Files over 100 MB are refused.

## What it can do

| App | Open | Save | Basic operations |
|---|---|---|---|
| **Word** | .odt, .docx, .txt | .odt, .docx, .txt, .html, PDF (print) | Bold, italic, underline, strikethrough, font, size, colour, highlight, Heading 1–3, alignment, bullets, numbering, indent, tables, pictures, links, find & replace, word count, zoom, print |
| **Excel** | .ods, .xlsx, .xlsm, .csv | .ods, .xlsx, .csv, PDF (print) | Works like Excel: selection box with a **fill handle** (drag to continue 1, 2, 3 / dates / Jan, Feb / Item1, Item2 or copy formulas; Ctrl switches copy/series; double-click fills down), drag-select, header and select-all clicks, **right-click menu**, row height and column width by dragging. About 140 functions (`SUM SUMIFS COUNTIFS AVERAGEIFS IF IFS IFERROR IFNA SWITCH XLOOKUP VLOOKUP INDEX MATCH DATE EDATE EOMONTH DATEDIF NETWORKDAYS TEXT TEXTJOIN SUBSTITUTE LARGE SMALL RANK STDEV SUMPRODUCT PMT ROUND`â¦, press **fx** for the full list), function suggestions while typing, click cells to insert references, F4 for `$`, cross-sheet references (`Sheet2!A1`). Formatting: font and size, bold/italic/underline/strikethrough, colours, fill, **borders**, **wrap text**, **merge & center**, alignment, number formats (â¹ / $ / â¬ / Â£, %, date, time, more/fewer decimals), format painter. **Freeze panes**, **filter** (â¾ buttons), sort, AutoSum, insert/delete rows and columns (formulas adjust), copy/cut/paste and paste values, Ctrl+D / Ctrl+Enter, multiple sheets, find & replace, status-bar Sum/Average/Count/Min/Max |
| **PowerPoint** | .odp, .pptx | .odp, .pptx, PDF (print) | New slide (4 layouts), duplicate/delete/reorder slides, text boxes, rectangles, ellipses, pictures, drag to move, corner handle to resize, text formatting, shape fill, slide background, bring to front / send to back, slideshow (F5, arrow keys, Esc) |

Shortcuts: **Ctrl+S** save, **Ctrl+Shift+S** save as, **Ctrl+O** open, **Ctrl+Z / Ctrl+Y** undo/redo, **Ctrl+P** print. You can also drag and drop a file onto the window to open it.

## Limits

* It's a "basic operations" editor. Complex layouts (text wrapping around pictures, headers and footers, charts, SmartArt, animations, pivot tables, macros) are not shown, and they are dropped if you re-save the file.
* The old binary formats (`.doc`, `.xls`, `.ppt`) are not supported. Save them as `.odt`/`.ods`/`.odp` or `.docx`/`.xlsx`/`.pptx` in Office or LibreOffice first.
* OpenDocument support covers the same basic features as the Office formats. ODF files have so far been tested only by saving and re-opening them in Office Lite; they have **not yet been checked in LibreOffice or MS Office** (see docs/COMPLIANCE.md, Part B).
* In Edge/Chrome, **Save** writes straight back to the file you opened. In other browsers it downloads a copy.
* Excel: the grid shows up to 3,000 rows × 60 columns (more data is kept and saved), and files with more than 500,000 filled cells are refused. Merged cells, borders, wrap, row heights, frozen panes and the filter range are kept; charts, conditional formatting, data validation, hidden columns, defined names and the filter's chosen values are not.
* For safety, formulas that could reach the internet or start programs when the file is opened in Excel (`WEBSERVICE`, `HYPERLINK`, DDE links, links to other workbooks…) are saved as plain text. You get a message when this happens.
* Hyperlinks are kept as text and never opened. Password-protected Office files cannot be opened.

The full technical documentation, security model and list of every review finding are in [docs/REVIEW-GUIDE.md](docs/REVIEW-GUIDE.md).

## Tested

Version 1.0 (Office formats): files saved by Office Lite were opened in Microsoft Word, Excel and PowerPoint (2013) without any repair prompt. Files created in Office were opened in Office Lite with their headings, lists, tables, formulas, formats, slide positions and shape colours intact.

## Get the exe (GitHub)

The exe is built on GitHub's servers from the **`office-lite`** branch. This is separate from the Meeting Recorder build on `main`.

1. Push the `office-lite` branch.
2. Open **Actions** → *Build Office Lite EXE* and wait for the green tick (about 2–3 minutes).
3. Download the artifact. It contains `OfficeLite.exe` (about 280 KB), `SHA256SUMS.txt` and `sbom.spdx.json`. The exe is Authenticode-signed only if the repository owner has added a code-signing certificate as the secrets `SIGNING_CERT_PFX_BASE64` and `SIGNING_CERT_PASSWORD`.
4. Double-click `OfficeLite.exe`. It opens Office Lite in an offline-locked Edge window (separate profile, all traffic sent to a dead proxy, background services off). The app is unpacked to `%LOCALAPPDATA%\OfficeLite`.

To publish a release instead, push a tag such as `office-lite-v1.3.1`.

The build does nothing but compile with the C# compiler that ships with Windows. It downloads no packages. It fails if the CSP hash doesn't match the shipped script, if any external script or style reference appears, or if the script uses any network API. To build locally: `powershell -ExecutionPolicy Bypass -File build-exe.ps1` → `dist\OfficeLite.exe`.
