# LAN Chat: checklist before use in an Indian Government office

Date: 2026-12-12.

> **Read this first.**
> - This is an engineering checklist written by the developer. It is **not** legal advice and **not** an approval.
> - Guidelines get revised, so confirm the current version of each one with your department's **CISO**, the **IT / NIC cell** and the competent authority.
> - The final approval must come from them, in writing.

Status in the tables means:
- ✅ the app already does this
- ⚠️ partly done, or the office must do it
- ❌ gap: needs a decision or code change before roll-out

---

## 1. Which rules apply (in short)

| Guideline / law | What it asks for (relevant parts) |
|---|---|
| **IT Act 2000, Sec. 70B** and **CERT-In Directions of 28 Apr 2022** | Report cyber incidents to CERT-In within **6 hours**. Keep ICT system **logs for 180 days**, within India. Sync clocks to **NIC / NPL NTP** servers |
| **CERT-In Guidelines on Information Security Practices for Government Entities** (June 2023) | A CISO in every entity. Security audit by a **CERT-In empanelled auditor**. Allow-listed software only. Patching, logging, least privilege, incident response |
| **National Information Security Policy & Guidelines (NISPG)**, MHA | Classified information (Restricted / Confidential / Secret / Top Secret) only on **approved** systems |
| **Central Secretariat Manual of Office Procedure (CSMOP)** and MHA instructions on messaging apps | No official or classified information on unauthorised messaging or VC apps. Official records must go through the proper file system (e-Office) |
| **Public Records Act 1993** and the **RTI Act 2005** | Official communication can be a public record. It must be kept and retrievable as the records-retention schedule requires |
| **MeitY Policy on Use of IT Resources** and the **GoI Email Policy** (2014) | Use of government IT only for official work, with authorised software |
| **Digital Personal Data Protection Act 2023** and **DPDP Rules 2025** | Notice and purpose for personal data (names, mobile numbers, login ids, faces and voices in meetings). Reasonable security safeguards. Breach intimation. Retention limits. Many duties phase in after the Rules were notified (Nov 2025), so confirm the dates in force |
| **CERT-In Technical Guidelines on SBOM** (2024) | A Software Bill of Materials for software used in government |
| **Policy on Adoption of Open Source Software for GoI** (2015) | Open source is preferred, and its licences must be honoured |
| **GIGW 3.0** / **IS 17802** (accessibility) | Accessibility of government apps. GIGW is mainly for web and mobile, so ask whether your department applies it to desktop tools |

**Note on NIC services.** For official messaging and VC, the government has its own platforms, **Sandes** (GIMS) and **NIC VC**. The department may ask why LAN Chat is needed instead. The usual answer is that LAN Chat works with **no internet at all, inside one office LAN**. Get that justification approved.

---

## 2. Decision needed first: what may be shared on it

| # | Item | Status |
|---|---|---|
| 2.1 | Get a written order from the competent authority on what LAN Chat may carry. Suggested scope: **unclassified, informal coordination only**. Never classified information, and never decisions that belong on file or in e-Office | ❌ office decision |
| 2.2 | Show this rule to users on first launch, so they accept it | ✅ v1.2: the rules and privacy notice must be accepted once (asked again when the text changes); also under **Rules & privacy**. The office can supply its own approved text (`LANCHAT_NOTICE_FILE`) |
| 2.3 | Decide whether chat counts as a public record. If yes, it needs export and archival, which the app does not have. See §5 | ❌ office decision |

---

## 3. Security audit and approval

| # | Item | Status |
|---|---|---|
| 3.1 | Developer self-review, including two adversarial reviews (`SECURITY_REVIEW.md`) | ✅ done, but this does **not** replace an independent audit |
| 3.2 | **Independent security audit by a CERT-In empanelled auditor:** source review, VAPT on the LAN, and a test of the exe on the office Windows build | ❌ must be done |
| 3.3 | Human code review using `REVIEW_GUIDE.md` | ❌ must be done |
| 3.4 | Manual hardware test (`REVIEW_GUIDE.md` §8) on 2–3 office PCs | ❌ must be done |
| 3.5 | Written approval from the CISO / IT cell to put `LanChat.exe` on the **software allow-list** (AppLocker / WDAC) | ❌ office step |
| 3.6 | **Code-sign** the exe with the department's certificate, and allow-list it by signer or hash. Today the exe is unsigned | ❌ needs a certificate |
| 3.7 | Disclose to the auditor that the code was written with an AI coding assistant | ⚠️ honesty item: state it in the audit request |

