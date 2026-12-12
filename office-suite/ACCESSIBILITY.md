# Office Lite — Accessibility statement

Office Lite 1.1.0 aims to meet **WCAG 2.1 Level AA**, which is the level required by the
*Guidelines for Indian Government Websites and Apps (GIGW 3.0)* and **IS 17802 (Parts 1 and 2)**.

**Status: partially conformant, self-assessed only.** No independent audit has been done and the
app has not yet been tested with NVDA, JAWS or Windows Narrator by a screen-reader user. A
department must have it audited before claiming conformance (see `docs/COMPLIANCE.md`).

## What has been done

| WCAG criterion | What Office Lite does |
|---|---|
| 1.1.1 Non-text content | Icon-only buttons (↶, ✂, **B**, ▭ …) get their tooltip as accessible name; decorative tile icons are hidden from screen readers. |
| 1.3.1 Info and relationships | Landmarks: `header`, `main`, ribbon as `toolbar`, slide list as `nav`, status bar as `status`. Dialogs use `role=dialog`, `aria-modal` and a labelled title. |
| 1.4.3 Contrast (minimum) | Grey text darkened to at least 4.5:1 (`#595959`, `#5f5f5f`, placeholder `#767676`). |
| 2.1.1 Keyboard | Everything works from the keyboard: ribbon, menus, dialogs, spreadsheet grid (arrows, Enter/F2, typing), slide thumbnails (Tab, Enter/Space), slide objects (Tab / Shift+Tab to select, Enter/F2 to edit, arrow keys to move, Delete). |
| 2.1.2 No keyboard trap | Dialogs trap focus only while open and close with Esc; Tab past the last slide object leaves the slide. |
| 2.3.3 / reduced motion | Animations are switched off when Windows "Show animations" is off (`prefers-reduced-motion`). |
| 2.4.3 Focus order, 2.4.7 Focus visible | Logical order; a 2–3 px dark outline on every focused control (white on the title bar). Focus returns to the button that opened a dialog. |
| 3.1.1 / 3.1.2 Language | `lang` attribute follows the chosen interface language (`en` / `hi`). |
| 4.1.2 Name, role, value | Editor is a labelled multi-line textbox; the grid has instructions; current slide is marked `aria-current`. |
| 4.1.3 Status messages | Messages ("Saved", errors) and the selected cell / object are announced through live regions without moving focus. |

## Known limitations

- Rich-text editing uses the browser's `contenteditable`; screen-reader behaviour depends on
  Edge and has not been verified with NVDA/JAWS.
- There is no field yet to enter alternative text for images and shapes (WCAG 1.1.1 for content
  the user creates is therefore the author's responsibility in another tool).
- The colour pickers are the browser's own and are only partly accessible.
- Hindi translation is machine-quality and should be reviewed by a native speaker.

## Feedback

Report accessibility problems to: *(department to fill in contact)*. GIGW expects a response
within a stated time; the department should set and publish it.
