# -*- coding: utf-8 -*-
"""run_desktop.py —— 打包入口（PyInstaller 从这里开始）

打包命令见 build_exe.bat / docs/桌面版打包.md
"""
import sys

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from forge.desktop import main
    sys.exit(main())