---

## 4. Logs, incident reporting and time (CERT-In Directions 2022)

| # | Item | Status |
|---|---|---|
| 4.1 | **No central server**, so no message content leaves the office LAN or goes outside India | ✅ |
| 4.2 | Security event logs: failed logins, lockouts, key changes, blocked files, refused connections | ✅ v1.2: local security log (`core/audit.py`), JSON lines with a hash chain, kept ≥ 180 days; `LANCHAT_LOG_DIR` lets IT choose the folder. ⚠️ IT still has to **collect** the files (e.g. a scheduled copy to a server); the app has no central upload by design |
| 4.3 | Clock sync: the OTP login needs a correct clock (±30 s). Point Windows Time to NIC / NPL NTP servers by GPO | ⚠️ office step |
| 4.4 | Incident procedure: who reports to CERT-In within 6 h if a PC or the app is compromised, a key is stolen or an impersonation is seen. Users should report fingerprint warnings (🔑) to IT | ❌ write it into the SOP |
| 4.5 | Network logs: firewall logs for TCP 47800 / UDP 47801 at the PC or switch | ⚠️ office step |

---

## 5. Records, retention and DPDP

| # | Item | Status |
|---|---|---|
| 5.1 | Personal data used: name (from the Windows sign-in), mobile number, Windows login id, IP address, and in meetings faces, voices and screens. Nothing goes outside the LAN | ✅ minimal, local |
| 5.2 | **Privacy notice** to users: what is collected, why, where it is stored and for how long | ✅ v1.2: built-in English + Hindi notice (see 2.2). ⚠️ Have the department legal/nodal officer approve the wording, or supply your own |
| 5.3 | Retention: an automatic expiry for chat history | ✅ v1.2: `--retention-days N` / `LANCHAT_RETENTION_DAYS` (0 = keep). ❌ The office decides *N* (check it against the records rules in 2.3 first) |
| 5.4 | Records / RTI: if chats must be retained, an **export** to a readable, signed archive is needed. Not in the app yet | ❌ gap if required |
| 5.5 | Meetings are **not recorded** by the app. If someone wants to record, take consent first; office rules apply | ✅ no recording |
| 5.6 | Encryption at rest (AES-256-GCM) with the key protected by Windows DPAPI | ✅ |
| 5.7 | Breach handling: if a PC is lost, the data is encrypted to that Windows account. Still report the loss as the DPDP and CERT-In process requires | ⚠️ SOP |
| 5.8 | Leaving staff: delete `%APPDATA%\LanChat` when the account is removed. Others see the old number as "offline" | ⚠️ SOP |

---

## 6. Cryptography

