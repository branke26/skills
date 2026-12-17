# skills.ps1 - nb-skills-sync 单入口脚本
# 用法:
#   .\skills.ps1 -Action status
#   .\skills.ps1 -Action add -Name <name> [-Init]
#   .\skills.ps1 -Action reconcile [-DryRun] [-Force]
#   .\skills.ps1 -Action reconcile -Scope project [-Root <项目根目录>]
#
# 全局: 真源 ~/.agents/skills  挂载 ~/.claude/skills
# 项目: 真源 <项目>/.agents/skills  挂载 <项目>/.claude/skills
# 路径不写死：-Scope / -Root > 环境变量 > 脚本自身真实位置推断。

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('status', 'add', 'reconcile')]
    [string]$Action,

    [string]$Name,

    [ValidateSet('global', 'project')]
    [string]$Scope = 'global',

    [string]$Root,

    [switch]$Init,
    [switch]$DryRun,
    [switch]$Force
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'

# 不管理的目录（单侧独有，按约定保持现状）
$SkipNames = @(
    '.chatcut-desktop-skills.json'
    'find-skills'
    'prd'
    'mobile-app-ui-design'
    'senior-designer'
)

function Get-RealPath {
    param([string]$Path)
    $current = $Path
    for ($i = 0; $i -lt 8; $i++) {
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if (-not $item) { break }
        if (-not ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) { break }
        $target = @($item.Target)[0]
        if (-not $target) { break }
        if (-not [System.IO.Path]::IsPathRooted($target)) {
            $target = Join-Path $item.DirectoryName $target
        }
        $current = $target
    }
    return $current
}

function Get-ProjectBase {
    param([string]$Path)

    $base = if ($Path) {
        if (-not (Test-Path -LiteralPath $Path)) { throw "项目根目录不存在: $Path" }
        (Resolve-Path -LiteralPath $Path).Path
    } else {
        $PWD.Path
    }

    # 允许直接传 <项目>/.agents 或 <项目>/.agents/skills
    $leaf = Split-Path $base -Leaf
    if ($leaf -eq 'skills' -and (Split-Path (Split-Path $base -Parent) -Leaf) -eq '.agents') {
        $base = Split-Path (Split-Path $base -Parent) -Parent
    } elseif ($leaf -eq '.agents') {
        $base = Split-Path $base -Parent
    }
    return $base
}

