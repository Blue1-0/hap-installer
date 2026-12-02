USB 驱动目录
============

本目录用于存放鸿蒙设备的 Windows USB 驱动，程序设备区“安装驱动”会递归
查找这里所有 .inf 并自动安装（需管理员权限）。

已内置（无需再处理）
--------------------
rk35\                          Rockchip RK35 系列（RK3566/RK3568/RK3588 等）
  ADBDriver\android_winusb.inf   HDC/ADB 用的 WinUSB 驱动
                                (USB\VID_2207&PID_0006, 0010~0015&MI_01)
                                catalog: androidwinusba64.cat / androidwinusb86.cat
  rockusb\rockusb.inf            Rockusb 烧录模式驱动 (VID_2207&PID_060x~12xx)
来源：Rockchip 官方 DriverAssitant v5.12

需要自行补充
------------
华为手机/平板（HarmonyOS）需另放 HarmonyOS-USB-Driver：
  DevEco Studio\sdk\default\openharmony\toolchains\drivers\HarmonyOS-USB-Driver\
把整个文件夹复制到本目录（保留子目录即可），程序会自动递归查找其 .inf。
注意：DevEco Studio 6.0 及以后版本可能不再随包附带该目录，
      可从华为开发者网站下载 “HarmonyOS USB Driver”，或用 Zadig 装 libusb-win32。

目录结构示例
------------
drivers\
  rk35\ADBDriver\...
  rk35\rockusb\...
  HarmonyOS-USB-Driver\...      (可选，华为设备)

说明
----
- 安装驱动需要管理员权限，程序会自动请求提权。
- 安装完成后建议拔插一次设备，然后“重启 hdc”→“刷新设备”。
- 若某类设备仍识别不到，可用主界面的“无线调试”（hdc tconn）免驱连接。
