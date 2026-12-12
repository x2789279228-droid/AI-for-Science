# 定时备份（评分表"部署运维"项）：SQLite 主库 + checkpoints 断点库（VACUUM INTO 一致性快照）
# + DocIR / 上传件。应用运行中也能备，不需要停服务。
# 计划任务注册（管理员 PowerShell，每天 03:00）：
#   schtasks /Create /TN "MeridianBackup" /SC DAILY /ST 03:00 ^
#     /TR "powershell -ExecutionPolicy Bypass -File D:\传智杯\scholar-agent\scripts\backup.ps1"
# 可选参数：-DataDir <目录>（默认按 SCHOLAR_DATA_DIR，否则 <仓库>\data）  -Keep <份数>（默认 7）
param(
    [string]$DataDir = "",
    [int]$Keep = 7,
    [switch]$Snapshot   # 连同 data-real 演示快照一起备（默认不备：200MB 体量按需）
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot          # scholar-agent/
$dest = Join-Path $root ("backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))

# 数据目录：参数 > 环境变量 SCHOLAR_DATA_DIR（与 app/config.py 同一优先级）> 默认 <仓库>\data。
# 旧版脚本写死 api\data——那是早期位置，运行时默认库早已在 <仓库>\data，备到的是一份不再更新的旧库。
if (-not $DataDir) {
    if ($env:SCHOLAR_DATA_DIR) { $DataDir = $env:SCHOLAR_DATA_DIR }
    else { $DataDir = Join-Path $root "data" }
}
if (-not (Test-Path -PathType Container $DataDir)) {
    Write-Error "数据目录不存在，未备份：$DataDir（库尚未初始化？或用 -DataDir 指定）"
    exit 1
}

# VACUUM INTO 需要 python 的 sqlite3 模块：优先仓库 venv，其次 PATH 上的 python
$py = Join-Path $root "api\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source } else { $py = "" }
}
if (-not $py) {
    Write-Error "找不到 python（VACUUM INTO 需要 sqlite3 模块），未备份"
    exit 1
}

New-Item -ItemType Directory -Force -Path $dest | Out-Null

function Backup-Sqlite([string]$Db, [string]$Out) {
    # WAL 模式下不能直接拷 .db 文件：还没合并进主文件的 -wal（最近的写入）会整段漏掉，
    # 碰上 checkpoint 做到一半拿到的甚至是坏库。VACUUM INTO 以只读连接取一致快照，顺带压实。
    & $py -c "import sqlite3, sys, pathlib; u = pathlib.Path(sys.argv[1]).resolve().as_uri() + '?mode=ro'; sqlite3.connect(u, uri=True).execute('VACUUM INTO ?', (sys.argv[2],))" $Db $Out
    if ($LASTEXITCODE -ne 0) { throw "VACUUM INTO 失败：$Db" }
}

try {
    foreach ($name in @("scholar.db", "checkpoints.db")) {
        $src = Join-Path $DataDir $name
        if (Test-Path $src) { Backup-Sqlite $src (Join-Path $dest $name) }
    }
    # DocIR / 上传件（论文原件与解析产物；figures / exports / parsing 可由这两者重新生成，不备）
    foreach ($dir in @("docir", "uploads")) {
        $src = Join-Path $DataDir $dir
        if (Test-Path $src) { Copy-Item -Recurse -Force $src (Join-Path $dest $dir) }
    }
    # -Snapshot：连同 data-real 演示快照一起备（T2-3）。快照是官方演示的唯一素材
    # （20 篇语料 + 解析产物，200MB，只存在本机一处）——丢了只能花一天重抓重解析。
    if ($Snapshot) {
        $snap = Join-Path $root "data-real"
        if (Test-Path (Join-Path $snap "scholar.db")) {
            Backup-Sqlite (Join-Path $snap "scholar.db") (Join-Path $dest "snapshot_scholar.db")
            foreach ($dir in @("docir", "uploads")) {
                $src = Join-Path $snap $dir
                if (Test-Path $src) { Copy-Item -Recurse -Force $src (Join-Path $dest "snapshot_$dir") }
            }
            Write-Host "已含 data-real 快照（snapshot_scholar.db / snapshot_docir / snapshot_uploads）"
        }
    }
} catch {
    # 半份备份比没有备份更危险（恢复时才发现缺库）：失败即清掉本次目录，以非零码退出
    if (Test-Path $dest) { Remove-Item -Recurse -Force $dest -ErrorAction SilentlyContinue }
    Write-Error "备份失败（本次目录已清理）：$_"
    exit 1
}

# 恢复说明随备份走：换机器 / 隔几个月再来看，不必回头翻仓库文档
# 首行必须用 $(...) 内插，不能写 "a" + (expr)：PowerShell 里逗号优先级高于加号，
# "a" + (expr), "b" 会被解析成「字符串 + 数组」，整份说明被拼成一行
$note = @(
    "Meridian 数据备份  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "来源数据目录：$DataDir",
    "恢复方法：",
    "  1) 停止 API（释放文件句柄）",
    "  2) 把本目录的 scholar.db / checkpoints.db / docir\ / uploads\ 拷回数据目录，",
    "     并删掉数据目录里残留的 *.db-wal 与 *.db-shm（它们属于被替换掉的旧库）",
    "  3) 重启 API"
)
Set-Content -Path (Join-Path $dest "RESTORE.txt") -Value $note -Encoding UTF8

# 只保留最近 $Keep 份（按目录名里的时间戳，新→旧）
if ($Keep -gt 0) {
    Get-ChildItem -Path $root -Directory -Filter "backup-*" |
        Sort-Object Name -Descending |
        Select-Object -Skip $Keep |
        Remove-Item -Recurse -Force
}
Write-Host "备份完成 -> $dest"
exit 0
