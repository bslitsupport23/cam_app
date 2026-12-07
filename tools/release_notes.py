"""Write the CHANGELOG section of the tagged version to release_notes.md."""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tag = os.environ.get("GITHUB_REF_NAME", "").lstrip("v")
text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
m = re.search(rf"^## {re.escape(tag)}\b.*?$(.*?)(?=^## |\Z)", text, re.S | re.M)
body = (m.group(1).strip() if m else f"Meeting Recorder {tag}") + (
    "\n\n---\n**Download** `MeetingRecorder.exe` below. Verify it with "
    "`Get-FileHash .\\MeetingRecorder.exe -Algorithm SHA256` against `SHA256SUMS.txt`.\n"
    "Windows may show *Windows protected your PC* (unsigned exe): click **More info → Run anyway**.")
(ROOT / "release_notes.md").write_text(body, encoding="utf-8")
print(f"release notes for {tag}: {len(body)} chars")
sys.exit(0)
