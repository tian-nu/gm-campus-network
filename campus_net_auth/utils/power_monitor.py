"""
Windows 电源事件监听器
通过子类化 Tkinter 窗口的 WndProc 拦截 WM_POWERBROADCAST 消息，
精准检测系统睡眠/休眠/唤醒事件，无需轮询。
"""

import logging
import sys
from typing import Callable, Optional

# 仅在 Windows 上可用
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    # Windows 消息常量
    WM_POWERBROADCAST = 0x0218

    # 电源事件类型
    PBT_APMSUSPEND = 0x0004              # 系统即将进入睡眠
    PBT_APMRESUMEAUTOMATIC = 0x0012      # 系统自动唤醒（也可能伴随 PBT_APMRESUMESUSPEND）
    PBT_APMRESUMESUSPEND = 0x0007        # 系统因用户操作唤醒
    PBT_POWERSETTINGCHANGE = 0x8013      # 电源设置变化

    # SetWindowLongPtr 在 32/64 位下名称不同
    #
    # 关键：ctypes 默认按 c_int 处理返回值、按 c_int 处理指针参数。
    # 64 位下 WndProc 地址超过 2^31，不显式声明 argtypes/restype 会直接抛
    # OverflowError: int too long to convert，监听静默失效；
    # 即便设进去了，GetWindowLongPtrW 返回的 64 位地址也会被截断成 32 位。
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        SetWindowLongPtr = ctypes.windll.user32.SetWindowLongPtrW
        GetWindowLongPtr = ctypes.windll.user32.GetWindowLongPtrW
    else:
        SetWindowLongPtr = ctypes.windll.user32.SetWindowLongW
        GetWindowLongPtr = ctypes.windll.user32.GetWindowLongW

    GWLP_WNDPROC = -4

    # LONG_PTR 在 64 位是 8 字节，32 位是 4 字节
    LONG_PTR = ctypes.c_ssize_t

    SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
    SetWindowLongPtr.restype = LONG_PTR
    GetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int]
    GetWindowLongPtr.restype = LONG_PTR

    CallWindowProc = ctypes.windll.user32.CallWindowProcW

    # WndProc 类型
    #   LRESULT  = LONG_PTR（64 位下不能用 c_long，会把返回值截断）
    #   WPARAM   = UINT_PTR，LPARAM = LONG_PTR
    WNDPROC = ctypes.WINFUNCTYPE(
        LONG_PTR,               # LRESULT
        wintypes.HWND,          # HWND
        ctypes.c_uint,          # MSG (UINT)
        ctypes.c_size_t,        # WPARAM (UINT_PTR)
        ctypes.c_ssize_t,       # LPARAM (LONG_PTR)
    )

    CallWindowProc.argtypes = [LONG_PTR, wintypes.HWND, ctypes.c_uint,
                               ctypes.c_size_t, ctypes.c_ssize_t]
    CallWindowProc.restype = LONG_PTR


class PowerMonitor:
    """
    Windows 电源事件监听器

    通过子类化 Tkinter 窗口的 WndProc，拦截 WM_POWERBROADCAST 消息，
    在系统睡眠/唤醒时触发回调，无需轮询，零延迟零误判。

    用法：
        monitor = PowerMonitor(tk_root, on_resume=callback, on_suspend=callback)
        monitor.start()
        # ... 退出时
        monitor.stop()
    """

    def __init__(
        self,
        root,
        on_resume: Optional[Callable[[], None]] = None,
        on_suspend: Optional[Callable[[], None]] = None,
    ):
        """
        初始化电源监听器

        Args:
            root: Tkinter 根窗口
            on_resume: 系统唤醒回调
            on_suspend: 系统睡眠回调
        """
        self.logger = logging.getLogger(__name__)
        self.root = root
        self.on_resume = on_resume
        self.on_suspend = on_suspend
        self._is_monitoring = False
        self._original_wndproc = None
        self._new_wndproc = None

    @property
    def is_running(self) -> bool:
        """是否正在监听"""
        return self._is_monitoring and self._original_wndproc is not None

    def start(self) -> None:
        """启动电源事件监听"""
        if sys.platform != "win32":
            self.logger.debug("非 Windows 平台，跳过电源监听")
            return

        if self._is_monitoring:
            self.logger.warning("电源监听已在运行")
            return

        try:
            hwnd = self.root.winfo_id()
            if not hwnd:
                self.logger.error("无法获取 Tkinter 窗口句柄")
                return

            # 保存原始 WndProc
            self._original_wndproc = GetWindowLongPtr(hwnd, GWLP_WNDPROC)
            if not self._original_wndproc:
                self.logger.error("无法获取原始 WndProc")
                return

            # 创建新的 WndProc 回调
            original = self._original_wndproc

            def _wnd_proc(hwnd, msg, wparam, lparam):
                """自定义 WndProc：拦截电源消息，其余交给原始处理器"""
                if msg == WM_POWERBROADCAST:
                    event_type = wparam
                    if event_type in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                        self.logger.info(f"检测到系统唤醒事件 (0x{event_type:04X})")
                        if self.on_resume:
                            try:
                                self.on_resume()
                            except Exception as e:
                                self.logger.error(f"唤醒回调异常: {e}")
                    elif event_type == PBT_APMSUSPEND:
                        self.logger.info("检测到系统进入睡眠")
                        if self.on_suspend:
                            try:
                                self.on_suspend()
                            except Exception as e:
                                self.logger.error(f"睡眠回调异常: {e}")
                    # 返回 TRUE 表示已处理
                    return 1

                # 其他消息交给原始 WndProc
                return CallWindowProc(original, hwnd, msg, wparam, lparam)

            self._new_wndproc = WNDPROC(_wnd_proc)

            # 替换 WndProc
            result = SetWindowLongPtr(
                hwnd,
                GWLP_WNDPROC,
                ctypes.cast(self._new_wndproc, ctypes.c_void_p).value,
            )

            if not result:
                self.logger.error("SetWindowLongPtr 失败")
                self._original_wndproc = None
                self._new_wndproc = None
                return

            self._is_monitoring = True
            self.logger.info("电源事件监听已启动")

        except Exception as e:
            self.logger.error(f"启动电源监听失败: {e}")
            self._original_wndproc = None
            self._new_wndproc = None

    def stop(self) -> None:
        """停止电源事件监听，恢复原始 WndProc"""
        if not self._is_monitoring or not self._original_wndproc:
            return

        try:
            hwnd = self.root.winfo_id()
            if hwnd:
                SetWindowLongPtr(
                    hwnd,
                    GWLP_WNDPROC,
                    self._original_wndproc,
                )
        except Exception as e:
            self.logger.error(f"恢复 WndProc 失败: {e}")

        self._is_monitoring = False
        self._original_wndproc = None
        self._new_wndproc = None
        self.logger.info("电源事件监听已停止")
