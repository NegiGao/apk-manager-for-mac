"""检查 tools/setup_mac.command（运行环境检测与自动安装）。

在 Linux 上模拟：下载地址换成本地 file:// 文件（假的 Python 包和假的 platform-tools），
uname 用假的，HOME 是临时目录。真实网络下载、macOS 上的运行仍需在 Mac 上验证。

用法（root 下会把 /usr/local/bin 临时遮住，模拟「本机没有 Python」）：
    python3 tests/setup_check.py --py312 /path/to/python3.12 [--app "build/APK Manager.app"]
"""
import argparse, hashlib, io, os, shutil, stat, subprocess, sys, tarfile, tempfile, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO, "tools", "setup_mac.command")
RESULTS = []


def check(cond, msg):
    RESULTS.append((bool(cond), msg))
    print(("   ✓ " if cond else "   ✗ ") + msg, flush=True)


def make_fixtures(work, py312):
    # 假的 python-build-standalone 包：python/bin/python3.12 → 本机 3.12
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = ("#!/bin/sh\nexec %s \"$@\"\n" % py312).encode()
        ti = tarfile.TarInfo("python/bin/python3.12"); ti.size = len(data); ti.mode = 0o755
        t.addfile(ti, io.BytesIO(data))
        lic = b"PSF"
        ti = tarfile.TarInfo("python/lib/python3.12/LICENSE.txt"); ti.size = len(lic); ti.mode = 0o644
        t.addfile(ti, io.BytesIO(lic))
    pbs = os.path.join(work, "cpython.tar.gz")
    open(pbs, "wb").write(buf.getvalue())
    # 假的 platform-tools：adb 记录每次调用的参数
    log = os.path.join(work, "adb-calls.log")
    zp = os.path.join(work, "platform-tools.zip")
    with zipfile.ZipFile(zp, "w") as z:
        zi = zipfile.ZipInfo("platform-tools/adb"); zi.external_attr = (stat.S_IFREG | 0o755) << 16
        z.writestr(zi, "#!/bin/sh\necho \"$*\" >> %s\n[ \"$1\" = version ] && echo 'Android Debug Bridge version 1.0.41' && exit 0\nexit 1\n" % log)
    return pbs, hashlib.sha256(open(pbs, "rb").read()).hexdigest(), zp, log


