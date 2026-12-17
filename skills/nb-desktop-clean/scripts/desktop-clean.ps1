#Requires -Version 7.0
<#
.SYNOPSIS
    桌面清理：把不在固定名单/固定文件夹里的顶层文件与文件夹，移入 mix_valut。

.DESCRIPTION
    默认只做 Plan（演练，不动文件）。Apply 只执行 Plan 生成并经过用户确认的那份清单。
    未在 folders.txt 登记且未命中 keep.txt 的文件夹，默认随本次清理一起移入 mix_valut；
    仅在 folders.txt 显式写为 ask 的文件夹才列为待确认。

.EXAMPLE
    pwsh -File desktop-clean.ps1 -Action Plan
    pwsh -File desktop-clean.ps1 -Action Apply -PlanFile "<skill>\data\logs\plan-....json"
    pwsh -File desktop-clean.ps1 -Action UndoLast
    pwsh -File desktop-clean.ps1 -Action ShowConfig
#>
[CmdletBinding()]
param(
    [ValidateSet('Init', 'Plan', 'Apply', 'UndoLast', 'ShowConfig', 'AddKeep')]
    [string]$Action = 'Plan',

    [string]$PlanFile = '',
    [string]$Source = '',
    [string]$Target = '',
    [string]$ConfigDir = '',

    # AddKeep：要加入固定的文件/文件夹名或路径
    [string[]]$Names = @(),

    # Plan：同时列出固定项明细（默认只报数量）
    [switch]$ShowFixed,

    # 仅 Init 使用：覆盖已有配置
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$script:Version = '0.3.0'

try {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch { }

# 配置与日志默认放在 skill 自己的 data 目录，不写到电脑其他位置
if (-not $ConfigDir) {
    $ConfigDir = Join-Path (Split-Path $PSScriptRoot -Parent) 'data'
}
$ConfigDir = [System.IO.Path]::GetFullPath($ConfigDir)

$KeepFile     = Join-Path $ConfigDir 'keep.txt'
$FolderFile   = Join-Path $ConfigDir 'folders.txt'
$SettingsFile = Join-Path $ConfigDir 'settings.txt'
$LogDir       = Join-Path $ConfigDir 'logs'

# ---------------------------------------------------------------- 工具函数

function Read-ConfigLines {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    Get-Content -LiteralPath $Path -Encoding UTF8 |
        ForEach-Object { $_.Trim() } |
        Where-Object { $_ -and -not $_.StartsWith('#') }
}

function Unquote {
    param([string]$Text)
    if ($null -eq $Text) { return '' }
    return $Text.Trim().Trim('"').Trim("'").Trim()
}

function Get-Settings {
    $map = @{}
    foreach ($line in Read-ConfigLines $SettingsFile) {
        if ($line -match '^([^=]+)=(.*)$') {
            $map[$matches[1].Trim().ToLowerInvariant()] = Unquote $matches[2]
        }
    }
    return $map
}

function Get-FolderRules {
    $rules = @()
    foreach ($line in Read-ConfigLines $FolderFile) {
        if ($line -match '^(.*?)\s*=\s*(固定|skip|move|extract|ask)\s*$') {
            $mode = $matches[2].ToLowerInvariant()
            if ($mode -eq '固定' -or $mode -eq 'skip') { $mode = 'fixed' }
            $rules += [PSCustomObject]@{
                Key  = (Unquote $matches[1])
                Mode = $mode
            }
        }
    }
    return $rules
}

# 返回命中的固定规则原文；未命中返回 $null
function Get-KeepHit {
    param([string]$FullPath, [string]$Name, [string[]]$Patterns)
    foreach ($raw in $Patterns) {
        $key = Unquote $raw
        if ($key -match '[*?]') {
            if ($Name -like $key -or $FullPath -like $key) { return $raw }
        }
        elseif ($Name -ieq $key -or $FullPath -ieq $key) { return $raw }
    }
    return $null
}

function Get-FolderMode {
    param([string]$FullPath, [string]$Name, $Rules)
    foreach ($r in $Rules) { if ($r.Key -ieq $FullPath) { return $r.Mode } }
    foreach ($r in $Rules) { if ($r.Key -ieq $Name) { return $r.Mode } }
    return 'move'
}

# 计算目标路径；重名追加 (2)/(3)，并避开本次 Plan 内已占用的名字
function Get-UniqueDestination {
    param(
        [string]$TargetDir,
        [string]$Name,
        [bool]$IsDirectory,
        [hashtable]$Reserved
    )

    $dest = Join-Path $TargetDir $Name
    if (-not (Test-Path -LiteralPath $dest) -and -not $Reserved.ContainsKey($dest.ToLowerInvariant())) {
        return $dest
    }

    if ($IsDirectory) {
        $base = $Name
        $ext  = ''
    }
    else {
        $base = [System.IO.Path]::GetFileNameWithoutExtension($Name)
        $ext  = [System.IO.Path]::GetExtension($Name)
    }

    $index = 2
    while ($index -le 9999) {
        $candidate = Join-Path $TargetDir ("{0} ({1}){2}" -f $base, $index, $ext)
        if (-not (Test-Path -LiteralPath $candidate) -and -not $Reserved.ContainsKey($candidate.ToLowerInvariant())) {
            return $candidate
        }
        $index++
    }
    throw "无法为 '$Name' 生成不冲突的目标名"
}

function Test-IsSpecialItem {
    param($Item)
    $attrs = [int]$Item.Attributes
    if ($attrs -band [int][System.IO.FileAttributes]::Hidden) { return $true }
    if ($attrs -band [int][System.IO.FileAttributes]::System) { return $true }
    if ($attrs -band [int][System.IO.FileAttributes]::ReparsePoint) { return $true }
    return $false
}

function Write-Section {
    param([string]$Text)
    Write-Host ''
    Write-Host "== $Text ==" -ForegroundColor Cyan
}

# ---------------------------------------------------------------- Init

if ($Action -eq 'Init') {
    $desktop    = [Environment]::GetFolderPath('Desktop')
    $initSource = if ($Source) { $Source } else { $desktop }
    $initTarget = if ($Target) { $Target } else { Join-Path $desktop 'mix_valut' }

    if (-not (Test-Path -LiteralPath $initSource -PathType Container)) {
        Write-Host "[X] 桌面目录不存在：$initSource" -ForegroundColor Red
        Write-Host "    用 -Source 指定正确的桌面路径。" -ForegroundColor Yellow
        exit 1
    }

    $existing = @($KeepFile, $FolderFile, $SettingsFile | Where-Object { Test-Path -LiteralPath $_ })
    if ($existing.Count -gt 0 -and -not $Force) {
        Write-Host "[!] 配置已存在，未做任何改动：" -ForegroundColor Yellow
        $existing | ForEach-Object { Write-Host "    $_" }
        Write-Host "    这份配置可能来自另一台电脑。确认要重建（会清空固定名单和文件夹策略，日志保留）时，加 -Force 再运行。" -ForegroundColor Yellow
        exit 3
    }

    New-Item -ItemType Directory -Path $ConfigDir -Force | Out-Null
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

    @'
# nb-desktop-clean 固定名单
# 一行一条；可写绝对路径、文件名或通配符（* ?）；不区分大小写。
# 命中即留在桌面，不参与移动。文件夹写在这里也生效（优先级高于 folders.txt）。
# 说「保留 X」时由 -Action AddKeep 自动追加，一般不用手改。
# 例：客户资料_*
#     *.psd
'@ | Set-Content -LiteralPath $KeepFile -Encoding utf8

    @'
# nb-desktop-clean 文件夹策略
# 格式：<文件夹名或绝对路径> = 固定 | move | extract | ask
#   固定    = 原地不动
#   move    = 整个文件夹移入 mix_valut，保留内部结构
#   extract = 只把文件夹里第一层的媒体/文档移到 mix_valut，文件夹本身保留
#   ask     = 每次列为待确认
# 未登记的文件夹默认随清理移入 mix_valut；显式写 ask 才列为待确认。旧写法 skip 仍兼容。
'@ | Set-Content -LiteralPath $FolderFile -Encoding utf8

    @"
# nb-desktop-clean 设置
# source 留空时自动使用系统桌面路径（兼容 OneDrive 重定向）
source=$initSource
target=$initTarget
"@ | Set-Content -LiteralPath $SettingsFile -Encoding utf8

    Write-Host "已初始化 nb-desktop-clean v$script:Version" -ForegroundColor Green
    Write-Host "  来源桌面：$initSource"
    Write-Host "  目标目录：$initTarget"
    Write-Host "  配置目录：$ConfigDir"
    Write-Host ''
    Write-Host "下一步：" -ForegroundColor Cyan
    Write-Host "  1. 说「保留 X」会自动写入固定名单；也可手改 keep.txt"
    Write-Host "  2. 在 folders.txt 登记文件夹：固定 / move / extract"
    Write-Host "  3. 先演练：-Action Plan；确认后再 -Action Apply"
    Write-Host ''
    Write-Host "规则：只移动不删除；未固定文件夹默认一起移入 mix_valut；目标重名自动加序号。" -ForegroundColor DarkGray
    exit 0
}

# ---------------------------------------------------------------- 配置解析

$settings = Get-Settings
if (-not $Source) {
    $Source = if ($settings['source']) { $settings['source'] } else { [Environment]::GetFolderPath('Desktop') }
}
if (-not $Target) {
    $Target = if ($settings['target']) { $settings['target'] } else { Join-Path $Source 'mix_valut' }
}

if (-not (Test-Path -LiteralPath $ConfigDir)) {
    Write-Host "[!] 首次使用：还没有配置目录 $ConfigDir" -ForegroundColor Yellow
    Write-Host "    先运行：pwsh -File `"$PSCommandPath`" -Action Init" -ForegroundColor White
    exit 3
}
if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$keepPatterns = @(Read-ConfigLines $KeepFile)
$folderRules  = @(Get-FolderRules)

$ShortcutExtensions = @('.lnk', '.url')
$ProgramExtensions  = @('.exe', '.msi', '.bat', '.cmd', '.com', '.ps1', '.reg', '.vbs', '.jar')
$ExtractExtensions  = @(
    '.mp4', '.mov', '.mkv', '.avi', '.wmv', '.webm', '.flv', '.m4v',
    '.mp3', '.wav', '.flac', '.aac', '.wma', '.ogg', '.m4a', '.opus',
    '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tiff', '.tif', '.svg', '.psd',
    '.md', '.markdown', '.txt', '.pdf', '.doc', '.docx', '.csv', '.xlsx', '.zip'
)

# ---------------------------------------------------------------- ShowConfig

if ($Action -eq 'ShowConfig') {
    Write-Host "nb-desktop-clean v$script:Version" -ForegroundColor Cyan
    Write-Host "  配置目录：$ConfigDir"
    Write-Host "  来源桌面：$Source"
    Write-Host "  目标目录：$Target"
    Write-Host ''
    Write-Host "固定名单 keep.txt（$($keepPatterns.Count) 条）" -ForegroundColor Yellow
    $keepPatterns | ForEach-Object { Write-Host "  $_" }
    Write-Host ''
    Write-Host "文件夹策略 folders.txt（$($folderRules.Count) 条）" -ForegroundColor Yellow
    $folderRules | ForEach-Object {
        $modeText = if ($_.Mode -eq 'fixed') { '固定' } else { $_.Mode }
        Write-Host ("  {0} = {1}" -f $_.Key, $modeText)
    }
    exit 0
}

# ---------------------------------------------------------------- AddKeep

if ($Action -eq 'AddKeep') {
    if ($Names.Count -eq 0) {
        Write-Host "用法：-Action AddKeep -Names `"文件名`",`"文件夹名`"" -ForegroundColor Yellow
        exit 1
    }

    # 兼容 shell 传入的 "a,b,c" 单参数写法
    $requested = @()
    foreach ($raw in $Names) {
        $requested += @($raw -split ',' | ForEach-Object { Unquote $_ } | Where-Object { $_ })
    }
    if ($requested.Count -eq 0) {
        Write-Host "没有可处理的名称。" -ForegroundColor Yellow
        exit 1
    }

    $addedFile = 0; $addedFolder = 0; $already = 0; $missing = 0
    foreach ($n in $requested) {
        $path = if ([System.IO.Path]::IsPathRooted($n)) { $n } else { Join-Path $Source $n }

        if (-not (Test-Path -LiteralPath $path)) {
            Write-Host "  [未找到] $n" -ForegroundColor Red
            $missing++
            continue
        }

        $item = Get-Item -LiteralPath $path -Force
        $name = $item.Name

        if ($item.PSIsContainer) {
            $rule = $folderRules | Where-Object { $_.Key -ieq $name -or $_.Key -ieq $item.FullName } | Select-Object -First 1
            if ($rule -and $rule.Mode -eq 'fixed') {
                Write-Host "  [已是固定] $name" -ForegroundColor DarkGray
                $already++
                continue
            }

            # 已有 move/extract/ask 规则时改写为固定；否则追加一条
            $lines = @(Get-Content -LiteralPath $FolderFile -Encoding utf8)
            $replaced = $false
            $out = foreach ($line in $lines) {
                if (-not $replaced -and $line -match '^(.*?)\s*=\s*(固定|skip|move|extract|ask)\s*$' -and (Unquote $matches[1]) -ieq $name) {
                    $replaced = $true
                    "$name = 固定"
                }
                else { $line }
            }
            if (-not $replaced) { $out = @($out) + "$name = 固定" }
            $out | Set-Content -LiteralPath $FolderFile -Encoding utf8

            if ($rule) {
                Write-Host "  [改为固定] $name（原 $($rule.Mode)）→ folders.txt" -ForegroundColor Green
            }
            else {
                Write-Host "  [固定文件夹] $name → folders.txt" -ForegroundColor Green
            }
            $addedFolder++
            continue
        }

        $ext = $item.Extension.ToLowerInvariant()
        if ($ShortcutExtensions -contains $ext -or $ProgramExtensions -contains $ext) {
            Write-Host "  [本来就固定] $name（快捷方式/程序）" -ForegroundColor DarkGray
            $already++
            continue
        }
        if (Get-KeepHit -FullPath $item.FullName -Name $name -Patterns $keepPatterns) {
            Write-Host "  [已固定] $name" -ForegroundColor DarkGray
            $already++
            continue
        }

        Add-Content -LiteralPath $KeepFile -Value $item.FullName -Encoding utf8
        Write-Host "  [固定文件] $name → keep.txt" -ForegroundColor Green
        $addedFile++
    }

    Write-Host ''
    Write-Host "完成：新增文件 $addedFile，新增文件夹 $addedFolder，已是固定 $already，未找到 $missing" -ForegroundColor Cyan
    Write-Host "下次 Plan 会按新名单执行。" -ForegroundColor DarkGray
    exit 0
}

# ---------------------------------------------------------------- Plan

if ($Action -eq 'Plan') {
    if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
        Write-Host "[X] 来源目录不存在：$Source" -ForegroundColor Red
        Write-Host "    如果这份配置来自另一台电脑，先重建本机配置：" -ForegroundColor Yellow
        Write-Host "    pwsh -File `"$PSCommandPath`" -Action Init -Force" -ForegroundColor White
        exit 3
    }
    if ($Source.TrimEnd('\') -ieq $Target.TrimEnd('\')) {
        throw "来源与目标相同：$Source"
    }

    Write-Host "nb-desktop-clean v$script:Version · 演练（不会移动任何文件）" -ForegroundColor Cyan
    Write-Host "  来源：$Source"
    Write-Host "  目标：$Target"

    $entries   = @()
    $reserved  = @{}
    $items     = @(Get-ChildItem -LiteralPath $Source -Force | Sort-Object { -not $_.PSIsContainer }, Name)

    foreach ($item in $items) {
        $full   = $item.FullName
        $name   = $item.Name
        $isDir  = [bool]$item.PSIsContainer

        # 1. 目标目录自身
        if ($full.TrimEnd('\') -ieq $Target.TrimEnd('\')) {
            $entries += [PSCustomObject]@{ Kind = 'Folder'; Source = $full; Action = 'Skip'; Reason = '目标目录自身'; Destination = '' }
            continue
        }

        # 2. 系统/隐藏/链接
        if ($name -ieq 'desktop.ini') {
            $entries += [PSCustomObject]@{ Kind = 'File'; Source = $full; Action = 'Skip'; Reason = '系统文件 desktop.ini'; Destination = '' }
            continue
        }
        if (Test-IsSpecialItem -Item $item) {
            $reason = if ([int]$item.Attributes -band [int][System.IO.FileAttributes]::ReparsePoint) { '链接/联接，不跟随' } else { '隐藏或系统项' }
            $entries += [PSCustomObject]@{ Kind = $(if ($isDir) { 'Folder' } else { 'File' }); Source = $full; Action = 'Skip'; Reason = $reason; Destination = '' }
            continue
        }

        # 3. 固定名单优先
        $hit = Get-KeepHit -FullPath $full -Name $name -Patterns $keepPatterns
        if ($hit) {
            $entries += [PSCustomObject]@{ Kind = $(if ($isDir) { 'Folder' } else { 'File' }); Source = $full; Action = 'Skip'; Reason = "固定名单：$hit"; Destination = '' }
            continue
        }

        # 4. 文件夹
        if ($isDir) {
            $mode = Get-FolderMode -FullPath $full -Name $name -Rules $folderRules

            if ($mode -eq 'fixed') {
                $entries += [PSCustomObject]@{ Kind = 'Folder'; Source = $full; Action = 'Skip'; Reason = '固定文件夹'; Destination = '' }
                continue
            }
            if ($mode -eq 'ask') {
                $entries += [PSCustomObject]@{ Kind = 'Folder'; Source = $full; Action = 'Skip'; Reason = '待确认文件夹（folders.txt：ask）'; Destination = '' }
                continue
            }
            if ($mode -eq 'move') {
                $dest = Get-UniqueDestination -TargetDir $Target -Name $name -IsDirectory $true -Reserved $reserved
                $reserved[$dest.ToLowerInvariant()] = $true
                $entries += [PSCustomObject]@{ Kind = 'Folder'; Source = $full; Action = 'Move'; Reason = '未固定文件夹'; Destination = $dest }
                continue
            }

            # extract：只收第一层的媒体/文档，文件夹保留
            $inner = @(Get-ChildItem -LiteralPath $full -File -Force | Sort-Object Name)
            foreach ($file in $inner) {
                if (Test-IsSpecialItem -Item $file) { continue }
                if ($ShortcutExtensions -contains $file.Extension.ToLowerInvariant()) { continue }
                if ($ProgramExtensions  -contains $file.Extension.ToLowerInvariant()) { continue }
                if ($ExtractExtensions -notcontains $file.Extension.ToLowerInvariant()) { continue }
                $innerHit = Get-KeepHit -FullPath $file.FullName -Name $file.Name -Patterns $keepPatterns
                if ($innerHit) {
                    $entries += [PSCustomObject]@{ Kind = 'File'; Source = $file.FullName; Action = 'Skip'; Reason = "固定名单：$innerHit"; Destination = '' }
                    continue
                }
                $dest = Get-UniqueDestination -TargetDir $Target -Name $file.Name -IsDirectory $false -Reserved $reserved
                $reserved[$dest.ToLowerInvariant()] = $true
                $entries += [PSCustomObject]@{ Kind = 'File'; Source = $file.FullName; Action = 'Move'; Reason = "folders.txt：extract（来自 $name）"; Destination = $dest }
            }
            $entries += [PSCustomObject]@{ Kind = 'Folder'; Source = $full; Action = 'Skip'; Reason = 'folders.txt：extract，文件夹保留'; Destination = '' }
            continue
        }

        # 5. 文件：快捷方式与程序保留
        $ext = $item.Extension.ToLowerInvariant()
        if ($ShortcutExtensions -contains $ext) {
            $entries += [PSCustomObject]@{ Kind = 'File'; Source = $full; Action = 'Skip'; Reason = '快捷方式'; Destination = '' }
            continue
        }
        if ($ProgramExtensions -contains $ext) {
            $entries += [PSCustomObject]@{ Kind = 'File'; Source = $full; Action = 'Skip'; Reason = '程序文件'; Destination = '' }
            continue
        }

        $dest = Get-UniqueDestination -TargetDir $Target -Name $name -IsDirectory $false -Reserved $reserved
        $reserved[$dest.ToLowerInvariant()] = $true
        $entries += [PSCustomObject]@{ Kind = 'File'; Source = $full; Action = 'Move'; Reason = '其余文件'; Destination = $dest }
    }

    $moves   = @($entries | Where-Object Action -eq 'Move')
    $skips   = @($entries | Where-Object Action -eq 'Skip')
    $pending = @($skips | Where-Object { $_.Reason -like '待确认文件夹*' -or $_.Reason -like '未登记文件夹*' })
    $fixed   = @($skips | Where-Object { $_.Reason -notlike '待确认文件夹*' -and $_.Reason -notlike '未登记文件夹*' })

    Write-Section "将移动 $($moves.Count) 项（统一目标：$Target）"
    if ($moves.Count -eq 0) {
        Write-Host '  （无）' -ForegroundColor DarkGray
    }
    else {
        $moveDirs  = @($moves | Where-Object Kind -eq 'Folder')
        $moveFiles = @($moves | Where-Object Kind -eq 'File')

        if ($moveDirs.Count -gt 0) {
            Write-Host ("  [文件夹]（{0} 项）" -f $moveDirs.Count) -ForegroundColor Cyan
            foreach ($e in $moveDirs) {
                $srcLeaf = Split-Path $e.Source -Leaf
                $dstLeaf = Split-Path $e.Destination -Leaf
                $renameNote = if ($dstLeaf -ne $srcLeaf) { " → $dstLeaf" } else { '' }
                Write-Host ("    {0}{1}" -f $srcLeaf, $renameNote) -ForegroundColor Green
            }
        }

        if ($moveFiles.Count -gt 0) {
            $fileGroups = $moveFiles | Group-Object {
                $ext = [System.IO.Path]::GetExtension($_.Source).ToLowerInvariant()
                if ($ext) { $ext } else { '(无扩展名)' }
            } | Sort-Object Name

            foreach ($g in $fileGroups) {
                Write-Host ("  [{0}]（{1} 项）" -f $g.Name, $g.Count) -ForegroundColor Cyan
                foreach ($e in $g.Group) {
                    $srcLeaf = Split-Path $e.Source -Leaf
                    $dstLeaf = Split-Path $e.Destination -Leaf
                    $renameNote = if ($dstLeaf -ne $srcLeaf) { " → $dstLeaf" } else { '' }
                    Write-Host ("    {0}{1}" -f $srcLeaf, $renameNote) -ForegroundColor Green
                }
            }
        }
    }

    if ($pending.Count -gt 0) {
        Write-Section "待确认文件夹 $($pending.Count) 项（默认跳过，需要你决定）"
        foreach ($e in $pending) {
            Write-Host ("  [DIR ] {0}" -f (Split-Path $e.Source -Leaf)) -ForegroundColor Yellow
        }
    }

    Write-Section "固定 $($fixed.Count) 项"
    $reasonSummary = ($fixed | Group-Object { ($_.Reason -split '：')[0] } | Sort-Object Name |
        ForEach-Object { "{0} {1}" -f $_.Name, $_.Count }) -join ' / '
    Write-Host ("  {0}" -f $reasonSummary) -ForegroundColor DarkGray
    if (-not $ShowFixed) {
        Write-Host "  不移动，明细不展开；说「查看固定」或加 -ShowFixed 可按分类查看" -ForegroundColor DarkGray
    }
    else {
        $fixed | Group-Object { ($_.Reason -split '：')[0] } | Sort-Object Name | ForEach-Object {
            Write-Host ("  [{0}]（{1} 项）" -f $_.Name, $_.Count) -ForegroundColor Yellow
            $_.Group | ForEach-Object { Write-Host ("    {0}" -f (Split-Path $_.Source -Leaf)) -ForegroundColor DarkGray }
        }
        Write-Section "快捷操作清单"
        Write-Host "  保留/固定：说「保留 <名字>」（或 -Action AddKeep -Names `"<名字>`"）" -ForegroundColor DarkCyan
        Write-Host "  取消固定 ：说「<名字> 可以移走」（从 keep.txt 移除或 folders.txt 改为 move）" -ForegroundColor DarkCyan
        Write-Host "  查看固定 ：说「查看固定」（或 -Action Plan -ShowFixed）" -ForegroundColor DarkCyan
        Write-Host "  执行清理 ：说「执行 / 可以 / ok」" -ForegroundColor DarkCyan
        Write-Host "  撤回移动 ：说「撤回」（或 -Action UndoLast）" -ForegroundColor DarkCyan
    }

    if (-not (Test-Path -LiteralPath $Target)) {
        Write-Host ''
        Write-Host "  [!] 目标目录尚不存在，Apply 时会创建：$Target" -ForegroundColor Yellow
    }

    $stamp    = Get-Date -Format 'yyyyMMdd-HHmmss'
    $planPath = Join-Path $LogDir "plan-$stamp.json"
    $payload  = [PSCustomObject]@{
        version = $script:Version
        created = (Get-Date).ToString('o')
        source  = $Source
        target  = $Target
        entries = $entries
    }
    $payload | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $planPath -Encoding utf8

    Write-Host ''
    Write-Host "  清单已保存：$planPath" -ForegroundColor Cyan
    Write-Host "  确认无误后执行：" -ForegroundColor White
    Write-Host ("  pwsh -File `"{0}`" -Action Apply -PlanFile `"{1}`"" -f $PSCommandPath, $planPath) -ForegroundColor White
    exit 0
}

# ---------------------------------------------------------------- Apply

if ($Action -eq 'Apply') {
    if (-not $PlanFile) {
        $latest = Get-ChildItem -LiteralPath $LogDir -Filter 'plan-*.json' -File |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $latest) { throw '找不到任何 plan 文件，请先运行 -Action Plan' }
        $PlanFile = $latest.FullName
    }
    if (-not (Test-Path -LiteralPath $PlanFile)) { throw "plan 文件不存在：$PlanFile" }

    $plan = Get-Content -LiteralPath $PlanFile -Raw -Encoding utf8 | ConvertFrom-Json
    $destRoot = $plan.target
    if (-not $destRoot) { throw 'plan 文件缺少 target' }

    if (-not (Test-Path -LiteralPath $destRoot)) {
        New-Item -ItemType Directory -Path $destRoot -Force | Out-Null
        Write-Host "  [+] 已创建目标目录：$destRoot" -ForegroundColor Green
    }

    $moves = @($plan.entries | Where-Object Action -eq 'Move')
    Write-Host "执行 plan：$PlanFile" -ForegroundColor Cyan
    Write-Host "  待移动：$($moves.Count) 项 → $destRoot"

    $results = @()
    $index = 0
    foreach ($entry in $moves) {
        $index++
        $src = $entry.Source
        $dst = $entry.Destination

        if (-not (Test-Path -LiteralPath $src)) {
            Write-Host "  [!] 源已不存在，跳过：$src" -ForegroundColor Yellow
            $results += [PSCustomObject]@{ Kind = $entry.Kind; Source = $src; Destination = $dst; Status = 'Skipped'; Error = '源已不存在' }
            continue
        }
        if (Test-Path -LiteralPath $dst) {
            Write-Host "  [!] 目标已存在，跳过：$dst" -ForegroundColor Yellow
            $results += [PSCustomObject]@{ Kind = $entry.Kind; Source = $src; Destination = $dst; Status = 'Skipped'; Error = '目标已存在' }
            continue
        }

        try {
            Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop
            Write-Host ("  [{0}/{1}] {2} → {3}" -f $index, $moves.Count, (Split-Path $src -Leaf), (Split-Path $dst -Leaf)) -ForegroundColor Green
            $results += [PSCustomObject]@{ Kind = $entry.Kind; Source = $src; Destination = $dst; Status = 'Moved'; Error = '' }
        }
        catch {
            Write-Host ("  [{0}/{1}] 失败：{2}" -f $index, $moves.Count, (Split-Path $src -Leaf)) -ForegroundColor Red
            Write-Host ("        {0}" -f $_.Exception.Message) -ForegroundColor DarkRed
            $results += [PSCustomObject]@{ Kind = $entry.Kind; Source = $src; Destination = $dst; Status = 'Failed'; Error = $_.Exception.Message }
        }
    }

    $moved  = @($results | Where-Object Status -eq 'Moved').Count
    $failed = @($results | Where-Object Status -eq 'Failed').Count
    $skipped = @($results | Where-Object Status -eq 'Skipped').Count

    $stamp   = Get-Date -Format 'yyyyMMdd-HHmmss'
    $runPath = Join-Path $LogDir "run-$stamp.json"
    [PSCustomObject]@{
        version  = $script:Version
        finished = (Get-Date).ToString('o')
        planFile = $PlanFile
        target   = $destRoot
        entries  = $results
    } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $runPath -Encoding utf8

    Write-Host ''
    Write-Host "完成：成功 $moved，失败 $failed，跳过 $skipped" -ForegroundColor Cyan
    Write-Host "运行日志：$runPath"
    Write-Host "如需撤回：pwsh -File `"$PSCommandPath`" -Action UndoLast" -ForegroundColor DarkGray

    if ($failed -gt 0) { exit 2 }
    exit 0
}

# ---------------------------------------------------------------- UndoLast

if ($Action -eq 'UndoLast') {
    $latest = Get-ChildItem -LiteralPath $LogDir -Filter 'run-*.json' -File |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $latest) { throw '找不到任何运行日志，无法撤回' }

    $log = Get-Content -LiteralPath $latest.FullName -Raw -Encoding utf8 | ConvertFrom-Json
    $moved = @($log.entries | Where-Object Status -eq 'Moved')
    if ($moved.Count -eq 0) { Write-Host '上次运行没有成功移动的项，无需撤回' -ForegroundColor Yellow; exit 0 }

    Write-Host "撤回：$($latest.Name)（$($moved.Count) 项）" -ForegroundColor Cyan
    $restored = 0
    foreach ($entry in ($moved | Sort-Object { $_.Destination } -Descending)) {
        $src = $entry.Source
        $dst = $entry.Destination
        if (-not (Test-Path -LiteralPath $dst)) {
            Write-Host "  [!] 已不在目标，跳过：$dst" -ForegroundColor Yellow
            continue
        }
        if (Test-Path -LiteralPath $src) {
            Write-Host "  [!] 原位置已有同名项，跳过：$src" -ForegroundColor Yellow
            continue
        }
        try {
            Move-Item -LiteralPath $dst -Destination $src -ErrorAction Stop
            Write-Host "  ← $(Split-Path $src -Leaf)" -ForegroundColor Green
            $restored++
        }
        catch {
            Write-Host "  [!] 撤回失败：$src" -ForegroundColor Red
            Write-Host "      $($_.Exception.Message)" -ForegroundColor DarkRed
        }
    }

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $undoPath = Join-Path $LogDir "undo-$stamp.json"
    [PSCustomObject]@{
        version   = $script:Version
        finished  = (Get-Date).ToString('o')
        sourceLog = $latest.FullName
        restored  = $restored
    } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $undoPath -Encoding utf8

    Write-Host ''
    Write-Host "已撤回 $restored 项。日志：$undoPath" -ForegroundColor Cyan
    exit 0
}
