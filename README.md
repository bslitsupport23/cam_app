# Meeting Recorder 2.2 — secure, offline, intelligent

A single Windows `.exe` that records meetings from your webcam automatically. It starts when people are present and talking, keeps everyone in frame, cleans up the audio, and transcribes Hindi and English offline. It then mines action items, decisions, open questions, chapters and analytics from the transcript — again on the PC, with no AI service. Everything is encrypted and nothing ever leaves the PC.

Nothing needs to be installed on your PC. The exe is built on GitHub's servers.

## Get the exe

1. Push this folder to your GitHub repository (`PUSH.bat` does it).
2. Open **Actions** → *Build secure EXE* and wait for the green tick (about 15–25 min). The build runs the full test suite on Windows first.
3. Download the artifact. It contains `MeetingRecorder.exe`, `SHA256SUMS.txt` and `build-dependencies.txt`.
4. Optional check: `Get-FileHash .\MeetingRecorder.exe -Algorithm SHA256` should match `SHA256SUMS.txt`.

To publish a release instead, push a tag such as `v2.0.0`. The exe is then attached to a GitHub Release.

## First run

1. **Create vault** → choose a 6–12 digit PIN.
2. **Export the recovery key** and keep it offline (a USB stick in a drawer, or printed). Without it, a Windows reinstall or an administrator password reset makes your recordings unreadable.
3. **Security tab** → *Add firewall block rule* (one UAC prompt) for an OS-level network block.
4. If recordings from the old version are found, the app offers to encrypt them and securely delete the unencrypted originals.

## Daily use

* **Auto-record** starts after people are seen *and* talking for 8 s. It keeps 5 s of pre-roll and stops after 3 min of quiet. F9 starts or stops recording manually.
* **Library**: search across titles, transcripts, notes and tags, then play in the app. Recordings never open in an outside player. Also: export (with a warning, and it's logged), verify, rename, and secure delete.
* **Smart rules** (Settings → *Auto-recording rules*): minimum people in view (for example 2+), minimum different voices (experimental), a recording schedule (days and hours), and *Pause auto-record* from the tray (15 min / 1 h / until tomorrow).
* **Active-speaker framing**: zooms in on whoever is talking and goes back to the group view when the room is quiet. Choose *Group* instead to keep everyone in the picture.
* **Help & support**: press F1 for the built-in guide. *About* shows the version, build and vault fingerprint. *Support report* creates a zip for IT (logs and system information only).
* **Always running**: starts silently in the tray at every Windows login and records in the background. Closing the window only hides it.
* **Notifications**: "● Recording started", then "■ Meeting saved (duration · people)" (click it to watch), then "📝 Summary ready" once the offline transcript and summary are done (click it to see them). By default, notifications contain no meeting content, because Windows keeps notification history outside the vault. This can be changed in Settings.
* **Summary**: the key points with timestamps and the main topics appear above the transcript in the Library. They are generated on the PC; no AI service is used.
* **Smart insights**: every transcript is scanned on the PC for **action items** (English, Hinglish, Hindi), **decisions**, **open questions**, **people mentioned**, **dates / times**, **numbers**, and **smart chapters** (long silences + topic shifts). Untitled meetings get an auto-title. All of this appears above the transcript in Library, and in the markdown export.
* **Insights tab**: a cross-meeting dashboard — top topics across every encrypted recording, most-mentioned people, recent action items / decisions / open questions. Everything is computed locally from the vault.
* **Locking**: the app locks after 5 min idle, when you minimise it to the tray, or with Ctrl+L. Recording continues while it's locked. Quitting, opening, and starting or stopping from the tray all need the PIN.
* **Security tab**: live status of every protection, audit-log verification, verification of all recordings, change PIN, recovery key, lock settings.

## Where things are

| What | Where |
|---|---|
| Encrypted recordings | `Videos\MeetingRecorder Vault\<random id>\` (folder names reveal nothing) |
| Key, PIN state, audit log, encrypted library | `%LOCALAPPDATA%\MeetingRecorder\` (restricted to your account) |

See **SECURITY.md** for the full design, what is and is not protected, and what has been tested.

## Development

```
pip install -r requirements.txt
python tools/fetch_models.py        # one-time, needs internet
python -m unittest discover -s tests -t . -v
python main.py
```

## LAN Chat (separate app, in `lanchat/`)

`lanchat/` is a **separate** WhatsApp-style messenger for the office LAN. It is
not part of MeetingRecorder and is never bundled into `MeetingRecorder.exe`:
MeetingRecorder stays 100 % offline and its network guard is unchanged.

- Login: mobile number `898687XXXX` + 6-digit OTP from an authenticator app (same as MeetingRecorder)
- Peer-to-peer, no server: colleagues are found automatically on the local subnet
- Private LAN addresses only (10/8, 172.16/12, 192.168/16, 169.254/16); public IPs are refused
- End-to-end encrypted chat, groups and resumable file transfer; encrypted history on disk

Built by `.github/workflows/lanchat.yml` (artifact `LanChat-<n>` with `LanChat.exe`).
Details: [lanchat/README.md](lanchat/README.md). Plan for audio/video meetings:
[lanchat/docs/PHASE2_MEETINGS.md](lanchat/docs/PHASE2_MEETINGS.md).
