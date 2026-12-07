# -*- coding: utf-8 -*-
"""墨墨桌面管理助手（SJ-desktop-manager）—— 启动入口。

运行方式：python main.py
依赖：仅使用 Python 标准库（tkinter），无需 pip install。
"""
import os
import sys
import time
import traceback

# 保证以任意工作目录启动时都能找到 core/gui 包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_LOG_PATH = ""
_LOG_MAX = 1024 * 1024      # 单个日志超过 1MB 轮转一次，只保留一份 .1


def _app_dir():
    """程序所在目录（PyInstaller 打包后 __file__ 落在临时解包目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _setup_logging():
    """把 stdout/stderr 接到 logs/app.log，返回日志路径（都不可写则返回 ""）。

    pythonw.exe 下 sys.stdout 和 sys.stderr 都是 None（本机 Python 3.13 实测），
    任何 print / traceback.print_exc() 的输出都会被直接丢弃——出问题时既没有
    控制台也没有文件，用户看到的只是「双击没反应」。
    这里统一落到文件，顺带让 gui/app.py 页面兜底里的 print_exc 真正生效。
    """
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    for d in (os.path.join(_app_dir(), "logs"),
              os.path.join(local, "MoMoDesktopManager", "logs")):
        try:
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, "app.log")
            if os.path.isfile(path) and os.path.getsize(path) > _LOG_MAX:
                os.replace(path, path + ".1")
            f = open(path, "a", encoding="utf-8", buffering=1)
            f.write("\n===== 启动 %s =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        except OSError:
            continue        # 只读安装目录 / 盘满：换下一个候选目录
        sys.stdout = f
        sys.stderr = f
        return path
    return ""


def _report_fatal(exc, log_path):
    """启动失败的最后一道防线：写堆栈 + 原生弹窗。

    pythonw 没有控制台，Tk 也可能还没起来，MessageBox 是唯一能让人看见的渠道。
    """
    try:
        # 显式传入 exc，不依赖 sys.exc_info()：本函数在 except 块之外被调用时
        # print_exc() 只会打印一行 "NoneType: None"，把真正的堆栈弄丢。
        traceback.print_exception(type(exc), exc, exc.__traceback__)
        sys.stderr.flush()
    except Exception:
        pass
    msg = "启动失败：%s\n\n%s" % (exc.__class__.__name__, exc)
    msg += ("\n\n完整堆栈已写入：\n%s" % log_path if log_path
            else "\n\n（日志目录不可写，未能保存堆栈）")
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "墨墨桌面管理助手", 0x10)
    except Exception:
        pass


def main():
    global _LOG_PATH
    _LOG_PATH = _setup_logging()
    from core.dpi import enable_dpi_awareness    # 必须在创建任何窗口前调用
    enable_dpi_awareness()
    from gui.app import App
    app = App()
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:        # SystemExit / KeyboardInterrupt 不在兜底范围
        _report_fatal(exc, _LOG_PATH)
        raise SystemExit(1)
