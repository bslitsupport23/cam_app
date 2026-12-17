"""PIN setup / unlock / recovery-key dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout)

from ..security.vault import PIN_MAX, PIN_MIN, Vault, VaultError, pin_problem
from ..security import mfa as _mfa
from ..security import winapi as _winapi


def _hide_from_capture(dialog: QDialog) -> None:
    """Exclude a Qt dialog from Win32 screen capture (PrintWindow, BitBlt,
    OBS, Teams screen-share, Clipboard History thumbnailers).  The window
    must exist, so this is called from showEvent()."""
    try:
        hwnd = int(dialog.winId())
    except Exception:
        return
    try:
        _winapi.exclude_from_capture(hwnd, True)
    except Exception:
        pass

_ERR = "color:#e74c3c;"
_OK = "color:#2ecc71;"


class _HardenedTextInput(QDialog):
    """QInputDialog replacement that applies SetWindowDisplayAffinity(WDA_
    EXCLUDEFROMCAPTURE) to exclude the input from OBS / Teams screen-share /
    Clipboard History / PrintWindow callers.  Used for TOTP and recovery
    passphrase prompts where the input echo is masked but the surrounding
    chrome and timing can still leak to a screen recorder."""

    def __init__(self, parent, title: str, label: str, echo_mode=QLineEdit.EchoMode.Password):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._value: str = ""
        lay = QVBoxLayout(self)
        lbl = QLabel(label)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        self._edit = QLineEdit()
        self._edit.setEchoMode(echo_mode)
        self._edit.setMinimumWidth(260)
        self._edit.returnPressed.connect(self._ok)
        lay.addWidget(self._edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                              QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def showEvent(self, e):
        super().showEvent(e)
        _hide_from_capture(self)

    def _ok(self):
        self._value = self._edit.text()
        self.accept()

    @classmethod
    def ask(cls, parent, title: str, label: str,
            echo_mode=QLineEdit.EchoMode.Password) -> tuple[str, bool]:
        dlg = cls(parent, title, label, echo_mode=echo_mode)
        ok = dlg.exec() == QDialog.DialogCode.Accepted
        value = dlg._value if ok else ""
        return value, ok


def _pin_edit(placeholder: str) -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.EchoMode.Password)
    e.setMaxLength(PIN_MAX)
    e.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,%d}" % PIN_MAX)))
    e.setPlaceholderText(placeholder)
    e.setMinimumWidth(220)
    e.setAlignment(Qt.AlignmentFlag.AlignCenter)
    e.setStyleSheet("font-size:16pt; letter-spacing:6px; padding:6px;")
    return e


class PinSetupDialog(QDialog):
    """Create or change the PIN. Pass `vault` to require the current PIN first."""

    def showEvent(self, e):
        super().showEvent(e)
        _hide_from_capture(self)

    def __init__(self, parent=None, vault: Vault | None = None, title="Create your PIN",
                 intro: str = "", allow_cancel: bool = True):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.vault = vault
        self.pin: str | None = None
        lay = QVBoxLayout(self)
        if intro:
            lbl = QLabel(intro)
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        form = QFormLayout()
        self.cur = _pin_edit("current PIN") if vault is not None else None
        if self.cur is not None:
            form.addRow("Current PIN:", self.cur)
        self.new = _pin_edit(f"{PIN_MIN}-{PIN_MAX} digits")
        self.confirm = _pin_edit("repeat")
        form.addRow("New PIN:", self.new)
        form.addRow("Confirm:", self.confirm)
        lay.addLayout(form)
        self.msg = QLabel(f"Use {PIN_MIN}-{PIN_MAX} digits. Avoid birthdays and simple patterns.")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   (QDialogButtonBox.StandardButton.Cancel if allow_cancel
                                    else QDialogButtonBox.StandardButton.NoButton))
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self._allow_cancel = allow_cancel

    def reject(self):
        if self._allow_cancel:
            super().reject()

    def _ok(self):
        if self.cur is not None:
            ok, why = self.vault.verify_pin(self.cur.text())
            if not ok:
                self.msg.setText(why)
                self.msg.setStyleSheet(_ERR)
                self.cur.clear()
                return
        pin = self.new.text()
        problem = pin_problem(pin)
        if problem:
            self.msg.setText(problem)
            self.msg.setStyleSheet(_ERR)
            return
        if pin != self.confirm.text():
            self.msg.setText("The two PINs do not match.")
            self.msg.setStyleSheet(_ERR)
            return
        self.pin = pin
        self.accept()


class UnlockDialog(QDialog):
    def showEvent(self, e):
        super().showEvent(e)
        _hide_from_capture(self)

    def __init__(self, vault: Vault, audit, parent=None, reason: str = ""):
        super().__init__(parent)
        self.vault, self.audit = vault, audit
        self.setWindowTitle("Meeting Recorder - locked")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setModal(True)
        lay = QVBoxLayout(self)
        head = QLabel("🔒  Enter your PIN to unlock")
        head.setStyleSheet("font-size:13pt; font-weight:600;")
        lay.addWidget(head)
        if reason:
            sub = QLabel(reason)
            sub.setStyleSheet("color:#888;")
            lay.addWidget(sub)
        sub2 = QLabel("Recording continues in the background while the app is locked.")
        sub2.setStyleSheet("color:#888; font-size:9pt;")
        lay.addWidget(sub2)
        self.pin = _pin_edit("PIN")
        self.pin.returnPressed.connect(self._try)
        lay.addWidget(self.pin)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        row = QHBoxLayout()
        forgot = QPushButton("Forgot PIN…")
        forgot.setFlat(True)
        forgot.clicked.connect(self._forgot)
        self.btn = QPushButton("Unlock")
        self.btn.setDefault(True)
        self.btn.clicked.connect(self._try)
        row.addWidget(forgot)
        row.addStretch()
        row.addWidget(self.btn)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(500)
        self._tick()

    def _tick(self):
        wait = self.vault.lockout_remaining()
        locked = wait > 0
        self.pin.setEnabled(not locked)
        self.btn.setEnabled(not locked)
        if locked:
            self.msg.setText(f"Too many wrong attempts. Try again in {int(wait) + 1} s.")
            self.msg.setStyleSheet(_ERR)
        elif self.msg.text().startswith("Too many"):
            self.msg.setText("")
            self.pin.setFocus()

    def _try(self):
        ok, why = self.vault.verify_pin(self.pin.text())
        self.pin.clear()
        if ok:
            if _mfa.is_enrolled(self.vault) and not self._ask_totp():
                self.msg.setText("Second-factor code was wrong.")
                self.msg.setStyleSheet(_ERR)
                self.audit.append("unlock_failed", attempts=self.vault.failed_attempts, factor="mfa")
                return
            self.audit.append("unlock_ok", mfa=_mfa.is_enrolled(self.vault))
            self.accept()
            return
        self.audit.append("unlock_failed", attempts=self.vault.failed_attempts)
        if self.vault.lockout_remaining() > 0:
            self.audit.append("lockout", seconds=int(self.vault.lockout_remaining()))
        self.msg.setText(why)
        self.msg.setStyleSheet(_ERR)
        self._tick()

    def _ask_totp(self) -> bool:
        """Prompt for the 6-digit TOTP from the enrolled authenticator app.

        Returns False only when the user cancelled, hit the per-session cap
        of 3 wrong attempts, or MFA is currently rate-limited (persistent
        across dialog reopens — see _mfa.verify).  Code entry is masked so
        a screen recorder cannot read it.
        """
        for _attempt in range(3):
            wait = _mfa.lockout_remaining(self.vault)
            if wait > 0:
                self.msg.setText(f"Too many wrong codes. Locked for {int(wait) + 1} s.")
                self.msg.setStyleSheet(_ERR)
                return False
            code, ok = _HardenedTextInput.ask(
                self, "Two-factor code",
                "Enter the 6-digit code from your authenticator app:",
                echo_mode=QLineEdit.EchoMode.Password)
            if not ok:
                return False
            if _mfa.verify(self.vault, code):
                return True
            self.audit.append("mfa_failed")
        return False

    def _forgot(self):
        QMessageBox.information(
            self, "Reset PIN",
            "To reset the PIN you need the recovery key file you exported and its passphrase.\n\n"
            "Without it the PIN cannot be reset - this is what stops someone at your "
            "unlocked PC from simply resetting it.")
        got = ask_recovery_file(self)
        if not got:
            return
        path, phrase = got
        try:
            if not self.vault.matches_recovery(path, phrase):
                QMessageBox.warning(self, "Reset PIN", "That recovery key belongs to a different vault.")
                self.audit.append("pin_reset_failed", reason="wrong_vault")
                return
        except VaultError as e:
            QMessageBox.warning(self, "Reset PIN", str(e))
            self.audit.append("pin_reset_failed", reason="bad_recovery")
            return
        # Recovery file + passphrase proves possession of the vault key,
        # but it must NOT bypass 2FA — the Security tab tells the user a
        # TOTP is always required after PIN, and this flow is inside the
        # locked UI.  If MFA is enrolled, require the second factor before
        # allowing a PIN reset.
        if _mfa.is_enrolled(self.vault) and not self._ask_totp():
            self.msg.setText("Second-factor code is required to reset the PIN.")
            self.msg.setStyleSheet(_ERR)
            self.audit.append("pin_reset_failed", reason="mfa_required")
            return
        dlg = PinSetupDialog(self, title="Choose a new PIN")
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.pin:
            self.vault.set_pin(dlg.pin)
            self.audit.append("pin_reset_with_recovery_key", mfa=_mfa.is_enrolled(self.vault))
            self.accept()


def ask_recovery_file(parent) -> tuple[Path, str] | None:
    path, _ = QFileDialog.getOpenFileName(parent, "Open recovery key", str(Path.home()),
                                          "Recovery key (*.mrkey);;All files (*)")
    if not path:
        return None
    phrase, ok = _HardenedTextInput.ask(
        parent, "Recovery passphrase",
        "Passphrase for this recovery key:",
        echo_mode=QLineEdit.EchoMode.Password)
    if not ok or not phrase:
        return None
    return Path(path), phrase


class RecoveryExportDialog(QDialog):
    def showEvent(self, e):
        super().showEvent(e)
        _hide_from_capture(self)

    def __init__(self, vault: Vault, audit, parent=None):
        super().__init__(parent)
        self.vault, self.audit = vault, audit
        self.setWindowTitle("Export recovery key")
        lay = QVBoxLayout(self)
        info = QLabel(
            "<b>Why:</b> your recordings are locked to this Windows account. If Windows is "
            "reinstalled, the account password is reset by an administrator, or you move to a new "
            "PC, the recovery key is the only way to open them again. It also lets you reset a "
            "forgotten PIN.<br><br><b>Store it offline</b> (USB stick in a drawer, or printed) - "
            "not on this PC. Anyone with the file <i>and</i> the passphrase can decrypt your vault.")
        info.setWordWrap(True)
        lay.addWidget(info)
        form = QFormLayout()
        self.p1 = QLineEdit()
        self.p1.setEchoMode(QLineEdit.EchoMode.Password)
        self.p2 = QLineEdit()
        self.p2.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Passphrase (12+ chars):", self.p1)
        form.addRow("Repeat:", self.p2)
        lay.addLayout(form)
        self.msg = QLabel(f"Vault fingerprint: {vault.fingerprint}")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        a, b = self.p1.text(), self.p2.text()
        if len(a) < 12:
            self.msg.setText("Passphrase must be at least 12 characters (a short sentence works well).")
            self.msg.setStyleSheet(_ERR)
            return
        if a != b:
            self.msg.setText("Passphrases do not match.")
            self.msg.setStyleSheet(_ERR)
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save recovery key",
                                              str(Path.home() / "MeetingRecorder-recovery.mrkey"),
                                              "Recovery key (*.mrkey)")
        if not path:
            return
        try:
            self.vault.export_recovery(Path(path), a)
        except Exception as e:
            self.msg.setText(f"Could not save: {e}")
            self.msg.setStyleSheet(_ERR)
            return
        self.audit.append("recovery_key_exported")
        QMessageBox.information(self, "Recovery key saved",
                                "Saved. Move the file to offline storage and remember the passphrase.")
        self.accept()


class FirstRunDialog(QDialog):
    CREATE, RESTORE = 1, 2

    def showEvent(self, e):
        super().showEvent(e)
        _hide_from_capture(self)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Meeting Recorder - secure setup")
        self.choice = 0
        lay = QVBoxLayout(self)
        t = QLabel("<h3>Welcome</h3>Everything this app records is encrypted (AES-256) and stays "
                   "on this PC. The app never connects to the internet.<br><br>"
                   "First, create your secure vault and a PIN.")
        t.setWordWrap(True)
        lay.addWidget(t)
        b1 = QPushButton("Create a new secure vault")
        b1.setDefault(True)
        b1.clicked.connect(lambda: self._pick(self.CREATE))
        b2 = QPushButton("Restore from a recovery key…")
        b2.clicked.connect(lambda: self._pick(self.RESTORE))
        lay.addWidget(b1)
        lay.addWidget(b2)

    def _pick(self, c):
        self.choice = c
        self.accept()
