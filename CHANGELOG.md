# Changelog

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
