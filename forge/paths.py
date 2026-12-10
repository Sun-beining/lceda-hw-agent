# -*- coding: utf-8 -*-
"""forge/paths.py —— 唯一路径入口（源码运行 / 打包成 exe 两种形态）

为什么需要它：
  PyInstaller 打包后 `__file__` 指向临时解包目录（_MEIPASS），
  如果还按 `parents[N]` 推路径，会出现两个问题：
    · 读不到 web/ 和 kb/entries.json（它们在 _MEIPASS 里，这个对）
    · **把 .forge_memory 写进临时目录** —— 程序一关就没了（这个错）

所以分成两个根：
  RES   = 只读资源（web/、kb 数据）—— 打包后在 _MEIPASS
  APP   = 可写数据（.forge_memory/）—— 永远在 exe 旁边（或源码根目录）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    RES = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    APP = Path(sys.executable).resolve().parent
else:
    RES = Path(__file__).resolve().parents[1]
    APP = RES

# 允许环境变量覆盖（测试与多实例用）
MEM_ROOT = Path(os.environ.get("FORGE_MEMORY_DIR") or (APP / ".forge_memory"))
WEB_DIR = RES / "web"
