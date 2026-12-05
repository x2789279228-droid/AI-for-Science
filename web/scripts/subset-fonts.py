# -*- coding: utf-8 -*-
"""
Meridian 品牌字体子集化脚本(一次性工具,产物提交入库)。

产出(web/public/fonts/):
  JetBrainsMono-var.woff2      等宽(arxiv_id / payload / 分数 / 代码块),可变字重 100-800
  Newsreader-Italic-500.woff2   品牌字标专用:斜体 500 的静态实例,只收 Meridian 的 7 个字形(约 3 KB)

两份字体均为 SIL OFL 1.1,许可原文随字体放在 public/fonts/OFL-*.txt(取自 google/fonts 仓库)。
v3：NotoSerifSC / PlayfairDisplay 随四皮肤体系下线，不再子集化。
v5：Space Grotesk 随字标换成衬线斜体而下线;界面字体改走系统字体栈,不再加载。

子集字符集:扫描 web/app + web/components 全部 .tsx/.ts 源码中实际出现的字符
(页面 UI 全是静态文案,覆盖即充分),再补 ASCII 可打印区与常用中英标点。
未来新增文案若含未收录汉字,自动回落系统衬线,不会破版。

用法:
  python scripts/subset-fonts.py
依赖: pip install fonttools brotli(子集与 woff2 压缩)
"""
from __future__ import annotations

import io
import string
import subprocess
import sys
import urllib.request
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = WEB_DIR / "public" / "fonts"
CACHE_DIR = WEB_DIR / "scripts" / ".font-cache"

# google/fonts GitHub 原始文件;镜像走 jsdelivr(任一可用即可)
SOURCES = {
    "JetBrainsMono": {
        "urls": [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf",
            "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/jetbrainsmono/JetBrainsMono[wght].ttf",
        ],
        "out": "JetBrainsMono-var.woff2",
    },
    # 字标只用 Newsreader Italic 500:先固定轴值成静态实例,再只收字标的 7 个字形(ı 为 U+0131,点用 CSS 画)
    "Newsreader": {
        "urls": [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/newsreader/Newsreader-Italic%5Bopsz,wght%5D.ttf",
            "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/newsreader/Newsreader-Italic[opsz,wght].ttf",
        ],
        "out": "Newsreader-Italic-500.woff2",
        "instance": {"opsz": 16, "wght": 500},
        "unicodes": "U+004D,U+0065,U+0072,U+0131,U+0064,U+0061,U+006E",
    },
}

# 品牌词兜底(防止源码扫描遗漏)
BRAND_TEXT = (
    "MERIDIAN Meridian SCHOLAR 循证 · 可审计的科研证据系统 "
    "文献库 溯源问答 阅读器 引用图谱 检索发现 研究缝隙 写作 Copilot "
    "评审模式 透明度中心 0123456789"
)
EXTRA = "！？。，、；：「」『』（）《》〈〉【】·—–…％℃→←↗⇒✓✗⚠📌💡🪨🌿◎⭐👍👇↑↓⟳"

def collect_chars() -> str:
    """扫描前端源码字符 + ASCII + 品牌词兜底,合并去重。"""
    chars: set[str] = set(string.printable)
    chars.update(BRAND_TEXT)
    chars.update(EXTRA)
    for pattern in ("app/**/*.tsx", "app/**/*.ts", "components/**/*.tsx", "lib/**/*.ts"):
        for f in WEB_DIR.glob(pattern):
            try:
                chars.update(f.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
    # 控制字符剔除
    return "".join(sorted(c for c in chars if c.isprintable() or c in "\n\t"))

def fetch(name: str, urls: list[str]) -> Path:
    CACHE_DIR.mkdir(exist_ok=True)
    dst = CACHE_DIR / f"{name}.ttf"
    if dst.exists() and dst.stat().st_size > 1_000_000:
        print(f"[cache] {dst}")
        return dst
    for url in urls:
        try:
            print(f"[fetch] {name} ← {url}")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=120).read()
            dst.write_bytes(data)
            return dst
        except Exception as e:  # noqa: BLE001 - 换下一个镜像
            print(f"        failed: {e}")
    raise RuntimeError(f"{name} 所有镜像下载失败——检查网络后重试")

def instantiate(src: Path, location: dict[str, float]) -> Path:
    """可变字体 → 固定轴值的静态实例(字标只需要一个字重)。"""
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    font = TTFont(src)
    instantiateVariableFont(font, location, inplace=True)
    dst = CACHE_DIR / f"{src.stem}-{location['wght']:g}.ttf"
    font.save(dst)
    return dst

def subset(src: Path, out_path: Path, text: str, extra_args: list[str], only: str | None = None) -> None:
    """only 给定时只收这些码位(字标字体),否则按源码扫描出的字符集 + 通用标点区收。"""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "fontTools.subset", str(src),
        "--flavor=woff2",
        "--layout-features=*",
        f"--output-file={out_path}",
        *extra_args,
    ]
    if only:
        cmd += [f"--unicodes={only}", "--name-IDs=*"]
    else:
        cmd += [f"--text={text}", "--unicodes=U+0000-00FF,U+2000-206F,U+3000-303F,U+FF00-FFEF"]
    subprocess.run(cmd, check=True)
    size_kb = out_path.stat().st_size / 1024
    print(f"[done] {out_path.name}: {size_kb:.0f} KB")

def main() -> None:
    text = collect_chars()
    cjk = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    print(f"corpus: {len(text)} chars(CJK {cjk})")
    for name, spec in SOURCES.items():
        src = fetch(name, spec["urls"])
        if "instance" in spec:
            src = instantiate(src, spec["instance"])
        subset(src, OUT_DIR / spec["out"], text, [], spec.get("unicodes"))
    print("全部完成 →", OUT_DIR)

if __name__ == "__main__":
    main()
