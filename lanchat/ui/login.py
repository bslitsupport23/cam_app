"""Mobile number + OTP login (same UX as MeetingRecorder): setup, login, lost phone."""
from __future__ import annotations

from PySide6.QtCore import QRegularExpression, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap, QRegularExpressionValidator
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from ..core import otp, sysuser
from ..core.account import Profile

_ERR = "color:#e74c3c;"


def _mobile_edit() -> QLineEdit:
    e = QLineEdit()
    e.setMaxLength(otp.MOBILE_LEN)
    e.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,%d}" % otp.MOBILE_LEN)))
    e.setPlaceholderText(f"{otp.MOBILE_PREFIX}XXXX")
    e.setMinimumWidth(240)
    e.setAlignment(Qt.AlignmentFlag.AlignCenter)
    e.setStyleSheet("font-size:14pt; letter-spacing:2px; padding:6px;")
    return e


def _otp_edit() -> QLineEdit:
    e = QLineEdit()
    e.setMaxLength(otp.DIGITS)
    e.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,%d}" % otp.DIGITS)))
    e.setPlaceholderText("6-digit OTP")
    e.setMinimumWidth(240)
    e.setAlignment(Qt.AlignmentFlag.AlignCenter)
    e.setStyleSheet("font-size:16pt; letter-spacing:6px; padding:6px;")
    return e


def qr_label(text: str) -> QLabel | None:
    """QR code for the authenticator app, or None if the qrcode module is missing."""
    try:
        import qrcode
    except Exception:
        return None
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    m = qr.get_matrix()
    cell = max(3, 220 // len(m))
    pm = QPixmap(len(m) * cell, len(m) * cell)
    pm.fill(QColor("white"))
    p = QPainter(pm)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("black"))
    for y, row in enumerate(m):
        for x, on in enumerate(row):
            if on:
                p.drawRect(x * cell, y * cell, cell, cell)
    p.end()
    lbl = QLabel()
    lbl.setPixmap(pm)
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lbl


class SetupDialog(QDialog):
    """First run (or lost phone): name + mobile number, then link an authenticator by QR."""

    def __init__(self, profile: Profile, relink: bool = False, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.relink = relink
        self.secret = otp.new_secret()
        self.mobile = profile.mobile if relink else ""
        self.setWindowTitle("LAN Chat - link new phone" if relink else "LAN Chat - set up login")
        self.setModal(True)
        lay = QVBoxLayout(self)
        head = QLabel("📱  Login with mobile number and OTP")
        head.setStyleSheet("font-size:13pt; font-weight:600;")
        lay.addWidget(head)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)

        p1 = QWidget()
        f1 = QFormLayout(p1)
        intro = QLabel(f"Your mobile number is your identity on the office network. Only numbers "
                       f"starting with <b>{otp.MOBILE_PREFIX}</b> are allowed.")
        intro.setWordWrap(True)
        f1.addRow(intro)
        # the name comes from the Windows account (not typed), so it matches the office login
        self.name = QLineEdit(sysuser.system_name())
        self.name.setMaxLength(64)
        self.name.setReadOnly(True)
        self.name.setToolTip("Taken from your Windows account. Colleagues see this name.")
        self.mob = _mobile_edit()
        self.mob.returnPressed.connect(self._next)
        f1.addRow("Your name (from Windows):", self.name)
        f1.addRow("Mobile no.:", self.mob)
        self.stack.addWidget(p1)

        p2 = QWidget()
        self.l2 = QVBoxLayout(p2)
        i2 = QLabel("The OTP is not sent by SMS. On your phone open <b>Google Authenticator</b> or "
                    "<b>Microsoft Authenticator</b>, tap <b>+</b> and scan this QR code (or choose "
                    "<i>Enter a setup key</i> and type the key below).")
        i2.setWordWrap(True)
        self.l2.addWidget(i2)
        self.qr_slot = QVBoxLayout()
        self.l2.addLayout(self.qr_slot)
        self.key_lbl = QLabel()
        self.key_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.key_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.key_lbl.setStyleSheet("font-family:Consolas,monospace; font-size:11pt;")
        self.l2.addWidget(self.key_lbl)
        self.l2.addWidget(QLabel("Then enter the 6-digit OTP shown in the app:"))
        self.code = _otp_edit()
        self.code.returnPressed.connect(self._next)
        self.l2.addWidget(self.code)
        self.stack.addWidget(p2)

        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        row = QHBoxLayout()
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self._go(0))
        self.back.setVisible(False)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.btn = QPushButton("Next")
        self.btn.setDefault(True)
        self.btn.clicked.connect(self._next)
        row.addWidget(self.back)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(self.btn)
        lay.addLayout(row)
        if relink:
            self._show_qr()
            self.back.setEnabled(False)

    def _err(self, text):
        self.msg.setText(text)
        self.msg.setStyleSheet(_ERR)

    def _go(self, page):
        self.stack.setCurrentIndex(page)
        self.back.setVisible(page == 1)
        self.btn.setText("Verify && finish" if page == 1 else "Next")
        self.msg.setText("")
        (self.code if page == 1 else self.mob).setFocus()

    def _show_qr(self):
        while self.qr_slot.count():
            w = self.qr_slot.takeAt(0).widget()
            if w:
                w.deleteLater()
        qr = qr_label(otp.provisioning_uri(self.secret, self.mobile))
        if qr is not None:
            self.qr_slot.addWidget(qr)
        self.key_lbl.setText(f"Account: {self.mobile}\nSetup key: {otp.pretty_secret(self.secret)}")
        self._go(1)

    def _next(self):
        if self.stack.currentIndex() == 0:
            if not self.name.text().strip():
                self._err("Enter your name.")
                return
            problem = otp.mobile_problem(self.mob.text())
            if problem:
                self._err(problem)
                return
            self.mobile = otp.normalize_mobile(self.mob.text())
            self._show_qr()
            return
        step = otp.match_step(self.secret, self.code.text())
        self.code.clear()
        if step is None:
            self._err("Wrong OTP. Check that the phone's time is set automatically, then try the "
                      "current code again.")
            return
        if self.relink:
            self.profile.relink(self.secret, step)
            self.accept()
            return
        recovery = self.profile.create(self.mobile, self.name.text(), self.secret, step)
        box = QMessageBox(self)
        box.setWindowTitle("Recovery key")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("Write down this recovery key and keep it safe. You need it if you lose "
                    f"your phone:\n\n{recovery}\n\nIt is shown only once.")
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        copy = box.addButton("Copy", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(recovery))
        box.exec()
        self.accept()


