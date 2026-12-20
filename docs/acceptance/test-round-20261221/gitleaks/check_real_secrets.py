"""真实凭据核对（TC-SYS-S012 的补充证据，与 gitleaks 规则是否生效无关）：
读本机 .env 里的凭据值，在「全部历史的 patch 流」与「当前工作区受跟踪文件」里逐个做固定串匹配，
只输出每个值的出现次数，不输出值本身。用法（仓库根目录）：
  api/.venv/Scripts/python.exe <本脚本> --env api/.env --patch <git log -p -U0 --full-history --all 的输出文件>
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
NAME_HINTS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD")
MIN_LEN = 16


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=".env")
    ap.add_argument("--patch", required=True)
    args = ap.parse_args()

    secrets: dict[str, str] = {}
    for ln in Path(args.env).read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        name, _, val = ln.partition("=")
        name, val = name.strip(), val.strip().strip('"').strip("'")
        if any(h in name.upper() for h in NAME_HINTS) and len(val) >= MIN_LEN:
            secrets[name] = val
    patch = Path(args.patch).read_text(encoding="utf-8", errors="replace")
    tracked = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.decode("utf-8").split("\0")
    workdir_hits: dict[str, int] = {n: 0 for n in secrets}
    files_scanned = 0
    for rel in tracked:
        p = Path(rel)
        if not rel or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files_scanned += 1
        for n, v in secrets.items():
            workdir_hits[n] += text.count(v)
    print(f".env={args.env} · 凭据变量 {len(secrets)} 个（名含 KEY/SECRET/TOKEN/PASSWORD，值长 ≥{MIN_LEN}；值不打印）")
    print(f"历史 patch 流：{patch.count('diff --git ')} 个文件变更块")
    print(f"工作区受跟踪文件：{files_scanned} 个")
    total = 0
    for n, v in secrets.items():
        h_hist = patch.count(v)
        total += h_hist + workdir_hits[n]
        print(f"  {n}: 历史 {h_hist} 处 · 工作区 {workdir_hits[n]} 处")
    print(f"合计命中：{total}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
