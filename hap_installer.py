# -*- coding: utf-8 -*-
"""
HAP 一键安装器 (OpenHarmony)
============================
功能：
  1. 浏览选择本地 .hap 文件，自动解析应用名称 / 包名 / 版本 / 大小 / 目标 API
  2. 自动枚举 adb-style hdc 已连接的设备（也可手动刷新）
  3. 点击“安装到设备”，等价于 DevEco Studio 的“运行”：把包推送到设备并安装
  4. 可选安装成功后自动拉起应用
说明：
  - 本工具随包附带 OpenHarmony API 11 的 hdc.exe 与 libusb_shared.dll，
    不依赖目标电脑安装 DevEco Studio / SDK。
  - 兼容性：hdc 命令在 OpenHarmony 9/10/11/12 以及 HarmonyOS NEXT 上通用，
    包本身能否安装取决于设备的 API 版本与签名。
"""

import os
import sys
import re
import json
import glob
import time
import struct
import zipfile
import queue
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

APP_TITLE = "HAP 一键安装器 · OpenHarmony"


# ---------------------------------------------------------------------------
# 基础路径：兼容“源码运行”和“PyInstaller 打包后运行”两种方式
# ---------------------------------------------------------------------------
def app_dir():
    if getattr(sys, "frozen", False):
        # PyInstaller onedir 模式：--add-data 的资源位于 _internal，
        # 即 sys._MEIPASS 指向的目录
        return getattr(
            sys,
            "_MEIPASS",
            os.path.dirname(os.path.abspath(sys.executable)),
        )
    return os.path.dirname(os.path.abspath(__file__))


def hdc_path():
    local = os.path.join(app_dir(), "hdc.exe")
    if os.path.isfile(local):
        return local
    return "hdc"  # 回退：使用系统 PATH 中的 hdc


def decode_bytes(data):
    if not data:
        return ""
    text = data.decode("utf-8", "replace")
    if "\ufffd" in text:
        try:
            text = data.decode("gbk", "replace")
        except Exception:
            pass
    return text


def run_hdc(args, timeout=300):
    """调用 hdc，返回 (returncode, 合并输出)。使用列表参数，路径含空格也安全。"""
    cmd = [hdc_path()] + list(args)
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=app_dir(),
            creationflags=flags,
        )
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, decode_bytes(out)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        return -1, decode_bytes(out) + "\n[命令超时]"
    except Exception as exc:
        return -1, "[调用 hdc 失败] %s" % exc


def human_size(num):
    if num >= 1024 * 1024:
        return "%.2f MB" % (num / 1024.0 / 1024.0)
    if num >= 1024:
        return "%.1f KB" % (num / 1024.0)
    return "%d B" % num


# ---------------------------------------------------------------------------
# USB 驱动相关：鸿蒙设备的 HDC 接口是厂商自定义类（0xFF），
# Windows 默认驱动无法识别，必须先安装专用驱动，hdc 才能枚举到设备。
# ---------------------------------------------------------------------------
def driver_dir():
    return os.path.join(app_dir(), "drivers")


def is_admin():
    try:
        import ctypes
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def run_cmd(args, timeout=180):
    """执行系统命令（非 hdc），返回 (returncode, 合并输出)。"""
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, decode_bytes(out)
    except subprocess.TimeoutExpired:
        proc.kill()
        return -1, "[命令超时]"
    except Exception as exc:
        return -1, "[执行失败] %s" % exc


def find_driver_infs():
    """递归查找随包附带的驱动 .inf（支持 drivers 下的子目录）。"""
    if not os.path.isdir(driver_dir()):
        return []
    return sorted(glob.glob(os.path.join(driver_dir(), "**", "*.inf"), recursive=True))


def detect_hdc_in_system():
    """检查设备管理器是否已识别到 HDC / HarmonyOS 设备（只看设备描述，避免误匹配类名）。"""
    rc, out = run_cmd(["pnputil", "/enum-devices", "/connected"], timeout=60)
    for line in out.splitlines():
        s = line.strip()
        low = s.lower()
        if not s:
            continue
        # 跳过“类名: hdc”“mshdc.inf”“类 GUID”等干扰行
        if "类名" in s or "class" in low or ".inf" in low or "guid" in low:
            continue
        if "hdc" in low or "harmony" in low:
            return True
    return False


def detect_problem_device():
    """是否存在异常状态的设备（通常代表驱动未安装/未正常工作）。"""
    rc, out = run_cmd(["pnputil", "/enum-devices", "/problem"], timeout=60)
    return ("实例 ID" in out) or ("Instance ID" in out)


