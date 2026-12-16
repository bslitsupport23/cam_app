# Changelog

## 2.3.0 — 2026-12-16

### Live preview face auto-zoom
The live camera preview now applies the AutoFramer so faces are tracked,
centred and zoomed in real time — the preview matches exactly what gets
recorded instead of showing a yellow crop hint on top of the wide view.
Professional overlays replace the old green rectangles: corner-bracket
viewfinder markers for faces, a `● REC` badge during recording, an
`AUTO SPEAKER 1.84x` / `AUTO GROUP 1.21x` badge, and a bottom-left face
count.  Minimum face coverage is guaranteed (≥25 % of frame height) so
a small/distant face still gets a meaningful zoom.

### Modern UI redesign
Full theme overhaul (`app/ui/theme.py`) with a tighter dark palette,
rounded corners, card-styled group boxes, thinner scrollbars, better
contrast + typography (Segoe UI Variable), accent-coloured focus rings,
and refined sidebar states — `apply_theme` API unchanged.

### Security: TPM-backed vault key sealing
New `app/security/tpm.py` binds the vault key to this PC's TPM chip via
the Windows CNG Platform Crypto Provider.  When enabled (Security tab →
*Enable TPM sealing*) the key file magic switches to `MRK2`; the TPM-
sealed layer uses AES-GCM keyed from a non-exportable TPM RSA key.
Copying the vault off this PC and reading it elsewhere now requires the
recovery key — the DPAPI copy alone is no longer sufficient.

### Security: Tamper-evident meeting ledger
Every finished meeting is appended to an encrypted, HMAC-chained
manifest (`app/security/manifest.py`).  Each record MACs the previous
record's MAC + the current meeting's canonical body (video SHA-256,
duration, status, trigger…), so an attacker cannot silently delete,
insert, re-order or re-write meetings without the master key.  The last
`(seq, mac)` is cached in the vault state (the "anchor"), so trimming
records off the end is detected.  Verify from Security tab → *Verify
tamper-evident ledger*.

### Security: Optional TOTP 2FA
New `app/security/mfa.py` adds RFC-6238 TOTP as an optional second
factor on top of the PIN.  Compatible with Google / Microsoft
Authenticator / Aegis / 1Password / Bitwarden.  Replay-protected: the
last accepted step is persisted so a shoulder-surfed 30 s code cannot
be reused.  Secret is stored inside the encrypted vault state — never
in the clear.  Enable from Security tab → *Enable 2FA*.

### Security: Runtime process hardening
New `app/security/tamper.py` runs at startup (before any third-party
import) to apply Windows mitigation policies:

* DLL search restricted to `System32` (blocks same-folder hijacking).
* `ProcessExtensionPointDisablePolicy` (no AppInit DLLs / LSPs).
* `ProcessImageLoadPolicy` (no low-mandatory / remote / low-integrity images).
* `ProcessStrictHandleCheckPolicy` (double-close → crash).
* Windows Error Reporting disabled — crashes won't write a minidump of
  (potentially decrypted) RAM to disk.
* `IsDebuggerPresent` / `CheckRemoteDebuggerPresent` surfaced as a
  startup warning in the audit log + Security tab.
* Hooks for publisher-based Authenticode verification; today the
  `TRUSTED_PUBLISHERS` list is empty (unsigned release flow) — flip it
  on when the release is signed.

### UI: Security tab rebuilt
Three new status rows (TPM sealing, two-factor unlock, tamper-evident
ledger, process hardening) and three new actions (toggle TPM, toggle
2FA, verify ledger).  Live hardening report is read from the main
module via `sys.modules`, so it works both from source and in the
frozen build.

### Tests
New `tests/test_hardening.py` covers TOTP enrol/confirm/verify/replay,
manifest chain verification + anchor-detects-truncation, and the
tamper-module helpers (SHA-256 of self, debugger probe).

## 2.2.0 — 2026-12-07

### Security hardening pass over the new insights code
An adversarial review of everything added in 2.2 found eight concrete defects.
All eight are fixed and covered by unit tests:

1. **Markdown export escaped**. `app/exporters.py` now routes every insight
   field (names, dates, numbers, keywords, chapter titles, point/action/decision
   text) through `_md_escape`, so a transcript that contains
   `"[click](http://evil)"` can never render as a link in an exported `.md`.
2. **Atomic auto-title** (`app/library.py:set_title_if_empty`). Replaces the
   earlier read-check-write; a user rename between the transcript finishing
   and the suggestion being applied can no longer be silently overwritten.
3. **InsightsTab state ordering** (`app/ui/insights_tab.py`). A `_state_lock`
   now guards `_loading` / `_last_load` / `_cache`, and the worker thread
   publishes the cache *before* releasing `_loading` so a concurrent
   `reload()` can only ever see a consistent pair.
4. **Name-extractor memory cap** (`app/insights.py:_extract_names`). A
   hostile transcript made of millions of distinct capitalised tokens no
   longer grows `Counter` unboundedly; past the cap, new keys are dropped.
5. **keyword_trends distinct-term cap** (`app/analytics.py:keyword_trends`).
   Both the global and per-week counters refuse new keys past `distinct_cap`,
   preventing a multilingual / junk archive from pushing memory arbitrarily.
6. **Truncation cue in the dashboard**. The Insights tab shows an amber
   `Showing insights from the X most recent meetings out of Y` line when
   it scans more than 300 meetings, so the top numbers aren't silently
   truncated.
7. **Untrusted int in the people counter**. A tampered summary that writes
   `"count": "-99999999999..."` can no longer poison `Counter`; a shared
   `_safe_int()` validator caps every count field.
