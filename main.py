"""MeetingRecorder - secure, fully offline webcam meeting recorder for Windows."""
from __future__ import annotations

# 1) The offline guard must be installed before ANY third-party import.
from app.security import guard  # noqa: E402  (stdlib-only module)
from app.security import tamper  # noqa: E402  (stdlib-only module)

guard.install()
# 1a) Harden the process (DLL search, mitigations, WER opt-out) before any
# third-party library loads. Same constraint as the offline guard: later
# imports may bring in native code we do not want searching our folder.
_TAMPER_REPORT = tamper.harden_process()

import logging  # noqa: E402
import os  # noqa: E402
import logging.handlers  # noqa: E402
import sys  # noqa: E402

from app import paths  # noqa: E402

paths.ensure_dirs()
_handler = logging.handlers.RotatingFileHandler(paths.LOG_DIR / "app.log", maxBytes=2_000_000,
                                                backupCount=3, encoding="utf-8")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    handlers=[_handler] + ([logging.StreamHandler(sys.stdout)] if sys.stdout else []))
log = logging.getLogger("main")


def _fatal(msg: str):
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.critical(None, "Meeting Recorder", msg)
    sys.exit(1)


def _find_vault_marker():
    """Find a .mrvault marker, trying the default recordings directory and
    then every fixed-drive root (to handle users who moved their vault to
    D:/ etc.).  Returns (fingerprint, mac, directory) or None.

    Settings are not yet readable at recovery-confirmation time (the vault
    is still closed), so the configured recordings_dir is out of reach.
    Enumerating fixed drives covers the common case where the user has a
    second local disk without needing the vault to be open.
    """
    from app.store import MeetingStore
    from app.security import winapi
    candidates = [paths.DEFAULT_RECORDINGS_DIR]
    try:
        if winapi.IS_WINDOWS:
            import string
            for letter in string.ascii_uppercase:
                root = f"{letter}:\\"
                if not os.path.isdir(root):
                    continue
                if winapi.drive_type(root) != winapi.DRIVE_FIXED:
                    continue
                candidates.append(__import__("pathlib").Path(root) / "MeetingRecorder Vault")
    except Exception:
        pass
    for d in candidates:
        mk = MeetingStore.read_marker(d)
        if mk is not None:
            return (*mk, d)
    return None


