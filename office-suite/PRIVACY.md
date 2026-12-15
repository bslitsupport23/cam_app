# Office Lite — Privacy statement

Version 1.3.0. Written to help a department show compliance with the **Digital Personal Data
Protection Act, 2023 (DPDP Act)** and the IT Act, 2000. The department remains the *Data Fiduciary*
for any personal data inside the documents its staff open. Office Lite is a local tool that never
receives or transmits data, so no third party processes anything.

## What Office Lite does with data

| Question | Answer | How it is enforced (evidence) |
|---|---|---|
| Does it send anything over the internet or the LAN? | **No.** No telemetry, analytics, update checks, crash reports, web fonts or CDNs. | Content-Security-Policy in `OfficeLite.html`: `default-src 'none'; connect-src 'none'; form-action 'none'; frame-src 'none'; img-src data: blob:` and a hash-pinned script. `build-exe.ps1` refuses to build if the script contains a network API (`fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`, …) or the markup references any external file. Links inside documents are never opened (`click` handler, `window.open` disabled). |
| Does it collect personal data? | **No.** No accounts, no login, no user or device identifiers. | No such code exists. |
| Where are documents stored? | Only where the user saves them (local disk or a department share), through the normal Save dialog. | `save()` in `OfficeLite.html`. |
| What does the app itself remember? | Two settings in the browser's local storage on that PC: language (`ol-lang`) and default file format (`ol-format`). The "Recent" list on the home screen holds file **names** in memory only and is gone when the app closes. Document contents are never stored by the app. | Search `localStorage` in `OfficeLite.html`: only `ol-lang` and `ol-format` are read or written. |
| How can a user delete that? | Close the app (clears Recent). Delete `%LOCALAPPDATA%\OfficeLite` (the app's own Edge profile, created by `OfficeLite.exe`) to remove the two settings. If the HTML file is opened directly in a browser instead, clear that site's data. | `launcher/OfficeLite.cs` (`--user-data-dir`). |
| What happens when a file is opened from Windows ("Open with")? | `OfficeLite.exe` reads that one file and writes a temporary copy of the app page containing it (as base64 text) to `%LOCALAPPDATA%\OfficeLite\open-<random>.html`, which only that user can read. It is deleted about 20 seconds later, after Edge has loaded it; any leftover older than 2 minutes is deleted on the next start. | `OpenPage` / `TryDelete` in `launcher/OfficeLite.cs`. |
| Cookies or third-party code? | None. | CSP; `sbom.spdx.json` lists no third-party components. |
| Cross-border transfer? | Not applicable: nothing is transferred anywhere. | |

## Department responsibilities (software cannot do these)

- Classify documents (for example Restricted or Confidential) and handle them under the
  department's information-security policy.
- Use encrypted disks (BitLocker) on PCs that hold personal data, and keep Windows and Edge updated.
- Report incidents to CERT-In within 6 hours (CERT-In Directions of 28 April 2022) and handle
  personal-data breaches as the DPDP Act and Rules require.

Contact for privacy questions: *(department to fill in the Grievance Officer / CISO contact)*.
