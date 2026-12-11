"""Create a group, or (admin) rename it and add/remove members."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

from ..core.node import Node


class GroupDialog(QDialog):
    def __init__(self, node: Node, gid: str | None = None, parent=None):
        super().__init__(parent)
        self.node = node
        self.gid = gid
        self.result_gid: str | None = None
        g = node.group(gid) if gid else None
        self.group = g
        is_admin = g is None or g.get("admin") == node.me.mobile
        self.setWindowTitle("New group" if g is None else f"Group - {g['name']}")
        self.resize(420, 520)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Group name:"))
        self.name = QLineEdit(g["name"] if g else "")
        self.name.setMaxLength(64)
        self.name.setEnabled(is_admin)
        row.addWidget(self.name)
        lay.addLayout(row)
        if g is not None:
            admin = g.get("admin")
            adm = QLabel(f"Admin: {node.peer_name(admin) if admin else 'unknown (not synced yet)'}")
            adm.setTextFormat(Qt.TextFormat.PlainText)
            lay.addWidget(adm)
        lay.addWidget(QLabel("Members (tick to include):" if is_admin else "Members:"))
        self.list = QListWidget()
        lay.addWidget(self.list)
        members = set(g["members"]) if g else {node.me.mobile}
        people = {c["mobile"]: c for c in node.contacts()}
        for m in members:
            people.setdefault(m, {"mobile": m, "name": node.peer_name(m), "online": node.is_online(m)})
        for m, c in sorted(people.items(), key=lambda kv: (kv[0] != node.me.mobile,
                                                            (kv[1].get("name") or kv[0]).lower())):
            label = "You" if m == node.me.mobile else f"{c.get('name') or m}  ({m})"
            if m != node.me.mobile and c.get("online"):
                label += "  • online"
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, m)
            if is_admin and m != node.me.mobile:
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if m in members else Qt.CheckState.Unchecked)
            elif m not in members:
                continue
            self.list.addItem(it)
        if is_admin:
            hint = QLabel("Colleagues appear here after LAN Chat has seen them on the network.")
            hint.setStyleSheet("color:#888; font-size:9pt;")
            hint.setWordWrap(True)
            lay.addWidget(hint)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close if not is_admin else
                                QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _checked(self) -> list[str]:
        out = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            m = it.data(Qt.ItemDataRole.UserRole)
            if m == self.node.me.mobile:
                continue
            if it.checkState() == Qt.CheckState.Checked:
                out.append(m)
        return out

    def _save(self):
        chosen = self._checked()
        try:
            if self.group is None:
                if not chosen:
                    raise ValueError("Pick at least one member.")
                g = self.node.create_group(self.name.text(), chosen)
            else:
                g = self.group
                cur = set(g["members"]) - {self.node.me.mobile}
                add = [m for m in chosen if m not in cur]
                remove = [m for m in cur if m not in chosen]
                if self.name.text().strip() != g["name"]:
                    g = self.node.rename_group(g["id"], self.name.text())
                if add:
                    g = self.node.add_members(g["id"], add)
                if remove:
                    g = self.node.remove_members(g["id"], remove)
            self.result_gid = g["id"]
        except ValueError as e:
            QMessageBox.warning(self, "Group", str(e))
            return
        self.accept()