def _confirm_recovery_matches(got) -> bool:
    """Refuse silently installing a foreign key: if recordings from another
    vault exist on this PC, the recovery key must belong to them.

    The .mrvault marker is HMAC-signed with the manifest key derived from
    the vault master.  We recompute the MAC with the master the recovery
    file unlocks and compare to the stored MAC — if an attacker rewrote the
    marker to show their own fingerprint, the HMAC under the real master
    will mismatch and the user is warned.
    """
    from PySide6.QtWidgets import QMessageBox
    from app.security import crypto as _crypto
    from app.security.vault import Vault
    from app.store import MeetingStore
    found = _find_vault_marker()
    if found is None:
        return True
    existing_fp, existing_mac, _marker_dir = found
    # Read the master the supplied recovery file unlocks (does not touch
    # vault.key — we need the key material to recompute HMAC(manifest_key,
    # marker_body) so a swapped marker is caught).
    try:
        master = Vault.read_recovery(*got)
    except Exception as e:
        _fatal(f"Could not read the recovery file: {e}")
        return False
    new_fp = __import__("app.security.vault", fromlist=["fingerprint_of"]).fingerprint_of(master)
    manifest_key = _crypto.hkdf(master, b"mr/manifest/v1")
    expected_mac = Vault.marker_mac_static(manifest_key,
                                            MeetingStore.marker_body_for(existing_fp))
    import hmac as _hmac
    if existing_mac and _hmac.compare_digest(existing_mac, expected_mac) and existing_fp == new_fp:
        return True
    return QMessageBox.warning(
        None, "Different vault",
        f"This recovery key (fingerprint {new_fp}) does NOT match the recordings already on this PC "
        f"(fingerprint {existing_fp}).\n\nThe vault marker on disk also fails HMAC verification "
        "against this recovery key.\n\nIf you did not create this key yourself, someone may be "
        "trying to make future recordings readable to them. Continue anyway?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes


def _open_vault(app):
    """Return an open Vault, running first-run / repair flows as needed."""
    from PySide6.QtWidgets import QDialog, QInputDialog, QLineEdit, QMessageBox
    from app.security.vault import KeyUnavailable, StateMissing, Vault, VaultError
    from app.ui.lock_dialog import FirstRunDialog, PinSetupDialog, RecoveryExportDialog, ask_recovery_file

    vault = Vault(paths.KEY_FILE, paths.STATE_FILE)
    created = False

    if not vault.exists():
        dlg = FirstRunDialog()
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.choice:
            sys.exit(0)
        if dlg.choice == FirstRunDialog.RESTORE:
            got = ask_recovery_file(None)
            if not got:
                sys.exit(0)
            try:
                if not _confirm_recovery_matches(got):
                    sys.exit(0)
                vault.restore_from_recovery(*got)
            except VaultError as e:
                _fatal(str(e))
        else:
            vault.create()
            created = True
    else:
        try:
            vault.open()
        except KeyUnavailable as e:
            box = QMessageBox(QMessageBox.Icon.Critical, "Vault key unavailable",
                              f"{e}\n\nYour recordings are safe but cannot be opened on this account.")
            b_restore = box.addButton("Restore from recovery key…", QMessageBox.ButtonRole.AcceptRole)
            b_new = box.addButton("Start a new empty vault…", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Quit", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is b_restore:
                got = ask_recovery_file(None)
                if not got:
                    sys.exit(0)
                try:
                    if not _confirm_recovery_matches(got):
                        sys.exit(0)
                    vault.restore_from_recovery(*got)
                except VaultError as err:
                    _fatal(str(err))
            elif box.clickedButton() is b_new:
                text, ok = QInputDialog.getText(
                    None, "Start a new vault",
                    "Existing recordings will stay encrypted and unreadable.\nType NEW VAULT to confirm:",
                    QLineEdit.EchoMode.Normal)
                if not ok or text.strip() != "NEW VAULT":
                    sys.exit(0)
                # Orphan every file still encrypted/MAC'd under the old
                # master so the new vault does not fail IntegrityError on
                # every read for the lifetime of this install.  We can't
                # fully reach settings['recordings_dir'] here (vault is
                # closed), but settings.json is plaintext JSON on disk
                # (it's only MAC'd — reading the unauthenticated field as
                # a hint is safe as long as we also walk every fixed-drive
                # default).
                companions = [paths.SETTINGS_FILE, paths.LIBRARY_FILE,
                              paths.LIBRARY_FILE.with_suffix(".bak"),
                              paths.TPM_SEAL_FILE, paths.AUDIT_FILE]
                try:
                    from app.store import MeetingStore as _MS, _ID_RE
                    from app.security import winapi as _winapi
                    import json as _json
                    import string as _string
                    from pathlib import Path as _Path

                    candidate_dirs: list[_Path] = []
                    candidate_dirs.append(_Path(paths.DEFAULT_RECORDINGS_DIR))
                    # Read user-chosen recordings_dir from settings.json as
                    # an UNAUTHENTICATED hint (MAC may fail under old key).
                    try:
                        raw = paths.SETTINGS_FILE.read_text(encoding="utf-8")
                        hint = _json.loads(raw).get("recordings_dir")
                        if isinstance(hint, str) and hint:
                            candidate_dirs.append(_Path(hint))
                    except (OSError, ValueError):
                        pass
                    if _winapi.IS_WINDOWS:
                        for letter in _string.ascii_uppercase:
                            root = f"{letter}:\\"
                            if (os.path.isdir(root)
                                    and _winapi.drive_type(root) == _winapi.DRIVE_FIXED):
                                candidate_dirs.append(_Path(root) / "MeetingRecorder Vault")
                    seen = set()
                    for d in candidate_dirs:
                        try:
                            key = str(d.resolve())
                        except OSError:
                            key = str(d)
                        if key in seen or not d.exists():
                            continue
                        seen.add(key)
                        companions.append(d / "manifest.mrv")
                        companions.append(d / _MS.MARKER_NAME)
                        # Per-meeting content was encrypted under the old
                        # master too.  Orphan whole meeting subdirectories
                        # (16-hex names) so _startup_maintenance.recover()
                        # does not loop forever on undecryptable video.mrv.
                        try:
                            for sub in d.iterdir():
                                if sub.is_dir() and _ID_RE.match(sub.name):
                                    companions.append(sub)
                        except OSError:
                            pass
                except Exception:
                    log.exception("could not enumerate companions for start_new_vault")
                vault.start_new_vault(companions)
                # Clear the vault-held freshness anchors so the next load of
                # settings/library/manifest treats "no file" as "fresh install",
                # not "rolled back".
                for k in ("settings_gen", "library_gen", "manifest_anchor"):
                    try:
                        vault.set(k, None)
                    except Exception:
                        log.exception("could not clear %s anchor", k)
                created = True
            else:
                sys.exit(0)
        except StateMissing:
            QMessageBox.warning(
                None, "Security state missing",
                "The file that stores your PIN and lockout state is missing or was modified.\n\n"
                "For safety, open your recovery key to confirm you own this vault and set a new PIN.")
            got = ask_recovery_file(None)
            if not got:
                sys.exit(0)
            try:
                if not vault.matches_recovery(*got):
                    _fatal("That recovery key belongs to a different vault.")
            except VaultError as e:
                _fatal(str(e))
            vault.reset_state_with_master()

    if not vault.has_pin:
        dlg = PinSetupDialog(None, title="Create your PIN", allow_cancel=False,
                             intro="This PIN unlocks the app. Recording keeps running in the background "
                                   "while the app is locked.")
        dlg.exec()
        if not dlg.pin:
            sys.exit(0)
        vault.set_pin(dlg.pin)
    return vault, created


def main():
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app import autostart, ffmpeg_util
    from app.security import acl, winapi
    from app.security.audit import AuditLog
    from app.ui.lock_dialog import RecoveryExportDialog
    from app.ui.theme import apply_theme

    app = QApplication(sys.argv)
    app.setApplicationName(paths.APP_NAME)
    app.setApplicationDisplayName("Meeting Recorder")
    app.setOrganizationName("SAIL Bokaro Steel Plant")
    app.setApplicationVersion(paths.APP_VERSION)
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app, "system")
    from app import branding
    from app.ui.about import make_splash, splash_message
    app.setWindowIcon(branding.app_icon())

    # ---- single instance: a second launch brings the running app to the front
    from app import instance
    primary = instance.acquire()
    if primary is None:
        if instance.ask_running_instance_to_show():
            return 0                      # the running app opens itself
        # no answer: an older version (without the signal) or a process stuck while exiting
        pid = instance.stale_pid()
        others = [pid] if pid else instance.other_instances()
        if others and QMessageBox.question(
                None, "Meeting Recorder",
                "Another Meeting Recorder (an older version, or one that stopped responding) is still "
                "running in the background.\n\nClose it and start this version?\n\n"
                "(A recording in progress there may lose its last few seconds - everything already "
                "saved stays safe and encrypted.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            instance.end_all(others)
            primary = instance.acquire()
        if primary is None:
            QMessageBox.information(None, "Meeting Recorder",
                                    "Meeting Recorder is already running. Look for its icon in the "
                                    "taskbar's hidden icons (^) next to the clock.")
            return 0

    # Refuse to unlock on fatal tamper findings (debugger attached in frozen
    # build, EXE SHA pin mismatch, failed Authenticode on a signed build).
    # These are the only states where the master key would leak the moment
    # we open the vault — show a clear message and abort BEFORE any unlock
    # UI is drawn.
    if _TAMPER_REPORT.fatal:
        _fatal(
            "Meeting Recorder cannot start because the process looks tampered with:\n\n  • "
            + "\n  • ".join(_TAMPER_REPORT.warnings)
            + "\n\nIf this is a legitimate build, re-download the installer and try again."
        )

    splash = None
    if not autostart.launched_from_startup():
        splash = make_splash()
        splash.show()
        splash_message(splash, "Starting securely...")
        app.processEvents()

    # every helper process (ffmpeg) ends automatically when the app ends - even after a crash
    if not winapi.kill_children_with_me():
        log.warning("could not create job object; helper processes are stopped manually on exit")
    for tool in ("netsh.exe", "icacls.exe", "whoami.exe"):
        guard.allow_executable(winapi.SYSTEM32 / tool)
    guard.allow_startfile_dir(paths.TMP_DIR)
    acl.restrict_to_user(paths.DATA_DIR)

    splash_message(splash, "Verifying components...")
    app.processEvents()
    ff = ffmpeg_util.TrustedFFmpeg()
    if not ff.prepare():
        QMessageBox.warning(None, "Meeting Recorder",
                            "The video encoder is missing from this build - recording is disabled.")

    if splash is not None:            # dialogs may follow - never hide them behind the splash
        splash.close()
    from PySide6.QtCore import QTimer
    holder = {"window": None}

    def _answer_show_requests():
        if not primary.poll():
            return
        w = holder["window"]
        modal = app.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()
        elif w is not None:
            w.show_unlocked("Meeting Recorder is already running - unlock to open it")
    show_timer = QTimer()
    show_timer.timeout.connect(_answer_show_requests)
    show_timer.start(400)
    vault, created = _open_vault(app)
    audit = AuditLog(paths.AUDIT_FILE, vault.audit_key,
                     get_anchor=lambda: vault.get("anchor"), set_anchor=lambda a: vault.set("anchor", a))
    if audit.startup_warning:
        vault.set("warnings", list(vault.get("warnings", []) or []) + [audit.startup_warning])
    unclean = paths.RUNNING_MARKER.exists()
    paths.RUNNING_MARKER.write_text("1", encoding="ascii")
    audit.append("app_start", version=paths.APP_VERSION, frozen=paths.FROZEN,
                 unclean_previous_exit=unclean, new_vault=created,
                 ffmpeg_sha256=(ff.sha256 or "")[:16],
                 hardenings=len(_TAMPER_REPORT.hardenings_applied),
                 tamper_warnings=len(_TAMPER_REPORT.warnings))
    for w in _TAMPER_REPORT.warnings:
        audit.append("tamper_warning", detail=str(w)[:160])
        vault.set("warnings", list(vault.get("warnings", []) or []) + [w])

    from app.app_state import AppState
    from app.ui import MainWindow
    state = AppState(vault, audit, ff)
    apply_theme(app, state.s.get("theme", "system"))
    state.start()

    # v2.1 default: start silently in the tray at every Windows login
    if not vault.get("autostart_default_applied"):
        state.s.update({"start_with_windows": True})
        vault.set("autostart_default_applied", True)
    # v2.1 default: one person alone is not a meeting - auto-record needs 2+ people
    if not vault.get("min_people_default_applied"):
        if int(state.s["min_people"]) < 2:
            state.s.update({"min_people": 2})
        vault.set("min_people_default_applied", True)
    try:
        if state.s["start_with_windows"]:
            autostart.enable()
        else:
            autostart.disable()
    except Exception:
        log.exception("autostart update failed")
    from_startup = autostart.launched_from_startup()

    window = MainWindow(state)
    holder["window"] = window
    if created:
        window.locked = False          # PIN was just created
        window.show()
        window.schedule_legacy_check()
        if QMessageBox.question(window, "Recovery key",
                                "Strongly recommended: export a recovery key now.\n\nWithout it, a Windows "
                                "reinstall or a password reset by an administrator makes your recordings "
                                "permanently unreadable.\n\nExport now?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                                ) == QMessageBox.StandardButton.Yes:
            RecoveryExportDialog(vault, audit, window).exec()
    elif from_startup or state.s["start_minimized"]:
        # started at Windows login: stay in the tray, locked, auto-record running
        if window.tray:
            window.tray.showMessage("Meeting Recorder", "Running in the background. Auto-record is on.",
                                    window.tray.MessageIcon.Information, 4000)
    else:
        window.show_unlocked()

    code = app.exec()
    show_timer.stop()
    # Clear any transcript still sitting on the clipboard: QTimer.singleShot
    # drops its callback once app.exec() returns, so without this call a
    # transcript copied within the auto-clear window leaks past app exit.
    try:
        from app.ui.library_tab import LibraryTab as _LibTab
        _LibTab.clear_pending_clipboard_at_exit()
    except Exception:
        log.exception("clipboard teardown failed")
    if window.tray:
        window.tray.hide()                 # disappears from the tray immediately
    window.hide()
    import threading

    def _watchdog():                       # never hang on exit: hard stop after 60 s
        import time as _t
        _t.sleep(60)
        log.error("shutdown took too long - forcing exit")
        os._exit(1)
    threading.Thread(target=_watchdog, daemon=True, name="ExitWatchdog").start()
    try:
        state.shutdown()
    except Exception:
        log.exception("shutdown problem")
    try:
        paths.RUNNING_MARKER.unlink()
    except OSError:
        pass
    primary.release()
    log.info("exit")
    return code


if __name__ == "__main__":
    rc = main()
    logging.shutdown()
    # Hard exit: never linger as a window-less process holding the single-instance
    # lock (state.shutdown() has already saved and closed everything).
    os._exit(int(rc or 0))
