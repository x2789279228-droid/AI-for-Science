#!/usr/bin/env python3
"""把 `uv export` 的跨平台 requirements 过滤并压平为 Linux x86_64 / CPython 3.12 的锁定清单。

`pip download --platform ...` 对 requirements 行上的环境标记仍按宿主机求值
（例如在 Windows 上会跳过 `sys_platform != "win32"` 的 uvloop），因此必须在下载前
用目标环境求值标记，并去掉标记只保留 `name==version`。
"""
from __future__ import annotations

import sys

from packaging.requirements import Requirement

TARGET_ENV = {
    "implementation_name": "cpython",
    "implementation_version": "3.12.16",
    "os_name": "posix",
    "platform_machine": "x86_64",
    "platform_release": "",
    "platform_system": "Linux",
    "platform_version": "",
    "python_full_version": "3.12.16",
    "platform_python_implementation": "CPython",
    "python_version": "3.12",
    "sys_platform": "linux",
}


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} <exported-requirements.txt> <pinned-linux.txt>", file=sys.stderr)
        return 2
    src, dst = sys.argv[1], sys.argv[2]
    selected: list[str] = []
    with open(src, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            req = Requirement(line)
            if req.marker is not None and not req.marker.evaluate(TARGET_ENV):
                continue
            extras = f"[{','.join(sorted(req.extras))}]" if req.extras else ""
            selected.append(f"{req.name}{extras}{req.specifier}")
    with open(dst, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(selected) + "\n")
    print(f"selected {len(selected)} requirements for Linux x86_64 / CPython 3.12")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