def run(home, arch, args, extra=None, stdin=subprocess.DEVNULL):
    fakebin = os.path.join(home, "fakebin")
    os.makedirs(fakebin, exist_ok=True)
    with open(os.path.join(fakebin, "uname"), "w") as f:
        f.write("#!/bin/sh\n[ \"$1\" = -m ] && echo %s && exit 0\nexec /usr/bin/uname \"$@\"\n" % arch)
    os.chmod(os.path.join(fakebin, "uname"), 0o755)
    env = {"HOME": home, "PATH": fakebin + ":/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "zh_CN.UTF-8"}
    env.update(extra or {})
    r = subprocess.run(["/usr/bin/setsid", "/bin/bash", SCRIPT] + args, env=env, stdin=stdin,
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--py312", required=True)
    ap.add_argument("--app")
    a = ap.parse_args()
    for c in ("/usr/local/bin/python3", "/opt/homebrew/bin/python3"):
        if os.access(c, os.X_OK):
            print("本机存在 %s，无法模拟「没有 Python」。root 下请用：unshare -m sh -c 'mount -t tmpfs none /usr/local/bin && …'" % c)
            return 2
    work = tempfile.mkdtemp(prefix="setup-check-")
    pbs, sha, zp, adblog = make_fixtures(work, a.py312)
    urls = {"APKMGR_SETUP_PBS_URL": "file://" + pbs, "APKMGR_SETUP_PBS_SHA256": sha,
            "APKMGR_SETUP_ADB_URL": "file://" + zp}

    def newhome():
        return tempfile.mkdtemp(prefix="home-", dir=work)

    def sup(h):
        return os.path.join(h, "Library", "Application Support", "APK安装管家")

    print("\n[S1] 只检测（--check）：缺 Python 和 adb")
    h = newhome()
    rc, out = run(h, "x86_64", ["--check"], urls)
    check(rc == 1 and "✗ Python 3" in out and "✗ adb" in out, "两项都报告缺少，退出码 1（%s）" % rc)
    check("file://" + pbs in out and "file://" + zp in out and sha in out, "列出了两个下载链接和 Python 包的 SHA-256")
    check(not os.path.exists(sup(h)), "只检测时什么都没创建")

    print("\n[S2] 默认询问模式，但没有可交互的终端")
    h = newhome()
    rc, out = run(h, "x86_64", [], urls)
    check(rc == 1 and not os.path.exists(os.path.join(sup(h), "python")), "没有确认就不安装，退出码 1（%s）" % rc)

    print("\n[S3] --yes：自动下载、校验、安装两项")
    h = newhome()
    open(adblog, "w").close()
    rc, out = run(h, "x86_64", ["--yes"], urls)
    py = os.path.join(sup(h), "python", "bin", "python3.12")
    adb = os.path.join(sup(h), "platform-tools", "adb")
    check(rc == 0 and os.access(py, os.X_OK) and os.access(adb, os.X_OK), "装好 Python 和 adb，退出码 0（%s）" % rc)
    calls = open(adblog).read().split()
    check(calls and set(calls) == {"version"}, "对 adb 只运行过 version（%s），没有启动 / 重启 / 结束 adb 服务" % sorted(set(calls)))
    check(not [n for n in os.listdir(sup(h)) if n.startswith(".setup.")], "临时目录已清理")
    rc2, out2 = run(h, "x86_64", ["--check"], urls)
    check(rc2 == 0 and py in out2 and adb in out2, "再检测：两项都找到（退出码 %s）" % rc2)
    if a.app:
        env = {"HOME": h, "PATH": os.path.join(h, "fakebin") + ":/usr/bin:/bin:/usr/sbin:/sbin",
               "APKMGR_ADB": os.path.join(HERE, "fakeadb", "adb")}
        p = subprocess.Popen([os.path.join(a.app, "Contents", "MacOS", "launcher")], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import time, json, urllib.request
        pf = os.path.join(h, ".apk-installer", "port")
        port = None
        for _ in range(200):
            if os.path.exists(pf) and open(pf).read().strip().isdigit():
                port = open(pf).read().strip(); break
            time.sleep(0.1)
        log = open(os.path.join(h, "Library", "Logs", "APK安装管家.log")).read()
        check(port and "python=%s" % py in log, "APK Manager 启动器自动用上了刚装的 Python（端口 %s）" % port)
        if port:
            try:
                rq = urllib.request.Request("http://127.0.0.1:%s/api/quit" % port, data=json.dumps({"force": True}).encode(),
                                            headers={"Content-Type": "application/json"})
                urllib.request.urlopen(rq, timeout=10)
            except Exception:
                pass
        try:
            p.wait(15)
        except Exception:
            p.kill()

    print("\n[S4] SHA-256 不一致：丢弃，不安装")
    h = newhome()
    rc, out = run(h, "arm64", ["--yes"], dict(urls, APKMGR_SETUP_PBS_SHA256="0" * 64))
    check(rc == 2 and "SHA-256" in out and not os.path.exists(os.path.join(sup(h), "python")),
          "报告校验失败、没装 Python，退出码 2（%s）" % rc)
    check(os.access(os.path.join(sup(h), "platform-tools", "adb"), os.X_OK), "另一项（adb）照常装好")

    print("\n[S5] 已有 adb（Android Studio 位置）：只补 Python，不下载 adb")
    h = newhome()
    pt = os.path.join(h, "Library", "Android", "sdk", "platform-tools")
    os.makedirs(pt)
    shutil.copy(os.path.join(HERE, "fakeadb", "adb"), os.path.join(pt, "adb"))
    rc, out = run(h, "arm64", ["--yes"], dict(urls, APKMGR_SETUP_ADB_URL="file:///nonexistent.zip"))
    check(rc == 0 and "✓ adb: " + os.path.join(pt, "adb") in out and not os.path.exists(os.path.join(sup(h), "platform-tools")),
          "用现有 adb，不下载（退出码 %s）" % rc)
    check(os.access(os.path.join(sup(h), "python", "bin", "python3.12"), os.X_OK), "补装了 Python")

    print("\n[S6] Apple 芯片：.app 自带 Python 能运行 → 不下载；被拦下 → 当作缺少")
    h = newhome()
    appd = os.path.join(h, "Applications", "APK Manager.app", "Contents", "Resources", "python", "bin")
    os.makedirs(appd)
    bpy = os.path.join(appd, "python3.12")
    open(bpy, "w").write("#!/bin/sh\nexec %s \"$@\"\n" % a.py312); os.chmod(bpy, 0o755)
    pt = os.path.join(h, "Library", "Android", "sdk", "platform-tools"); os.makedirs(pt)
    shutil.copy(os.path.join(HERE, "fakeadb", "adb"), os.path.join(pt, "adb"))
    rc, out = run(h, "arm64", ["--check"], urls)
    check(rc == 0 and "✓ Python: " + bpy in out, "找到 .app 自带的 Python（退出码 %s）" % rc)
    rc, out = run(h, "x86_64", ["--check"], urls)
    check(rc == 1 and "✗ Python 3" in out, "Intel Mac 不用 .app 里的 arm64 Python（退出码 %s）" % rc)
    open(bpy, "w").write("#!/bin/sh\nexit 137\n")
    rc, out = run(h, "arm64", ["--check"], urls)
    check(rc == 1 and "✗ Python 3" in out, "自带 Python 无法运行时报告缺少（退出码 %s）" % rc)

    print("\n[S7] 语言")
    h = newhome()
    rc, out = run(h, "x86_64", ["--check"], dict(urls, APKMGR_SETUP_LANG="ja"))
    check("見つかりません" in out and "ダウンロードリンク" in out, "日文")
    rc, out = run(h, "x86_64", ["--check"], dict(urls, APKMGR_SETUP_LANG="en"))
    check("not found" in out and "Download links" in out, "英文")

    shutil.rmtree(work, ignore_errors=True)
    ok = sum(1 for r in RESULTS if r[0])
    print("\n===== 环境检测脚本 %d / %d 项通过 =====" % (ok, len(RESULTS)))
    for good, msg in RESULTS:
        if not good:
            print("未通过：", msg)
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
