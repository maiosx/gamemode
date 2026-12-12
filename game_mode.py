"""
Game Mode - closes your other running apps and opens the Windows Start menu.

Requirements:  pip install PyQt6 psutil
Run:           pythonw game_mode.py
Build an exe:  pip install pyinstaller
               pyinstaller --noconsole --onefile --name "Game Mode" game_mode.py
"""
import sys
import os
import json
import time
import ctypes
import subprocess
from ctypes import wintypes

import psutil
import winreg
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QCheckBox, QListWidget, QPlainTextEdit, QInputDialog, QMessageBox,
)

APP_NAME = "Game Mode"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "GameMode")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
CLOSED_PATH = os.path.join(CONFIG_DIR, "closed_apps.json")

# Never touched, regardless of the user's list.
ALWAYS_PROTECTED = {
    "explorer.exe", "dwm.exe", "csrss.exe", "winlogon.exe", "taskmgr.exe",
    "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "textinputhost.exe", "applicationframehost.exe", "sihost.exe", "ctfmon.exe",
    "python.exe", "pythonw.exe", "game mode.exe", "gamemode.exe",
}

DEFAULT_CONFIG = {
    "protected": ["steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe"],
    "open_start_menu": True,
    "autostart": False,
    "activate_on_launch": False,
}

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
WM_CLOSE = 0x0010


# ---------------------------------------------------------------- config
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def set_autostart(enabled):
    if getattr(sys, "frozen", False):
        cmd = f'"{sys.executable}"'
    else:
        pyw = sys.executable.replace("python.exe", "pythonw.exe")
        cmd = f'"{pyw}" "{os.path.abspath(__file__)}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "GameMode", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, "GameMode")
            except FileNotFoundError:
                pass


# ---------------------------------------------------------------- process logic
def visible_windows():
    """Return {pid: [hwnd, ...]} for visible, non-cloaked top-level windows with a title."""
    result = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            cloaked = ctypes.c_int(0)
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if not cloaked.value:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                result.setdefault(pid.value, []).append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return result


def find_targets(user_protected):
    """Work out which processes to close. Returns (processes, windows_by_pid)."""
    protected = ALWAYS_PROTECTED | {p.lower() for p in user_protected}
    windows_dir = os.environ.get("SystemRoot", r"C:\Windows").lower()
    me = psutil.Process()
    my_user = me.username()
    windows = visible_windows()

    target_names = set()
    for pid in windows:
        if pid == me.pid:
            continue
        try:
            p = psutil.Process(pid)
            name = p.name().lower()
            exe = (p.exe() or "").lower()
            if name in protected or exe.startswith(windows_dir) or p.username() != my_user:
                continue
            target_names.add(name)
        except (psutil.Error, OSError):
            continue

    # Include helper processes of the same app (e.g. browser child processes).
    targets = []
    for p in psutil.process_iter(["pid", "name", "username"]):
        try:
            if (p.info["pid"] != me.pid
                    and (p.info["name"] or "").lower() in target_names
                    and p.info["username"] == my_user):
                targets.append(p)
        except (psutil.Error, OSError):
            continue
    return targets, windows


def close_processes(targets, windows, app=None, grace_seconds=4.0):
    """Ask nicely (WM_CLOSE), wait, then force-kill what's left. Returns (closed, forced)."""
    for p in targets:
        for hwnd in windows.get(p.pid, []):
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    deadline = time.time() + grace_seconds
    alive = targets
    while alive and time.time() < deadline:
        alive = [p for p in alive if p.is_running()]
        if app:
            app.processEvents()
        time.sleep(0.15)

    alive = [p for p in alive if p.is_running()]
    for p in alive:
        try:
            p.kill()
        except (psutil.Error, OSError):
            pass
    psutil.wait_procs(alive, timeout=2)
    return len(targets) - len(alive), len(alive)


def snapshot_apps(targets):
    """Record how to relaunch each app (taken BEFORE closing). Only top-level
    processes are saved, so a browser's helper processes aren't relaunched."""
    target_pids = {p.pid for p in targets}
    entries, seen = [], set()
    for p in targets:
        try:
            if p.ppid() in target_pids:
                continue  # a helper of another closed process
            exe = p.exe()
            cmdline = p.cmdline()
            if not exe or not cmdline:
                continue
            key = (exe.lower(), tuple(cmdline))
            if key in seen:
                continue
            seen.add(key)
            try:
                cwd = p.cwd()
            except (psutil.Error, OSError):
                cwd = None
            entries.append({"exe": exe, "cmdline": cmdline, "cwd": cwd})
        except (psutil.Error, OSError):
            continue
    return entries


def save_closed(entries):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CLOSED_PATH, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2)


def load_closed():
    try:
        with open(CLOSED_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def restore_apps(entries):
    """Relaunch saved apps. Returns (launched, skipped, failed) counts."""
    running_exes = set()
    for p in psutil.process_iter(["exe"]):
        if p.info["exe"]:
            running_exes.add(p.info["exe"].lower())

    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    launched = skipped = failed = 0
    for e in entries:
        if e["exe"].lower() in running_exes:
            skipped += 1  # already running (e.g. you reopened it yourself)
            continue
        cwd = e["cwd"] if e.get("cwd") and os.path.isdir(e["cwd"]) else None
        for cmd in (e["cmdline"], [e["exe"]]):
            try:
                subprocess.Popen(cmd, cwd=cwd, creationflags=flags, close_fds=True)
                launched += 1
                break
            except (OSError, ValueError):
                continue
        else:
            failed += 1
    return launched, skipped, failed


def open_start_menu():
    VK_LWIN, KEYEVENTF_KEYUP = 0x5B, 0x0002
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)