function Resolve-Roots {
    param([string]$Scope, [string]$Root)

    # 项目级：真源与挂载都落在项目内，与环境变量无关
    if ($Scope -eq 'project' -or $Root) {
        $base = Get-ProjectBase $Root
        return [pscustomobject]@{
            Scope  = 'project'
            Base   = $base
            Agents = [System.IO.Path]::GetFullPath((Join-Path $base '.agents\skills'))
            Claude = [System.IO.Path]::GetFullPath((Join-Path $base '.claude\skills'))
        }
    }

    $homeDir = if ($env:USERPROFILE) { $env:USERPROFILE } elseif ($HOME) { $HOME } else { throw '无法定位用户目录' }

    $defaultClaude = if ($env:CLAUDE_CONFIG_DIR) {
        Join-Path $env:CLAUDE_CONFIG_DIR 'skills'
    } else {
        Join-Path $homeDir '.claude\skills'
    }
    $defaultAgents = Join-Path $homeDir '.agents\skills'

    $claudeRoot = if ($env:NB_CLAUDE_SKILLS_ROOT) { $env:NB_CLAUDE_SKILLS_ROOT } else { $defaultClaude }

    if ($env:NB_AGENTS_SKILLS_ROOT) {
        $agentsRoot = $env:NB_AGENTS_SKILLS_ROOT
    } else {
        # 脚本位于 <source-root>\<skill>\scripts\skills.ps1
        # 穿透 junction 后，其父目录就是真源根。
        $skillDir = Split-Path $PSScriptRoot -Parent
        $realSkillDir = Get-RealPath $skillDir
        $candidate = Split-Path $realSkillDir -Parent
        $claudePrefix = $claudeRoot.TrimEnd('\') + '\'

        if ($realSkillDir -like "$claudePrefix*") {
            # skill 被真目录复制在 .claude 侧，真源回退到默认 .agents
            $agentsRoot = $defaultAgents
        } elseif ($candidate -and (Test-Path -LiteralPath $candidate)) {
            $agentsRoot = $candidate
        } else {
            $agentsRoot = $defaultAgents
        }
    }

    return [pscustomobject]@{
        Scope  = 'global'
        Base   = $homeDir
        Agents = [System.IO.Path]::GetFullPath($agentsRoot)
        Claude = [System.IO.Path]::GetFullPath($claudeRoot)
    }
}

function Test-IsJunction {
    param([string]$Path)
    try {
        $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        return [bool]($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
    } catch {
        try {
            $di = New-Object System.IO.DirectoryInfo($Path)
            return [bool]($di.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
        } catch { return $false }
    }
}

function Test-LinkAlive {
    param([string]$Path)
    $real = Get-RealPath $Path
    return (Test-Path -LiteralPath $real)
}

function Get-ManagedDirs {
    param([string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) { return @() }
    return @(Get-ChildItem -LiteralPath $Root -Directory -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notin $SkipNames -and $_.Name -notlike 'chatcut-*' })
}

function New-Junction {
    param([string]$Link, [string]$Target)
    $parent = Split-Path $Link -Parent
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    cmd /c mklink /J "$Link" "$Target" | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Remove-Junction {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        # 死链用 Test-Path 检测不到，直接交给 rmdir
    }
    cmd /c rmdir "$Path" | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Write-Utf8Bom {
    param([string]$Path, [string]$Text)
    $dir = Split-Path $Path -Parent
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [System.IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding($true)))
}

function Invoke-Status {
    param($roots)

    Write-Host '==> 双端状态'
    Write-Host "    真源 = $($roots.Agents)"
    Write-Host "    挂载 = $($roots.Claude)"
    if (-not (Test-Path -LiteralPath $roots.Agents)) { Write-Host '    [!] 真源目录不存在' -ForegroundColor Yellow }
    if (-not (Test-Path -LiteralPath $roots.Claude)) { Write-Host '    [!] 挂载目录不存在' -ForegroundColor Yellow }
    if ($roots.Scope -eq 'project' -and -not (Test-Path -LiteralPath $roots.Agents)) {
        Write-Host '    [!] 项目内没有 .agents/skills：技能真源应放在项目里，别直接建在 .claude/skills' -ForegroundColor Yellow
    }
    Write-Host ''

    $agentsNames = @(Get-ManagedDirs $roots.Agents | ForEach-Object { $_.Name })
    $claudeNames = @(Get-ManagedDirs $roots.Claude | ForEach-Object { $_.Name })

    $onlyAgents = @($agentsNames | Where-Object { $_ -notin $claudeNames })
    $onlyClaude = @($claudeNames | Where-Object { $_ -notin $agentsNames })
    $both = @($agentsNames | Where-Object { $_ -in $claudeNames })

    $realDirs = New-Object System.Collections.Generic.List[string]
    $deadLinks = New-Object System.Collections.Generic.List[string]
    foreach ($n in $both) {
        $cp = Join-Path $roots.Claude $n
        if (Test-IsJunction $cp) {
            if (-not (Test-LinkAlive $cp)) { $deadLinks.Add($n) }
        } else {
            $realDirs.Add($n)
        }
    }

    Write-Host "==> [仅真源] 缺 junction (B 型): $($onlyAgents.Count)"
    if ($onlyAgents.Count -eq 0) { Write-Host '    (无)' } else { $onlyAgents | ForEach-Object { Write-Host "    - $_" } }
    Write-Host ''

    Write-Host "==> [仅挂载侧] 真目录或死链: $($onlyClaude.Count)"
    if ($onlyClaude.Count -eq 0) {
        Write-Host '    (无)'
    } else {
        foreach ($n in $onlyClaude) {
            $cp = Join-Path $roots.Claude $n
            if (Test-IsJunction $cp) {
                if (Test-LinkAlive $cp) { Write-Host "    - $n  [junction]" }
                else { Write-Host "    - $n  [DEAD JUNCTION]" -ForegroundColor Red }
            } else {
                Write-Host "    - $n  [真目录]"
            }
        }
    }
    Write-Host ''

    Write-Host "==> [两边都有但挂载侧是真目录] (D 型): $($realDirs.Count)"
    if ($realDirs.Count -eq 0) { Write-Host '    (无)' } else { $realDirs | ForEach-Object { Write-Host "    - $_" } }
    Write-Host ''

    Write-Host "==> [两边都有但挂载侧是死链] (C 型): $($deadLinks.Count)"
    if ($deadLinks.Count -eq 0) { Write-Host '    (无)' } else { $deadLinks | ForEach-Object { Write-Host "    - $_" } }
    Write-Host ''

    if ($onlyAgents.Count -eq 0 -and $onlyClaude.Count -eq 0 -and $realDirs.Count -eq 0 -and $deadLinks.Count -eq 0) {
        Write-Host '==> [CLEAN] 双端布局一致' -ForegroundColor Green
    } else {
        Write-Host '==> [ATTN] 有偏差，跑 -Action reconcile 修复' -ForegroundColor Yellow
    }
}

function Invoke-Add {
    param($roots, $name, [bool]$init)

    if (-not $name) { throw 'add 模式需要 -Name <name>' }
    if ($name -notmatch '^[a-z0-9][a-z0-9\-]*[a-z0-9]$') {
        throw 'name 必须是 kebab-case（小写字母/数字/连字符，首尾不能是连字符）'
    }

    $agentsPath = Join-Path $roots.Agents $name
    $claudePath = Join-Path $roots.Claude $name

    Write-Host "==> 创建 skill: $name"
    Write-Host "    真源: $agentsPath"
    Write-Host "    挂载: $claudePath"
    Write-Host ''

    if (-not (Test-Path -LiteralPath $roots.Agents)) {
        New-Item -ItemType Directory -Force -Path $roots.Agents | Out-Null
    }

    if (Test-Path -LiteralPath $agentsPath) {
        Write-Host "[SKIP] 真源已存在: $agentsPath"
    } else {
        New-Item -ItemType Directory -Force -Path $agentsPath | Out-Null
        New-Item -ItemType Directory -Force -Path (Join-Path $agentsPath 'scripts') | Out-Null
        Write-Host "[OK]   已建真源: $agentsPath"

        if ($init) {
            $today = Get-Date -Format 'yyyy-MM-dd'
            $template = @"
---
name: $name
description: >
  TODO: 描述这个 skill 做什么 + 何时触发（1-2 句，包含用户会说的关键词）
---

# $name

## 入口行为

触发后...

## 边界

明确不做什么。

---

## 版本

- v0.1.0 ($today) - 初版
"@
            Write-Utf8Bom (Join-Path $agentsPath 'SKILL.md') $template
            Write-Host '[OK]   已生成 SKILL.md 骨架'
        }
    }

    Write-Host ''
    Write-Host '==> 补挂载侧 junction'
    if (Test-Path -LiteralPath $claudePath) {
        if (Test-IsJunction $claudePath) {
            Write-Host "[SKIP] 已是 junction: $claudePath"
        } else {
            Write-Host "[FAIL] 挂载侧有同名真目录，不是 junction: $claudePath" -ForegroundColor Red
            Write-Host '       先跑 -Action reconcile，或手动决定是否迁移。' -ForegroundColor Yellow
            exit 2
        }
    } else {
        if (New-Junction $claudePath $agentsPath) {
            Write-Host "[OK]   已建 junction: $claudePath -> $agentsPath"
        } else {
            Write-Host '[FAIL] mklink /J 失败' -ForegroundColor Red
            exit 3
        }
    }

    Write-Host ''
    Write-Host '==> 完成'
    Write-Host "    可在 $claudePath 直接编辑，内容与真源字节同步。"
}

function Invoke-Reconcile {
    param($roots, [bool]$dryRun, [bool]$force)

    Write-Host '==> 扫描双端偏差'
    Write-Host "    真源 = $($roots.Agents)"
    Write-Host "    挂载 = $($roots.Claude)"
    if ($dryRun) { Write-Host '    [DRY-RUN] 只报告，不动文件' -ForegroundColor Yellow }
    if ($roots.Scope -eq 'project' -and -not (Test-Path -LiteralPath $roots.Agents)) {
        Write-Host '    [!] 项目内没有 .agents/skills：技能真源应放在项目里，别直接建在 .claude/skills' -ForegroundColor Yellow
    }
    Write-Host ''

    $agentsNames = @(Get-ManagedDirs $roots.Agents | ForEach-Object { $_.Name })
    $claudeNames = @(Get-ManagedDirs $roots.Claude | ForEach-Object { $_.Name })

    $actions = New-Object System.Collections.Generic.List[object]

    # A: 挂载侧真目录，真源缺；孤立死链单独报 C
    foreach ($n in $claudeNames) {
        if ($n -in $agentsNames) { continue }
        $cp = Join-Path $roots.Claude $n
        if (Test-IsJunction $cp) {
            if (-not (Test-LinkAlive $cp)) {
                $actions.Add([pscustomobject]@{ Type = 'C'; Name = $n; Note = '孤立死链，真源无同名，需手动删除' })
            }
            continue
        }
        $actions.Add([pscustomobject]@{ Type = 'A'; Name = $n; Note = '真目录迁移到真源并转 junction' })
    }

    # B: 真源有，挂载侧缺
    foreach ($n in $agentsNames) {
        if ($n -in $claudeNames) { continue }
        $actions.Add([pscustomobject]@{ Type = 'B'; Name = $n; Note = '补 junction' })
    }

    # C/D: 两边都有
    foreach ($n in ($agentsNames | Where-Object { $_ -in $claudeNames })) {
        $cp = Join-Path $roots.Claude $n
        if (Test-IsJunction $cp) {
            if (-not (Test-LinkAlive $cp)) {
                $actions.Add([pscustomobject]@{ Type = 'C'; Name = $n; Note = '死链，需 -Force 重建' })
            }
        } else {
            $actions.Add([pscustomobject]@{ Type = 'D'; Name = $n; Note = '挂载侧是真目录，需 -Force 备份后转 junction' })
        }
    }

    if ($actions.Count -eq 0) {
        Write-Host '[CLEAN] 双端一致，无须 reconcile' -ForegroundColor Green
        return
    }

    Write-Host '==> 计划动作:' -ForegroundColor Yellow
    foreach ($a in $actions) {
        $tag = if ($a.Type -in @('A', 'B')) { '[AUTO] ' } else { '[FORCE]' }
        if ($dryRun) { $tag = '[DRY]  ' }
        Write-Host "    $tag $($a.Type) $($a.Name): $($a.Note)"
    }
    Write-Host ''

    if ($dryRun) { return }

    foreach ($a in $actions) {
        $shouldRun = ($a.Type -in @('A', 'B')) -or $force
        if (-not $shouldRun) {
            Write-Host "[SKIP] $($a.Type) $($a.Name): 需 -Force" -ForegroundColor Yellow
            continue
        }

        $agentsPath = Join-Path $roots.Agents $a.Name
        $claudePath = Join-Path $roots.Claude $a.Name

        Write-Host "==> 执行 $($a.Type): $($a.Name) ..."

        switch ($a.Type) {
            'A' {
                if (-not (Test-Path -LiteralPath $roots.Agents)) {
                    New-Item -ItemType Directory -Force -Path $roots.Agents | Out-Null
                }
                if (Test-Path -LiteralPath $agentsPath) {
                    Write-Host "    [SKIP] 真源已存在: $agentsPath" -ForegroundColor Yellow
                    break
                }
                try {
                    Move-Item -LiteralPath $claudePath -Destination $agentsPath -Force
                    if (New-Junction $claudePath $agentsPath) {
                        Write-Host '    [OK] 已迁移并建 junction'
                    } else {
                        Move-Item -LiteralPath $agentsPath -Destination $claudePath -Force
                        Write-Host '    [FAIL] mklink 失败，已回滚' -ForegroundColor Red
                    }
                } catch {
                    Write-Host "    [FAIL] $($_.Exception.Message)" -ForegroundColor Red
                }
            }
            'B' {
                if (New-Junction $claudePath $agentsPath) {
                    Write-Host '    [OK] 已建 junction'
                } else {
                    Write-Host '    [FAIL] mklink 失败' -ForegroundColor Red
                }
            }
            'C' {
                if (-not (Test-Path -LiteralPath $agentsPath)) {
                    Write-Host '    [FAIL] 真源缺同名目录，无法重建；请手动处理' -ForegroundColor Red
                    break
                }
                Remove-Junction $claudePath | Out-Null
                if (New-Junction $claudePath $agentsPath) {
                    Write-Host '    [OK] 已重建 junction'
                } else {
                    Write-Host '    [FAIL] mklink 失败' -ForegroundColor Red
                }
            }
            'D' {
                if (-not (Test-Path -LiteralPath $agentsPath)) {
                    Write-Host '    [FAIL] 真源缺同名目录，终止' -ForegroundColor Red
                    break
                }
                $backup = Join-Path $env:TEMP ("nb-skills-sync-{0}-{1}" -f $a.Name, (Get-Date -Format 'yyyyMMddHHmmss'))
                try {
                    New-Item -ItemType Directory -Force -Path $backup | Out-Null
                    Copy-Item -Path (Join-Path $claudePath '*') -Destination $backup -Recurse -Force -ErrorAction Stop

                    # 把挂载侧独有的文件并入真源，已存在的以真源为准
                    Get-ChildItem -LiteralPath $claudePath -Recurse -Force | ForEach-Object {
                        $rel = $_.FullName.Substring($claudePath.Length).TrimStart('\')
                        $dest = Join-Path $agentsPath $rel
                        if ($_.PSIsContainer) {
                            if (-not (Test-Path -LiteralPath $dest)) {
                                New-Item -ItemType Directory -Force -Path $dest | Out-Null
                            }
                        } elseif (-not (Test-Path -LiteralPath $dest)) {
                            Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
                        }
                    }

                    Remove-Item -LiteralPath $claudePath -Recurse -Force
                    if (New-Junction $claudePath $agentsPath) {
                        Write-Host "    [OK] 已转为 junction，旧内容备份: $backup"
                    } else {
                        Write-Host "    [FAIL] mklink 失败，旧内容备份: $backup" -ForegroundColor Red
                    }
                } catch {
                    Write-Host "    [FAIL] $($_.Exception.Message)；备份: $backup" -ForegroundColor Red
                }
            }
        }
    }

    Write-Host ''
    Write-Host '==> 完成'
}

# ---- 入口 ----
$roots = Resolve-Roots $Scope $Root
$scopeLabel = if ($roots.Scope -eq 'project') { "项目级 ($($roots.Base))" } else { '全局' }
Write-Host "==> 范围: $scopeLabel"
Write-Host "==> 定位: 真源=$($roots.Agents)  挂载=$($roots.Claude)"
Write-Host ''

switch ($Action) {
    'status'    { Invoke-Status $roots }
    'add'       { Invoke-Add $roots $Name ([bool]$Init) }
    'reconcile' { Invoke-Reconcile $roots ([bool]$DryRun) ([bool]$Force) }
}
