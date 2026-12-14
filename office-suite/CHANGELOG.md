# Changelog

All notable changes to Office Lite. Versions follow [Semantic Versioning](https://semver.org/).
The version is shown on the home screen and in the exe's file properties.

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