def relaunch_as_admin(extra_args):
    """以管理员身份重新拉起自己，成功后返回 True。"""
    try:
        import ctypes
        if getattr(sys, "frozen", False):
            exe = sys.executable
            params = extra_args
        else:
            exe = sys.executable
            params = '"%s" %s' % (os.path.abspath(__file__), extra_args)
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return ret > 32
    except Exception:
        return False


def install_drivers_cli():
    """管理员模式下执行驱动安装，返回退出码。"""
    infs = find_driver_infs()
    if not infs:
        print("未找到 drivers 目录下的 .inf 驱动文件")
        return 2
    ok = 0
    for inf in infs:
        print("== 安装 %s ==" % inf)
        rc, out = run_cmd(["pnputil", "/add-driver", inf, "/install"])
        print(out.strip() or "(无输出)")
        print("返回码：%s" % rc)
        if rc == 0:
            ok += 1
    # 触发一次设备重扫，让刚入库的驱动匹配已连接设备
    run_cmd(["pnputil", "/scan-devices"], timeout=120)
    print("完成：成功 %d / 共 %d 个驱动包" % (ok, len(infs)))
    return 0 if ok else 1


def _is_ascii(text):
    try:
        text.encode("ascii")
        return True
    except (UnicodeEncodeError, AttributeError):
        return False


