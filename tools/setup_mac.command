#!/bin/bash
# APK Manager —— 运行环境检测与自动安装（Python 3 / adb）
#
# 一行命令（不用先下载本工具）：
#   curl -fsSL https://raw.githubusercontent.com/NegiGao/apk-manager-for-mac/main/tools/setup_mac.command | bash
#
# 做什么：
#   1. 检测 APK Manager 能用的 Python 3 和 adb（与程序自己的查找顺序一致）。
#   2. 缺哪个，列出官方下载链接，确认后自动下载、校验并装好：
#        Python → python-build-standalone 的独立版（固定版本 + SHA-256 校验）
#        adb    → Google 官方 platform-tools
#      都装在 ~/Library/Application Support/APK安装管家/ 下，只给 APK Manager 用：
#      不需要管理员密码，不改系统 Python、不改 PATH、不改 shell 配置。
#   3. 不启动、不重启、不结束任何 adb 服务（只运行 `adb version` 确认能用）。
#
# 选项：
#   --check   只检测并显示链接，不下载
#   --yes     不再询问，直接安装缺少的部分
#
# 退出码：0 = 都齐了（或已装好）；1 = 仍有缺少；2 = 下载或校验失败
set -u

PBS_TAG="20261026"
PBS_PY="3.12.16"
PBS_SHA_ARM64="353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e"
PBS_SHA_X64="37c38fda76fec1fbf310adcbafb7f0d96af13b5511bf8ea954c3aa8eec185734"
ADB_URL="${APKMGR_SETUP_ADB_URL:-https://dl.google.com/android/repository/platform-tools-latest-darwin.zip}"
SUPPORT="$HOME/Library/Application Support/APK安装管家"
CURL=/usr/bin/curl; [ -x "$CURL" ] || CURL=curl

MODE=ask
for a in "$@"; do
  case "$a" in
    --check) MODE=check ;;
    --yes|-y) MODE=yes ;;
    -h|--help) sed -n '2,22p' "$0" 2>/dev/null; exit 0 ;;
  esac
done

LANG_UI="${APKMGR_SETUP_LANG:-}"
if [ -z "$LANG_UI" ]; then
  case "$(defaults read -g AppleLanguages 2>/dev/null | tr -d ' \n' | cut -c3-4)$(echo "${LANG:-}" | cut -c1-2)" in
    ja*) LANG_UI=ja ;; en*) LANG_UI=en ;; *) LANG_UI=zh ;;
  esac
fi
t() {  # t 中文 日本語 English
  case "$LANG_UI" in ja) printf '%s' "$2" ;; en) printf '%s' "$3" ;; *) printf '%s' "$1" ;; esac
}
say() { printf '%s\n' "$*"; }

