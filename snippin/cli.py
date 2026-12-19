"""Command-line interface for snippin."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from .capture import save_restore_token
from .shortcuts import (
    ensure_default_shortcuts,
    install_shortcuts,
    show_shortcuts,
    uninstall_shortcuts,
)


def _resolve_executable() -> str:
    env_bin = os.environ.get("SNIPPIN_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    if Path("/usr/bin/snippin").is_file():
        return "/usr/bin/snippin"
    which_bin = shutil.which("snippin")
    if which_bin:
        return which_bin
    candidate = Path(__file__).resolve().parent.parent / "bin" / "snippin"
    if candidate.is_file():
        return str(candidate)
    return sys.argv[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="snippin",
        description="轻量级通用截图与悬停贴图工具 (F1 截图 / F3 悬停)",
    )
    parser.add_argument("--version", action="version", version=f"snippin {__version__}")

    sub = parser.add_subparsers(dest="command")
    sub.add_parser("capture", help="开启截图 (默认绑定 F1)")
    sub.add_parser("pin", help="将最近截图或剪贴板图片悬停在桌面 (默认绑定 F3)")
    sub.add_parser("daemon", help="以单实例后台服务启动")
    sub.add_parser("quit", help="退出后台服务并关闭所有悬停贴图")

    p_init = sub.add_parser("init-desktop", help="初始化桌面快捷键并按需启动后台服务")
    p_init.add_argument("--daemon", action="store_true", help="初始化后作为后台单实例常驻")

    p_install = sub.add_parser("install-shortcuts", help="在 GNOME 中绑定 F1/F3 全局快捷键")
    p_install.add_argument("--capture-key", default="F1", help="截图快捷键 (默认: F1)")
    p_install.add_argument("--pin-key", default="F3", help="悬停快捷键 (默认: F3)")

    sub.add_parser("uninstall-shortcuts", help="移除 GNOME 中的 snippin 快捷键")
    sub.add_parser("reset-permission", help="重置 Wayland 屏幕共享记忆，下次按 F1 重新选择屏幕")
    sub.add_parser("status", help="查看当前快捷键绑定状态")

    args = parser.parse_args(argv)
    cmd = args.command or "capture"

    if cmd == "install-shortcuts":
        exe = _resolve_executable()
        if install_shortcuts(exe, capture_binding=args.capture_key, pin_binding=args.pin_key):
            print(
                f"已绑定 GNOME 快捷键: {args.capture_key} -> {exe} capture, "
                f"{args.pin_key} -> {exe} pin"
            )
            return 0
        print("当前桌面环境不支持 GNOME 快捷键自动配置，请手动绑定 F1/F3。", file=sys.stderr)
        return 1

    if cmd == "uninstall-shortcuts":
        uninstall_shortcuts()
        print("已移除 snippin 的 GNOME 快捷键。")
        return 0

    if cmd == "reset-permission":
        save_restore_token(None)
        print("已重置 Wayland 屏幕共享授权记录，下次按 F1 时将重新选择屏幕。")
        return 0

    if cmd == "status":
        info = show_shortcuts()
        if not info:
            print("尚未绑定快捷键。可运行: snippin install-shortcuts")
        else:
            for k, v in info.items():
                print(f"{k}: [{v['binding']}] {v['name']} -> {v['command']}")
        return 0

    if cmd == "init-desktop":
        exe = _resolve_executable()
        ensure_default_shortcuts(exe)
        if not args.daemon:
            return 0
        cmd = "daemon"

    from .app import SnippinApp

    app = SnippinApp()
    return app.run([sys.argv[0], cmd])


if __name__ == "__main__":
    raise SystemExit(main())
