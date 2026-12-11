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
    ap.add_argument("--no-discovery", action="store_true",
                    help="do not broadcast; connect only with Add by IP")
    return ap.parse_args(argv)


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

    root = default_root(args.profile)
    root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(root / "instance.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, "LAN Chat is already running for this profile.")
        return 0

    try:
        profile = Profile(root)
    except (OSError, ValueError) as e:          # wrong Windows user, or a damaged account.bin
        QMessageBox.critical(None, APP_NAME, f"Cannot open the profile (wrong Windows user?):\n{e}")
        return 1
    dlg = LoginDialog(profile) if profile.exists() else SetupDialog(profile)
    if dlg.exec() != QDialog.DialogCode.Accepted or not profile.exists():
        return 0

    # the display name always follows the Windows account (renamed account, old profile)
    from lanchat.core import sysuser
    if profile.name != sysuser.system_name():
        profile.set_name(sysuser.system_name())

    store = Store(root / "history.db", profile.data_key())
    node = Node(profile.identity(), profile.name, store, root,
                Path(args.downloads) if args.downloads else default_downloads(),
                tcp_port=args.port, allow_loopback=args.loopback, discovery=not args.no_discovery,
                login=sysuser.sam_user())
    win = MainWindow(node, profile)
    win.show()
    try:
        node.start()
    except OSError as e:
        QMessageBox.critical(win, APP_NAME, f"Cannot start networking:\n{e}")
        return 1
    try:
        return app.exec()
    finally:
        node.stop()
        store.close()
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())
