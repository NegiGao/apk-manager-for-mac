"""对打包出来的 ZIP 做交付检查（在 Linux 上模拟 macOS 的 Finder 启动环境）。

不能代替真实 Mac 验收：这里没有 Finder、Gatekeeper、macOS 的 ps、Chrome 应用窗口。
能验证的是：ZIP 解压后的启动器与 Python 代码本身在「最小环境 + 中文空格路径 + 只读目录
+ 不同 Python 版本 + 旧版数据」下的行为。

用法：
    python3 tests/delivery_check.py --zip APK-Manager-mac-v1.5.1.zip --py39 /path/to/python3.9 \
        --old14 <v1.4 代码目录> --old150 <v1.5.0 代码目录>
"""
import argparse, hashlib, json, os, shutil, socket, stat, subprocess, sys, tempfile, time, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FAKE_ADB = os.path.join(HERE, "fakeadb", "adb")
sys.path.insert(0, HERE)
from harness import APKS  # noqa: E402

RESULTS = []


def check(cond, msg):
    RESULTS.append((bool(cond), msg))
    print(("   ✓ " if cond else "   ✗ ") + msg, flush=True)
    return cond


def http(port, path, body=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    rq = urllib.request.Request("http://127.0.0.1:%s%s" % (port, path), data=data,
                                headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(rq, timeout=timeout))


def wait_port(home, timeout=20):
    pf = os.path.join(home, ".apk-installer", "port")
    t = time.time()
    while time.time() - t < timeout:
        try:
            p = open(pf).read().strip()
            if p.isdigit():
                http(p, "/api/ping", timeout=2)
                return p
        except Exception:
            pass
        time.sleep(0.1)
    return None


def finder_home(py=None):
    """造一个「Finder 视角」的 HOME：adb 放在 Android Studio 默认位置，Python 放在 pyenv 位置。"""
    home = tempfile.mkdtemp(prefix="home-")
    dev = os.path.join(home, "dev")
    os.makedirs(dev)
    pt = os.path.join(home, "Library", "Android", "sdk", "platform-tools")
    os.makedirs(pt)
    # 包一层：Finder 环境里没有 FAKE_* 变量，由这个脚本补上后再交给假 adb
    with open(os.path.join(pt, "adb"), "w") as f:
        f.write("#!/bin/bash\nexport FAKE_DEV_ROOT=%s FAKE_ADB_LOG=%s/adb.log\nexec %s \"$@\"\n"
                % (dev, home, FAKE_ADB))
    os.chmod(os.path.join(pt, "adb"), 0o755)
    if py:
        os.makedirs(os.path.join(home, ".pyenv", "shims"))
        os.symlink(py, os.path.join(home, ".pyenv", "shims", "python3"))
    sup = os.path.join(home, ".apk-installer")
    os.makedirs(sup)
    with open(os.path.join(sup, "browser"), "w") as f:     # 记住的浏览器 → 一个只记录调用的假浏览器
        f.write(os.path.join(home, "browser.sh"))
    with open(os.path.join(home, "browser.sh"), "w") as f:
        f.write("#!/bin/bash\necho \"$@\" >> %s/browser.log\n" % home)
    os.chmod(os.path.join(home, "browser.sh"), 0o755)
    return home


def launch_like_finder(app, home, extra_env=None, readonly=None):
    """readonly：把这个目录真正挂成只读再启动。root 不受 chmod 限制，所以 root 下用
    「独立挂载命名空间 + 只读 bind mount」；非 root 用 chmod 555 即可。"""
    env = {"HOME": home, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "zh_CN.UTF-8"}
    env.update(extra_env or {})
    cmd = [os.path.join(app, "Contents", "MacOS", "launcher")]
    if readonly and os.geteuid() == 0:
        cmd = ["/usr/bin/unshare", "-m", "/bin/sh", "-c",
               'mount --bind "$0" "$0" && mount -o remount,ro,bind "$0" "$0" && exec "$1"',
               readonly, cmd[0]]
    return subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def readonly_ok(path):
    """确认在同样的方式下这个目录确实写不进去（防止测试自己骗自己）。"""
    if os.geteuid() == 0:
        r = subprocess.run(["/usr/bin/unshare", "-m", "/bin/sh", "-c",
                            'mount --bind "$0" "$0" && mount -o remount,ro,bind "$0" "$0" && touch "$0/.w"',
                            path], capture_output=True)
        return r.returncode != 0 and not os.path.exists(os.path.join(path, ".w"))
    return not os.access(path, os.W_OK)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--py39")
    ap.add_argument("--old14")
    ap.add_argument("--old150")
    ap.add_argument("--py312", help="完整版检查（D6）用：本机的 Python 3.12，用来代替内置的 macOS 解释器跑起来")
    ap.add_argument("--only", help="只跑这些检查，逗号分隔，如 D1,D3")
    a = ap.parse_args()
    only = set((a.only or "D1,D2,D3,D4,D5,D6").upper().split(","))
    version = {}
    exec(open(os.path.join(REPO, "core", "version.py")).read(), version)
    VERSION = version["VERSION"]

    print("\n[D1] ZIP 本身（解压总是要做，后面的检查都依赖它）")
    sha = hashlib.sha256(open(a.zip, "rb").read()).hexdigest()
    print("     SHA-256", sha)
    root = tempfile.mkdtemp(prefix="交付 检查 ")
    target = os.path.join(root, "下载的 软件")
    os.makedirs(target)
    with zipfile.ZipFile(a.zip) as z:
        z.extractall(target)
        modes = {i.filename: (i.external_attr >> 16) for i in z.infolist()}
    app = os.path.join(target, "APK Manager.app")
    launcher = os.path.join(app, "Contents", "MacOS", "launcher")
    lm = modes.get("APK Manager.app/Contents/MacOS/launcher", 0)
    check(lm & stat.S_IXUSR, "ZIP 里启动器带可执行权限（%o）" % lm)
    os.chmod(launcher, 0o755)        # Python 的 zipfile 解压不还原权限；Finder/ditto 会
    plist = open(os.path.join(app, "Contents", "Info.plist")).read()
    check("<string>%s</string>" % VERSION in plist, "Info.plist 版本 = core/version.py = %s" % VERSION)
    res = os.path.join(app, "Contents", "Resources")
    pycs = [f for f in os.listdir(os.path.join(res, "core", "__pycache__"))]
    check(any(".cpython-" in f for f in pycs), "带预编译字节码（%s）" % sorted({f.split(".")[1] for f in pycs}))
    check(all(os.path.exists(os.path.join(res, "core", f.split(".")[0] + ".py")) for f in pycs),
          "每个 .pyc 都有对应的 .py 源码可回退")

    if "D2" in only:
        d2(app)
    if a.py39 and "D3" in only:
        d3(app, res, a.py39, VERSION)
    if "D4" in only:
        d4(app, a.py39)
    if "D5" in only:
        d5(app, a.old14, a.old150, VERSION)
    if "D6" in only:
        d6(a.zip, app, a.py312, a.py39)
    return finish()


def d2(app):
    print("\n[D2] Finder 式最小环境、中文空格路径：找不到可用 Python 时")
    home = finder_home(py=None)
    p = launch_like_finder(app, home, {"APKMGR_PYTHON": "/nonexistent"})
    rc = p.wait(20)
    logf = os.path.join(home, "Library", "Logs", "APK安装管家.log")
    log = open(logf).read() if os.path.exists(logf) else ""
    have_cands = [c for c in ("/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                              "/Library/Frameworks/Python.framework/Versions/Current/bin/python3")
                  if os.access(c, os.X_OK)]
    if have_cands:
        print("     （本机存在 %s，无法模拟「完全没有 Python」，跳过）" % have_cands)
    else:
        check(rc == 1 and "python=<none>" in log,
              "没有 Homebrew / python.org / pyenv 的 Python，且没有 xcode-select 时：不盲目执行 /usr/bin/python3，"
              "记日志并退出（rc=%s）" % rc)



def d3(app, res, py39, VERSION):
    if True:
        print("\n[D3] Finder 式最小环境、中文空格路径、只读 Resources、Python 3.9")
        home = finder_home(py=py39)
        logf = os.path.join(home, "Library", "Logs", "APK安装管家.log")
        for d, _, fs in os.walk(res):                 # 模拟装进 /Applications 后不可写
            os.chmod(d, 0o555)
        check(readonly_ok(res), "Resources 目录确实不可写（%s）" % (
            "root：独立挂载命名空间里的只读 bind mount" if os.geteuid() == 0 else "chmod 555"))
        p = launch_like_finder(app, home, readonly=res)
        port = wait_port(home)
        check(port, "启动成功，端口 %s" % port)
        if port:
            st = http(port, "/api/state")
            rt = st.get("runtime", {})
            check(rt.get("pythonVersion", "").startswith("3.9"), "实际运行的 Python：%s（%s）" % (
                rt.get("pythonVersion"), rt.get("python")))
            check(st.get("version") == VERSION, "界面拿到的版本 = %s" % st.get("version"))
            check(st["adb"]["available"] and "Library/Android/sdk" in (st["adb"]["path"] or ""),
                  "PATH 里没有 adb 时，仍按绝对路径找到：%s" % st["adb"]["path"])
            check(not any("cpython-39" in f for f in os.listdir(os.path.join(res, "core", "__pycache__"))),
                  "目录只读：没有写入新的字节码，其他版本的 .pyc 被忽略，从源码运行")
            log = open(logf).read()
            check("launcher: bundle=" in log and "python=%s" % os.path.join(home, ".pyenv/shims/python3") in log,
                  "日志记录了启动器选中的 Python")
            # 再点一次：只拉起窗口，不起第二个服务
            n0 = len(open(os.path.join(home, "browser.log")).read().splitlines())
            p2 = launch_like_finder(app, home, readonly=res)
            p2.wait(15)
            n1 = len(open(os.path.join(home, "browser.log")).read().splitlines())
            check(p2.returncode == 0 and n1 == n0 + 1, "再次双击：重新打开窗口，没有第二个服务")
            # 关闭窗口 → 25 秒后自动退出
            req = urllib.request.urlopen("http://127.0.0.1:%s/api/events" % port, timeout=5)
            req.readline(); req.close()
            t0 = time.time()
            p.wait(60)
            check(p.returncode is not None, "关闭窗口后自动退出（约 %.0f 秒）" % (time.time() - t0))
        for d, _, fs in os.walk(res):
            os.chmod(d, 0o755)



def d4(app, py39):
    print("\n[D4] 安装中强制退出：退出前把当前项记为待核验，下次启动先核验")
    home = finder_home(py=py39 or sys.executable)
    open(os.path.join(home, "dev", ".install_delay"), "w").write("4")
    p = launch_like_finder(app, home)
    port = wait_port(home)
    http(port, "/api/import", {"path": APKS["termux"]})
    time.sleep(1.5)
    http(port, "/api/install", {"serial": "FAKE1234567890", "mode": "all"})
    time.sleep(1.2)
    r = http(port, "/api/quit", {})
    check(not r["ok"] and r.get("code") == "busy_install", "安装中点退出：默认拒绝，要求确认（%s）" % r.get("code"))
    http(port, "/api/quit", {"force": True})
    p.wait(10)
    q = {i["label"]: i for i in json.load(open(os.path.join(home, ".apk-installer", "queue.json")))}
    check(q["Termux"]["status"] == "pending_verify" and q["Termux"]["arg"] == "quit",
          "退出前已把正在装的那项记为「待核验」")
    orphan = subprocess.run(["bash", "-c", "ps -eo args | grep -c '[f]akeadb/adb -s FAKE1234567890 install'"],
                            capture_output=True, text=True).stdout.strip()
    print("     退出瞬间仍在运行的 adb install 进程：%s 个（这是本程序启动的 adb 客户端，退出后由系统接管直到装完）" % orphan)
    time.sleep(4)
    p = launch_like_finder(app, home)
    port = wait_port(home)
    t = time.time()
    while time.time() - t < 15:
        it = {i["label"]: i for i in http(port, "/api/state")["items"]}["Termux"]
        if it["status"] != "pending_verify":
            break
        time.sleep(0.3)
    check(it["status"] == "success" and it["code"] == "installed_verified",
          "下次启动后自动核验：%s / %s" % (it["status"], it["code"]))
    http(port, "/api/quit", {"force": True}); p.wait(10)



def d5(app, old14, old150, VERSION):
    for label, old in (("v1.4", old14), ("v1.5.0", old150)):
        if not old:
            continue
        print("\n[D5] 从 %s 升级：队列、顺序、方案、设置保留" % label)
        home = finder_home(py=sys.executable)
        env = dict(os.environ, HOME=home, APKMGR_ADB=os.path.join(home, "Library/Android/sdk/platform-tools/adb"))
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        po = subprocess.Popen([sys.executable, "app.py", "--port", str(port), "--no-browser"], cwd=old,
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                http(port, "/api/state", timeout=2); break
            except Exception:
                time.sleep(0.1)
        time.sleep(1)
        for k in ("termux", "newpipe", "seal"):
            http(port, "/api/import", {"path": APKS[k]})
        ids = [i["id"] for i in http(port, "/api/state")["items"]]
        http(port, "/api/queue/reorder", {"ids": ids[::-1]})
        http(port, "/api/profile/save", {"name": "升级前的方案"})
        http(port, "/api/settings", {"lang": "ja", "autoMark": False, "grantPermissions": True})
        before = http(port, "/api/state")
        po.kill(); po.wait()
        p = launch_like_finder(app, home)
        nport = wait_port(home)
        after = http(nport, "/api/state")
        check([i["label"] for i in after["items"]] == [i["label"] for i in before["items"]],
              "队列与顺序保留：%s" % [i["label"] for i in after["items"]])
        check("升级前的方案" in after["profiles"], "顺序方案保留")
        s0, s1 = before["settings"], after["settings"]
        check(all(s1.get(k) == s0.get(k) for k in ("lang", "autoMark", "grantPermissions", "extractDir")),
              "设置保留（lang=%s autoMark=%s grant=%s）" % (s1.get("lang"), s1.get("autoMark"), s1.get("grantPermissions")))
        check(after.get("version") == VERSION, "升级后界面版本 %s" % after.get("version"))
        http(nport, "/api/quit", {"force": True}); p.wait(10)



RUNTIME_ABSENT = ["include", "share", "lib/pkgconfig", "lib/libpython3.12.dylib", "lib/tcl9.0", "lib/tk9.0",
                  "lib/python3.12/idlelib", "lib/python3.12/tkinter", "lib/python3.12/ensurepip",
                  "lib/python3.12/site-packages", "lib/python3.12/test", "bin/python3", "bin/pip3"]


def macho_info(path):
    """读 Mach-O 头：(是否 64 位 Mach-O, CPU 类型, 是否带代码签名段)。"""
    import struct
    with open(path, "rb") as f:
        hdr = f.read(32)
        magic, cpu, _sub, _ft, ncmds, sizeofcmds = struct.unpack("<IiiiII", hdr[:24])
        if magic != 0xFEEDFACF:
            return False, None, False
        cmds = f.read(sizeofcmds)
    off, signed = 0, False
    for _ in range(ncmds):
        cmd, size = struct.unpack("<II", cmds[off:off + 8])
        signed = signed or cmd == 0x1D           # LC_CODE_SIGNATURE
        off += size
    return True, cpu, signed


def d6(zip_path, app, py312, py39):
    print("\n[D6] 完整版：内置 Apple 芯片用的 Python")
    res = os.path.join(app, "Contents", "Resources")
    rt = os.path.join(res, "python")
    bpy = os.path.join(rt, "bin", "python3.12")
    if not os.path.exists(bpy):
        check(False, "包里没有内置 Python（Contents/Resources/python/bin/python3.12）")
        return
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
    links = [i.filename for i in infos if stat.S_ISLNK(i.external_attr >> 16)]
    check(not links, "ZIP 里没有符号链接（%d 个）" % len(links))
    bm = {i.filename: i.external_attr >> 16 for i in infos}.get("APK Manager.app/Contents/Resources/python/bin/python3.12", 0)
    check(bm & stat.S_IXUSR, "ZIP 里内置解释器带可执行权限（%o）" % bm)
    os.chmod(bpy, 0o755)
    is64, cpu, signed = macho_info(bpy)
    check(is64 and cpu == 0x0100000C, "内置解释器是 arm64 的 Mach-O（cpu=%s）" % (hex(cpu) if cpu is not None else None))
    check(signed, "内置解释器保留了原包的代码签名段（LC_CODE_SIGNATURE）")
    present = [p for p in RUNTIME_ABSENT if os.path.exists(os.path.join(rt, p))]
    check(not present, "裁掉的部分确实不在包里（Tk / IDLE / pip / 头文件 / 测试 / 重复的 libpython）%s" % (present or ""))
    check(os.path.exists(os.path.join(rt, "RUNTIME.txt")) and os.path.exists(os.path.join(rt, "lib", "python3.12", "LICENSE.txt")),
          "带来源说明 RUNTIME.txt 和 Python 许可证")
    import struct
    std = os.path.join(rt, "lib", "python3.12")
    srcs, missing, wrong = 0, [], 0
    for d, ds, fs in os.walk(std):
        if "__pycache__" in d:
            continue
        for n in fs:
            if n.endswith(".py"):
                srcs += 1
                pyc = os.path.join(d, "__pycache__", n[:-3] + ".cpython-312.pyc")
                if not os.path.exists(pyc):
                    missing.append(os.path.relpath(os.path.join(d, n), std))
                elif struct.unpack("<I", open(pyc, "rb").read(8)[4:8])[0] != 1:
                    wrong += 1
    appc = [os.path.join(res, "core", "__pycache__", n[:-3] + ".cpython-312.pyc")
            for n in os.listdir(os.path.join(res, "core")) if n.endswith(".py")]
    appc.append(os.path.join(res, "__pycache__", "app.cpython-312.pyc"))
    app_missing = [p for p in appc if not os.path.exists(p)]
    check(not missing and not wrong and not app_missing,
          "标准库 %d 个模块 + 程序代码都有 3.12 字节码，且为不看时间戳的 unchecked-hash 方式（缺 %d，方式不对 %d，程序缺 %d）"
          % (srcs, len(missing), wrong, len(app_missing)))
    if not py312:
        print("     （没给 --py312，跳过启动器选择的模拟）")
        return

    # 启动器选择：在 Linux 上用假的 uname 扮演 Apple 芯片，用包一层的脚本代替 macOS 解释器（记录被调用）
    orig = bpy + ".macho"
    shutil.move(bpy, orig)
    fakebin = tempfile.mkdtemp(prefix="fakebin-")

    def set_arch(arch):
        with open(os.path.join(fakebin, "uname"), "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = -m ] && echo %s && exit 0\nexec /usr/bin/uname \"$@\"\n" % arch)
        os.chmod(os.path.join(fakebin, "uname"), 0o755)

    def set_bundled(works, mark):
        with open(bpy, "w") as f:
            if works:
                f.write("#!/bin/sh\necho \"$*\" >> %s\nexec %s \"$@\"\n" % (mark, py312))
            else:
                f.write("#!/bin/sh\necho \"$*\" >> %s\necho 'killed: blocked' >&2\nexit 137\n" % mark)
        os.chmod(bpy, 0o755)

    def run(arch, works, env_extra=None, py=py39):
        set_arch(arch)
        home = finder_home(py=py)
        mark = os.path.join(home, "bundled-calls.log")
        set_bundled(works, mark)
        env = {"PATH": fakebin + ":/usr/bin:/bin:/usr/sbin:/sbin"}
        env.update(env_extra or {})
        p = launch_like_finder(app, home, env)
        port = wait_port(home)
        st = http(port, "/api/state") if port else {}
        calls = open(mark).read().splitlines() if os.path.exists(mark) else []
        log = open(os.path.join(home, "Library", "Logs", "APK安装管家.log")).read()
        if port:
            http(port, "/api/quit", {"force": True})
        try:
            p.wait(15)
        except Exception:
            p.kill()
        return port, st.get("runtime", {}), calls, log, home

    try:
        port, rtinfo, calls, log, home = run("arm64", True, py=None)
        check(port and any("app.py --app-mode" in c for c in calls) and "python=%s" % bpy in log,
              "Apple 芯片、本机没有任何 Python：用内置 Python 启动成功（端口 %s，日志选中内置解释器）" % port)
        check(any(c.strip() == "-S -c" for c in calls) and calls.index(next(c for c in calls if "app.py" in c)) > 0,
              "先做一次试启动（-S -c ''），再正式启动")
        port, rtinfo, calls, log, home = run("arm64", False)
        check(port and "bundled python could not start" in log
              and "python=%s" % os.path.join(home, ".pyenv/shims/python3") in log and rtinfo.get("pythonVersion", "").startswith("3.9"),
              "内置 Python 试启动失败（模拟被系统拦下）：记日志，退回系统 Python 3.9 启动成功")
        check(not any("app.py" in c for c in calls), "失败后没有再用内置 Python 正式启动")
        port, rtinfo, calls, log, home = run("x86_64", True)
        check(port and not calls and "python=%s" % os.path.join(home, ".pyenv/shims/python3") in log,
              "Intel Mac（x86_64）：完全不碰内置 Python，用系统 Python 启动")
        port, rtinfo, calls, log, home = run("arm64", True, {"APKMGR_PYTHON": py39})
        check(port and not calls and "python=%s" % py39 in log,
              "指定了 APKMGR_PYTHON 时以它为准，不用内置 Python")
    finally:
        os.remove(bpy)
        shutil.move(orig, bpy)
        shutil.rmtree(fakebin, ignore_errors=True)


def finish():
    ok = sum(1 for r in RESULTS if r[0])
    print("\n===== 交付检查 %d / %d 项通过 =====" % (ok, len(RESULTS)))
    for good, msg in RESULTS:
        if not good:
            print("未通过：", msg)
    return 0 if RESULTS and ok == len(RESULTS) else 1      # 有任何一项失败，退出码非零


if __name__ == "__main__":
    sys.exit(main())
