"""Usage rules and privacy notice, shown before first use (DPDP Act 2023 notice,
office usage order).

Each user must accept the notice once. When the text changes (new office wording,
another retention period), its hash changes and the user is asked again.

The office can replace the default wording with its own approved text: set
`LANCHAT_NOTICE_FILE` (e.g. by GPO) to a UTF-8 text file. At most 64 KB is
read. `{retention}` and `{logdir}` in that file are filled in.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

MAX_BYTES = 64 * 1024

DEFAULT = """\
LAN CHAT: USAGE RULES AND PRIVACY NOTICE

1. What LAN Chat may be used for
   - Only UNCLASSIFIED, informal office coordination.
   - Do NOT share classified information (Restricted, Confidential, Secret,
     Top Secret) or personal data of citizens.
   - Official decisions and noting belong on file / e-Office, not in chat.
   - Follow your office's orders on the use of IT resources.

2. What personal data the app uses, and why
   - Your name (from your Windows sign-in), your mobile number, and your
     Windows login id: to show you to colleagues and to identify you.
   - Your PC's IP address on the office network: to connect to colleagues.
   - In meetings: your camera picture, voice and (if you share it) your
     screen, sent live to the people in the meeting. Meetings are not recorded.
   - Messages and files you send.

3. Where it is kept
   - Only on the office PCs involved. There is no server, no cloud and no
     internet connection. Nothing is sent to Active Directory.
   - Your chat history is encrypted on this PC (only your Windows account can
     open it).
   - Chat retention: {retention}
   - Received files are saved in your Downloads folder.

4. Security log
   - For IT security (CERT-In rules), the app keeps a local security log:
     logins, failed logins, key changes, files sent / received / blocked
     (name, size, checksum), meetings and connections.
   - Message text and file contents are NEVER logged.
   - Log folder: {logdir}. Kept for at least 180 days. IT may collect it.

5. Your responsibilities
   - Compare the key fingerprint (key button) with colleagues you work with.
   - Report any "key changed" warning or anything suspicious to IT at once.
   - Lock your PC (Win+L) when you leave it. Close private windows before
     sharing your screen.

To ask about, correct or delete your data, contact your office IT cell /
nodal officer.

----------------------------------------------------------------------
LAN Chat: उपयोग के नियम और गोपनीयता सूचना (सारांश)

- केवल अवर्गीकृत (unclassified), अनौपचारिक कार्यालयी समन्वय के लिए।
  वर्गीकृत जानकारी या नागरिकों का व्यक्तिगत डेटा साझा न करें। आधिकारिक
  निर्णय फ़ाइल / ई-ऑफिस पर ही हों।
- ऐप आपका नाम (Windows लॉगिन से), मोबाइल नंबर, Windows लॉगिन आईडी, PC का
  IP पता, संदेश, फ़ाइलें और मीटिंग में कैमरा / आवाज़ / स्क्रीन (लाइव, रिकॉर्डिंग
  नहीं) उपयोग करता है।
- सारा डेटा केवल कार्यालय के PCs पर रहता है: कोई सर्वर, क्लाउड या इंटरनेट नहीं।
  चैट इतिहास इस PC पर एन्क्रिप्टेड है। चैट रखने की अवधि: {retention}
- IT सुरक्षा (CERT-In) हेतु स्थानीय सुरक्षा लॉग कम से कम 180 दिन रखा जाता है।
  संदेश का पाठ और फ़ाइल की सामग्री कभी लॉग नहीं होती।
- "key changed" चेतावनी या कोई संदिग्ध बात तुरंत IT को बताएँ।
"""


def retention_text(days: int) -> str:
    if not days:
        return "kept until you delete it (no automatic deletion is set)."
    return f"messages older than {days} days are deleted automatically."


def _office_text() -> str | None:
    path = os.environ.get("LANCHAT_NOTICE_FILE", "").strip()
    if not path:
        return None
    try:
        with open(Path(path), "rb") as f:
            data = f.read(MAX_BYTES)
        text = data.decode("utf-8", errors="replace").strip()
        return text or None
    except OSError:
        return None


def notice_text(retention_days: int, logdir: str) -> str:
    template = _office_text() or DEFAULT
    # plain replace, not str.format: an office text with other braces must not break
    return (template.replace("{retention}", retention_text(retention_days))
                    .replace("{logdir}", str(logdir)))


def notice_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


ACCEPT_KEY = "setting:notice_accepted"


def accepted(store, text: str) -> bool:
    rec = store.get(ACCEPT_KEY) or {}
    return rec.get("hash") == notice_hash(text)


def mark_accepted(store, text: str, when_ms: int) -> None:
    store.put(ACCEPT_KEY, {"hash": notice_hash(text), "at": int(when_ms)})
