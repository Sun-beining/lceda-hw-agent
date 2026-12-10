# -*- coding: utf-8 -*-
"""从浏览器 LevelDB 里把铸板的 localStorage 挖出来。

为什么要这个：会话和产物只存在浏览器 localStorage，服务端没有 ——
用户说"我不好描述问题"，那就得先把内容读出来。这也是个设计缺陷的证据。
"""
import sys
from pathlib import Path

D = Path(r"C:\Users\华儿开始的地方\AppData\Local\Microsoft\Edge\User Data\Default\Local Storage\leveldb")


def score(txt: str) -> float:
    """给解码结果打分：CJK 汉字 + 常见 ASCII 越多越好，控制字符扣分。"""
    good = 0
    for ch in txt[:8000]:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF:      # 汉字
            good += 3
        elif 0x3000 <= o <= 0x303F:    # 中文标点
            good += 2
        elif 32 <= o < 127:
            good += 1
        elif o in (9, 10, 13):
            good += 1
        elif o < 9 or (14 <= o < 32) or 0xE000 <= o <= 0xF8FF:
            good -= 6                  # 控制符 / 私用区 = 解错了
    return good


def decode_at(raw: bytes, start: int, length: int = 300000):
    """在 start 附近 ±3 字节内找一个能解出最多汉字的偏移。"""
    best, best_s = "", -1
    for off in range(-3, 4):
        s = start + off
        if s < 0:
            continue
        chunk = raw[s:s + length]
        txt = chunk.decode("utf-16-le", "ignore")
        sc = score(txt)
        if sc > best_s:
            best, best_s = txt, sc
    return best, best_s


def scan(path: Path):
    raw = path.read_bytes()
    out = {}
    for tag in (b"forge_doc_v2:", b"forge_chat_v2:", b"forge_ask:", b"forge_last_task"):
        i = 0
        while True:
            i = raw.find(tag, i)
            if i < 0:
                break
            j = i
            while j < len(raw) and 32 <= raw[j] < 127:
                j += 1
            key = raw[i:j].decode("ascii", "replace")
            txt, sc = decode_at(raw, j + 1)
            if sc > 0 and len(txt) > len(out.get(key, "")):
                out[key] = txt
            i = j
    return out


def main():
    if not D.is_dir():
        print("找不到 Edge 的 localStorage 目录：", D)
        return 1
    best = {}
    for p in sorted(D.iterdir()):
        if p.suffix not in (".log", ".ldb"):
            continue
        try:
            got = scan(p)
        except Exception as e:                            # noqa: BLE001
            continue
        for k, v in got.items():
            if len(v) > len(best.get(k, "")):
                best[k] = v
    if not best:
        print("没扫到铸板的键。可能：用的是别的浏览器 / 已清缓存 / 值被 snappy 压缩")
        return 1
    for k, v in sorted(best.items()):
        print("=" * 70)
        print("KEY:", k, " 长度:", len(v))
        print("-" * 70)
        print(v[:6000])
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
