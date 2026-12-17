"""Security centre: live status of every protection + security actions."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import paths
from ..security import acl, firewall, guard, mfa, tamper
from ..security.vault import Vault, VaultError
from .lock_dialog import PinSetupDialog, RecoveryExportDialog

GOOD, WARN, BAD = "#2ecc71", "#f39c12", "#e74c3c"


class _Sig(QObject):
    status = Signal(dict)
    verify_progress = Signal(int, int)
    verify_done = Signal(list)
    msg = Signal(str, str)


class SecurityTab(QWidget):
    def __init__(self, app_state, main_window):
        super().__init__()
        self.app, self.win = app_state, main_window
        self.sig = _Sig()
        self.sig.status.connect(self._apply_status)
        self.sig.verify_progress.connect(self._verify_progress)
        self.sig.verify_done.connect(self._verify_done)
        self.sig.msg.connect(lambda t, m: QMessageBox.information(self, t, m))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)

        # ---------------- status
        box = QGroupBox("Protection status")
        self.grid = QGridLayout(box)
        self.rows: dict[str, tuple[QLabel, QLabel]] = {}
        for i, (key, title) in enumerate([
            ("enc", "Encryption at rest"), ("key", "Key protection"), ("tpm", "TPM sealing"),
            ("mfa", "Two-factor unlock"), ("guard", "Offline guard"),
            ("fw", "Windows Firewall block"), ("acl_data", "App data folder"),
            ("acl_vault", "Recordings vault folder"), ("ffmpeg", "ffmpeg integrity"),
            ("recovery", "Recovery key"), ("audit", "Audit log"),
            ("manifest", "Tamper-evident ledger"), ("capture", "Screen-capture block"),
            ("tamper", "Process hardening"),
        ]):
            dot, text = QLabel("●"), QLabel("checking…")
            text.setWordWrap(True)
            self.grid.addWidget(dot, i, 0, Qt.AlignmentFlag.AlignTop)
            self.grid.addWidget(QLabel(f"<b>{title}</b>"), i, 1, Qt.AlignmentFlag.AlignTop)
            self.grid.addWidget(text, i, 2)
            self.rows[key] = (dot, text)
        self.grid.setColumnStretch(2, 1)
        lay.addWidget(box)

        self.warn_box = QLabel("")
        self.warn_box.setWordWrap(True)
        self.warn_box.setStyleSheet(f"background:{BAD};color:white;padding:8px;border-radius:5px;")
        self.warn_box.hide()
        self.btn_ack = QPushButton("Acknowledge warnings")
        self.btn_ack.hide()
        self.btn_ack.clicked.connect(self._ack)
        lay.addWidget(self.warn_box)
        lay.addWidget(self.btn_ack)

        # ---------------- actions
        act = QGroupBox("Actions")
        al = QGridLayout(act)
        self.btn_fw = QPushButton("Add firewall block rule…")
        self.btn_fw.clicked.connect(self._toggle_fw)
        b_pin = QPushButton("Change PIN…")
        b_pin.clicked.connect(self._change_pin)
        b_rec = QPushButton("Export recovery key…")
        b_rec.clicked.connect(lambda: RecoveryExportDialog(self.app.vault, self.app.audit, self).exec()
                              and self.refresh())
        b_lock = QPushButton("Lock now  (Ctrl+L)")
        b_lock.clicked.connect(lambda: self.win.lock("manual"))
        b_audit = QPushButton("Verify audit log")
        b_audit.clicked.connect(self._verify_audit)
        self.btn_verify = QPushButton("Verify all recordings")
        self.btn_verify.clicked.connect(self._verify_all)
        b_view = QPushButton("View audit log…")
        b_view.clicked.connect(self._view_audit)
        b_update = QPushButton("Check for updates…")
        b_update.setToolTip("Open the release page in your browser. The app itself never contacts the internet.")
        b_update.clicked.connect(self._show_updates)
        self.btn_tpm = QPushButton("Enable TPM sealing…")
        self.btn_tpm.setToolTip("Bind the vault key to this PC's TPM chip. "
                                "Moving the recordings to another PC becomes impossible without the recovery key.")
        self.btn_tpm.clicked.connect(self._toggle_tpm)
        self.btn_mfa = QPushButton("Enable 2FA (authenticator app)…")
        self.btn_mfa.setToolTip("Require a code from Google/Microsoft Authenticator (etc.) in addition to the PIN.")
        self.btn_mfa.clicked.connect(self._toggle_mfa)
        self.btn_manifest = QPushButton("Verify tamper-evident ledger")
        self.btn_manifest.clicked.connect(self._verify_manifest)
        self.btn_manifest_reset = QPushButton("Reset ledger anchor…")
        self.btn_manifest_reset.setToolTip(
            "ONLY if manifest.mrv was legitimately lost. Clears the vault's "
            "anchor and starts a fresh tamper-evident chain from #1. Previous "
            "records can no longer be verified against it.")
        self.btn_manifest_reset.clicked.connect(self._reset_manifest_anchor)
        b_ref = QPushButton("Refresh status")
        b_ref.clicked.connect(self.refresh)
        for i, b in enumerate((b_lock, b_pin, b_rec, self.btn_fw,
                               self.btn_tpm, self.btn_mfa,
                               b_audit, self.btn_verify, self.btn_manifest,
                               self.btn_manifest_reset,
                               b_view, b_update, b_ref)):
            al.addWidget(b, i // 2, i % 2)
        self.progress = QProgressBar()
        self.progress.hide()
        self.verify_result = QLabel("")
        self.verify_result.setWordWrap(True)
        # Buttons occupy rows 0..6 (13 buttons, 2 per row); progress + result go below.
        al.addWidget(self.progress, 7, 0, 1, 2)
        al.addWidget(self.verify_result, 8, 0, 1, 2)
        lay.addWidget(act)

        # ---------------- lock settings
        ls = QGroupBox("Lock settings")
        fl = QFormLayout(ls)
        self.sp_lock = QSpinBox()
        self.sp_lock.setRange(0, 240)
        self.sp_lock.setSuffix(" min idle  (0 = never)")
        self.sp_lock.setValue(int(self.app.s["auto_lock_minutes"]))
        self.chk_hide = QCheckBox("Lock when the window is closed / minimised to the tray")
        self.chk_hide.setChecked(bool(self.app.s["lock_on_hide"]))
        self.chk_cap = QCheckBox("Hide the app window from screenshots and screen recorders")
        self.chk_cap.setChecked(bool(self.app.s["block_screen_capture"]))
        b_save = QPushButton("Save lock settings")
        b_save.clicked.connect(self._save_lock)
        fl.addRow("Auto-lock after:", self.sp_lock)
        fl.addRow(self.chk_hide)
        fl.addRow(self.chk_cap)
        fl.addRow(b_save)
        lay.addWidget(ls)

        note = QLabel(
            "<small><b>What this protects against:</b> someone copying the recordings folder, a stolen "
            "or decommissioned disk, other Windows users on this PC, backup/sync tools picking up "
            "recordings, silent edits to recordings or the log, and any network transfer by the app."
            "<br><b>What it cannot protect against:</b> malware or a person already running as your "
            "unlocked Windows account, or someone who knows your Windows password and PIN. Keep "
            "Windows updated and lock your PC (Win+L) when away.</small>")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch()
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.addWidget(scroll)
        self._fw_active = False

    # ---------------------------------------------------------------- status
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def refresh(self):
        threading.Thread(target=self._gather, daemon=True, name="SecStatus").start()

    def _gather(self):
        a = self.app
        st = {}
        st["fw"] = firewall.is_active() if paths.IS_WINDOWS else None
        st["acl_data"] = acl.is_restricted(paths.DATA_DIR)
        st["acl_vault"] = acl.is_restricted(a.store.root)
        st["ffmpeg"] = a.ff.verify_unchanged()
        st["tpm_available"] = Vault.tpm_available()
        st["tpm_sealed"] = a.vault.is_tpm_sealed()
        st["tpm_sealed_strict"] = a.vault.is_tpm_sealed_strict()
        st["mfa_enrolled"] = mfa.is_enrolled(a.vault)
        self.sig.status.emit(st)

    def _set(self, key, color, text):
        dot, lbl = self.rows[key]
        dot.setStyleSheet(f"color:{color};font-size:14pt;")
        lbl.setText(text)

    def _apply_status(self, st: dict):
        a = self.app
        self._set("enc", GOOD, "AES-256-GCM. Recordings, speech track, thumbnails, transcripts and the "
                                "library are encrypted; each file is bound to its meeting.")
        self._set("key", GOOD, f"{a.vault.protector.name}. Fingerprint {a.vault.fingerprint}")
        g = guard.stats
        if guard.is_installed():
            extra = f" Last: {g['last']}" if g["last"] else ""
            self._set("guard", GOOD, f"Active. Blocked {g['network_blocked']} network and "
                                     f"{g['process_blocked']} process attempts this session.{extra}")
        else:
            self._set("guard", BAD, "NOT active")
        if st["fw"] is None:
            self._set("fw", WARN, "Only available on Windows.")
        elif not paths.FROZEN:
            self._set("fw", WARN, "Available in the built .exe (not when running from source).")
        elif st["fw"]:
            self._set("fw", GOOD, "Inbound and outbound traffic is blocked for the app and ffmpeg.")
        else:
            self._set("fw", WARN, "Not set. Recommended: adds an OS-level block on top of the in-app guard.")
        self._fw_active = bool(st["fw"])
        self.btn_fw.setText("Remove firewall block rule…" if self._fw_active else "Add firewall block rule…")
        self.btn_fw.setEnabled(paths.IS_WINDOWS and paths.FROZEN)
        self._set("acl_data", GOOD if st["acl_data"] else WARN,
                  "Only your Windows account (and SYSTEM) can open it." if st["acl_data"]
                  else "Other accounts may be able to read it.")
        self._set("acl_vault", GOOD if st["acl_vault"] else WARN,
                  f"{a.store.root} - restricted to you." if st["acl_vault"]
                  else f"{a.store.root} - not restricted (files are still encrypted).")
        self._set("ffmpeg", GOOD if st["ffmpeg"] else BAD,
                  f"Verified (SHA-256 {(a.ff.sha256 or '')[:16]}…)" if st["ffmpeg"]
                  else "ffmpeg binary changed on disk - restart the app.")
        if a.vault.get("recovery_exported"):
            self._set("recovery", GOOD, "Exported. Keep it offline.")
        else:
            self._set("recovery", WARN, "Not exported yet - without it, a Windows reinstall or password "
                                        "reset makes recordings unrecoverable.")
        self._set("capture", GOOD if a.s["block_screen_capture"] else WARN,
                  "On (Windows 10 2004+)" if a.s["block_screen_capture"] else "Off")
        if not self.rows["audit"][1].text().startswith(("All", "Chain", "Line", "Log", "Last")):
            self._set("audit", GOOD, "Hash-chained (HMAC-SHA256). Press 'Verify audit log' to check.")

        # ---- TPM sealing -----------------------------------------
        if st["tpm_sealed_strict"]:
            # Genuinely MRK4-sealed: binding is the plaintext of an OAEP
            # ciphertext only this TPM can decrypt.
            self._set("tpm", GOOD, "Vault key is sealed to this PC's TPM — recordings cannot be opened on another machine.")
            self.btn_tpm.setText("Disable TPM sealing…")
        elif st["tpm_sealed"]:
            # MRK2/MRK3 — legacy wrap that is derivable off-box (public
            # TPM-RSA blob or compile-time constants).  The vault is NOT
            # actually bound to this TPM.  Show a YELLOW banner telling
            # the user to re-enable sealing so the migration to MRK4
            # completes.
            self._set("tpm", WARN,
                      "Vault uses a LEGACY TPM wrap that can be reproduced off-box. "
                      "Click 'Re-enable TPM sealing…' to upgrade to the current "
                      "TPM-decrypt binding (MRK4). Recordings stay encrypted either way.")
            self.btn_tpm.setText("Re-enable TPM sealing…")
        elif st["tpm_available"]:
            self._set("tpm", WARN, "TPM detected but not in use. Recommended to bind the vault key to this PC.")
            self.btn_tpm.setText("Enable TPM sealing…")
        else:
            self._set("tpm", WARN, "No TPM available on this PC (or firmware TPM disabled).")
            self.btn_tpm.setText("Enable TPM sealing…")
            self.btn_tpm.setEnabled(False)

        # ---- Two-factor unlock ------------------------------------
        if st["mfa_enrolled"]:
            self._set("mfa", GOOD, "An authenticator app is paired. A 6-digit code is required after the PIN.")
            self.btn_mfa.setText("Disable 2FA…")
        else:
            self._set("mfa", WARN, "Not paired. Add any TOTP authenticator app for an extra factor.")
            self.btn_mfa.setText("Enable 2FA (authenticator app)…")

        # ---- Tamper-evident manifest ------------------------------
        if not self.rows["manifest"][1].text().startswith(("All ", "Chain", "Record", "Manifest")):
            self._set("manifest", GOOD, "Every meeting is linked into an HMAC-chained ledger. Press 'Verify tamper-evident ledger'.")

        # ---- Process hardening ------------------------------------
        # The report lives on the main-entry module. In a frozen build that
        # module is registered under '__main__' rather than 'main'; probe both.
        t_report = None
        for mod_name in ("main", "__main__"):
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, "_TAMPER_REPORT"):
                t_report = getattr(mod, "_TAMPER_REPORT")
                break
        if t_report is None:
            self._set("tamper", WARN, "Process hardening report is not available (running from source).")
        elif t_report.warnings:
            self._set("tamper", BAD, "⚠ " + " · ".join(t_report.warnings))
        else:
            n = len(t_report.hardenings_applied)
            self._set("tamper", GOOD, f"{n} hardenings active (DLL search, mitigations, WER opt-out).")
        warns = list(a.vault.get("warnings", []) or [])
        if a.audit.startup_warning:
            warns.append(a.audit.startup_warning)
        if warns:
            self.warn_box.setText("⚠  " + "\n⚠  ".join(dict.fromkeys(warns)))
            self.warn_box.show()
            self.btn_ack.show()
        else:
            self.warn_box.hide()
            self.btn_ack.hide()

    def _ack(self):
        self.app.vault.set("warnings", [])
        self.app.audit.startup_warning = None
        self.app.audit.append("warnings_acknowledged")
        self.refresh()

    # ---------------------------------------------------------------- actions
    def _change_pin(self):
        dlg = PinSetupDialog(self, vault=self.app.vault, title="Change PIN")
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.pin:
            self.app.vault.set_pin(dlg.pin)
            self.app.audit.append("pin_changed")
            QMessageBox.information(self, "PIN", "PIN changed.")

    def _toggle_fw(self):
        progs = [Path(sys.executable)]
        if self.app.ff.path:
            progs.append(Path(self.app.ff.path))
        if self._fw_active:
            ok, msg = firewall.remove_rules()
            self.app.audit.append("firewall_rules_removed", ok=ok)
        else:
            ok, msg = firewall.add_rules(progs)
            self.app.audit.append("firewall_rules_added", ok=ok)
        QMessageBox.information(self, "Windows Firewall", msg)
        self.refresh()

    def _verify_audit(self):
        r = self.app.audit.verify()
        self.app.audit.append("audit_verified", ok=r.ok, entries=r.entries)
        self._set("audit", GOOD if r.ok else BAD, r.message)

    def _verify_all(self):
        meetings = self.app.lib.all()
        if not meetings:
            self.verify_result.setText("No recordings to verify.")
            return
        self.btn_verify.setEnabled(False)
        self.progress.setRange(0, len(meetings))
        self.progress.setValue(0)
        self.progress.show()

        def work():
            bad = []
            for i, m in enumerate(meetings, 1):
                ok, why = self.app.store.verify(m.id, m.video_sha256, m.root)
                if not ok:
                    bad.append(f"{m.stamp}: {why}")
                self.sig.verify_progress.emit(i, len(meetings))
            self.app.audit.append("recordings_verified", total=len(meetings), failed=len(bad))
            self.sig.verify_done.emit(bad)

        threading.Thread(target=work, daemon=True, name="VerifyAll").start()

    def _verify_progress(self, i, n):
        self.progress.setValue(i)

    def _verify_done(self, bad: list):
        self.progress.hide()
        self.btn_verify.setEnabled(True)
        n = self.progress.maximum()
        if bad:
            self.verify_result.setStyleSheet(f"color:{BAD};")
            self.verify_result.setText(f"{len(bad)} of {n} recordings FAILED verification:\n" + "\n".join(bad[:20]))
        else:
            self.verify_result.setStyleSheet(f"color:{GOOD};")
            self.verify_result.setText(f"All {n} recordings verified - unmodified and readable.")

    def _view_audit(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Audit log (latest 300 entries)")
        dlg.resize(820, 520)
        v = QVBoxLayout(dlg)
        t = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["#", "Time", "Event", "Details"])
        t.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rows = list(reversed(self.app.audit.tail(300)))
        t.setRowCount(len(rows))
        for r, rec in enumerate(rows):
            ts = rec.get("ts") or 0
            vals = [str(rec.get("seq", "")), time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
                    rec.get("ev", ""), ", ".join(f"{k}={v}" for k, v in (rec.get("d") or {}).items())]
            for c, val in enumerate(vals):
                t.setItem(r, c, QTableWidgetItem(val))
        t.resizeColumnsToContents()
        v.addWidget(t)
        dlg.exec()

    def _show_updates(self):
        from .update_dialog import UpdateDialog
        self.app.audit.append("update_dialog_opened")
        UpdateDialog(self.app, self).exec()

    def _save_lock(self):
        changed = self.app.s.update({"auto_lock_minutes": self.sp_lock.value(),
                                     "lock_on_hide": self.chk_hide.isChecked(),
                                     "block_screen_capture": self.chk_cap.isChecked()})
        if changed:
            self.app.audit.append("settings_changed", keys=",".join(changed))
        self.win.apply_capture_block()
        self.refresh()
        QMessageBox.information(self, "Lock settings", "Saved.")

    # ---------------------------------------------------------------- TPM
    def _toggle_tpm(self):
        v = self.app.vault
        try:
            if v.is_tpm_sealed():
                if QMessageBox.question(
                        self, "Disable TPM sealing",
                        "Removing TPM sealing lets this vault be opened by anyone who also has the "
                        "Windows user's DPAPI key (e.g. after copying the profile to another PC).\n\n"
                        "Only disable this if you really need to move recordings to another machine.\n\n"
                        "Continue?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
                v.disable_tpm()
                self.app.audit.append("tpm_disabled")
                QMessageBox.information(self, "TPM sealing", "TPM sealing removed.")
            else:
                if QMessageBox.question(
                        self, "Enable TPM sealing",
                        "The vault key will be sealed to this PC's TPM.  The recordings will "
                        "become unreadable on any other PC (recovery key still works).\n\n"
                        "Make sure you have exported your recovery key first.  Continue?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
                v.enable_tpm()
                self.app.audit.append("tpm_enabled")
                QMessageBox.information(self, "TPM sealing",
                                        "Vault key sealed to this PC's TPM.")
        except VaultError as e:
            QMessageBox.warning(self, "TPM sealing", str(e))
        self.refresh()

    # ---------------------------------------------------------------- 2FA
    def _toggle_mfa(self):
        v = self.app.vault
        if mfa.is_enrolled(v):
            # Use the capture-excluded, password-echo dialog — the 6-digit
            # code is the second factor, so any screen recorder / OBS /
            # Teams share / PrintWindow that captures it in cleartext can
            # be replayed by an attacker within the ±1 step (~90 s) window
            # to disarm MFA.  Pass-3 hardened the unlock-time TOTP prompt;
            # this parallel disable-2FA prompt was missed.
            from PySide6.QtWidgets import QLineEdit as _QLineEdit
            from .lock_dialog import _HardenedTextInput
            code, ok = _HardenedTextInput.ask(
                self, "Disable 2FA",
                "Enter the current 6-digit code to confirm:",
                echo_mode=_QLineEdit.EchoMode.Password)
            if not ok:
                return
            if mfa.disarm(v, code):
                self.app.audit.append("mfa_disabled")
                QMessageBox.information(self, "2FA", "Two-factor unlock disabled.")
            else:
                QMessageBox.warning(self, "2FA", "That code is wrong.")
        else:
            secret, uri = mfa.enrol(v, account=self.app.vault.fingerprint,
                                    issuer="Meeting Recorder")
            dlg = _MfaEnrolDialog(self, secret, uri)
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.code:
                if mfa.confirm(v, secret, dlg.code):
                    self.app.audit.append("mfa_enrolled")
                    QMessageBox.information(self, "2FA",
                                            "Two-factor unlock is now active.  From the next "
                                            "unlock, your authenticator app will be required.")
                else:
                    QMessageBox.warning(self, "2FA",
                                        "That code did not match — nothing was saved.")
        self.refresh()

    # ---------------------------------------------------------------- manifest
    def _verify_manifest(self):
        r = self.app.manifest.verify(self.app.store)
        self.app.audit.append("manifest_verified", ok=r.ok, entries=r.entries)
        self._set("manifest", GOOD if r.ok else BAD, r.message)

    def _reset_manifest_anchor(self):
        """Clear the manifest anchor so append() can rebase after the file
        was legitimately lost (antivirus quarantine, disk corruption, user
        wipe).  The confirmation flow forces the operator to type the exact
        destructive phrase before anything is cleared."""
        anchor = self.app.vault.get("manifest_anchor") or {}
        seq = int(anchor.get("seq", 0)) if anchor else 0
        if seq == 0:
            QMessageBox.information(
                self, "Reset ledger anchor",
                "There is no anchor to clear — the tamper-evident ledger is empty.")
            return
        warn = QMessageBox.warning(
            self, "Reset ledger anchor",
            f"This DESTROYS the tamper-evident link to the previous {seq} meeting "
            "record(s). Use this only if you are certain the manifest file was "
            "legitimately lost (antivirus quarantine, disk fault, deleted by "
            "mistake).\n\nAfter resetting, future meetings start a fresh chain "
            "from #1; prior records can no longer be verified.\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if warn != QMessageBox.StandardButton.Yes:
            return
        # Route through _HardenedTextInput — the phrase itself is public,
        # but every sensitive prompt on the Security tab goes through the
        # capture-excluded dialog, so future reuse of this code path stays
        # safe.
        from PySide6.QtWidgets import QLineEdit as _QLineEdit
        from .lock_dialog import _HardenedTextInput
        phrase, ok = _HardenedTextInput.ask(
            self, "Type to confirm",
            "Type  I ACCEPT MANIFEST RESET  to proceed:",
            echo_mode=_QLineEdit.EchoMode.Normal)
        if not ok or phrase.strip() != "I ACCEPT MANIFEST RESET":
            return
        # Audit BEFORE the destructive action so (a) an audit.append failure
        # or process crash between the two lines does not destroy the anchor
        # without a forensic record, and (b) an adversarial insider cannot
        # pre-fill the audit disk to decouple accountability from the
        # destruction.
        try:
            self.app.audit.append("manifest_anchor_reset_requested",
                                  previous_seq=seq,
                                  previous_mac=str(anchor.get("mac", ""))[:16])
        except Exception as e:
            QMessageBox.critical(self, "Reset ledger anchor",
                                  f"Could not record audit event; refusing "
                                  f"to clear anchor without evidence trail: {e}")
            return
        try:
            self.app.manifest.reset_anchor("I ACCEPT MANIFEST RESET")
        except Exception as e:
            # Reset itself failed — audit that too, matching the pre-reset
            # request event.
            try:
                self.app.audit.append("manifest_anchor_reset_failed",
                                      previous_seq=seq, error=str(e)[:160])
            except Exception:
                pass
            QMessageBox.critical(self, "Reset ledger anchor",
                                  f"Could not reset: {e}")
            return
        try:
            self.app.audit.append("manifest_anchor_reset_completed",
                                  previous_seq=seq,
                                  previous_mac=str(anchor.get("mac", ""))[:16])
        except Exception:
            # Completion audit failed, but the pre-reset request event
            # already records the destruction's intent + state.
            __import__("logging").getLogger(__name__).exception(
                "manifest_anchor_reset_completed audit append failed")
        QMessageBox.information(
            self, "Reset ledger anchor",
            "Cleared.  Future meetings will start a new tamper-evident chain.")
        self.refresh()


def QInputDialog_getText_safe(parent, title: str, label: str) -> tuple[str, bool]:
    """Thin wrapper so the imports stay tidy and tests can monkey-patch easily."""
    from PySide6.QtWidgets import QInputDialog, QLineEdit
    text, ok = QInputDialog.getText(parent, title, label, QLineEdit.EchoMode.Normal)
    return text, ok


class _MfaEnrolDialog(QDialog):
    """Show the TOTP secret (text + QR-friendly URI) and read back the first code.

    The shared secret is the second factor.  Any screen-recorder, OBS/Teams
    screen-share, Clipboard History thumbnailer or PrintWindow caller that
    sees it pixel-perfect can forever generate valid codes against this
    vault, so we tell the compositor to redact the window via
    SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE).  The flag must be
    applied AFTER the native HWND exists (via showEvent).
    """

    def __init__(self, parent, secret: str, uri: str):
        super().__init__(parent)
        self.setWindowTitle("Pair authenticator app")
        self.code: str | None = None
        lay = QVBoxLayout(self)
        intro = QLabel(
            "<b>Step 1.</b> In your authenticator app, add a new entry by typing the secret "
            "below (or scan the URI with a QR generator saved on this PC — the app itself never "
            "goes online).<br><br>"
            f"<b>Secret:</b>  <code>{secret}</code><br>"
            f"<b>otpauth URI:</b>  <code style='font-size:8pt;'>{uri}</code><br><br>"
            "<b>Step 2.</b> Enter the 6-digit code it shows:")
        intro.setWordWrap(True)
        intro.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(intro)
        from PySide6.QtWidgets import QLineEdit, QDialogButtonBox
        self._edit = QLineEdit()
        self._edit.setMaxLength(6)
        self._edit.setPlaceholderText("123456")
        self._edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._edit.setStyleSheet("font-size:16pt; letter-spacing:6px; padding:6px;")
        lay.addWidget(self._edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            from app.ui.lock_dialog import _hide_from_capture
            _hide_from_capture(self)
        except Exception:
            __import__("logging").getLogger(__name__).exception(
                "could not apply capture-affinity to MFA enrol dialog")

    def _ok(self):
        self.code = self._edit.text().strip()
        self.accept()
