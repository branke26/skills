[CmdletBinding()]
param(
    [ValidateSet('sync', 'list', 'scan', 'status', 'push')]
    [string]$Action = 'sync',

    [string]$SourceRoot = '',
    [string]$RepoRoot = '',
    [string]$Category = '',
    [string]$Query = '',
    [switch]$OnlySelf,
    [string]$Message = '',
    [switch]$SkipChangelog
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch {}

$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)

function Resolve-RealPath {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $Path }
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.LinkType -and $item.Target) {
        $target = if ($item.Target -is [array]) { $item.Target[0] } else { $item.Target }
        if ($target) { return $target }
    }
    return $item.FullName
}

function Resolve-SourceSkillsRoot {
    param([string]$Explicit)
    if ($Explicit) { return (Resolve-RealPath $Explicit) }
    if ($env:NB_AGENTS_SKILLS_ROOT) { return (Resolve-RealPath $env:NB_AGENTS_SKILLS_ROOT) }
    $scriptDir = Split-Path -Parent $PSCommandPath
    $skillDir = Split-Path -Parent $scriptDir
    $realSkillDir = Resolve-RealPath $skillDir
    $parent = Split-Path -Parent $realSkillDir
    if (Test-Path -LiteralPath $parent) {
        return $parent
    }
    return (Join-Path $env:USERPROFILE '.agents\skills')
}

function Resolve-PublishRepoRoot {
    param([string]$Explicit)
    if ($Explicit) { return $Explicit }
    if ($env:NB_SKILLS_PUBLISH_REPO) { return $env:NB_SKILLS_PUBLISH_REPO }
    return (Join-Path $env:USERPROFILE 'Desktop\Branke_Dev\skills')
}

function Read-JsonFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.UTF8Encoding]::new($false))
    if (-not $raw.Trim()) { return $null }
    return ($raw | ConvertFrom-Json)
}

function Write-Utf8File {
    param([string]$Path, [string]$Content)
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($Path, $Content, $Utf8NoBom)
}

function Get-OptionalProp {
    param($Obj, [string]$Name, $Default = $null)
    if ($null -eq $Obj) { return $Default }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -eq $prop -or $null -eq $prop.Value) { return $Default }
    return $prop.Value
}

function Test-WildcardMatchAny {
    param([string]$Value, [string[]]$Patterns)
    if (-not $Patterns) { return $false }
    foreach ($p in $Patterns) {
        if ($Value -like $p) { return $true }
    }
    return $false
}

function Parse-SkillFrontmatter {
    param([string]$SkillMdPath, [string]$FallbackName)
    $result = [ordered]@{
        name        = $FallbackName
        description = ''
        detectedUrl = ''
    }
    if (-not (Test-Path -LiteralPath $SkillMdPath)) { return $result }

    $raw = [System.IO.File]::ReadAllText($SkillMdPath, [System.Text.UTF8Encoding]::new($false))
    if ($raw -match 'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+') {
        $result.detectedUrl = ($Matches[0] -replace '\.git$', '').TrimEnd('.', ',', ')', ']')
    }

    $lines = $raw -split "\r?\n"
    if ($lines.Count -lt 3 -or $lines[0].Trim() -ne '---') { return $result }

    $fmEnd = -1
    for ($i = 1; $i -lt $lines.Count; $i++) {
        if ($lines[$i].Trim() -eq '---') {
            $fmEnd = $i
            break
        }
    }
    if ($fmEnd -lt 1) { return $result }

    $fmLines = $lines[1..($fmEnd - 1)]
    $i = 0
    while ($i -lt $fmLines.Count) {
        $line = $fmLines[$i]
        if ($line -match '^\s*name\s*:\s*(.*)$') {
            $val = $Matches[1].Trim().Trim('"').Trim("'")
            if ($val) { $result.name = $val }
            $i++
            continue
        }
        if ($line -match '^\s*description\s*:\s*(.*)$') {
            $val = $Matches[1].Trim()
            if ($val -in @('>', '>-', '|', '|-')) {
                $parts = New-Object System.Collections.Generic.List[string]
                $i++
                while ($i -lt $fmLines.Count -and ($fmLines[$i] -match '^\s+\S' -or $fmLines[$i].Trim() -eq '')) {
                    $t = $fmLines[$i].Trim()
                    if ($t) { $parts.Add($t) }
                    $i++
                }
                $result.description = ($parts -join ' ').Trim()
                continue
            } else {
                $val = $val.Trim('"').Trim("'")
                $parts = New-Object System.Collections.Generic.List[string]
                if ($val) { $parts.Add($val) }
                $i++
                while ($i -lt $fmLines.Count -and $fmLines[$i] -match '^\s+\S' -and $fmLines[$i] -notmatch '^\s*[A-Za-z0-9_-]+\s*:') {
                    $parts.Add($fmLines[$i].Trim())
                    $i++
                }
                $result.description = ($parts -join ' ').Trim()
                continue
            }
        }
        $i++
    }
    return $result
}

