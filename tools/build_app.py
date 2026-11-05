#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 apkmgr 打包成 macOS 的 .app（无需 Xcode / py2app，纯文件组装）。"""
import os
import plistlib
import shutil
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)      # 仓库根目录
OUT = os.path.join(os.path.dirname(HERE), "build")
APP_NAME = "APK Manager"

sys.path.insert(0, HERE)
from make_icon import build_icns  # noqa: E402

def _read_version():
    ns = {}
    exec(open(os.path.join(SRC, "core", "version.py"), encoding="utf-8").read(), ns)
    return ns


_VNS = _read_version()
VERSION, AUTHOR, HOMEPAGE = _VNS["VERSION"], _VNS["AUTHOR"], _VNS["HOMEPAGE"]

LAUNCHER = r'''#!/bin/bash
# APK Manager —— .app 启动器
# 从 Finder 双击时 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin，所以这里只用绝对路径找 Python，
# 不依赖终端里的 PATH。找到后 exec 过去，挑端口、开窗口、单实例都由 Python 处理。
BUNDLE="$(cd "$(dirname "$0")/../.." && pwd)"
RES="$BUNDLE/Contents/Resources"
LOGDIR="$HOME/Library/Logs"
LOG="$LOGDIR/APK安装管家.log"
mkdir -p "$LOGDIR"

PY=""
# 完整版：.app 里自带 Apple 芯片用的 Python。先做一次极轻的试启动确认它能运行（比如没被系统拦下），
# 不行就记日志、照旧去找系统里的 Python。Intel Mac 跳过它。指定了 APKMGR_PYTHON 时以它为准。
BPY="$RES/python/bin/python3.12"
if [ -z "$APKMGR_PYTHON" ] && [ -x "$BPY" ]; then
  if [ "$(uname -m 2>/dev/null)" = "arm64" ]; then
    if "$BPY" -S -c '' >/dev/null 2>&1; then
      PY="$BPY"
    else
      { echo "[$(date '+%Y-%m-%d %H:%M:%S')] launcher: bundled python could not start, falling back"; } >>"$LOG" 2>/dev/null
    fi
  fi
fi
[ -z "$PY" ] && for c in \
  "$APKMGR_PYTHON" \
  "$HOME/Library/Application Support/APK安装管家/python/bin/python3.12" \
  /opt/homebrew/bin/python3 \
  /usr/local/bin/python3 \
  /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
  "$HOME/.pyenv/shims/python3"
do
  [ -n "$c" ] && [ -x "$c" ] && PY="$c" && break
done
# /usr/bin/python3 在没装 Xcode 命令行工具时只是一个占位程序，运行它会弹安装框；
# 先确认命令行工具确实装了再用它。
if [ -z "$PY" ] && [ -x /usr/bin/python3 ] && /usr/bin/xcode-select -p >/dev/null 2>&1; then
  PY=/usr/bin/python3
fi

{ echo "[$(date '+%Y-%m-%d %H:%M:%S')] launcher: bundle=$BUNDLE python=${PY:-<none>}"; } >>"$LOG" 2>/dev/null

if [ -z "$PY" ]; then
  # 没有可用的 Python：提示，并可一键运行「运行环境检测与自动安装」（tools/setup_mac.command）
  SETUP="$RES/tools/setup_mac.command"
  ONELINER="curl -fsSL https://raw.githubusercontent.com/NegiGao/apk-manager-for-mac/main/tools/setup_mac.command | bash"
  ANS="$(/usr/bin/osascript -e 'display alert "APK Manager: Python 3 not found / 未找到 Python 3 / Python 3 が見つかりません" message "自动安装：下载独立版 Python（缺 adb 时一并下载官方 platform-tools），只给本程序用，不需要管理员密码。
自動インストール：独立版 Python（adb がなければ公式 platform-tools も）を本アプリ専用に入れます。管理者パスワード不要。
Auto install: downloads a standalone Python (and official platform-tools if adb is missing) for this app only. No admin password.

Or install yourself / 或自行安装 / 手動: brew install python · python.org" as critical buttons {"Cancel / 取消", "Auto install / 自动安装"} default button 2' 2>/dev/null)"
  case "$ANS" in
    *"Auto install"*)
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] launcher: user chose auto install -> $SETUP" >>"$LOG" 2>/dev/null
      if ! /usr/bin/osascript -e 'on run argv' \
             -e 'tell application "Terminal" to do script ("bash " & quoted form of (item 1 of argv))' \
             -e 'tell application "Terminal" to activate' -e 'end run' "$SETUP" >/dev/null 2>&1; then
        printf '%s' "$ONELINER" | /usr/bin/pbcopy 2>/dev/null
        /usr/bin/osascript -e 'display alert "APK Manager" message "无法自动打开「终端」。安装命令已复制，请打开「终端」粘贴并回车。
「ターミナル」を開けませんでした。コマンドをコピーしたので、ターミナルに貼り付けて Enter を押してください。
Could not open Terminal. The install command is copied — paste it into Terminal and press Return."' >/dev/null 2>&1
      fi
      ;;
  esac
  exit 1
fi

cd "$RES" || exit 1
exec "$PY" app.py --app-mode >>"$LOG" 2>&1
'''



