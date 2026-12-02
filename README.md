# HAP 一键安装器 · OpenHarmony

> 一个免装 DevEco Studio 的 OpenHarmony / HarmonyOS HAP 安装小工具：选包 → 连设备 → 点安装，效果等同于 DevEco Studio 点「运行」。

![platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6)
![python](https://img.shields.io/badge/python-3.8%2B-3776AB)
![ui](https://img.shields.io/badge/UI-Tkinter-4B8BBE)
![license](https://img.shields.io/badge/license-MIT-green)

---

## 为什么需要它

给非开发人员（测试、产线、客户现场）装 HAP 包，传统做法是装完整套 DevEco Studio，几个 G，还要配 SDK、配环境变量。

本工具把这条链路压成一个二十多 MB 的绿色包：

- **hdc + libusb 随包自带**，不依赖系统环境变量，也不需要装 DevEco；
- **内置 Rockchip（RK35 系列）Windows USB 驱动**，一键 `pnputil` 安装，解决「插上没反应」；
- **路径问题全部内部消化**，HAP 放桌面、下载、微信接收目录、中文文件夹都能装。

---

## 功能特性

| 功能 | 说明 |
|---|---|
| HAP 信息解析 | 直接读包内 `pack.info` / `module.json`，显示应用名、包名、版本、目标 API、主 Ability、文件大小 |
| 签名预检 | 选包即读取签名块，未签名红字、已签名绿字提示（只判断有无签名，不做验签） |
| 设备枚举 | 调用 `hdc list targets`，自动识别未授权设备并给出提示 |
| 一键装驱动 | UAC 提权后 `pnputil /add-driver ... /install`，装完自动 `/scan-devices` 重扫并重启 hdc |
| 无线调试 | 输入 `IP:端口` 走 `hdc tconn`，**完全不需要 USB 驱动** |
| 安装 + 启动 | `hdc install -r`，成功后可选自动 `aa start` 拉起应用 |
| 冲突自动处理 | 识别 `code:9568336`（debug 类型不一致），可一键卸载旧版本并重装 |
| 路径容错 | 正斜杠 / 中文 / 空格 / 超长路径自动逐级降级重试（见下文） |
| 实时日志 | 每条 hdc 命令与原始输出都打印到窗口，可一键清空 |

---

## 快速开始

### 方式一：直接下载（推荐给使用者）

1. 到 [Releases](../../releases) 下载最新的 `HAP安装工具.zip`；
2. 解压到**英文路径**（例如 `D:\Tools\HapInstaller`），双击 `HapInstaller.exe`；
3. 连设备 → 点「刷新设备」→ 选包 → 点「安装到设备」。

> 首次使用若设备识别不到，先点一次「安装驱动」（会弹 UAC，选「是」）。

### 方式二：源码运行（推荐给开发者）

```bash
git clone https://github.com/<your-name>/hap-installer.git
cd hap-installer
python hap_installer.py
```

仅依赖 Python 3.8+ 标准库（含 tkinter），无需 `pip install`。

---

## 使用说明

### 三步装包

```
1. 浏览文件…    →  选择 .hap（支持任意目录）
2. 刷新设备     →  下拉框选中目标设备
3. 安装到设备   →  日志区实时显示 hdc 交互过程
```

勾选「安装成功后自动启动应用」可在安装完成后自动执行 `aa start -b <bundle> -a <ability>`。

### 设备连不上怎么办

软件通过「设备管理器里有没有 HDC 设备」+「hdc 是否枚举到目标」两个信号做分流诊断：

| 日志提示 | 含义 | 处理 |
|---|---|---|
| Windows 已识别到 HDC 设备 | 驱动正常，设备未授权 | 在设备屏幕上点「允许 USB 调试」 |
| 检测到驱动异常的 USB 设备 | 驱动缺失（黄叹号） | 点「安装驱动」 |
| 未检测到 USB 设备 | 系统层面没看到设备 | 换线 / 换口 / 改用无线调试 |

### 驱动方案对照

| 设备类型 | 需要的驱动 | 本工具是否内置 |
|---|---|---|
| RK35 系列开发板（RK3568 / RK3588 等） | `android_winusb.inf`（VID_2207，WinUSB） | ✅ 已内置 |
| 同上，烧录模式 | `rockusb.inf` | ✅ 已内置 |
| 华为手机 / 平板（HarmonyOS） | `HarmonyOS-USB-Driver` | ❌ 需自行放入 `drivers/`，或改用无线调试 |
| 任意设备 | 无需驱动 | ✅ 用「无线调试」直接连 |

RK35 的 hdc 接口是 `bInterfaceClass=0xFF` 厂商自定义类，Windows 默认驱动不认它，必须装上面这套带签名的 WinUSB 驱动——这就是「装过 DevEco 的电脑能用、干净电脑不能用」的真正原因。

### 无线调试（免驱动兜底）

设备上开启：`设置 → 开发者选项 → 无线调试`（与电脑同一局域网），
点工具里的「无线调试」，输入设备屏幕上显示的 `IP:端口`（如 `192.168.1.20:35563`），
连上后点「刷新设备」，列表里会出现形如 `192.168.1.20:35563` 的条目。

---

## 路径容错机制

hdc 在 Windows 上对本地文件路径相当挑剔，这是最容易踩的坑：

- **只认反斜杠盘符路径**（`D:\a\b.hap`）。传 `D:/a/b.hap` 会被当成相对路径，
  拼到 hdc 的工作目录后面，报：

  ```
  [Fail]Error opening file: no such file or directory,
  path:...\HapInstaller\_internal\D:/a/b.hap
  ```

- 中文、空格、超长路径在部分版本上同样解析失败。

因此安装前会按顺序尝试，任一成功即停止，全部失败才判定为路径问题：

```
① 标准绝对路径   D:\blue\app.hap
② 8.3 短路径     D:\BLUE\APP~1.HAP
③ 纯 ASCII 临时副本  C:\...\Temp\hapinst_xxx\install.hap  （装完自动删除）
```

> 实测注意：Windows 的 8.3 短名**不会转换中日韩字符**（`测试包.hap` → `测试包~1.HAP`），
> 所以中文路径真正兜底的是第 ③ 步，且临时目录本身也做了 ASCII 校验，避开中文用户名。

日志中的 `原始文件：` 与 `安装包：` 两行就是实际提交给 hdc 的路径，排查时看这两行即可。

---

## 签名预检

选择 HAP 后立刻检查是否带签名块，结果显示在「选择 HAP 包」下方：

- ✓ 绿色：已签名，可提交安装（证书仍由设备校验）
- ✗ 红色：未签名，设备会返回 `code:9568320 error: no signature file`
- ? 棕灰：读取失败，无法判断

判断依据：已签名的 HAP 会在「文件数据」与「中央目录」之间插入 `HapSigningBlock`，
尾部有 16 字节魔数 `<hap sign block>`（对应官方 `HAP_SIG_BLOCK_MAGIC_LO/HI`）。
实现见 `check_hap_signature()`：先按 EOCD 定位中央目录，只在其之前搜索魔数，
避免把包内普通内容误判为签名；不解析 PKCS7、不做完整验签。

> 曾把魔数误写成 `<hap sig block>`（少一个 `n`），导致真实签名包被判为未签名；
> 现已修正，并用真实的 signed / unsigned 包做过回归验证。

> 预检只回答「有没有签名」，不回答「这台设备是否接受这个证书」——
> 证书链、Profile 包名、调试设备 UDID 等仍需设备端校验。签名是否正确最终以
> 设备返回的错误码为准（`error: signature verify failed` 表示证书/Profile 不匹配）。

---

## 常见报错

| 日志 | 原因 | 解决 |
|---|---|---|
| `Error opening file: no such file or directory` | 路径格式不对 / 文件被移动 / 被杀软锁定 | 用新版（自动容错）；确认文件存在且未被占用 |
| `error: signature verify failed` | 包签名不匹配 | 换成签名后的 hap，`*-unsigned.hap` 正常设备装不上 |
| `error: 9568320 error: no signature file` | 包里没有签名块 | 用签名后的 `*-signed.hap`，不要用 `*-unsigned.hap` |
| `error: 9568336 install debug type not same` | 设备已装版本的 debug 标志（debug / release）与新包不同 | 工具会弹窗询问是否卸载旧版本后重装；也可手动 `hdc uninstall <包名>` |
| `Not match target founded` | 设备未连接或未授权 | 刷新设备，检查连接与授权弹窗 |
| `install failed due to grant request permissions failed` | 申请了系统级权限 | 去掉该权限或改用系统签名 |
| 返回码 0 但显示失败 | 部分 hdc 失败也返回 0 | 工具已改为按输出文本判定，无需处理 |

---

## 项目结构

```
hap-installer/
├── hap_installer.py        # 全部逻辑（单文件，约 850 行）
├── HapInstaller.spec       # PyInstaller 打包配置
├── hdc.exe                 # OpenHarmony API 11 hdc（随包分发）
├── libusb_shared.dll       # hdc 的 USB 后端
├── drivers/                # 随包分发的 Windows USB 驱动
│   ├── README.txt
│   └── rk35/
│       ├── ADBDriver/      # android_winusb.inf + 签名 catalog（hdc 用）
│       └── rockusb/        # rockusb.inf/.sys/.cat（烧录模式）
└── dist/HapInstaller/      # 打包产物（不入库，见 .gitignore）
```

代码结构（`hap_installer.py`）：

| 区块 | 作用 |
|---|---|
| `run_hdc()` / `hdc_path()` | 定位并使用随包 hdc，统一 UTF-8 / GBK 输出解码 |
| `parse_hap()` | 以 zip 方式解析包内元信息，不依赖 SDK |
| `parse_devices()` | 解析 `list targets` 输出，过滤 `[Empty]` / `[Fail]` |
| `is_admin()` / `install_drivers_cli()` | UAC 提权 + `pnputil` 批量装驱动 |
| `path_for_hdc()` / `hdc_install_attempts()` | 路径容错（见上一节） |
| `detect_hdc_in_system()` / `detect_problem_device()` | 区分「缺驱动」与「未授权」，避免误导 |
| `App` | Tkinter 界面，后台线程跑 hdc，队列回传日志防卡 UI |

---

## 从源码构建

```bash
python -m pip install pyinstaller
pyinstaller HapInstaller.spec --noconfirm
# 产物：dist/HapInstaller/HapInstaller.exe
```

`HapInstaller.spec` 中的 `datas` 决定了随包内容，新增驱动时把它放进 `drivers/` 即可自动收录：

```python
datas=[('hdc.exe', '.'), ('libusb_shared.dll', '.'), ('drivers', 'drivers')]
```

Windows 下打包，仅支持 Windows 目标平台。

---

## 已知限制

- **仅 Windows**：依赖 `pnputil`、`GetShortPathNameW`、UAC 等 Windows 专有机制；
- **华为官方驱动未内置**：DevEco Studio 6.x 的 SDK 已不再附带 `drivers` 目录，需自行放入或使用无线调试；
- **命令行 API 受限于 hdc 本身**：安装成功与否取决于设备 API 版本与签名策略，本工具不参与签名；
- **无图标与安装程序**：绿色免安装，双击即用（可自行用 `--icon` 补图标）。

---

## 第三方组件

| 组件 | 来源 | 说明 |
|---|---|---|
| `hdc.exe` | OpenHarmony SDK | 遵循 OpenHarmony 开源许可 |
| `libusb_shared.dll` | libusb | LGPL 2.1 |
| `drivers/rk35/*` | Rockchip DriverAssistant | 版权归 Rockchip，再分发前请确认合规 |

> ⚠️ 上传公开仓库时建议：驱动与 hdc 二进制若涉及再分发限制，可改为放在 Release 附件中，或用 Git LFS 管理。

---

## License

MIT，详见 [LICENSE](LICENSE)。`drivers/` 与 `hdc.exe` 等第三方二进制不受此许可约束，
再分发前请按「第三方组件」一节确认合规。