| # | Item | Status |
|---|---|---|
| 6.1 | Algorithms: X25519, Ed25519, ChaCha20-Poly1305, AES-256-GCM, HKDF-SHA256 and scrypt. All are from the standard OpenSSL-based `cryptography` library; nothing is home-made | ✅ |
| 6.2 | If the department needs **FIPS-approved** or specific government-approved algorithms: ChaCha20-Poly1305 is not FIPS-approved, while AES-GCM, Ed25519 and X25519 are now in NIST standards. Ask the CISO whether this matters for unclassified use | ⚠️ ask |
| 6.3 | Not approved for **classified** traffic. That needs crypto approved by the competent government agency | ❌ by design: do not use for classified information (see 2.1) |
| 6.4 | Identity is trust-on-first-use. For government use, an **IT-signed staff list** (number → key) is strongly recommended (`SECURITY_REVIEW.md` #8) | ❌ recommended follow-up |

---

## 7. Endpoint and network setup (by IT)

| # | Item | Status |
|---|---|---|
| 7.1 | Set `LANCHAT_SUBNETS` by GPO to the office subnets only | ⚠️ office step |
| 7.2 | Windows Firewall: allow `LanChat.exe` on TCP 47800 and UDP 47801 only, for the Domain profile and the local subnet. Block it on the Public profile | ⚠️ office step |
| 7.3 | Antivirus / EDR: scan the exe and allow-list it by signature, not by "disable AV" | ⚠️ office step |
| 7.4 | Camera and microphone privacy settings: allow desktop apps | ⚠️ office step |
| 7.5 | GPO: block Office macros from the Internet zone. LAN Chat marks every received file as Zone 3 | ⚠️ office step |
| 7.6 | Screen lock by GPO. LAN Chat also auto-locks after 10 minutes idle | ✅ / ⚠️ |
| 7.7 | The app does **not** talk to Active Directory, the internet or any cloud. It only reads the local Windows sign-in name | ✅ |
| 7.8 | Updates: no auto-update (by design, nothing goes to the internet). IT must push new versions and track patches for Python, Qt and OpenSSL | ⚠️ needs an owner (see 8.3) |

---

## 8. Software supply chain and licences

| # | Item | Status |
|---|---|---|
| 8.1 | `pip-audit` fails the build on known CVEs; exact versions go in `build-dependencies.txt`; `SHA256SUMS.txt` is produced | ✅ |
| 8.2 | **SBOM** in a standard format (CycloneDX or SPDX), as the CERT-In SBOM guidelines ask | ✅ v1.2: CI writes `LanChat-sbom.cdx.json` (CycloneDX, runtime packages only) |
| 8.3 | **Owner and support:** name who maintains the app, fixes bugs and ships security updates | ❌ office decision |
| 8.4 | Licences: PySide6 / Qt are **LGPL-3.0**; `cryptography` is Apache-2.0 / BSD; `qrcode` is BSD; Python is PSF. LGPL needs a notice and the ability to replace the Qt libraries | ✅ v1.2: `THIRD_PARTY_LICENSES.txt` (full texts) next to the exe and under the **Licences** menu, with the LGPL relinking statement. ⚠️ The office must be able to hand out the LAN Chat source on request |
| 8.5 | Pin dependency hashes and GitHub Actions SHAs (`SECURITY_REVIEW.md`, recommendations) | ❌ recommended |
| 8.6 | Source code is hosted on GitHub. Check that the department allows code for an internal tool to sit in that repo. It holds no secrets or personal data | ⚠️ ask |

---

## 9. Known limitations to disclose to the approver

These come from `SECURITY_REVIEW.md` R1–R6:
- The meeting host relays all media and can see and hear it.
- Screen share sends the whole screen.
- There is no echo cancellation.
- Legacy Office files may contain macros.
- The login id is self-reported.
- Nothing has been tested on real hardware yet.

---

## 10. Short roll-out plan

1. Get a written scope order: unclassified only (§2).
2. Human code review, then the manual test on 2–3 PCs.
3. Code gaps closed in v1.2: security log (4.2), notice and usage rule (2.2, 5.2), retention (5.3), SBOM and licence notice (8.2, 8.4). Still open: export, only if records rules need it (5.4); an IT-signed staff key list (6.4). Set the office values: `LANCHAT_SUBNETS`, `LANCHAT_RETENTION_DAYS`, `LANCHAT_LOG_DIR`, `LANCHAT_NOTICE_FILE`.
4. CERT-In empanelled audit, then fix its findings.
5. Code-sign; the CISO adds the exe to the allow-list; IT applies the GPOs (§7).
6. A pilot with one section for 2–4 weeks, then a wider roll-out.
7. Write the SOP: incident reporting, leaving staff, lost PC, updates.

---

## Hinglish summary

- Sabse pehle likhit order chahiye ki LAN Chat pe **sirf unclassified, informal kaam** hoga. Classified information aur file ke decisions isme nahi.
- Roll-out se pehle ye zaroori hain:
  - **CERT-In empanelled auditor** se security audit
  - CISO ki approval
  - exe pe code-signing
  - allow-list
- v1.2 mein ye ban gaye hain: security log file (CERT-In, 180+ din, hash chain), rules + privacy notice (English + Hindi, accept karna zaroori), retention/auto-delete (`LANCHAT_RETENTION_DAYS`), SBOM (CycloneDX) aur licence notice. Chat export abhi nahi hai (sirf records rules maange to banega). Log files ko collect karna IT ka kaam hai.
- Achhi baat ye hai ki data LAN se bahar nahi jaata, koi cloud nahi, AD se koi baat nahi, aur encryption pehle se hai.
- Ye sirf engineering checklist hai. Final faisla department ke CISO / NIC cell ka hai.
