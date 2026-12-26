#!/usr/bin/env python
"""P0-3：获取演示数据包（Release 下载 / 本地 zip 离线导入），校验 sha256 后解压到仓库根。

用法：
  python scripts/fetch_demo_data.py                         # GitHub latest Release 自动找资产
  python scripts/fetch_demo_data.py --zip ../scholar-demo-data-20261226.zip
  DEMO_DATA_ZIP=/path/to.zip make demo-data
  DEMO_DATA_URL=https://.../scholar-demo-data-xxx.zip python scripts/fetch_demo_data.py --url ...

解压只允许 data-real/ 与 downloads/ 两类路径（拒绝绝对路径 / .. 穿越）。
sha256 来源：--sha256、同目录同名 .sha256 文件（pack_demo_data.py 产物）或 Release 的 .sha256 资产。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # scholar-agent/
DEFAULT_REPO = "x2789279228-droid/AI-for-Science"
ALLOWED_PREFIXES = ("data-real/", "downloads/")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_sidecar_sha(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8").strip().split()[0]
    except (OSError, IndexError, ValueError):
        return ""


def _download(url: str, dst: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "meridian-demo-fetch"})
    with urllib.request.urlopen(req, timeout=120) as r, dst.open("wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)


def _latest_release_assets(repo: str) -> tuple[str, str]:
    api = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(api, headers={"User-Agent": "meridian-demo-fetch",
                                              "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    assets = data.get("assets") or []
    zips = [a for a in assets if str(a.get("name", "")).startswith("scholar-demo-data-")
            and str(a.get("name", "")).endswith(".zip")]
    if not zips:
        raise RuntimeError(f"{repo} latest release（{data.get('tag_name')}）没有 scholar-demo-data-*.zip 资产")
    z = max(zips, key=lambda a: str(a.get("name", "")))
    sha = next((a for a in assets if a.get("name") == z["name"] + ".sha256"), None)
    return str(z.get("browser_download_url", "")), (str(sha.get("browser_download_url", "")) if sha else "")


def _extract(zpath: Path, dest: Path) -> int:
    n = 0
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir():
                continue
            if not name.startswith(ALLOWED_PREFIXES):
                raise RuntimeError(f"zip 含不允许的路径：{name}（只接受 data-real/ 与 downloads/）")
            if name.startswith("/") or ".." in Path(name).parts:
                raise RuntimeError(f"zip 路径越界：{name}")
            target = (dest / name).resolve()
            if dest_resolved not in target.parents:
                raise RuntimeError(f"zip 路径越界：{name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
            n += 1
    return n


def _sidecar_sha(zpath: Path) -> str:
    """同目录 sha256 侧车：支持 `<zip>.sha256` 与 `<base>.sha256`（pack_demo_data.py 产物）。"""
    for cand in (zpath.with_name(zpath.name + ".sha256"), zpath.with_suffix(".sha256")):
        if cand.is_file():
            return _read_sidecar_sha(cand)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="获取演示数据包并解压到 data-real/ 与 downloads/")
    ap.add_argument("--zip", default="", help="本地 zip（或环境变量 DEMO_DATA_ZIP）")
    ap.add_argument("--url", default="", help="zip 下载地址（或环境变量 DEMO_DATA_URL）")
    ap.add_argument("--sha256", default="", help="期望的 zip sha256（可选；默认读同目录 .sha256）")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--dest", default=str(ROOT), help="解压目标仓库根（默认 scholar-agent/）")
    args = ap.parse_args()
    dest = Path(args.dest)
    tmp_dir: Path | None = None
    try:
        zpath = Path(args.zip or os.environ.get("DEMO_DATA_ZIP", "") or "")
        expected = args.sha256.strip().lower()
        if str(zpath):
            if not zpath.is_file() and not zpath.is_absolute() and (ROOT / zpath).is_file():
                zpath = ROOT / zpath       # 相对路径：兼容从 api/ 或仓库根调用
            if not zpath.is_file():
                print(f"✗ 本地 zip 不存在：{zpath}", file=sys.stderr)
                return 1
            if not expected:
                expected = _sidecar_sha(zpath)
        else:
            url = args.url or os.environ.get("DEMO_DATA_URL", "")
            sha_url = ""
            if not url:
                print(f"[demo-data] 查询 {args.repo} 最新 Release 资产…", flush=True)
                url, sha_url = _latest_release_assets(args.repo)
            if not url:
                print("✗ 未找到可下载的 scholar-demo-data-*.zip；请用 --zip 离线导入", file=sys.stderr)
                return 1
            tmp_dir = Path(tempfile.mkdtemp(prefix="demo_data_"))
            zpath = tmp_dir / "scholar-demo-data.zip"
            print(f"[demo-data] 下载 {url}", flush=True)
            _download(url, zpath)
            if not expected and sha_url:
                sha_file = tmp_dir / "sha256.txt"
                try:
                    _download(sha_url, sha_file)
                    expected = _read_sidecar_sha(sha_file)
                except Exception as e:  # noqa: BLE001
                    print(f"[demo-data] 获取 .sha256 失败（继续但不校验）：{e}", flush=True)
        actual = _sha256(zpath)
        if expected:
            if actual != expected:
                print(f"✗ sha256 不匹配：期望 {expected}，实际 {actual}", file=sys.stderr)
                return 1
            print(f"[demo-data] sha256 校验通过：{actual[:16]}…", flush=True)
        else:
            print(f"[demo-data] ⚠ 未提供 sha256（同目录无 .sha256 / 未传 --sha256），跳过校验 · 实际 {actual}", flush=True)
        n = _extract(zpath, dest)
        print(f"[demo-data] 已解压 {n} 个文件 → {dest}/data-real 与 {dest}/downloads", flush=True)
        print("[demo-data] 下一步：make demo（或先 rm -f data/.demo_loaded 再 make demo 以刷新 data/ 快照）")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"✗ 演示数据获取失败：{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        if tmp_dir is not None:
            for p in sorted(tmp_dir.rglob("*"), reverse=True):
                try:
                    p.unlink() if p.is_file() else p.rmdir()
                except OSError:
                    pass


if __name__ == "__main__":
    raise SystemExit(main())