# ---------- 架构 ----------
ARCH="$(uname -m 2>/dev/null)"
if [ "$ARCH" != "arm64" ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then
  ARCH=arm64        # 在 Rosetta 下运行的终端里也装 Apple 芯片原生版
fi
if [ "$ARCH" = "arm64" ]; then
  PBS_TRIPLE=aarch64-apple-darwin; PBS_SHA="$PBS_SHA_ARM64"
else
  PBS_TRIPLE=x86_64-apple-darwin; PBS_SHA="$PBS_SHA_X64"
fi
PBS_FILE="cpython-${PBS_PY}+${PBS_TAG}-${PBS_TRIPLE}-install_only_stripped.tar.gz"
PBS_URL="${APKMGR_SETUP_PBS_URL:-https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/${PBS_FILE//+/%2B}}"
PBS_SHA="${APKMGR_SETUP_PBS_SHA256:-$PBS_SHA}"

# ---------- 检测 ----------
py_ok() {  # 能真正启动且是 3.8 以上
  [ -n "$1" ] && [ -x "$1" ] && "$1" -S -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1
}
find_python() {
  local app c
  for app in "${APKMGR_SETUP_APP:-}" "/Applications/APK Manager.app" "$HOME/Applications/APK Manager.app"; do
    c="$app/Contents/Resources/python/bin/python3.12"
    if [ -n "$app" ] && [ "$ARCH" = "arm64" ] && py_ok "$c"; then echo "$c"; return 0; fi
  done
  for c in "${APKMGR_PYTHON:-}" "$SUPPORT/python/bin/python3.12" /opt/homebrew/bin/python3 /usr/local/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/Current/bin/python3 "$HOME/.pyenv/shims/python3"; do
    if py_ok "$c"; then echo "$c"; return 0; fi
  done
  # /usr/bin/python3 没装命令行工具时只是占位程序，运行它会弹安装框，所以先确认
  if [ -x /usr/bin/python3 ] && /usr/bin/xcode-select -p >/dev/null 2>&1 && py_ok /usr/bin/python3; then
    echo /usr/bin/python3; return 0
  fi
  return 1
}
adb_ok() { [ -n "$1" ] && [ -x "$1" ] && "$1" version >/dev/null 2>&1; }   # 只看版本，不启动 adb 服务
find_adb() {
  local c
  for c in "${APKMGR_ADB:-}" "$SUPPORT/platform-tools/adb" "$(command -v adb 2>/dev/null)" \
           "${ANDROID_HOME:+$ANDROID_HOME/platform-tools/adb}" "${ANDROID_SDK_ROOT:+$ANDROID_SDK_ROOT/platform-tools/adb}" \
           "$HOME/Library/Android/sdk/platform-tools/adb" "$HOME/Android/Sdk/platform-tools/adb" \
           /opt/homebrew/bin/adb /usr/local/bin/adb "$HOME/platform-tools/adb"; do
    if adb_ok "$c"; then echo "$c"; return 0; fi
  done
  return 1
}

say "== APK Manager $(t '运行环境检测' '実行環境チェック' 'environment check') ($ARCH) =="
PY="$(find_python)"; NEED_PY=$?
ADB="$(find_adb)"; NEED_ADB=$?
if [ $NEED_PY -eq 0 ]; then say "✓ Python: $PY"; else say "✗ Python 3: $(t '未找到' '見つかりません' 'not found')"; fi
if [ $NEED_ADB -eq 0 ]; then say "✓ adb: $ADB"; else say "✗ adb: $(t '未找到' '見つかりません' 'not found')"; fi

if [ $NEED_PY -eq 0 ] && [ $NEED_ADB -eq 0 ]; then
  say "$(t '都已就绪，可以直接打开 APK Manager。' '準備完了です。APK Manager を開けます。' 'All set. You can open APK Manager.')"
  exit 0
fi

say ""
say "$(t '下载链接（官方来源）：' 'ダウンロードリンク（公式）：' 'Download links (official sources):')"
[ $NEED_PY -ne 0 ] && say "  Python $PBS_PY ($PBS_TRIPLE, ~17 MB): $PBS_URL" && say "    SHA-256 $PBS_SHA"
[ $NEED_ADB -ne 0 ] && say "  Android platform-tools (adb, ~7 MB): $ADB_URL"
say "$(t '安装位置' 'インストール先' 'Install to'): $SUPPORT"
say "$(t '（只给 APK Manager 用，不需要管理员密码，不改系统设置）' '（APK Manager 専用。管理者パスワード不要、システム設定は変更しません）' '(for APK Manager only; no admin password, no system changes)')"

if [ "$MODE" = check ]; then exit 1; fi
if [ "$MODE" = ask ]; then
  ans=""
  if [ -r /dev/tty ]; then
    printf '%s [Y/n] ' "$(t '现在自动下载并安装？' '今すぐ自動でダウンロード・インストールしますか？' 'Download and install now?')"
    read -r ans </dev/tty || ans=n
  else
    say "$(t '没有可交互的终端；要直接安装请加 --yes' '対話できる端末がありません。そのまま入れるには --yes を付けてください' 'No interactive terminal; re-run with --yes to install')"
    exit 1
  fi
  case "$ans" in ""|y|Y|yes|YES|是|はい) ;; *) say "$(t '已取消，没有做任何改动。' 'キャンセルしました。何も変更していません。' 'Cancelled. Nothing was changed.')"; exit 1 ;; esac
