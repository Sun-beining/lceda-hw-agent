# -*- coding: utf-8 -*-
"""forge/desktop.py —— 双击就开的桌面版（原生窗口，不是浏览器）

用户要求（2026-12-10）：「下一步我需要能直接点 EXE 文件就能打开的 agent 软件，
而不是还需要借助浏览器使用的网页。」

做法：
  · 服务端仍在本地起（复用 forge.serve 的全部逻辑，一行不改）
  · 外面套一个 **WebView2 原生窗口**（pywebview）—— 不是浏览器标签页
  · 窗口关掉 = 服务停掉，不留后台进程

为什么不直接打包成纯 GUI：
  · 界面已经是一整套 HTML（四栏/弹窗/日志），重写成 Qt 等于推倒重来
  · WebView2 是 Windows 10/11 自带的系统组件，用户机器上已有，不需要额外装
  · 关键差别是**窗口归属**：pywebview 开的是自己的窗口，没有地址栏、没有标签页

命令行：
  python -m forge.desktop              # 正常启动
  python -m forge.desktop --port 8810  # 指定端口
  python -m forge.desktop --browser    # 调试：退回浏览器模式
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
import urllib.request

APP_TITLE = "铸板 Forge · 硬件开发 Agent"


def _free_port(prefer: int = 8810) -> int:
    """端口被占就往后找，别因为一个端口起不来。

    ★ 别加 SO_REUSEADDR：Windows 上它允许"抢占"已被监听的端口，
      于是探测永远成功，真正 bind 时才炸。裸 bind 才是可靠的占用检测。
    """
    for p in range(prefer, prefer + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return prefer


def _wait_ready(port: int, timeout: float = 25.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port,
                                        timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:                                 # noqa: BLE001
            time.sleep(0.2)
    return False


def _serve_in_thread(port: int) -> threading.Thread:
    """把 HTTP 服务放进后台线程（daemon：窗口关掉进程就退）。"""
    from http.server import ThreadingHTTPServer
    from .serve import Handler

    def run():
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        srv.serve_forever()

    th = threading.Thread(target=run, daemon=True, name="forge-http")
    th.start()
    return th


class _Tee:
    """同时写到控制台和文件 —— 打包后没有控制台可看，但文件能事后查。"""

    def __init__(self, *streams):
        self.streams = [x for x in streams if x]

    def write(self, data):
        for st in self.streams:
            try:
                st.write(data)
                st.flush()
            except Exception:                             # noqa: BLE001
                pass
        return len(data)

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except Exception:                             # noqa: BLE001
                pass

    def isatty(self):
        return False


def _open_app_log():
    """把 stdout/stderr 复制一份到 .forge_memory/app.log —— 这是我能读到的"控制台"。"""
    try:
        from .paths import MEM_ROOT
        MEM_ROOT.mkdir(parents=True, exist_ok=True)
        f = open(MEM_ROOT / "app.log", "a", encoding="utf-8", buffering=1)
        f.write("\n==== %s 启动 ====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        sys.stdout = _Tee(sys.__stdout__, f)
        sys.stderr = _Tee(sys.__stderr__, f)
        return f
    except Exception:                                     # noqa: BLE001
        return None


def main(argv=None) -> int:
    _logf = _open_app_log()
    ap = argparse.ArgumentParser(prog="forge.desktop", description=APP_TITLE)
    ap.add_argument("--port", type=int, default=8810)
    ap.add_argument("--browser", action="store_true", help="调试：用默认浏览器打开")
    ap.add_argument("--headless", action="store_true",
                    help="只起服务不开窗口（自测/服务器用）")
    a = ap.parse_args(argv)

    port = _free_port(a.port)
    print("[i] 端口 %d，数据目录 %s" % (port, __import__("forge.paths", fromlist=["MEM_ROOT"]).MEM_ROOT))
    _serve_in_thread(port)
    if not _wait_ready(port):
        print("[x] 服务没起来，端口 %d" % port)
        return 2
    url = "http://127.0.0.1:%d/" % port

    if a.headless:
        print("[i] headless 模式：http://127.0.0.1:%d/  （Ctrl+C 退出）" % port)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    if a.browser:
        import webbrowser
        webbrowser.open(url)
        print("[i] 浏览器模式：%s（Ctrl+C 退出）" % url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    try:
        import webview
    except Exception as e:                                # noqa: BLE001
        print("[x] 没有 pywebview（%s），退回浏览器" % e)
        import webbrowser
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    win = webview.create_window(APP_TITLE, url, width=1440, height=920,
                                min_size=(1100, 700), text_select=True)
    # 用 EdgeChromium（WebView2）；用户机器上没有就退回系统默认后端
    try:
        webview.start(gui="edgechromium", debug=False)
    except Exception:                                     # noqa: BLE001
        webview.start(debug=False)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