8. **Sub-sentence timestamps clamped** (`app/insights.py:_sentences`).
   The 0.1 s per-sentence step could accumulate past the segment's own end
   when a segment held many short sentences; sub-sentence `end` is now
   clamped to the real `segment.end`.

### Updates (new) — explicit, user-initiated, still offline
- **Security → *Check for updates…*** opens a dialog that shows your current version / build /
  commit, the one trusted release URL (allow-listed in the security code), and the path to the
  .exe to replace. Buttons copy the URL / path to the clipboard, or hand the URL off to your
  default browser via Windows (`ShellExecuteW` under a single-shot carve-out in the offline
  guard — the recorder's own process still never opens a network socket).
- **How dependency updates reach the app**: there is no runtime `pip install` — it would be blocked
  by the offline guard anyway. Every CI build resolves the newest compatible versions, runs
  `pip-audit` and the full test suite, and publishes the exact version list used
  (`build-dependencies.txt`) next to each release. Updating = replacing the whole .exe.

### Smart insights (new) — all offline, no AI service, nothing leaves the PC
- **Action items** mined from every transcript. Catches English ("Rajesh will prepare…"), Hinglish
  ("karna hai", "bhej dena", "kar lunga") and Hindi ("कर देंगे", "तैयार कर").
- **Decisions** ("we decided", "final hai", "approved", "तय हुआ") surfaced above the transcript with
  their timestamps.
- **Open questions** — every question in the meeting with a jump-to timestamp (English, Hinglish *kya*
  and Devanagari *क्या*).
- **People mentioned** — person-name candidates with occurrence counts and first-mention time.
- **Dates & times** — "by Friday", "next Monday", "EOD", "कल", "15 December", 12:30…
- **Numbers** — crore / lakh / percent / currency amounts, with short surrounding context.
- **Smart chapters** — a meeting is auto-split into chapters using long silences and topic shifts,
  each titled from its own top keywords.
- **Auto-title** — untitled meetings get a 3-6 word title drawn from their transcript (user can still
  rename). Toggle in Settings → Smart Insights.
- **Meeting analytics** — talk ratio, speaking pace (wpm), silence ratio, long-pause count, engagement
  score and a 10-bucket "word timeline" are stored with every transcript.
- **Insights tab** — a new cross-meeting dashboard: top topics across every encrypted recording,
  most-mentioned people, recent action items, decisions and open questions.
- **Markdown export** now includes the full insights block (snapshot, action items, decisions,
  open questions, people, dates, numbers, chapters, topics) above the transcript.

Everything runs on the PC using pattern matching and TF-IDF-style scoring in pure Python; no new
runtime dependencies, no external service, no change to the offline guard.

## 2.1.1 — 2026-12-07

### Fixed
- **"Already running" when it wasn't visible**: opening the exe again now brings the running app to the front
  (after the PIN) instead of only showing a message.
- If an older version, or a process stuck while exiting, is still running in the background, the app offers to
  close it and start (it checks that the process really is Meeting Recorder before ending it).
- **Quit really quits**: the tray icon disappears immediately, the process always ends, and every helper
  process (ffmpeg for recording / playback / transcription) is ended by Windows together with the app - also
  after a crash (Windows Job Object). A 60 s watchdog guarantees the exit never hangs.

## 2.1.0 — 2026-12-07

### Transcription fixes
- **Language lock**: *Auto* now only ever chooses Hindi or English. Whisper could previously mis-detect Hindi as
  Czech/Russian and produce gibberish. Urdu and other Indic guesses are treated as Hindi.
- **Better Hindi**: the bundled model is now `small` (was `base`).
- **Garbage filter** drops hallucinated / low-confidence segments.
- **Re-transcribe** any meeting (Library → *Re-transcribe…* → Hindi / English / Auto), even after the speech
  track was removed - audio is decoded from the encrypted video in RAM.

### Smart recording
- **One person alone is not a meeting**: auto-record now needs at least 2 people in view by default
  (applied once to existing installs too; manual recording always works).
- **Active-speaker framing** — the camera zooms in on whoever is talking (mouth movement while voice is heard),
  holds each speaker for at least 2.5 s, and returns to the group view after 3 s of silence.
  Choose *Active speaker* or *Group* in Settings → Auto Framing.
- **Minimum people in view** — e.g. only record when 2+ people are visible.
- **Minimum different voices** *(experimental)* — only start when 2+ distinct voices are heard.
- **Recording schedule** — auto-record only on chosen days/hours; a meeting running past the end time is not cut.
- **Pause auto-record** from the tray: 15 min / 1 h / until tomorrow 06:00 (needs PIN).

### Always on
- Starts silently in the tray at Windows login (on by default) and records in the background.
- Notifications: *Recording started*, *Meeting saved* (click → plays), *Summary ready* (click → opens it).
- Offline meeting summary (key points with timestamps + topics) for English, Hindi and Hinglish.

### Professional
- SAIL Bokaro Steel Plant branding: app icon, exe file properties (company, product, version, copyright),
  splash screen, About dialog with build number and commit.
- New sidebar layout, refreshed theme, two-column live status.
- Built-in user guide (F1).
- *Support report* — one-click zip of logs and system info for IT (never recordings, transcripts or keys).

### Build
- All GitHub actions on Node 24; vulnerable dependencies are upgraded automatically before testing.
- Tagged versions (`v2.1.0`) publish a GitHub Release with the exe, checksums and dependency list.

## 2.0.0 — 2026-12-07
- Encrypted vault (AES-256-GCM, DPAPI), PIN lock with lockout and auto-lock, recovery key.
- HMAC audit log, per-recording SHA-256 verification, secure delete, Windows Firewall rule.
- No plaintext on disk while recording; correct A/V sync; crash recovery; offline guard.