class LoginDialog(QDialog):
    """Daily login: the profile already knows who you are (it lives in your Windows
    account and is protected by DPAPI), so only the OTP from your phone is asked."""

    def __init__(self, profile: Profile, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.setWindowTitle("LAN Chat - login")
        self.setModal(True)
        lay = QVBoxLayout(self)
        head = QLabel("🔒  Enter your OTP")
        head.setStyleSheet("font-size:13pt; font-weight:600;")
        lay.addWidget(head)
        who = QLabel()
        who.setTextFormat(Qt.TextFormat.PlainText)        # names are never rich text
        who.setText(f"{sysuser.system_name()}\n{otp.mask_mobile(profile.mobile)}")
        who.setStyleSheet("font-size:11pt;")
        lay.addWidget(who)
        sub = QLabel("The 6-digit OTP comes from the authenticator app on your phone.")
        sub.setStyleSheet("color:#888; font-size:9pt;")
        lay.addWidget(sub)
        form = QFormLayout()
        self.code = _otp_edit()
        self.code.returnPressed.connect(self._try)
        form.addRow("OTP:", self.code)
        lay.addLayout(form)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        row = QHBoxLayout()
        forgot = QPushButton("Lost phone…")
        forgot.setFlat(True)
        forgot.clicked.connect(self._forgot)
        self.btn = QPushButton("Login")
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
        self.code.setFocus()

    def _tick(self):
        wait = self.profile.lockout_remaining()
        locked = wait > 0
        for w in (self.code, self.btn):
            w.setEnabled(not locked)
        if locked:
            self.msg.setText(f"Too many wrong attempts. Try again in {int(wait) + 1} s.")
            self.msg.setStyleSheet(_ERR)
        elif self.msg.text().startswith("Too many"):
            self.msg.setText("")

    def _try(self):
        ok, why = self.profile.verify_login(self.profile.mobile, self.code.text())
        self.code.clear()
        if ok:
            self.accept()
            return
        self.msg.setText("Wrong OTP." if why == "Wrong mobile number or OTP." else why)
        self.msg.setStyleSheet(_ERR)
        self.code.setFocus()

    def _forgot(self):
        key, ok = QInputDialog.getText(self, "Lost phone", "Enter the recovery key you wrote down at setup:")
        if not ok or not key.strip():
            return
        if not self.profile.check_recovery(key):
            QMessageBox.warning(self, "Lost phone", "That recovery key is not correct.")
            return
        dlg = SetupDialog(self.profile, relink=True, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.accept()
