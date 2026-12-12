"""LAN Chat entry point.

    python lanchat/main.py                  normal start
    python lanchat/main.py --profile test2  second profile (e.g. two copies on one PC)
    python lanchat/main.py --loopback       also allow 127.0.0.1 (testing on one PC only)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    # run as a script / frozen exe: make `lanchat` importable as a package
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lanchat import APP_NAME  # noqa: E402
from lanchat.core import protocol as P  # noqa: E402
from lanchat.core.account import Profile, default_downloads, default_root  # noqa: E402


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="LanChat", description=APP_NAME)
    ap.add_argument("--profile", default="", help="profile name (separate login, keys and history)")
    ap.add_argument("--port", type=int, default=P.DEFAULT_TCP_PORT, help="TCP port to listen on")
    ap.add_argument("--loopback", action="store_true", help="allow 127.0.0.1 peers (testing)")
    ap.add_argument("--downloads", default="", help="folder for received files")
    ap.add_argument("--subnets", default="",
                    help="only these office networks, e.g. 10.20.0.0/16,192.168.5.0/24 (recommended)")
    ap.add_argument("--retention-days", default="",
                    help="delete chat messages older than this many days (0 = keep; office policy). "
                         "Default: LANCHAT_RETENTION_DAYS, else 0")
    ap.add_argument("--no-discovery", action="store_true",
                    help="do not broadcast; connect only with Add by IP")
    return ap.parse_args(argv)


def retention_days(value: str) -> int:
    """--retention-days / LANCHAT_RETENTION_DAYS: 0 (keep) or 1..3650 days."""
    raw = (value or os.environ.get("LANCHAT_RETENTION_DAYS", "") or "0").strip()
    if not raw.isascii() or not raw.isdigit() or int(raw) > 3650:
        raise ValueError(f"retention days must be 0 (keep) or 1-3650, not {raw!r}")
    return int(raw)


def log_folder(root: Path, profile: str) -> Path:
    """LANCHAT_LOG_DIR (set by IT) or <profile>/logs. A shared folder gets one sub-folder per
    Windows user and profile, so two writers never share one hash chain."""
    base = os.environ.get("LANCHAT_LOG_DIR", "").strip()
    if not base:
        return root / "logs"
    user = "".join(ch for ch in os.environ.get("USERNAME", "user") if ch.isalnum() or ch in "._-") or "user"
    return Path(base) / f"{user}_{profile or 'default'}"


def main(argv=None) -> int:
    args = parse_args(argv)
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    from lanchat.core.node import Node
    from lanchat.core.store import Store
    from lanchat.ui.login import LoginDialog, SetupDialog
    from lanchat.ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")

    from lanchat.core import netfilter
    try:
        netfilter.set_office_subnets(args.subnets or os.environ.get("LANCHAT_SUBNETS", ""))
    except ValueError as e:
        QMessageBox.critical(None, APP_NAME, f"--subnets: {e}")
        return 2
    try:
        keep_days = retention_days(args.retention_days)
    except ValueError as e:
        QMessageBox.critical(None, APP_NAME, f"--retention-days: {e}")
        return 2

    root = default_root(args.profile)
    root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(root / "instance.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, "LAN Chat is already running for this profile.")
        return 0

    from lanchat import VERSION
    from lanchat.core import audit, notice, sysuser
    logdir = log_folder(root, args.profile)
    seclog = audit.SecurityLog(logdir, audit.keep_days_from_env())
    if not seclog.ok:
        QMessageBox.warning(None, APP_NAME, f"The security log folder cannot be written:\n{logdir}\n"
                                            "Please tell IT. LAN Chat will still start.")

    try:
        profile = Profile(root)
    except (OSError, ValueError) as e:          # wrong Windows user, or a damaged account.bin
        seclog.event("profile_open_failed", error=type(e).__name__)
        QMessageBox.critical(None, APP_NAME, f"Cannot open the profile (wrong Windows user?):\n{e}")
        return 1
    profile.audit = seclog
    if profile.exists():
        seclog.who = profile.mobile
    seclog.event("app_start", version=VERSION, windows_login=sysuser.sam_user(),
                 profile=args.profile or "default", subnets=args.subnets or os.environ.get("LANCHAT_SUBNETS", ""),
                 discovery=not args.no_discovery, retention_days=keep_days)
    dlg = LoginDialog(profile) if profile.exists() else SetupDialog(profile)
    if dlg.exec() != QDialog.DialogCode.Accepted or not profile.exists():
        seclog.event("app_stop", reason="login_cancelled")
        return 0
    seclog.who = profile.mobile

    # the display name always follows the Windows account (renamed account, old profile)
    if profile.name != sysuser.system_name():
        profile.set_name(sysuser.system_name())

    store = Store(root / "history.db", profile.data_key())
    rules = notice.notice_text(keep_days, str(logdir))
    if not notice.accepted(store, rules):
        from lanchat.ui.notice import NoticeDialog
        if NoticeDialog(rules).exec() != QDialog.DialogCode.Accepted:
            seclog.event("notice_declined", notice_sha256=notice.notice_hash(rules))
            store.close()
            return 0
        notice.mark_accepted(store, rules, P.now_ms())
        seclog.event("notice_accepted", notice_sha256=notice.notice_hash(rules))

    node = Node(profile.identity(), profile.name, store, root,
                Path(args.downloads) if args.downloads else default_downloads(),
                tcp_port=args.port, allow_loopback=args.loopback, discovery=not args.no_discovery,
                login=sysuser.sam_user(), audit=seclog, retention_days=keep_days)
    win = MainWindow(node, profile)
    win.notice_text = rules
    win.show()
    try:
        node.start()
    except OSError as e:
        seclog.event("network_start_failed", error=str(e))
        QMessageBox.critical(win, APP_NAME, f"Cannot start networking:\n{e}")
        return 1
    seclog.event("network_started", tcp_port=node.tcp_port)
    try:
        return app.exec()
    finally:
        seclog.event("app_stop", reason="quit")
        node.stop()
        store.close()
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())
