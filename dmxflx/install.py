#!/usr/bin/env python3
"""Install terminal-less app launchers and optional auto-start on macOS and Windows.

- macOS: creates ``~/Applications/DMXFLX.app`` (``LSUIElement = true``, menu bar
  only, no Dock icon, no Terminal window) and optionally installs a Login
  LaunchAgent (``~/Library/LaunchAgents/com.dmxflx.bridge.plist``).
- Windows: creates a console-less Start Menu shortcut (via ``pythonw.exe`` /
  ``pyw.exe``), optional Desktop shortcut, and optional Startup folder shortcut
  for automatic launch in the bottom-right system tray at login.
"""

from __future__ import annotations

import argparse
import os
import platform
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

APP_NAME = "DMXFLX"
BUNDLE_ID = "com.dmxflx.bridge"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _install_macos(autostart: bool, system_apps: bool, launch: bool) -> int:
    apps_dir = Path("/Applications") if system_apps else (Path.home() / "Applications")
    app_dir = apps_dir / f"{APP_NAME}.app"
    contents = app_dir / "Contents"
    macos_dir = contents / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=True)

    python_exe = sys.executable
    repo_root = _repo_root()
    log_path = Path.home() / "Library" / "Logs" / "dmxflx.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    info_plist = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": "DMXFLX Art-Net Bridge",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleVersion": "0.1.0",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleExecutable": APP_NAME,
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "12.0",
        "LSUIElement": True,  # Menu bar only (no Dock icon, no Terminal window)
        "NSHighResolutionCapable": True,
    }
    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump(info_plist, f)

    launcher_script = (
        "#!/bin/sh\n"
        f"export PYTHONPATH={shlex.quote(str(repo_root))}\"${{PYTHONPATH:+:$PYTHONPATH}}\"\n"
        f"exec {shlex.quote(python_exe)} -m dmxflx.tray >> {shlex.quote(str(log_path))} 2>&1\n"
    )
    launcher_path = macos_dir / APP_NAME
    launcher_path.write_text(launcher_script, encoding="utf-8")
    launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    print(f"[macOS] Installed menu bar app: {app_dir}")
    print(f"[macOS] Logs: {log_path}")

    agent_path = Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"
    if autostart:
        agent_path.parent.mkdir(parents=True, exist_ok=True)
        agent_plist = {
            "Label": BUNDLE_ID,
            "ProgramArguments": [str(launcher_path)],
            "RunAtLoad": True,
            "KeepAlive": False,
            "StandardOutPath": str(log_path),
            "StandardErrorPath": str(log_path),
        }
        with agent_path.open("wb") as f:
            plistlib.dump(agent_plist, f)
        subprocess.run(["launchctl", "unload", str(agent_path)], capture_output=True)
        subprocess.run(["launchctl", "load", str(agent_path)], capture_output=True)
        print(f"[macOS] Enabled login auto-start: {agent_path}")

    if launch:
        subprocess.Popen(["open", str(app_dir)])
        print(f"[macOS] Launched {APP_NAME}.app (check the top menu bar).")

    return 0


def _uninstall_macos(system_apps: bool) -> int:
    apps_dir = Path("/Applications") if system_apps else (Path.home() / "Applications")
    app_dir = apps_dir / f"{APP_NAME}.app"
    agent_path = Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"

    if agent_path.exists():
        subprocess.run(["launchctl", "unload", str(agent_path)], capture_output=True)
        agent_path.unlink()
        print(f"[macOS] Removed LaunchAgent: {agent_path}")
    if app_dir.exists():
        shutil.rmtree(app_dir)
        print(f"[macOS] Removed app bundle: {app_dir}")
    return 0


def _find_pythonw() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    if candidate.exists():
        return str(candidate)
    pyw = shutil.which("pyw.exe") or shutil.which("pythonw.exe")
    return pyw or str(exe)


def _create_windows_shortcut(shortcut_path: Path, target: str, arguments: str, workdir: str) -> None:
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    ps_escape = lambda s: s.replace("'", "''")
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{ps_escape(str(shortcut_path))}'); "
        f"$sc.TargetPath = '{ps_escape(target)}'; "
        f"$sc.Arguments = '{ps_escape(arguments)}'; "
        f"$sc.WorkingDirectory = '{ps_escape(workdir)}'; "
        "$sc.Description = 'AlphaTheta DDJ-FLX10 Art-Net DMX512 Bridge'; "
        "$sc.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
    )


def _install_windows(autostart: bool, desktop: bool, launch: bool) -> int:
    pythonw = _find_pythonw()
    repo_root = _repo_root()
    pyw_entry = repo_root / "dmxflx_tray.pyw"
    arguments = f'"{pyw_entry}"' if pyw_entry.exists() else "-m dmxflx.tray"

    appdata = Path(os.environ.get("APPDATA", Path.home()))
    start_menu_lnk = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"
    _create_windows_shortcut(start_menu_lnk, pythonw, arguments, str(repo_root))
    print(f"[Windows] Created Start Menu shortcut: {start_menu_lnk}")

    if desktop:
        desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
        _create_windows_shortcut(desktop_lnk, pythonw, arguments, str(repo_root))
        print(f"[Windows] Created Desktop shortcut: {desktop_lnk}")

    if autostart:
        startup_lnk = (
            appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{APP_NAME}.lnk"
        )
        _create_windows_shortcut(startup_lnk, pythonw, arguments, str(repo_root))
        print(f"[Windows] Enabled Windows login auto-start: {startup_lnk}")

    if launch:
        cmd = [pythonw, str(pyw_entry)] if pyw_entry.exists() else [pythonw, "-m", "dmxflx.tray"]
        subprocess.Popen(cmd, cwd=str(repo_root))
        print("[Windows] Launched DMXFLX in the system tray (bottom-right notification area).")

    return 0


def _uninstall_windows() -> int:
    appdata = Path(os.environ.get("APPDATA", Path.home()))
    targets = [
        appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk",
        appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{APP_NAME}.lnk",
        Path.home() / "Desktop" / f"{APP_NAME}.lnk",
    ]
    for lnk in targets:
        if lnk.exists():
            lnk.unlink()
            print(f"[Windows] Removed shortcut: {lnk}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install/uninstall terminal-less DMXFLX tray launcher and optional auto-start"
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="Start DMXFLX automatically at login (macOS LaunchAgent / Windows Startup)",
    )
    parser.add_argument(
        "--system",
        action="store_true",
        help="macOS only: install into /Applications instead of ~/Applications",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Windows only: also create a Desktop shortcut",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        help="Launch the tray app immediately after installing",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove installed app bundle / shortcuts and auto-start entries",
    )
    args = parser.parse_args(argv)

    system = platform.system()
    if system == "Darwin":
        if args.uninstall:
            return _uninstall_macos(system_apps=args.system)
        return _install_macos(autostart=args.autostart, system_apps=args.system, launch=args.launch)
    if system == "Windows":
        if args.uninstall:
            return _uninstall_windows()
        return _install_windows(autostart=args.autostart, desktop=args.desktop, launch=args.launch)

    print(f"Launcher installer is only needed on macOS and Windows (detected: {system}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