def _short_path(path):
    """返回 Windows 8.3 短路径（纯 ASCII），失败返回 None。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 32768)
        if n and buf.value:
            return buf.value
    except Exception:
        pass
    return None


def _make_ascii_temp_dir():
    """创建纯 ASCII 路径的临时目录，避开中文用户名等情况。"""
    import shutil
    import tempfile

    bases = []
    for key in ("TEMP", "TMP"):
        val = os.environ.get(key)
        if val:
            bases.append(val)
    drive = os.environ.get("SystemDrive", "C:") + "\\"
    bases.append(os.path.join(drive, "ProgramData"))
    bases.append(os.path.join(drive, "Temp"))
    bases.append(tempfile.gettempdir())

    seen = set()
    for base in bases:
        key = base.lower()
        if key in seen or not os.path.isdir(base):
            continue
        seen.add(key)
        try:
            d = tempfile.mkdtemp(prefix="hapinst_", dir=base)
        except Exception:
            continue
        if _is_ascii(d):
            return d
        shutil.rmtree(d, ignore_errors=True)
    return None


def path_for_hdc(path):
    """把路径转成 hdc 稳定可用的绝对路径。

    hdc 在 Windows 上只认反斜杠盘符路径；路径含中文等非 ASCII 字符时，
    hdc 还可能因 ANSI 编码转换失败打不开文件。因此：
      1. 先规范为 C:\\... 绝对路径；
      2. 纯 ASCII 直接返回；
      3. 含中文时优先转 8.3 短路径（若短名仍是纯 ASCII，不复制文件）；
      4. 否则复制到纯 ASCII 临时目录再安装。
    返回 (实际路径, 需要清理的临时目录或 None)。
    """
    p = os.path.normpath(os.path.abspath(path))
    if _is_ascii(p):
        return p, None
    sp = _short_path(p)
    if sp and _is_ascii(sp):
        return sp, None
    try:
        import shutil
        d = _make_ascii_temp_dir()
        if d:
            dst = os.path.join(d, "install.hap")
            shutil.copy2(p, dst)
            return dst, d
    except Exception:
        pass
    return p, None


def is_open_error(output):
    """hdc 是否报「打不开本地文件」类错误（路径问题）。"""
    low = (output or "").lower()
    return ("error opening file" in low) or ("no such file or directory" in low)


def is_debug_type_conflict(output):
    """是否 debug 类型冲突（code:9568336）：设备已装版本的 debug 标志与新包不一致。"""
    low = (output or "").lower()
    return ("9568336" in low) or ("debug type not same" in low)


def hdc_install_attempts(path):
    """按可靠性顺序给出多种可用路径形式，让 hdc 逐个尝试。

    hdc 在 Windows 上有两个坑：
      1. 只认反斜杠盘符路径（D:\\...）；传 D:/... 会被拼到 cwd 后面；
      2. 某些版本对空格 / 中文 / 超长路径解析失败。
    因此这里覆盖：标准绝对路径 → 8.3 短路径 →（失败后）纯 ASCII 临时副本。
    """
    p = os.path.normpath(os.path.abspath(path))
    plan = []
    seen = set()

    def push(label, value):
        if value and value.lower() not in seen:
            seen.add(value.lower())
            plan.append((label, value))

    push("标准绝对路径", p)
    push("8.3 短路径", _short_path(p))
    return plan


def copy_to_ascii_temp(path):
    """把安装包复制到纯 ASCII 临时目录，返回 (新路径, 临时目录)。"""
    import shutil

    try:
        d = _make_ascii_temp_dir()
        if not d:
            return None, None
        dst = os.path.join(d, "install.hap")
        shutil.copy2(os.path.normpath(os.path.abspath(path)), dst)
        return dst, d
    except Exception:
        return None, None


def popup(title, text):
    try:
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo(title, text)
        r.destroy()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# HAP 解析：HAP 本质是 zip，pack.info / module.json 含版本信息，
# resources.index 中含应用名称字符串（$string:app_name 的实际值）。
# ---------------------------------------------------------------------------
# 签名预检开关：已修复魔数误判，重新启用
SIGN_PRECHECK_ENABLED = True

# HAP 签名块（HapSigningBlock）魔数：16 字节 "<hap sign block>"，
# 对应 HAP_SIG_BLOCK_MAGIC_LO = 0x676973207061683c（小端 "<hap sig"）
#       HAP_SIG_BLOCK_MAGIC_HI = 0x3e6b636f6c62206e（小端 "n block>"）
# 注意：此前误写成 "<hap sig block>"（15 字节，少一个 n），导致真实签名包被判为未签名。
HAP_SIGN_MAGIC = b"<hap sign block>"


def check_hap_signature(path):
    """检查 HAP 是否带签名块，返回 (state, detail)。

    state: True 已签名 / False 未签名 / None 无法判断。
    官方 HapSigningBlock 位于「文件数据」与「中央目录（Central Directory）」之间，
    尾部魔数为 16 字节 "<hap sign block>"。这里只判断「有没有签名」，
    证书链 / Profile / 设备 UDID 是否被设备接受仍需设备端校验。
    """
    try:
        size = os.path.getsize(path)
    except Exception as exc:
        return None, "无法读取文件：%s" % exc

    try:
        with open(path, "rb") as fh:
            # 签名块紧跟中央目录，读文件尾即可（16MB 足以覆盖超大中央目录）
            tail_len = min(size, 16 * 1024 * 1024)
            fh.seek(size - tail_len)
            data = fh.read(tail_len)
    except Exception as exc:
        return None, "读取签名块失败：%s" % exc

    # 定位中央目录起点：签名块必在其之前。限制搜索范围可避免把包内普通内容
    # 中偶然出现的相同字节串误判为签名块。
    cd_rel = len(data)
    eocd = data.rfind(b"PK\x05\x06")
    if eocd >= 0 and eocd + 22 <= len(data):
        try:
            cd_size, cd_off = struct.unpack_from("<II", data, eocd + 12)
            rel = cd_off - (size - tail_len)
            abs_cd_off = size - tail_len + rel
            if 0 <= rel <= len(data) and abs_cd_off + cd_size <= size:
                cd_rel = rel
        except Exception:
            pass

    idx = data[:cd_rel].rfind(HAP_SIGN_MAGIC)
    if idx >= 0:
        detail = "检测到 HAP 签名块"
        if idx + 20 <= len(data):
            ver = struct.unpack_from("<I", data, idx + 16)[0]
            if 1 <= ver <= 8:
                detail += "（版本 %d）" % ver
        return True, detail

    # 兼容早期 META-INF 形式的签名
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                up = name.upper()
                if up.startswith("META-INF/") and up.rsplit(".", 1)[-1] in ("RSA", "DSA", "EC", "SF"):
                    return True, "检测到 META-INF 签名文件"
    except Exception:
        pass

    return False, "未检测到签名块"


def parse_hap(path):
    info = {
        "file": path,
        "name": os.path.basename(path),
        "bundle": "",
        "version": "",
        "code": "",
        "size": human_size(os.path.getsize(path)),
        "api": "",
        "ability": "",
        "error": "",
    }
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            pack = None
            module = None
            if "pack.info" in names:
                try:
                    pack = json.loads(zf.read("pack.info").decode("utf-8", "replace"))
                except Exception:
                    pass
            if "module.json" in names:
                try:
                    module = json.loads(zf.read("module.json").decode("utf-8", "replace"))
                except Exception:
                    pass

            if pack:
                app = pack.get("summary", {}).get("app", {})
                info["bundle"] = app.get("bundleName", "")
                ver = app.get("version", {})
                info["version"] = str(ver.get("name", ""))
                info["code"] = str(ver.get("code", ""))
                mods = pack.get("summary", {}).get("modules", [])
                if mods:
                    api = mods[0].get("apiVersion", {})
                    compatible = api.get("compatible", "?")
                    target = api.get("target", "?")
                    info["api"] = "兼容 %s / 目标 %s" % (compatible, target)
                    info["ability"] = mods[0].get("mainAbility", "")

            if module:
                app = module.get("app", {})
                if not info["bundle"]:
                    info["bundle"] = app.get("bundleName", "")
                if not info["version"]:
                    info["version"] = str(app.get("versionName", ""))
                if not info["code"]:
                    info["code"] = str(app.get("versionCode", ""))
                if not info["api"]:
                    info["api"] = "兼容 %s / 目标 %s" % (
                        app.get("minAPIVersion", "?"),
                        app.get("targetAPIVersion", "?"),
                    )
                if not info["ability"]:
                    abilities = module.get("module", {}).get("abilities", [])
                    if abilities:
                        info["ability"] = abilities[0].get("name", "")

            if "resources.index" in names:
                raw = zf.read("resources.index").decode("utf-8", "replace")
                for key in ("app_name", "EntryAbility_label", "module_desc"):
                    match = re.search(
                        r"([^\x00]{1,60})\x00[^\x00]{0,6}\x00" + re.escape(key) + r"\x00",
                        raw,
                    )
                    if match:
                        value = "".join(ch for ch in match.group(1) if ch.isprintable()).strip()
                        if value and not value.startswith("$"):
                            info["name"] = value
                            break
    except Exception as exc:
        info["error"] = str(exc)
    return info


def parse_devices(output):
    devices = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("[empty") or "not found" in line.lower():
            continue
        token = line.split()[0].strip()
        if not token or token.startswith("[") or "[" in token:
            continue
        if re.fullmatch(r"[A-Za-z0-9_.:#-]{4,}", token) and token not in devices:
            devices.append(token)
    return devices


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
class App:
    def __init__(self, root):
        self.root = root
        self.hap_path = ""
        self.info = None
        self.devices = []
        self.msg_queue = queue.Queue()
        self.installing = False

        root.title(APP_TITLE)
        root.geometry("860x680")
        root.minsize(760, 600)
        self.configure_style()
        self.build_widgets()
        self.root.after(100, self.poll_queue)
        # 先取版本再扫设备，避免两个 hdc 进程同时抢占 8710 端口
        self.root.after(200, self.check_hdc)
        self.root.after(700, self.refresh_devices)

    def configure_style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("TFrame", background="#F5F7FA")
        st.configure("TLabelframe", background="#F5F7FA")
        st.configure("TLabelframe.Label", background="#F5F7FA", foreground="#1F4E79")
        st.configure("TButton", padding=6)
        st.configure("Accent.TButton", padding=10, font=("Microsoft YaHei UI", 11, "bold"))

    def build_widgets(self):
        root = self.root
        main = ttk.Frame(root, padding=14)
        main.pack(fill=tk.BOTH, expand=True)

        # 标题
        title = tk.Label(
            main,
            text="HAP 一键安装器",
            font=("Microsoft YaHei UI", 18, "bold"),
            fg="#1F4E79",
            bg="#F5F7FA",
        )
        title.pack(anchor=tk.W)
        sub = tk.Label(
            main,
            text="选择 .hap 包 → 连接设备 → 点击安装，效果等同于 DevEco Studio 点击运行",
            font=("Microsoft YaHei UI", 9),
            fg="#666666",
            bg="#F5F7FA",
        )
        sub.pack(anchor=tk.W, pady=(2, 12))

        # 文件选择
        file_frame = ttk.LabelFrame(main, text=" 1. 选择 HAP 包 ", padding=10)
        file_frame.pack(fill=tk.X)
        self.path_var = tk.StringVar(value="尚未选择文件")
        path_entry = ttk.Entry(file_frame, textvariable=self.path_var, state="readonly")
        path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(file_frame, text="浏览文件…", command=self.browse_file).pack(side=tk.LEFT)

        # 签名预检提示（位于「选择 HAP 包」下方、「包信息」上方；未签名用红字）
        self.sig_var = tk.StringVar(value="")
        self.sig_label = tk.Label(
            main,
            textvariable=self.sig_var,
            font=("Microsoft YaHei UI", 9, "bold"),
            fg="#C00000",
            bg="#F5F7FA",
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=800,
        )
        # 暂时关闭签名预检：不 pack 即完全隐藏，功能代码保留待修复后启用
        if SIGN_PRECHECK_ENABLED:
            self.sig_label.pack(fill=tk.X, pady=(6, 0))

        # 包信息
        info_frame = ttk.LabelFrame(main, text=" 2. 包信息 ", padding=10)
        info_frame.pack(fill=tk.X, pady=(12, 0))
        self.info_vars = {}
        fields = [
            ("name", "应用名称"),
            ("bundle", "包名"),
            ("version", "版本"),
            ("size", "文件大小"),
            ("api", "目标 API"),
            ("ability", "主 Ability"),
        ]
        for idx, (key, label) in enumerate(fields):
            row = idx // 2
            col = (idx % 2) * 2
            ttk.Label(info_frame, text=label + "：", foreground="#555555").grid(
                row=row, column=col, sticky=tk.W, padx=(6, 2), pady=4
            )
            var = tk.StringVar(value="—")
            ttk.Label(info_frame, textvariable=var, foreground="#111111").grid(
                row=row, column=col + 1, sticky=tk.W, padx=(2, 18), pady=4
            )
            self.info_vars[key] = var

        # 设备
        dev_frame = ttk.LabelFrame(main, text=" 3. 目标设备 ", padding=10)
        dev_frame.pack(fill=tk.X, pady=(12, 0))
        self.dev_var = tk.StringVar()
        self.dev_combo = ttk.Combobox(dev_frame, textvariable=self.dev_var, state="readonly", width=34)
        self.dev_combo.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(dev_frame, text="刷新设备", command=self.refresh_devices).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(dev_frame, text="安装驱动", command=self.install_driver_gui).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(dev_frame, text="无线调试", command=self.connect_network).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(dev_frame, text="重启 hdc", command=self.restart_hdc).pack(side=tk.LEFT)

        # 操作区
        action_frame = ttk.Frame(main, padding=(0, 14, 0, 6))
        action_frame.pack(fill=tk.X)
        self.launch_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(action_frame, text="安装成功后自动启动应用", variable=self.launch_var).pack(
            side=tk.LEFT, padx=(4, 16)
        )
        self.install_btn = ttk.Button(
            action_frame,
            text="安装到设备",
            style="Accent.TButton",
            command=self.install,
        )
        self.install_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 日志
        log_frame = ttk.LabelFrame(main, text=" 运行日志 ", padding=6)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        log_head = ttk.Frame(log_frame)
        log_head.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(log_head, text="清空日志", width=12, command=self.clear_log).pack(side=tk.RIGHT)
        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            height=12,
            font=("Consolas", 9),
            background="#FFFFFF",
            foreground="#222222",
            relief=tk.FLAT,
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.configure(state=tk.DISABLED)

        # 底部状态
        self.status_var = tk.StringVar(value="就绪")
        tk.Label(
            main,
            textvariable=self.status_var,
            font=("Microsoft YaHei UI", 9),
            fg="#888888",
            bg="#F5F7FA",
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(8, 0))

    # ---- 日志/状态：所有 UI 操作都通过主线程队列完成 ----
    def log(self, text):
        self.msg_queue.put(("log", str(text)))

    def set_status(self, text):
        self.msg_queue.put(("status", str(text)))

    def poll_queue(self):
        try:
            while True:
                kind, value = self.msg_queue.get_nowait()
                if kind == "log":
                    self.log_text.configure(state=tk.NORMAL)
                    self.log_text.insert(tk.END, value + "\n")
                    self.log_text.see(tk.END)
                    self.log_text.configure(state=tk.DISABLED)
                elif kind == "status":
                    self.status_var.set(value)
                elif kind == "devices":
                    self.devices = value
                    self.dev_combo["values"] = value
                    if value:
                        self.dev_var.set(value[0])
                    else:
                        self.dev_var.set("")
                elif kind == "done":
                    self.installing = False
                    self.install_btn.configure(state=tk.NORMAL, text="安装到设备")
        except queue.Empty:
            pass
        self.root.after(100, self.poll_queue)

    # ---- 按钮行为 ----
    def clear_log(self):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)
        self.status_var.set("日志已清空")

    def update_signature_hint(self, path):
        """选包后立即检查签名块：未签名用红字提示，避免白跑一次推包。"""
        state, detail = check_hap_signature(path)
        if state is True:
            self.sig_var.set("✓ 已签名（%s），可提交安装（证书仍由设备校验）" % detail)
            self.sig_label.configure(fg="#0F7B3F")
            self.log("[签名] %s" % detail)
        elif state is False:
            self.sig_var.set(
                "✗ 此包未签名（%s）：设备会拒绝安装并报 error: no signature file，请改用 *-signed.hap" % detail
            )
            self.sig_label.configure(fg="#C00000")
            self.log("[签名] 未检测到签名块，该包无法安装（设备返回 code:9568320 no signature file）。")
            self.log("[签名] 解决：用 DevEco 重新签名出包（Project Structure → Signing Configs），或用 hap-sign-tool 手动签名。")
        else:
            self.sig_var.set("? 签名状态无法判断：%s" % detail)
            self.sig_label.configure(fg="#8A6D3B")
            self.log("[签名] 预检失败：%s" % detail)

    def browse_file(self):
        path = filedialog.askopenfilename(
            title="选择 HAP 安装包",
            filetypes=[("HAP 安装包", "*.hap"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self.hap_path = path
        self.path_var.set(path)
        info = parse_hap(path)
        self.info = info
        self.info_vars["name"].set(info["name"])
        self.info_vars["bundle"].set(info["bundle"] or "—")
        self.info_vars["version"].set(
            (info["version"] + ("  (%s)" % info["code"] if info["code"] else "")) or "—"
        )
        self.info_vars["size"].set(info["size"])
        self.info_vars["api"].set(info["api"] or "—")
        self.info_vars["ability"].set(info["ability"] or "—")
        self.log("已选择：%s" % path)
        self.log(
            "解析结果：%s | 版本 %s | 大小 %s | 目标 %s"
            % (info["name"], info["version"], info["size"], info["api"])
        )
        if info["error"]:
            self.log("[提示] 包信息部分解析失败：%s" % info["error"])
        if SIGN_PRECHECK_ENABLED:
            self.update_signature_hint(path)
        self.set_status("已就绪，等待安装")

    def ask_yes_no(self, title, text):
        """从工作线程向主线程弹确认框并等待结果。"""
        box = {"ok": False}
        done = threading.Event()

        def ask():
            try:
                box["ok"] = messagebox.askyesno(title, text, parent=self.root)
            finally:
                done.set()

        try:
            self.root.after(0, ask)
        except Exception:
            return False
        done.wait(180)
        return box["ok"]

    def resolve_debug_conflict(self, device, path, info, install_path, attempt):
        """处理 code:9568336：debug 类型不一致无法覆盖安装，需先卸载旧版本。

        返回 (rc, out)。未执行卸载时返回 (1, "") 交由上层按失败处理。
        """
        bundle = (info.get("bundle") or "").strip()
        if not bundle:
            try:
                bundle = (parse_hap(path).get("bundle") or "").strip()
            except Exception:
                bundle = ""

        self.log("[诊断] code:9568336：设备上已安装的版本与本包的 debug 类型不一致（debug / release），不允许覆盖安装。")
        if not bundle:
            self.log("[结果] 需要卸载旧版本才能重装，但未能解析出包名。请手动执行：hdc uninstall <包名>")
            return 1, ""

        self.log("[说明] 解决方式：先卸载设备上的旧版本，再安装本包。卸载会清除该应用在设备上的数据。")
        if not self.ask_yes_no(
            "需要先卸载旧版本",
            "设备上已安装同一应用：\n%s\n\n但它与新包的 debug 类型不同，无法覆盖安装。\n\n"
            "是否卸载旧版本并重新安装？\n\n注意：这会清除该应用在设备上的全部数据。" % bundle,
        ):
            self.log("[取消] 未卸载旧版本，安装终止。")
            return 1, ""

        self.log("> hdc -t %s uninstall %s" % (device, bundle))
        rc_u, out_u = run_hdc(["-t", device, "uninstall", bundle], timeout=120)
        self.log(out_u.strip() or "(无输出)")
        if rc_u != 0:
            self.log("[警告] 卸载返回码 %s，可能未成功，仍继续尝试安装…" % rc_u)
        time.sleep(1.0)
        self.log("[重装] 重新安装本包…")
        return attempt(install_path)

    def check_hdc(self):
        def worker():
            rc, out = run_hdc(["-v"], timeout=15)
            version = out.strip().splitlines()[0] if out.strip() else "未知"
            self.set_status("hdc：%s  |  路径：%s" % (version, hdc_path()))

        threading.Thread(target=worker, daemon=True).start()

    def refresh_devices(self):
        self.set_status("正在扫描已连接设备…")

        def worker():
            rc, out = run_hdc(["list", "targets"], timeout=30)
            devices = parse_devices(out)
            if not devices:
                # hdc 服务冷启动时第一次列表可能为空，稍等再试一次
                time.sleep(0.8)
                rc, out = run_hdc(["list", "targets"], timeout=30)
                devices = parse_devices(out)

            if devices:
                self.log("[设备] " + "\n[设备] ".join(devices))
            elif detect_hdc_in_system():
                self.log("[设备] 未发现设备：Windows 已识别到 HDC 设备，请确认手机已弹出并点“允许 USB 调试”。")
            elif detect_problem_device():
                self.log("[设备] 检测到驱动异常的 USB 设备，最可能是缺少 HDC 驱动。请点击“安装驱动”。")
            else:
                self.log("[设备] 未检测到设备：请检查数据线是否为数据线、换一个 USB 口直连，")
                self.log("[设备] 或使用“无线调试”连接。已装过 DevEco 的电脑通常还需确认 USB 调试已开启。")

            self.msg_queue.put(("devices", devices))
            self.set_status("发现 %d 台设备" % len(devices) if devices else "未发现设备")

        threading.Thread(target=worker, daemon=True).start()

    def install_driver_gui(self):
        infs = find_driver_infs()
        if not infs:
            messagebox.showerror(
                "缺少驱动文件",
                "程序目录下的 drivers\\ 文件夹里没有 .inf 驱动文件。\n\n"
                "请把 DevEco Studio 里的 HarmonyOS-USB-Driver 目录\n"
                "（sdk\\default\\openharmony\\toolchains\\drivers\\）\n"
                "整个复制到本工具的 drivers\\ 目录下，再重新点击“安装驱动”。",
            )
            return
        if not is_admin():
            if relaunch_as_admin("--install-driver"):
                self.log("[驱动] 已以管理员身份启动驱动安装，完成后回到本窗口点“刷新设备”。")
            else:
                self.log("[驱动] 管理员权限获取失败或已取消。")
            return

        def worker():
            ok = 0
            for inf in infs:
                self.log("> pnputil /add-driver \"%s\" /install" % inf)
                rc, out = run_cmd(["pnputil", "/add-driver", inf, "/install"])
                self.log(out.strip() or "(无输出)")
                if rc == 0:
                    ok += 1
            run_cmd(["pnputil", "/scan-devices"], timeout=120)
            self.log("[驱动] 完成：成功 %d / 共 %d 个驱动包，已触发设备重扫。" % (ok, len(infs)))
            self.log("[驱动] 请拔插一次设备；若仍无设备，点“重启 hdc”再“刷新设备”。")
            run_hdc(["kill", "-r"], timeout=30)
            time.sleep(1.5)
            self.refresh_devices()

        threading.Thread(target=worker, daemon=True).start()

    def connect_network(self):
        from tkinter import simpledialog

        addr = simpledialog.askstring(
            "无线调试",
            "输入设备 IP:端口\n（开发者选项 → 无线调试 中查看，如 192.168.1.20:5555）",
            parent=self.root,
        )
        if not addr:
            return
        addr = addr.strip()

        def worker():
            self.log("> hdc tconn %s" % addr)
            rc, out = run_hdc(["tconn", addr], timeout=30)
            self.log(out.strip() or "(无输出)")
            time.sleep(0.6)
            self.refresh_devices()

        threading.Thread(target=worker, daemon=True).start()

    def restart_hdc(self):
        def worker():
            self.log("> hdc kill -r")
            run_hdc(["kill", "-r"], timeout=30)
            time.sleep(1.5)  # 等待 hdc 服务重新起来，避免立刻查询拿到空列表
            self.refresh_devices()

        threading.Thread(target=worker, daemon=True).start()

    def install(self):
        if self.installing:
            return
        if not self.hap_path or not os.path.isfile(self.hap_path):
            messagebox.showwarning("未选择文件", "请先浏览选择一个 .hap 安装包。")
            return
        device = self.dev_var.get().strip()
        if not device:
            if len(self.devices) == 1:
                device = self.devices[0]
            else:
                messagebox.showwarning("未选择设备", "请先用数据线连接设备，并点击“刷新设备”。")
                return

        self.installing = True
        self.install_btn.configure(state=tk.DISABLED, text="安装中…")
        self.set_status("正在安装，请稍候…")
        path = self.hap_path
        info = self.info or {}
        launch = self.launch_var.get()

        def attempt(ip):
            args = ["-t", device, "install", "-r", ip]
            self.log("> hdc " + " ".join(args))
            rc, out = run_hdc(args, timeout=600)
            self.log(out.strip() if out.strip() else "(无输出)")
            return rc, out

        def worker():
            self.log("=" * 60)
            self.log("目标设备：%s" % device)
            self.log("原始文件：%s" % path)
            temp_dir = None
            rc, out = 1, ""
            try:
                plan = hdc_install_attempts(path)
                used_ip = plan[0][1]
                for label, ip in plan:
                    self.log("安装包：%s  [%s]" % (ip, label))
                    used_ip = ip
                    rc, out = attempt(ip)
                    if not is_open_error(out):
                        break
                    self.log("[重试] hdc 无法打开该路径，换下一种路径形式…")
                else:
                    # 所有路径形式都被拒绝打开 → 复制到纯 ASCII 临时目录再试
                    self.log("[重试] 复制安装包到纯 ASCII 临时目录后再安装…")
                    tmp_path, temp_dir = copy_to_ascii_temp(path)
                    if tmp_path:
                        self.log("安装包：%s  [临时副本]" % tmp_path)
                        used_ip = tmp_path
                        rc, out = attempt(tmp_path)
                    else:
                        self.log("[失败] 无法创建纯 ASCII 临时目录（请检查磁盘权限）。")

                if is_open_error(out):
                    self.log("[结果] hdc 始终无法打开本地文件，安装未开始。")
                    self.log("[原因] 多为路径含中文/特殊字符、文件被占用，或杀毒软件拦截读取。")
                    self.set_status("安装失败：hdc 打不开文件")
                else:
                    if is_debug_type_conflict(out):
                        rc, out = self.resolve_debug_conflict(device, path, info, used_ip, attempt)
                    failed = rc != 0 or "error:" in out.lower() or "install failed" in out.lower()
                    if failed:
                        low = out.lower()
                        if is_debug_type_conflict(out):
                            self.log("[结果] 安装失败：debug 类型仍不一致，未完成安装。")
                            self.log("[建议] 手动卸载后重试：hdc -t %s uninstall <包名>，或让打包方把" % device)
                            self.log("       build-profile.json5 的 debuggable 配置与设备已装版本保持一致后重新出包。")
                            self.set_status("安装失败：debug 类型不一致")
                        elif "signature" in low or "verify" in low:
                            self.log("[结果] 安装失败：签名校验未通过（当前包无签名或证书不匹配）。")
                        elif "code:" in low and "9568320" in low:
                            self.log("[结果] 安装失败：包与设备 API 版本或签名配置不匹配。")
                        else:
                            self.log("[结果] 安装失败（返回码 %s）。请检查设备授权、签名与 API 版本。" % rc)
                        if not is_debug_type_conflict(out):
                            self.set_status("安装失败")
                    else:
                        self.log("[结果] 安装成功。")
                        self.set_status("安装成功")
                        if launch and info.get("bundle") and info.get("ability"):
                            start_args = [
                                "-t",
                                device,
                                "shell",
                                "aa",
                                "start",
                                "-b",
                                info["bundle"],
                                "-a",
                                info["ability"],
                            ]
                            self.log("> hdc " + " ".join(start_args))
                            rc2, out2 = run_hdc(start_args, timeout=60)
                            self.log(out2.strip() if out2.strip() else "(无输出)")
                            self.log("[结果] 应用已启动。" if rc2 == 0 else "[结果] 启动应用失败，但安装已完成。")
            finally:
                if temp_dir:
                    import shutil

                    shutil.rmtree(temp_dir, ignore_errors=True)
            self.log("=" * 60)
            self.msg_queue.put(("done", None))

        threading.Thread(target=worker, daemon=True).start()


def main():
    # 管理员模式：仅安装随包驱动后退出
    if "--install-driver" in sys.argv:
        if not is_admin():
            popup("需要管理员权限", "安装 USB 驱动需要管理员权限，请右键以管理员身份运行。")
            return 1
        code = install_drivers_cli()
        popup(
            "驱动安装",
            "驱动安装完成，请回到主窗口点击“刷新设备”。"
            if code == 0
            else "驱动安装未完成，请检查 drivers 目录是否包含 .inf 文件。",
        )
        return code

    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
