param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('status', 'sync')]
    [string]$Action,

    [string]$Name,

    [ValidateSet('claude', 'codex', 'antigravity')]
    [string[]]$Target = @('claude', 'codex', 'antigravity'),

    [string]$Root
)

$ErrorActionPreference = 'Stop'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Resolve-CommandsRoot {
    if ($Root) { return $Root }
    if ($env:NB_AGENTS_COMMANDS_ROOT) { return $env:NB_AGENTS_COMMANDS_ROOT }
    $agentsSkills = $env:NB_AGENTS_SKILLS_ROOT
    if (-not $agentsSkills) { $agentsSkills = Join-Path $env:USERPROFILE '.agents\skills' }
    return Join-Path (Split-Path $agentsSkills -Parent) 'commands'
}

function Get-TargetDir([string]$t) {
    switch ($t) {
        'claude' {
            if ($env:CLAUDE_CONFIG_DIR) { $base = $env:CLAUDE_CONFIG_DIR } else { $base = Join-Path $env:USERPROFILE '.claude' }
            return Join-Path $base 'commands'
        }
        'codex' {
            if ($env:CODEX_HOME) { $base = $env:CODEX_HOME } else { $base = Join-Path $env:USERPROFILE '.codex' }
            return Join-Path $base 'prompts'
        }
        'antigravity' {
            # agy 1.6+ 不再把 global_workflows 当斜杠命令（legacy workflows 已废弃），
            # 改为把每个命令渲染成一个全局 Skill：~/.gemini/config/skills/<name>/SKILL.md
            return Join-Path $env:USERPROFILE '.gemini\config\skills'
        }
    }
    throw "Unknown target: $t"
}

function Read-Command([string]$Path) {
    $raw = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
    $raw = $raw -replace "`r`n", "`n"
    if ($raw.Length -gt 0 -and $raw[0] -eq [char]0xFEFF) { $raw = $raw.Substring(1) }
    $fields = New-Object System.Collections.Specialized.OrderedDictionary
    $body = $raw
    if ($raw -match '(?s)^---\n(.*?)\n---(?:\n|$)(.*)$') {
        $fm = $Matches[1]
        $body = $Matches[2]
        foreach ($line in ($fm -split "`n")) {
            $trim = $line.Trim()
            if ($trim -eq '' -or $trim.StartsWith('#')) { continue }
            if ($line -match '^([A-Za-z0-9_-]+):\s*(.*)$') {
                $fields[$Matches[1]] = $Matches[2].TrimEnd()
            } else {
                throw "Unsupported frontmatter line in $Path : $line"
            }
        }
    }
    return @{ Fields = $fields; Body = $body }
}

function Get-ArgumentsFallback([string]$body) {
    # Antigravity skills 不做 $ARGUMENTS 替换（官方迁移指引要求把占位符改写成一句说明），
    # 用户随 /命令 输入的文本会附在 Skill 指令之后。
    if ($body -match '[\u4e00-\u9fff]') {
        return '（用户随这条命令一起发来的内容；如果用户没有附上，先问我）'
    }
    return '(what the user typed together with this command; if they gave none, ask them first)'
}

function Render-Command($cmd, [string]$t, [string]$name) {
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add('---')
    $fields = $cmd.Fields
    switch ($t) {
        'claude' {
            foreach ($k in $fields.Keys) { $lines.Add(('{0}: {1}' -f $k, $fields[$k])) }
            if (-not $fields.Contains('disable-model-invocation')) { $lines.Add('disable-model-invocation: true') }
        }
        'codex' {
            foreach ($k in @('description', 'argument-hint')) {
                if ($fields.Contains($k)) { $lines.Add(('{0}: {1}' -f $k, $fields[$k])) }
            }
        }
        'antigravity' {
            # Skill frontmatter 必须有 name（与目录名一致）和非空 description
            $lines.Add(('name: {0}' -f $name))
            if ($fields.Contains('description')) { $lines.Add(('description: {0}' -f $fields['description'])) }
        }
    }
    $lines.Add('---')
    $body = $cmd.Body
    if ($body.StartsWith("`n")) { $body = $body.Substring(1) }
    $body = $body.TrimEnd("`n")
    if ($t -eq 'antigravity') {
        $body = $body.Replace('$ARGUMENTS', (Get-ArgumentsFallback $body))
    }
    return ($lines -join "`n") + "`n`n" + $body + "`n"
}