def build():
    app = os.path.join(OUT, APP_NAME + ".app")
    if os.path.isdir(app):
        shutil.rmtree(app)
    macos = os.path.join(app, "Contents", "MacOS")
    res = os.path.join(app, "Contents", "Resources")
    os.makedirs(macos)
    os.makedirs(res)

    # 代码
    for name in ("app.py", "README.md", "README.ja.md", "README.zh-CN.md", "LICENSE"):
        src = os.path.join(SRC, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(res, name))
    os.makedirs(os.path.join(res, "tools"), exist_ok=True)
    for t in ("mac_diagnose.sh", "setup_mac.command"):
        shutil.copy2(os.path.join(SRC, "tools", t), os.path.join(res, "tools", t))
        os.chmod(os.path.join(res, "tools", t), 0o755)
    os.makedirs(os.path.join(res, "docs"), exist_ok=True)
    shutil.copy2(os.path.join(SRC, "docs", "MAC_ACCEPTANCE.md"), os.path.join(res, "docs", "MAC_ACCEPTANCE.md"))
    for folder in ("core", "web"):
        shutil.copytree(os.path.join(SRC, folder), os.path.join(res, folder),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    # 预编译字节码，省掉每次启动的编译开销（bundle 目录通常不可写）
    import compileall
    compileall.compile_dir(os.path.join(res, "core"), quiet=1, force=True)
    compileall.compile_file(os.path.join(res, "app.py"), quiet=1, force=True)

    # 图标
    build_icns(os.path.join(res, "app.icns"))

    # 启动器
    launcher = os.path.join(macos, "launcher")
    with open(launcher, "w", encoding="utf-8") as f:
        f.write(LAUNCHER)
    os.chmod(launcher, os.stat(launcher).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    info = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": "local.apk.installer",
        "CFBundleExecutable": "launcher",
        "CFBundleIconFile": "app.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "CFBundleInfoDictionaryVersion": "6.0",
        "LSMinimumSystemVersion": "10.13",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHumanReadableCopyright": "© 2026 %s · %s" % (AUTHOR, HOMEPAGE),
        "CFBundleGetInfoString": "APK Manager %s · %s · %s" % (VERSION, AUTHOR, HOMEPAGE),
    }
    with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump(info, f)

    with open(os.path.join(app, "Contents", "PkgInfo"), "w") as f:
        f.write("APPL????")
    return app


# ---------------------------------------------------------------------------
# 内置 Python（完整版）：python-build-standalone 的 aarch64-apple-darwin install_only_stripped 包解压后的 python/ 目录
RUNTIME_DROP = [
    "include", "share", "lib/pkgconfig",
    "lib/tcl*", "lib/tk*", "lib/itcl*", "lib/thread*", "lib/libtcl*", "lib/libtk*",
    "lib/libpython3.12.dylib",                  # bin/python3.12 是静态链接的，不加载它（重复的 18 MB）
    "lib/python3.12/idlelib", "lib/python3.12/tkinter", "lib/python3.12/turtledemo",
    "lib/python3.12/ensurepip", "lib/python3.12/lib2to3", "lib/python3.12/pydoc_data",
    "lib/python3.12/test", "lib/python3.12/site-packages", "lib/python3.12/config-3.12-darwin",
    "lib/python3.12/lib-dynload/_tkinter*", "lib/python3.12/turtle.py",
]


def add_runtime(res, runtime, pyc_python, source_note=""):
    """把内置 Python 放进 Resources/python，只留程序用得到的部分，并用 3.12 预编译全部字节码。"""
    import glob
    import subprocess
    dest = os.path.join(res, "python")
    shutil.copytree(runtime, dest, symlinks=True)
    for g in RUNTIME_DROP:
        for p in glob.glob(os.path.join(dest, g)):
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
    bindir = os.path.join(dest, "bin")
    for n in os.listdir(bindir):                  # 只留解释器本体
        if n != "python3.12":
            os.remove(os.path.join(bindir, n))
    for dp, ds, fs in os.walk(dest, topdown=False):  # 不留符号链接（ZIP 里不放链接）和原包旧字节码
        for n in fs + ds:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                os.remove(p)
            elif n == "__pycache__":
                shutil.rmtree(p)
    with open(os.path.join(dest, "RUNTIME.txt"), "w", encoding="utf-8") as f:
        f.write("Bundled Python runtime for Apple Silicon Macs (arm64).\n"
                "Source: python-build-standalone (https://github.com/astral-sh/python-build-standalone)\n"
                "%s\n"
                "License: Python Software Foundation License; see lib/python3.12/LICENSE.txt\n"
                "Trimmed for APK Manager: no Tk/IDLE/pip/headers/tests.\n" % source_note)
    ver = subprocess.run([pyc_python, "-c", "import sys;print('%d.%d' % sys.version_info[:2])"],
                         capture_output=True, text=True).stdout.strip()
    if ver != "3.12":
        raise SystemExit("--pyc-python 必须是 Python 3.12（现在是 %r）" % ver)
    # 字节码统一用 3.12、unchecked-hash 方式生成：不看源文件时间戳，ZIP 解压后时间变了也照样有效
    shutil.rmtree(os.path.join(res, "core", "__pycache__"), ignore_errors=True)
    shutil.rmtree(os.path.join(res, "__pycache__"), ignore_errors=True)
    targets = [os.path.join(dest, "lib", "python3.12"), os.path.join(res, "core"), os.path.join(res, "app.py")]
    r = subprocess.run([pyc_python, "-m", "compileall", "-q", "-f", "-j", "0",
                        "--invalidation-mode", "unchecked-hash"] + targets, capture_output=True, text=True)
    if r.returncode != 0:
        # 少数故意写成旧语法的文件（如 lib2to3 测试数据）会编译失败；已删掉，所以这里应为 0
        raise SystemExit("预编译失败：%s" % (r.stderr or r.stdout)[-800:])
    return dest


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="打包 APK Manager.app")
    ap.add_argument("--python-runtime", help="完整版：python-build-standalone（3.12, aarch64-apple-darwin）解压后的 python 目录")
    ap.add_argument("--pyc-python", help="用来预编译字节码的 Python 3.12（构建机上的）")
    ap.add_argument("--runtime-note", default="", help="写进 RUNTIME.txt 的来源说明（版本、发布号、SHA-256）")
    a = ap.parse_args()
    out = build()
    if a.python_runtime:
        if not a.pyc_python:
            raise SystemExit("--python-runtime 需要同时给 --pyc-python")
        add_runtime(os.path.join(out, "Contents", "Resources"), a.python_runtime, a.pyc_python, a.runtime_note)
    print(out)