# ---------------------------------------------------------------- UI
class GameMode(QWidget):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.setWindowTitle(APP_NAME)
        self.resize(460, 560)

        layout = QVBoxLayout(self)
        title = QLabel(APP_NAME)
        title.setStyleSheet("font-size: 26px; font-weight: 600;")
        sub = QLabel("Closes your other apps, then opens the Start menu.")
        sub.setStyleSheet("color: gray;")
        layout.addWidget(title)
        layout.addWidget(sub)

        self.activate_btn = QPushButton("Activate Game Mode")
        self.activate_btn.setMinimumHeight(52)
        self.activate_btn.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.activate_btn.clicked.connect(lambda: self.activate(confirm=True))
        layout.addWidget(self.activate_btn)

        self.restore_btn = QPushButton()
        self.restore_btn.setMinimumHeight(40)
        self.restore_btn.clicked.connect(self.restore)
        layout.addWidget(self.restore_btn)
        self.refresh_restore_btn()

        preview_btn = QPushButton("Preview what will be closed")
        preview_btn.clicked.connect(self.preview)
        layout.addWidget(preview_btn)

        self.cb_start = QCheckBox("Open the Start menu after closing apps")
        self.cb_start.setChecked(self.cfg["open_start_menu"])
        self.cb_autostart = QCheckBox("Start Game Mode with Windows")
        self.cb_autostart.setChecked(self.cfg["autostart"])
        self.cb_launch = QCheckBox("Activate automatically when Game Mode launches")
        self.cb_launch.setChecked(self.cfg["activate_on_launch"])
        for cb in (self.cb_start, self.cb_autostart, self.cb_launch):
            cb.toggled.connect(self.save_settings)
            layout.addWidget(cb)

        layout.addWidget(QLabel("Protected apps (never closed):"))
        self.list = QListWidget()
        self.list.addItems(self.cfg["protected"])
        layout.addWidget(self.list, 1)

        row = QHBoxLayout()
        add_btn, rm_btn = QPushButton("Add…"), QPushButton("Remove")
        add_btn.clicked.connect(self.add_protected)
        rm_btn.clicked.connect(self.remove_protected)
        row.addWidget(add_btn)
        row.addWidget(rm_btn)
        layout.addLayout(row)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        layout.addWidget(self.log)

        if "--activate" in sys.argv or self.cfg["activate_on_launch"]:
            QTimer.singleShot(1500, lambda: self.activate(confirm=False))

    # -- settings
    def save_settings(self):
        self.cfg["open_start_menu"] = self.cb_start.isChecked()
        self.cfg["autostart"] = self.cb_autostart.isChecked()
        self.cfg["activate_on_launch"] = self.cb_launch.isChecked()
        self.cfg["protected"] = [self.list.item(i).text() for i in range(self.list.count())]
        save_config(self.cfg)
        try:
            set_autostart(self.cfg["autostart"])
        except OSError as e:
            self.say(f"Couldn't update startup entry: {e}")

    def add_protected(self):
        name, ok = QInputDialog.getText(self, "Protect an app", "Process name (e.g. mygame.exe):")
        if ok and name.strip():
            self.list.addItem(name.strip().lower())
            self.save_settings()

    def remove_protected(self):
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self.save_settings()

    def say(self, text):
        self.log.appendPlainText(text)

    # -- restore
    def refresh_restore_btn(self):
        n = len(load_closed())
        self.restore_btn.setText(f"Restore closed apps ({n})" if n else "Restore closed apps")
        self.restore_btn.setEnabled(n > 0)

    def restore(self):
        entries = load_closed()
        if not entries:
            return
        launched, skipped, failed = restore_apps(entries)
        save_closed([])  # list is spent once restored
        self.refresh_restore_btn()
        msg = f"Restored {launched} app(s)."
        if skipped:
            msg += f" {skipped} already running."
        if failed:
            msg += f" {failed} couldn't be relaunched."
        self.say(msg)

    # -- actions
    def names(self, targets):
        return sorted({(p.name() if p.is_running() else "?") for p in targets})

    def preview(self):
        targets, _ = find_targets(self.cfg["protected"])
        names = self.names(targets)
        self.say("Would close: " + (", ".join(names) if names else "nothing"))

    def activate(self, confirm=True):
        targets, windows = find_targets(self.cfg["protected"])
        names = self.names(targets)
        if not names:
            self.say("Nothing to close.")
        else:
            if confirm:
                reply = QMessageBox.question(
                    self, APP_NAME,
                    "Close these apps?\n\n" + "\n".join(names) +
                    "\n\nUnsaved work in apps that don't close on request will be lost.",
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
            save_closed(snapshot_apps(targets))  # must happen before anything is closed
            self.refresh_restore_btn()
            closed, forced = close_processes(targets, windows, QApplication.instance())
            self.say(f"Closed {closed} process(es); {forced} could not be closed.")
        if self.cb_start.isChecked():
            self.showMinimized()
            QTimer.singleShot(400, open_start_menu)


def main():
    if sys.platform != "win32":
        print("Game Mode only runs on Windows.")
        return
    app = QApplication(sys.argv)
    w = GameMode()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