function Normalize-Text([string]$s) {
    if ($null -eq $s) { return '' }
    $s = $s -replace "`r`n", "`n"
    if ($s.Length -gt 0 -and $s[0] -eq [char]0xFEFF) { $s = $s.Substring(1) }
    return $s.TrimEnd("`n") + "`n"
}

function Get-SkipList([string]$commandsRoot) {
    $skip = @()
    $cfg = Join-Path $commandsRoot '.commands-sync.json'
    if (Test-Path $cfg) {
        $json = [IO.File]::ReadAllText($cfg, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($json.antigravitySkip) { $skip = @($json.antigravitySkip) }
    }
    return $skip
}

$commandsRoot = Resolve-CommandsRoot
if (-not (Test-Path $commandsRoot)) { throw "Commands truth folder not found: $commandsRoot" }
$skip = Get-SkipList $commandsRoot
$allFiles = @(Get-ChildItem -Path $commandsRoot -Filter '*.md' -File | Sort-Object Name)
$truthNames = @($allFiles | ForEach-Object { $_.BaseName })
$files = $allFiles
if ($Name) { $files = @($allFiles | Where-Object { $_.BaseName -eq $Name }) }
if ($files.Count -eq 0) { Write-Output "No command files found in $commandsRoot"; exit 0 }

$counts = @{ ok = 0; missing = 0; drift = 0; written = 0; skip = 0 }

foreach ($file in $files) {
    $name = $file.BaseName
    $cmd = Read-Command $file.FullName
    foreach ($t in $Target) {
        if ($t -eq 'antigravity' -and ($skip -contains $name)) {
            Write-Output ("[skip]   {0} -> {1} (built-in / skip list)" -f $name, $t)
            $counts.skip++
            continue
        }
        $dir = Get-TargetDir $t
        if ($t -eq 'antigravity') {
            $destDir = Join-Path $dir $name
            $dest = Join-Path $destDir 'SKILL.md'
        } else {
            $destDir = $dir
            $dest = Join-Path $dir ($name + '.md')
        }
        $rendered = Normalize-Text (Render-Command $cmd $t $name)
        $exists = Test-Path $dest
        if (-not $exists) { $state = 'missing' }
        else {
            $current = Normalize-Text ([IO.File]::ReadAllText($dest, [Text.Encoding]::UTF8))
            if ($current -eq $rendered) { $state = 'ok' } else { $state = 'drift' }
        }
        if ($Action -eq 'status') {
            Write-Output ("[{0,-7}] {1} -> {2}  ({3})" -f $state, $name, $t, $dest)
            $counts[$state]++
        } else {
            if ($state -eq 'ok') {
                Write-Output ("[ok]      {0} -> {1}" -f $name, $t)
                $counts.ok++
            } else {
                if (-not (Test-Path $destDir)) { New-Item -ItemType Directory -Force -Path $destDir | Out-Null }
                [IO.File]::WriteAllText($dest, $rendered, $Utf8NoBom)
                if ($state -eq 'missing') { $label = 'new' } else { $label = 'update' }
                Write-Output ("[{0,-7}] {1} -> {2}  ({3})" -f $label, $name, $t, $dest)
                $counts.written++
            }
        }
    }
}

if (-not $Name) {
    foreach ($t in $Target) {
        # Antigravity 的命令以 Skill 形式落在 ~/.gemini/config/skills/<name>/SKILL.md，
        # 该目录同时住着所有全局技能，没法按命令名判 extra，跳过。
        if ($t -eq 'antigravity') { continue }
        $dir = Get-TargetDir $t
        if (Test-Path $dir) {
            foreach ($f in @(Get-ChildItem -Path $dir -Filter '*.md' -File)) {
                if ($truthNames -notcontains $f.BaseName) {
                    Write-Output ("[extra]   {0}/{1} exists in target but not in truth source" -f $t, $f.Name)
                }
            }
        }
    }
}

Write-Output ''
if ($Action -eq 'status') {
    Write-Output ("Summary: ok={0} missing={1} drift={2} skip={3}" -f $counts.ok, $counts.missing, $counts.drift, $counts.skip)
} else {
    Write-Output ("Summary: written={0} already-ok={1} skip={2}" -f $counts.written, $counts.ok, $counts.skip)
}