function Copy-FilteredDirectory {
    param(
        [string]$SrcDir,
        [string]$DstDir,
        [string[]]$ExcludeDirs,
        [string[]]$ExcludeFiles
    )
    if (Test-Path -LiteralPath $DstDir) {
        Remove-Item -LiteralPath $DstDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $DstDir -Force | Out-Null

    $queue = New-Object System.Collections.Generic.Queue[string]
    $queue.Enqueue('')

    while ($queue.Count -gt 0) {
        $rel = $queue.Dequeue()
        $curSrc = if ($rel) { Join-Path $SrcDir $rel } else { $SrcDir }
        $curDst = if ($rel) { Join-Path $DstDir $rel } else { $DstDir }

        if (-not (Test-Path -LiteralPath $curDst)) {
            New-Item -ItemType Directory -Path $curDst -Force | Out-Null
        }

        foreach ($entry in (Get-ChildItem -LiteralPath $curSrc -Force -ErrorAction SilentlyContinue)) {
            if ($entry.PSIsContainer) {
                if (Test-WildcardMatchAny -Value $entry.Name -Patterns $ExcludeDirs) { continue }
                $childRel = if ($rel) { Join-Path $rel $entry.Name } else { $entry.Name }
                $queue.Enqueue($childRel)
            } else {
                if (Test-WildcardMatchAny -Value $entry.Name -Patterns $ExcludeFiles) { continue }
                $dstFile = Join-Path $curDst $entry.Name
                Copy-Item -LiteralPath $entry.FullName -Destination $dstFile -Force
            }
        }
    }
}

function Invoke-PrivacyScan {
    param(
        [string]$TargetDir,
        [string[]]$ExtraPatterns
    )
    $builtinPatterns = @(
        @{ Name = 'API Key (sk-*)';       Regex = 'sk-[A-Za-z0-9]{16,}' },
        @{ Name = 'GitHub Token';         Regex = '(gho|ghp|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}' },
        @{ Name = 'Bearer Token';         Regex = 'Bearer\s+[A-Za-z0-9._-]{20,}' },
        @{ Name = 'Private Key Block';    Regex = '-----BEGIN [A-Z ]*PRIVATE KEY-----' },
        @{ Name = 'Windows User Path';    Regex = '(?i)[A-Z]:\\Users\\(?!<user>|<username>|User\\)[A-Za-z0-9._-]+\\' },
        @{ Name = 'Hardcoded D: Users';   Regex = '(?i)D:\\Users\s+Table' }
    )

    $allPatterns = New-Object System.Collections.Generic.List[hashtable]
    foreach ($bp in $builtinPatterns) { $allPatterns.Add($bp) }
    if ($ExtraPatterns) {
        $idx = 1
        foreach ($ep in $ExtraPatterns) {
            if ($ep) {
                $allPatterns.Add(@{ Name = "Custom#$idx"; Regex = $ep })
                $idx++
            }
        }
    }

    $textExts = @('.md', '.txt', '.json', '.yaml', '.yml', '.ps1', '.py', '.sh', '.js', '.ts', '.tsx', '.html', '.css', '.toml', '.ini', '.cfg')
    $findings = New-Object System.Collections.Generic.List[object]

    if (-not (Test-Path -LiteralPath $TargetDir)) { return $findings }

    foreach ($file in (Get-ChildItem -LiteralPath $TargetDir -Recurse -File -ErrorAction SilentlyContinue)) {
        if ($textExts -notcontains $file.Extension.ToLowerInvariant()) { continue }
        $isSelfScript = ($file.Name -eq 'publish.ps1')
        $lines = [System.IO.File]::ReadAllLines($file.FullName, [System.Text.UTF8Encoding]::new($false))
        $relPath = $file.FullName.Substring($TargetDir.Length).TrimStart('\', '/')
        for ($ln = 0; $ln -lt $lines.Count; $ln++) {
            $line = $lines[$ln]
            if ($isSelfScript -and $line -match 'Regex\s*=') { continue }
            foreach ($pat in $allPatterns) {
                if ($line -match $pat.Regex) {
                    $snippet = $line.Trim()
                    if ($snippet.Length -gt 100) { $snippet = $snippet.Substring(0, 100) + '...' }
                    $findings.Add([PSCustomObject]@{
                        Rule    = $pat.Name
                        File    = $relPath
                        Line    = $ln + 1
                        Snippet = $snippet
                    })
                }
            }
        }
    }
    return $findings
}

function Format-ShortSummary {
    param([string]$Text, [int]$MaxLen = 90)
    if (-not $Text) { return '（无简介）' }
    $clean = ($Text -replace '\r?\n', ' ' -replace '\s+', ' ' -replace '\|', '\|').Trim()
    if ($clean.Length -gt $MaxLen) {
        $cut = $MaxLen - 1
        if ($cut -gt 0 -and [char]::IsHighSurrogate($clean[$cut - 1])) { $cut-- }
        return $clean.Substring(0, $cut) + '…'
    }
    return $clean
}

function Format-SourceCell {
    param($Entry)
    $url = $Entry.source_url
    $suite = $Entry.suite
    $label = $Entry.source_label
    if ($url) {
        if (-not $label) {
            $label = if ($suite) { $suite } elseif ($url -match 'github\.com/[^/]+/([^/]+)') { $Matches[1] } else { '原仓库' }
        }
        return "[$label]($url)"
    }
    if ($Entry.source_note) { return $Entry.source_note }
    if ($suite) { return $suite }
    return '—'
}

# --- Main ---
$resolvedSource = Resolve-SourceSkillsRoot -Explicit $SourceRoot
$resolvedRepo = Resolve-PublishRepoRoot -Explicit $RepoRoot

if (-not (Test-Path -LiteralPath $resolvedSource)) {
    throw "Source skills root not found: $resolvedSource"
}
if (-not (Test-Path -LiteralPath $resolvedRepo)) {
    throw "Publish repo root not found: $resolvedRepo"
}

$configPath = Join-Path $resolvedRepo 'publish-config.json'
$config = Read-JsonFile -Path $configPath
if (-not $config) {
    throw "Missing or invalid publish-config.json in $resolvedRepo"
}

$owner = $config.githubOwner
$repoName = $config.githubRepo
$branch = if ($config.defaultBranch) { $config.defaultBranch } else { 'main' }
$repoUrl = "https://github.com/$owner/$repoName"
$skillsOutDir = Join-Path $resolvedRepo 'skills'
$extraPatterns = @(Get-OptionalProp $config 'secretPatterns' @())

if ($Action -eq 'status') {
    Write-Host "Source : $resolvedSource"
    Write-Host "Repo   : $resolvedRepo ($repoUrl)"
    Push-Location $resolvedRepo
    try {
        git status --short
    } finally {
        Pop-Location
    }
    exit 0
}

if ($Action -eq 'scan') {
    $hits = @(Invoke-PrivacyScan -TargetDir $skillsOutDir -ExtraPatterns $extraPatterns)
    if ($hits.Count -eq 0) {
        Write-Host "[PASS] Privacy scan clean (0 issues) in $skillsOutDir"
        exit 0
    } else {
        Write-Host "[FAIL] Privacy scan found $($hits.Count) issue(s):"
        $hits | Format-Table -AutoSize
        exit 2
    }
}

if ($Action -eq 'list') {
    $includePatterns = @(Get-OptionalProp $config 'includePatterns' @('nb-*'))
    $includeNames    = @(Get-OptionalProp $config 'includeNames' @())
    $excludeNames    = @(Get-OptionalProp $config 'excludeNames' @())

    $catalogPath = Join-Path $resolvedRepo 'catalog.json'
    $catalog = Read-JsonFile -Path $catalogPath
    $categoryDefs = New-Object System.Collections.Generic.List[object]
    $categoryMap = @{}
    if ($catalog -and (Get-OptionalProp $catalog 'categories' $null)) {
        foreach ($c in $catalog.categories) {
            $categoryDefs.Add($c)
            $categoryMap[$c.id] = $c
        }
    }
    if (-not $categoryMap.ContainsKey('uncategorized')) {
        $uncatObj = [PSCustomObject]@{ id = 'uncategorized'; name = '待分类'; description = '尚未在 catalog.json 中归类的 Skill' }
        $categoryDefs.Add($uncatObj)
        $categoryMap['uncategorized'] = $uncatObj
    }
    $catalogSkills = Get-OptionalProp $catalog 'skills' $null

    $allLocalDirs = @(Get-ChildItem -LiteralPath $resolvedSource -Directory | Sort-Object Name)
    $localNameSet = New-Object System.Collections.Generic.HashSet[string]
    $items = New-Object System.Collections.Generic.List[object]
    $uncatList = New-Object System.Collections.Generic.List[string]

    foreach ($dir in $allLocalDirs) {
        $n = $dir.Name
        [void]$localNameSet.Add($n)
        $isSelf = ((Test-WildcardMatchAny -Value $n -Patterns $includePatterns) -or ($includeNames -contains $n)) -and ($excludeNames -notcontains $n)
        if ($OnlySelf -and (-not $isSelf)) { continue }

        $catMeta = if ($catalogSkills) { Get-OptionalProp $catalogSkills $n $null } else { $null }
        $catId = if ($catMeta -and (Get-OptionalProp $catMeta 'category' '')) { $catMeta.category } else { 'uncategorized' }
        if (-not $categoryMap.ContainsKey($catId)) { $catId = 'uncategorized' }
        if ($catId -eq 'uncategorized') { $uncatList.Add($n) }
        $catName = $categoryMap[$catId].name

        $tagline = [string](Get-OptionalProp $catMeta 'tagline' '')
        if (-not $tagline) {
            $meta = Parse-SkillFrontmatter -SkillMdPath (Join-Path $dir.FullName 'SKILL.md') -FallbackName $n
            $tagline = Format-ShortSummary -Text $meta.description -MaxLen 75
        }
        $tags = @(Get-OptionalProp $catMeta 'tags' @())
        $suite = [string](Get-OptionalProp $catMeta 'suite' '')

        if ($Category) {
            if ($catId -ne $Category -and ($catName -notlike "*$Category*")) { continue }
        }
        if ($Query) {
            $haystack = "$n $catName $tagline $suite $($tags -join ' ')"
            if ($haystack -notlike "*$Query*") { continue }
        }

        $items.Add([PSCustomObject]@{
            Name     = $n
            Type     = if ($isSelf) { '自建' } else { '第三方' }
            CatId    = $catId
            CatName  = $catName
            Tagline  = $tagline
            Suite    = $suite
        })
    }

    $staleInCatalog = New-Object System.Collections.Generic.List[string]
    if ($catalogSkills) {
        foreach ($prop in $catalogSkills.PSObject.Properties) {
            if (-not $localNameSet.Contains($prop.Name)) {
                $staleInCatalog.Add($prop.Name)
            }
        }
    }

    $selfTotal = @($items | Where-Object { $_.Type -eq '自建' }).Count
    $extTotal  = @($items | Where-Object { $_.Type -eq '第三方' }).Count
    Write-Host "=== LOCAL SKILLS INVENTORY ==="
    Write-Host "Source  : $resolvedSource"
    Write-Host "Catalog : $catalogPath"
    Write-Host "Matched : $($items.Count) (自建 $selfTotal / 第三方 $extTotal)"
    if ($uncatList.Count -gt 0) {
        Write-Host "Uncategorized (新增待补分类) : $($uncatList.Count) -> $($uncatList -join ', ')"
    }
    if ($staleInCatalog.Count -gt 0) {
        Write-Host "StaleInCatalog (本地已删可清理) : $($staleInCatalog.Count) -> $($staleInCatalog -join ', ')"
    }
    Write-Host ""

    foreach ($c in $categoryDefs) {
        $grp = @($items | Where-Object { $_.CatId -eq $c.id })
        if ($grp.Count -eq 0) { continue }
        Write-Host "## $($c.name) ($($grp.Count))"
        foreach ($it in $grp) {
            $tag = if ($it.Type -eq '自建') { '[自建]' } else { '[第三方]' }
            Write-Host ("  {0} {1,-28} - {2}" -f $tag, $it.Name, $it.Tagline)
        }
        Write-Host ""
    }
    exit 0
}

if ($Action -eq 'sync') {
    $includePatterns = @(Get-OptionalProp $config 'includePatterns' @('nb-*'))
    $includeNames    = @(Get-OptionalProp $config 'includeNames' @())
    $excludeNames    = @(Get-OptionalProp $config 'excludeNames' @())
    $excludeDirs     = @(Get-OptionalProp $config 'excludeDirs' @('data', '__pycache__', '_legacy', '.git', 'node_modules', 'venv', '.venv'))
    $excludeFiles    = @(Get-OptionalProp $config 'excludeFiles' @('local-env.md', 'keep.txt', 'folders.txt', 'settings.txt', 'key.txt', '*.pyc', '.env*'))

    # Load unified catalog.json
    $catalogPath = Join-Path $resolvedRepo 'catalog.json'
    $catalog = Read-JsonFile -Path $catalogPath
    $categoryDefs = New-Object System.Collections.Generic.List[object]
    $categoryMap = @{}
    if ($catalog -and (Get-OptionalProp $catalog 'categories' $null)) {
        foreach ($c in $catalog.categories) {
            $categoryDefs.Add($c)
            $categoryMap[$c.id] = $c
        }
    }
    if (-not $categoryMap.ContainsKey('uncategorized')) {
        $uncatObj = [PSCustomObject]@{
            id          = 'uncategorized'
            name        = '待分类'
            description = '新安装、尚未在 catalog.json 中归类的 Skill'
        }
        $categoryDefs.Add($uncatObj)
        $categoryMap['uncategorized'] = $uncatObj
    }

    $catalogSkills = Get-OptionalProp $catalog 'skills' $null

    $allLocalDirs = @(Get-ChildItem -LiteralPath $resolvedSource -Directory | Sort-Object Name)
    $selectedDirs = @($allLocalDirs | Where-Object {
        $n = $_.Name
        $included = (Test-WildcardMatchAny -Value $n -Patterns $includePatterns) -or ($includeNames -contains $n)
        $excluded = ($excludeNames -contains $n)
        $included -and (-not $excluded)
    })
    $selectedNames = @($selectedDirs | ForEach-Object { $_.Name })

    if (-not (Test-Path -LiteralPath $skillsOutDir)) {
        New-Item -ItemType Directory -Path $skillsOutDir -Force | Out-Null
    }

    # Remove stale self skill folders no longer in selected list
    foreach ($existing in (Get-ChildItem -LiteralPath $skillsOutDir -Directory -ErrorAction SilentlyContinue)) {
        if ($selectedNames -notcontains $existing.Name) {
            Remove-Item -LiteralPath $existing.FullName -Recurse -Force
        }
    }

    $selfEntries = New-Object System.Collections.Generic.List[object]
    $installedEntries = New-Object System.Collections.Generic.List[object]
    $uncategorizedNames = New-Object System.Collections.Generic.List[string]

    foreach ($dir in $allLocalDirs) {
        $dirName = $dir.Name
        $isSelf = ($selectedNames -contains $dirName)
        $catMeta = if ($catalogSkills) { Get-OptionalProp $catalogSkills $dirName $null } else { $null }

        $catId = if ($catMeta -and (Get-OptionalProp $catMeta 'category' '')) { $catMeta.category } else { 'uncategorized' }
        if (-not $categoryMap.ContainsKey($catId)) { $catId = 'uncategorized' }
        if ($catId -eq 'uncategorized') { $uncategorizedNames.Add($dirName) }
        $catName = $categoryMap[$catId].name

        $tags = @(Get-OptionalProp $catMeta 'tags' @())
        $suite = [string](Get-OptionalProp $catMeta 'suite' '')
        $featured = [bool](Get-OptionalProp $catMeta 'featured' $false)
        $license = [string](Get-OptionalProp $catMeta 'license' '')

        if ($isSelf) {
            $dstSkillDir = Join-Path $skillsOutDir $dirName
            Copy-FilteredDirectory -SrcDir $dir.FullName -DstDir $dstSkillDir -ExcludeDirs $excludeDirs -ExcludeFiles $excludeFiles

            $skillMd = Join-Path $dstSkillDir 'SKILL.md'
            $meta = Parse-SkillFrontmatter -SkillMdPath $skillMd -FallbackName $dirName
            $syncedFiles = @(Get-ChildItem -LiteralPath $dstSkillDir -Recurse -File -ErrorAction SilentlyContinue)
            $latestWrite = if ($syncedFiles.Count -gt 0) {
                ($syncedFiles | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime.ToString('yyyy-MM-dd')
            } else {
                (Get-Date).ToString('yyyy-MM-dd')
            }

            $tagline = [string](Get-OptionalProp $catMeta 'tagline' '')
            if (-not $tagline) { $tagline = Format-ShortSummary -Text $meta.description -MaxLen 75 }

            $selfEntries.Add([ordered]@{
                name          = $meta.name
                dir           = $dirName
                type          = 'self'
                category      = $catId
                category_name = $catName
                tagline       = $tagline
                summary       = $meta.description
                tags          = $tags
                featured      = $featured
                path          = "skills/$dirName"
                github_url    = "$repoUrl/tree/$branch/skills/$dirName"
                skill_md_url  = "$repoUrl/blob/$branch/skills/$dirName/SKILL.md"
                raw_url       = "https://raw.githubusercontent.com/$owner/$repoName/$branch/skills/$dirName/SKILL.md"
                install_cmd   = "npx skills add $owner/$repoName --skill $dirName"
                file_count    = $syncedFiles.Count
                updated_at    = $latestWrite
            })
        } else {
            # Metadata only for third-party / installed skills (never copy source files)
            $skillMd = Join-Path $dir.FullName 'SKILL.md'
            $meta = Parse-SkillFrontmatter -SkillMdPath $skillMd -FallbackName $dirName
            $tagline = [string](Get-OptionalProp $catMeta 'tagline' '')
            if (-not $tagline) { $tagline = Format-ShortSummary -Text $meta.description -MaxLen 75 }

            $sourceUrl = [string](Get-OptionalProp $catMeta 'source_url' '')
            if (-not $sourceUrl -and $meta.detectedUrl) { $sourceUrl = $meta.detectedUrl }
            $sourceLabel = [string](Get-OptionalProp $catMeta 'source_label' '')
            $sourceNote = [string](Get-OptionalProp $catMeta 'source_note' '')
            $installCmd = [string](Get-OptionalProp $catMeta 'install_cmd' '')

            $installedEntries.Add([ordered]@{
                name          = $meta.name
                dir           = $dirName
                type          = 'installed'
                category      = $catId
                category_name = $catName
                tagline       = $tagline
                tags          = $tags
                suite         = $suite
                license       = $license
                featured      = $featured
                source_url    = $sourceUrl
                source_label  = $sourceLabel
                source_note   = $sourceNote
                github_url    = $sourceUrl
                install_cmd   = $installCmd
            })
        }
    }

    # Build category stats & ordered registry
    $allSkills = New-Object System.Collections.Generic.List[object]
    foreach ($s in $selfEntries) { $allSkills.Add($s) }
    foreach ($e in $installedEntries) { $allSkills.Add($e) }

    $featuredExternal = @($installedEntries | Where-Object { $_.featured })

    $categoryStats = New-Object System.Collections.Generic.List[object]
    foreach ($c in $categoryDefs) {
        $sCount = @($selfEntries | Where-Object { $_.category -eq $c.id }).Count
        $iCount = @($installedEntries | Where-Object { $_.category -eq $c.id }).Count
        if (($sCount + $iCount) -eq 0 -and $c.id -eq 'uncategorized') { continue }
        $categoryStats.Add([ordered]@{
            id              = $c.id
            name            = $c.name
            description     = $c.description
            self_count      = $sCount
            installed_count = $iCount
            total_count     = $sCount + $iCount
        })
    }

    $registry = [ordered]@{
        schema_version = '1.1'
        generated_at   = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK')
        repo           = [ordered]@{
            owner        = $owner
            name         = $repoName
            branch       = $branch
            url          = $repoUrl
            raw_registry = "https://raw.githubusercontent.com/$owner/$repoName/$branch/registry.json"
            install_all  = "npx skills add $owner/$repoName"
        }
        stats          = [ordered]@{
            self_count          = $selfEntries.Count
            installed_count     = $installedEntries.Count
            featured_ext_count  = $featuredExternal.Count
            total_count         = $allSkills.Count
            uncategorized_count = $uncategorizedNames.Count
        }
        categories     = $categoryStats
        skills         = $allSkills
    }
    $registryJson = ($registry | ConvertTo-Json -Depth 8) + "`n"
    # 内容除了 generated_at 之外完全没变时，保留旧文件（避免每天只改时间戳产生无意义提交）
    $registryPath = Join-Path $resolvedRepo 'registry.json'
    $skipRegistryWrite = $false
    if (Test-Path -LiteralPath $registryPath) {
        try {
            $oldRegistryRaw = [System.IO.File]::ReadAllText($registryPath, $Utf8NoBom)
            $oldRegistryObj = $oldRegistryRaw | ConvertFrom-Json
            $oldRegistryObj.generated_at = $registry['generated_at']
            $normalizedOld = ($oldRegistryObj | ConvertTo-Json -Depth 8) + "`n"
            if ($normalizedOld -eq $registryJson) { $skipRegistryWrite = $true }
        } catch {}
    }
    if (-not $skipRegistryWrite) {
        Write-Utf8File -Path $registryPath -Content $registryJson
    }
    $registryJson = [System.IO.File]::ReadAllText($registryPath, $Utf8NoBom)

    # --- Build README.md ---
    $md = New-Object System.Collections.Generic.List[string]
    $md.Add("# Branke Skills")
    $md.Add("")
    $md.Add("个人整理的 Agent Skills 仓库，收录 $($selfEntries.Count) 个自建 Skill（``nb-*``）和 $($installedEntries.Count) 个常用第三方 Skill 目录。")
    $md.Add("")

    $md.Add("## 安装")
    $md.Add("")
    $md.Add('```bash')
    $md.Add("# 选择安装")
    $md.Add("npx skills add $owner/$repoName")
    $md.Add("")
    $md.Add("# 安装单个 Skill")
    $md.Add("npx skills add $owner/$repoName --skill nb-tool-guide")
    $md.Add('```')
    $md.Add("")
    $md.Add("也可以直接把仓库地址发给 AI：")
    $md.Add("")
    $md.Add('> 读取 `' + $repoUrl + '`，帮我安装 `<Skill 名称>`。')
    $md.Add("")

    # Self-built skills grouped by category
    $md.Add("## 自建 Skill（$($selfEntries.Count)）")
    $md.Add("")
    foreach ($cs in $categoryStats) {
        $group = @($selfEntries | Where-Object { $_.category -eq $cs.id })
        if ($group.Count -eq 0) { continue }
        $md.Add("### $($cs.name)")
        $md.Add("")
        $md.Add("| Skill | 说明 |")
        $md.Add("|---|---|")
        foreach ($s in $group) {
            $t = Format-ShortSummary -Text $s.tagline -MaxLen 90
            $md.Add("| [$($s.dir)](./skills/$($s.dir)/SKILL.md) | $t |")
        }
        $md.Add("")
    }

    # Installed third-party skills (collapsible by category, metadata only)
    if ($installedEntries.Count -gt 0) {
        $md.Add("## 第三方 Skill（$($installedEntries.Count)）")
        $md.Add("")
        $md.Add("仅记录名称、用途与来源链接/说明，源码归原作者所有。")
        $md.Add("")
        foreach ($cs in $categoryStats) {
            $group = @($installedEntries | Where-Object { $_.category -eq $cs.id })
            if ($group.Count -eq 0) { continue }
            $md.Add("<details>")
            $md.Add("<summary>$($cs.name)（$($group.Count)）</summary>")
            $md.Add("")
            $md.Add("| Skill | 说明 | 来源 |")
            $md.Add("|---|---|---|")
            foreach ($e in $group) {
                $t = Format-ShortSummary -Text $e.tagline -MaxLen 90
                $src = Format-SourceCell -Entry $e
                $md.Add("| $($e.dir) | $t | $src |")
            }
            $md.Add("")
            $md.Add("</details>")
            $md.Add("")
        }
    }

    $md.Add("## 其他")
    $md.Add("")
    $md.Add("- [更新日志](./CHANGELOG.md)")
    $md.Add("- [registry.json](./registry.json)（[Raw](https://raw.githubusercontent.com/$owner/$repoName/$branch/registry.json)）")
    $md.Add("")

    Write-Utf8File -Path (Join-Path $resolvedRepo 'README.md') -Content ($md -join "`n")

    # Detect stale catalog entries whose local folders were removed
    $localNameSet = New-Object System.Collections.Generic.HashSet[string]
    foreach ($d in $allLocalDirs) { [void]$localNameSet.Add($d.Name) }
    $staleInCatalog = New-Object System.Collections.Generic.List[string]
    if ($catalogSkills) {
        foreach ($prop in $catalogSkills.PSObject.Properties) {
            if (-not $localNameSet.Contains($prop.Name)) {
                $staleInCatalog.Add($prop.Name)
            }
        }
    }

    # Run privacy scan on synced skills/ AND root metadata files
    $hits = @(Invoke-PrivacyScan -TargetDir $skillsOutDir -ExtraPatterns $extraPatterns)

    Write-Host "=== SYNC SUMMARY ==="
    Write-Host "Source           : $resolvedSource"
    Write-Host "Publish Repo     : $resolvedRepo"
    Write-Host "Self Skills      : $($selfEntries.Count)"
    Write-Host "Installed 3rd    : $($installedEntries.Count) (featured: $($featuredExternal.Count))"
    Write-Host "Total Cataloged  : $($allSkills.Count)"
    if ($uncategorizedNames.Count -gt 0) {
        Write-Host "Uncategorized    : $($uncategorizedNames.Count) -> $($uncategorizedNames -join ', ')"
    } else {
        Write-Host "Uncategorized    : 0 (all classified)"
    }
    $missingSourceNames = @($installedEntries | Where-Object { -not $_.source_url -and -not $_.source_note } | ForEach-Object { $_.dir })
    if ($missingSourceNames.Count -gt 0) {
        Write-Host "Missing Source   : $($missingSourceNames.Count) -> $($missingSourceNames -join ', ')"
    } else {
        Write-Host "Missing Source   : 0 (all third-party entries have a source link or note)"
    }
    if ($staleInCatalog.Count -gt 0) {
        Write-Host "StaleInCatalog   : $($staleInCatalog.Count) -> $($staleInCatalog -join ', ')"
    } else {
        Write-Host "StaleInCatalog   : 0"
    }
    if ($hits.Count -eq 0) {
        Write-Host "Privacy Scan     : PASS (0 issues)"
    } else {
        Write-Host "Privacy Scan     : FAIL ($($hits.Count) issue(s) found!)"
        $hits | Format-Table -AutoSize
    }

    Write-Host ""
    Write-Host "=== GIT STATUS ==="
    Push-Location $resolvedRepo
    try {
        if (Test-Path -LiteralPath (Join-Path $resolvedRepo '.git')) {
            git status --short
        } else {
            Write-Host "(Not a git repo yet)"
        }
    } finally {
        Pop-Location
    }

    if ($hits.Count -gt 0) {
        exit 2
    }
    exit 0
}

if ($Action -eq 'push') {
    $hits = @(Invoke-PrivacyScan -TargetDir $skillsOutDir -ExtraPatterns $extraPatterns)
    if ($hits.Count -gt 0) {
        Write-Host "[BLOCKED] Privacy scan found $($hits.Count) issue(s). Fix them before pushing:"
        $hits | Format-Table -AutoSize
        exit 2
    }

    Push-Location $resolvedRepo
    try {
        $statusLines = @(git -c core.quotepath=false status --porcelain -uall)
        if ($statusLines.Count -eq 0) {
            Write-Host "Nothing to commit; working tree clean."
            exit 0
        }

        # 公开记录（CHANGELOG 与自动提交说明）只记自建 Skill 的内容新增/更新/移除。
        # 改 README、调同步脚本、装删第三方、整理目录等个人操作照常同步，但不写进记录。
        $includePatterns = @(Get-OptionalProp $config 'includePatterns' @('nb-*'))
        $includeNames    = @(Get-OptionalProp $config 'includeNames' @())
        $excludeNames    = @(Get-OptionalProp $config 'excludeNames' @())
        $recordExclude   = @(Get-OptionalProp $config 'changelogExclude' @('nb-skills-sync'))

        $skillCodes = @{}
        foreach ($line in $statusLines) {
            if ($line -match '^(.{2})\s+"?skills/([^/]+)/') {
                $codeRaw = $Matches[1].Trim()
                if (-not $codeRaw) { continue }
                $code = $codeRaw.Substring(0, 1)
                $name = $Matches[2]
                if (-not $skillCodes.ContainsKey($name)) {
                    $skillCodes[$name] = New-Object System.Collections.Generic.HashSet[string]
                }
                [void]$skillCodes[$name].Add($code)
            }
        }

        $addedSkills = New-Object System.Collections.Generic.List[string]
        $updatedSkills = New-Object System.Collections.Generic.List[string]
        $removedSkills = New-Object System.Collections.Generic.List[string]
        foreach ($name in ($skillCodes.Keys | Sort-Object)) {
            $isSelf = ((Test-WildcardMatchAny -Value $name -Patterns $includePatterns) -or ($includeNames -contains $name)) -and ($excludeNames -notcontains $name)
            if (-not $isSelf) { continue }
            if ($recordExclude -contains $name) { continue }
            $codes = $skillCodes[$name]
            if (@($codes | Where-Object { $_ -notin @('?', 'A') }).Count -eq 0) {
                $addedSkills.Add($name)
            } elseif (@($codes | Where-Object { $_ -ne 'D' }).Count -eq 0) {
                $removedSkills.Add($name)
            } else {
                $updatedSkills.Add($name)
            }
        }

        $summaryParts = New-Object System.Collections.Generic.List[string]
        if ($addedSkills.Count -gt 0) { $summaryParts.Add('新增 ' + ($addedSkills -join '、')) }
        if ($updatedSkills.Count -gt 0) { $summaryParts.Add('更新 ' + ($updatedSkills -join '、')) }
        if ($removedSkills.Count -gt 0) { $summaryParts.Add('移除 ' + ($removedSkills -join '、')) }

        $autoMessage = if ($summaryParts.Count -gt 0) {
            'chore: ' + ($summaryParts -join '；')
        } else {
            'chore: 同步仓库更新'
        }
        $commitMessage = if ($Message) { $Message } else { $autoMessage }

        if (-not $SkipChangelog -and $summaryParts.Count -gt 0) {
            $today = (Get-Date).ToString('yyyy-MM-dd')
            $changelogPath = Join-Path $resolvedRepo 'CHANGELOG.md'
            $existingLog = if (Test-Path -LiteralPath $changelogPath) {
                [System.IO.File]::ReadAllText($changelogPath, [System.Text.UTF8Encoding]::new($false))
            } else {
                "# Changelog`n`n记录自建 Skill 的更新。`n"
            }

            $entryLines = New-Object System.Collections.Generic.List[string]
            $entryLines.Add("## $today")
            if ($addedSkills.Count -gt 0) { $entryLines.Add('- 新增：' + ($addedSkills -join '、')) }
            if ($updatedSkills.Count -gt 0) { $entryLines.Add('- 更新：' + ($updatedSkills -join '、')) }
            if ($removedSkills.Count -gt 0) { $entryLines.Add('- 移除：' + ($removedSkills -join '、')) }
            $entry = "`n" + ($entryLines -join "`n") + "`n"

            $insertIdx = $existingLog.IndexOf("`n## ")
            if ($insertIdx -ge 0) {
                $newLog = $existingLog.Substring(0, $insertIdx) + $entry + $existingLog.Substring($insertIdx)
            } else {
                $newLog = $existingLog.TrimEnd() + "`n" + $entry
            }
            Write-Utf8File -Path $changelogPath -Content $newLog
        }

        git add -A
        git commit -m $commitMessage
        if ($LASTEXITCODE -ne 0) { throw "git commit failed." }

        git push -u origin $branch
        if ($LASTEXITCODE -ne 0) { throw "git push failed." }

        Write-Host "[OK] Pushed to $repoUrl ($branch) — $commitMessage"
        if ($summaryParts.Count -eq 0) {
            Write-Host "(本次仅同步仓库内容，未写入 CHANGELOG)"
        }
    } finally {
        Pop-Location
    }
}
