# 打包交付包
#
# 用法（在项目根目录执行）：
#   powershell -ExecutionPolicy Bypass -File tools\打包交付.ps1
#
# 产物：桌面上的 山里红果园-交付包-日期.zip
#
# 会排除：数据库、证书、密钥、依赖库、缓存

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

# 项目根目录（本脚本在 tools/ 下）
$Root = Split-Path -Parent $PSScriptRoot
$Stamp = Get-Date -Format 'yyyyMMdd'
$OutDir = [Environment]::GetFolderPath('Desktop')
$ZipPath = Join-Path $OutDir ("山里红果园-交付包-$Stamp.zip")
$Temp = Join-Path $env:TEMP ("deliver_" + (Get-Random))

Write-Host "项目目录: $Root"
Write-Host "输出位置: $ZipPath"

# ---- 必须存在的文件检查 ----
$required = @(
    'app.js', 'app.json', 'app.wxss',
    'project.config.json',
    'utils\goods.js', 'utils\config.js', 'utils\catalog.js',
    'utils\cart.js', 'utils\auth.js', 'utils\device.js',
    'server\server.py', 'server\smoke_test.py',
    '交付说明.md', '交付清单.md'
)
$missing = @()
foreach ($f in $required) {
    if (-not (Test-Path (Join-Path $Root $f))) { $missing += $f }
}
if ($missing.Count -gt 0) {
    Write-Host "缺少必要文件：" -ForegroundColor Red
    $missing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 1
}

# ---- 复制到临时目录 ----
New-Item -ItemType Directory -Force -Path $Temp | Out-Null

$excludeDirs = @('_libs', 'certs', 'data', '__pycache__', 'node_modules', '.git')
$excludeFiles = @('*.pyc', '*.db', '*.db-wal', '*.db-shm', 'recovery_code.txt',
                  'initial_password.txt', '*.bak*', '.env', '*.key', '*.crt')

$robocopyArgs = @($Root, $Temp, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP')
# 目录名匹配（不含路径）→ 任意层级同名目录都会被排除
foreach ($d in $excludeDirs) { $robocopyArgs += @('/XD', $d) }
# 同时给出 server 下的完整路径，双重保险
foreach ($d in $excludeDirs) {
    $nested = Join-Path (Join-Path $Root 'server') $d
    if (Test-Path $nested) { $robocopyArgs += @('/XD', $nested) }
}
foreach ($f in $excludeFiles) { $robocopyArgs += @('/XF', $f) }

Write-Host "`n复制文件..." -ForegroundColor Cyan
& robocopy @robocopyArgs | Out-Null
if ($LASTEXITCODE -ge 8) {
    Write-Host "复制失败（robocopy 退出码 $LASTEXITCODE）" -ForegroundColor Red
    exit 1
}

# ---- 写一份包内说明 ----
$readme = @"
# 交付包说明

生成时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm')

## 目录结构

  miniprogram/   小程序源码（用微信开发者工具打开这个目录）
  server/        后端服务
  交付说明.md    给客户的完整操作手册
  交付清单.md    你自己的交付 SOP

## 第一次部署

1. 装 Python 3.10 以上
2. 进 server 目录，设置环境变量后启动：

   set ADMIN_PASSWORD=你的强密码
   python server.py

3. 后台地址：http://服务器IP:8000/admin

## 注意

- 本包**不含**数据库、证书和依赖库
- 第一次启动会自动创建数据库和随机管理员密码
- 密码会写在 server\data\initial_password.txt
- 小程序端 utils\config.js 里的 API_BASE 要改成你的服务器地址
"@
Set-Content -Path (Join-Path $Temp '包内说明.md') -Value $readme -Encoding UTF8

# ---- 打包 ----
Write-Host "`n压缩..." -ForegroundColor Cyan
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path "$Temp\*" -DestinationPath $ZipPath -Force

Remove-Item $Temp -Recurse -Force -ErrorAction SilentlyContinue

$sizeKB = [math]::Round((Get-Item $ZipPath).Length / 1KB, 0)
Write-Host "`n打包完成" -ForegroundColor Green
Write-Host "  文件: $ZipPath"
Write-Host "  大小: $sizeKB KB"
Write-Host "`n提醒：交付前请照 交付清单.md 走一遍。"