fi

mkdir -p "$SUPPORT" || exit 2
TMP="$(mktemp -d "$SUPPORT/.setup.XXXXXX")" || exit 2
trap 'rm -rf "$TMP"' EXIT
FAIL=0

sha256() { if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1; else sha256sum "$1" | cut -d' ' -f1; fi; }

if [ $NEED_PY -ne 0 ]; then
  say ""; say "→ $(t '下载' 'ダウンロード' 'Downloading') Python $PBS_PY …"
  if "$CURL" -fL --retry 3 --progress-bar -o "$TMP/py.tar.gz" "$PBS_URL"; then
    got="$(sha256 "$TMP/py.tar.gz")"
    if [ "$got" != "$PBS_SHA" ]; then
      say "✗ $(t 'SHA-256 不一致，已丢弃下载的文件' 'SHA-256 が一致しないため破棄しました' 'SHA-256 mismatch; download discarded'): $got"; FAIL=1
    else
      mkdir -p "$TMP/py" && tar -xzf "$TMP/py.tar.gz" -C "$TMP/py" \
        && [ -x "$TMP/py/python/bin/python3.12" ] && "$TMP/py/python/bin/python3.12" -S -c '' >/dev/null 2>&1
      if [ $? -eq 0 ]; then
        rm -rf "$SUPPORT/python.old"; [ -d "$SUPPORT/python" ] && mv "$SUPPORT/python" "$SUPPORT/python.old"
        mv "$TMP/py/python" "$SUPPORT/python" && rm -rf "$SUPPORT/python.old"
        say "✓ Python: $SUPPORT/python/bin/python3.12"
      else
        say "✗ $(t '解压后无法运行（可能被系统拦下）' '展開後に実行できません（システムにブロックされた可能性）' 'Extracted but cannot run (possibly blocked by macOS)')"; FAIL=1
      fi
    fi
  else
    say "✗ $(t '下载失败' 'ダウンロード失敗' 'Download failed'): $PBS_URL"; FAIL=1
  fi
fi

if [ $NEED_ADB -ne 0 ]; then
  say ""; say "→ $(t '下载' 'ダウンロード' 'Downloading') platform-tools (adb) …"
  if "$CURL" -fL --retry 3 --progress-bar -o "$TMP/pt.zip" "$ADB_URL"; then
    mkdir -p "$TMP/pt" && /usr/bin/unzip -q "$TMP/pt.zip" -d "$TMP/pt" 2>/dev/null || unzip -q "$TMP/pt.zip" -d "$TMP/pt"
    if adb_ok "$TMP/pt/platform-tools/adb"; then
      rm -rf "$SUPPORT/platform-tools.old"; [ -d "$SUPPORT/platform-tools" ] && mv "$SUPPORT/platform-tools" "$SUPPORT/platform-tools.old"
      mv "$TMP/pt/platform-tools" "$SUPPORT/platform-tools" && rm -rf "$SUPPORT/platform-tools.old"
      say "✓ adb: $SUPPORT/platform-tools/adb"
    else
      say "✗ $(t '下载的 adb 无法运行' 'ダウンロードした adb を実行できません' 'Downloaded adb cannot run')"; FAIL=1
    fi
  else
    say "✗ $(t '下载失败' 'ダウンロード失敗' 'Download failed'): $ADB_URL"; FAIL=1
  fi
fi

say ""
if [ $FAIL -eq 0 ]; then
  say "$(t '完成。现在可以打开 APK Manager 了。' '完了しました。APK Manager を開けます。' 'Done. You can open APK Manager now.')"
  exit 0
fi
say "$(t '有部分没有装好，可以稍后重试，或按上面的链接手动下载。' '一部インストールできませんでした。後で再試行するか、上のリンクから手動でダウンロードしてください。' 'Some parts failed. Retry later, or download manually from the links above.')"
exit 2
