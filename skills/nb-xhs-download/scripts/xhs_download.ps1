<#
.SYNOPSIS
    下载小红书笔记视频（最高画质，优先 1920x1080）。无需登录、无需 yt-dlp。

.DESCRIPTION
    原理：小红书分享链接里的 xsec_token 属于"带权限的分享态"。GET 笔记页面，
    页面 HTML 内联 window.__INITIAL_STATE__，其中 note.video.mediaV2 保存了
    该视频的全部 CDN 转码档位（stream 数组）。

    关键点 —— 画质由 Cookie 决定，不是由 URL 决定：
      · 匿名请求（无 Cookie）        → 只下发 1 档 stream_types=[258] = 1280x720
      · 带完整 Cookie 的请求         → 下发 4 档 stream_types=[258,3090,268,3091]
    少任何一个 Cookie（尤其 HttpOnly 的 web_session / acw_tc）都会退回 720p。
    所以脚本支持 -Cookie / -CookieFile：给了就自动拿最高画质。

    档位编码（stream_type）：
      258  hd_258              1280x720   mp4    ~1.8Mbps
      268  fhd_268             1920x1080  mp4    ~3.0Mbps  ← 通常最高
      3090 WEB_720P_3090       1280x720   fmp4
      3091 FMP4_1080P_3091_web 1920x1080  fmp4   （.m4s 分片，缺 init，优先用 268）

    下载时先试 master_url（带 sign 签名，数百小时有效），失败自动回退
    backup_urls（sns-bak-v1 / sns-bak-v6，免签，永久有效）。

.PARAMETER Url
    小红书笔记链接（带 xsec_token 的分享链接最佳）。

.PARAMETER OutDir
    输出目录。默认 = 当前所在目录（在哪个文件夹调用，视频就落在哪里）。

.PARAMETER Subtitle
    同时下载官方字幕（zh-CN 优先，没有就取 en-US）。

.PARAMETER Cookie
    完整 Cookie 串。给了才能拿到 1080p。

.PARAMETER CookieFile
    从文件读取 Cookie 串（推荐，避免命令行转义问题）。

.PARAMETER Quality
    auto（默认，取最高）| 1080 | 720 | <具体高度数字>

.PARAMETER ListQuality
    只列出该笔记所有可用画质，不下载。

.EXAMPLE
    pwsh -File .\xhs_download.ps1 -Url "https://www.xiaohongshu.com/discovery/item/xxx?xsec_token=..."
    pwsh -File .\xhs_download.ps1 -Url "..." -CookieFile .\xhs_cookie.txt -Subtitle
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Url,
    # 默认下到当前所在目录（在哪个文件夹调用，视频就落在哪里）
    [string]$OutDir = (Get-Location).Path,
    [switch]$Subtitle,
    [string]$Cookie = '',
    [string]$CookieFile = '',
    [ValidateSet('auto', '1080', '720')]
    [string]$Quality = 'auto',
    [switch]$ListQuality,
    # 默认不允许降级：要 1080 拿不到 1080 就报错退出，绝不静默给 720p。
    [switch]$AllowFallback,
    # 只体检 Cookie 是否还有效（能否拿到 1080p），不下载。
    [switch]$CheckCookie
)

$ErrorActionPreference = 'Stop'
$UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"

# ---------- 0. 组装 Cookie ----------
if ($CookieFile) {
    # 相对路径按「当前目录」优先，其次「脚本所在目录」——从任意文件夹调用都不会报错
    if (-not [System.IO.Path]::IsPathRooted($CookieFile)) {
        $cand = @((Join-Path (Get-Location).Path $CookieFile), (Join-Path $PSScriptRoot $CookieFile))
        $hit = $cand | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($hit) { $CookieFile = $hit }
        else { Write-Host "Cookie 文件不存在: $CookieFile" -ForegroundColor Red; Write-Host ("  已尝试: " + ($cand -join '  |  ')) -ForegroundColor DarkGray; exit 1 }
    }
    if (-not (Test-Path $CookieFile)) { Write-Host "Cookie 文件不存在: $CookieFile" -ForegroundColor Red; exit 1 }
    $Cookie = (Get-Content $CookieFile -Raw).Trim()
}
$hasCookie = [bool]$Cookie

if ($CheckCookie) {
    Write-Host "=== Cookie 体检 ===" -ForegroundColor Cyan
    if (-not $hasCookie) { Write-Host "未提供 Cookie（匿名态只能拿 720p）" -ForegroundColor Yellow; exit 2 }
    $required = @('a1','web_session','websectiga','sec_poison_id','gid','webId','acw_tc')
    $missing = @($required | Where-Object { $Cookie -notmatch "(^|;\s*)$_=" })
    if ($missing) {
        Write-Host ("✗ 缺少关键 Cookie: " + ($missing -join ', ')) -ForegroundColor Red
        Write-Host "  其中 web_session / acw_tc 是 HttpOnly，document.cookie 读不到，必须用 CDP Network.getAllCookies 或浏览器 DevTools 导出。" -ForegroundColor Yellow
        exit 2
    }
    Write-Host "✓ 关键字段齐全（a1 / web_session / websectiga / sec_poison_id / gid / webId / acw_tc）" -ForegroundColor Green
    # a1 是判定主项，带有效期尾串；ets 只记录生成时刻，不作为判定依据（已实测过期仍可用）
    $a1 = [regex]::Match($Cookie,'a1=([^;]+)').Groups[1].Value
    Write-Host ("  a1 = " + $a1.Substring(0, [Math]::Min(20,$a1.Length)) + "...") -ForegroundColor DarkGray
    Write-Host "  实际能否拿 1080p 以线上探测为准，下面开始探测 ..." -ForegroundColor DarkGray
    Write-Host ""
}

$headers = @{
    'User-Agent'    = $UA
    'Accept'        = 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8'
    'Accept-Language' = 'zh-CN,zh;q=0.9'
    'Referer'       = 'https://www.xiaohongshu.com/'
}
if ($hasCookie) { $headers['Cookie'] = $Cookie }

# ---------- 1. 抓页面 ----------
Write-Host "[1/4] 抓取笔记页面 ..." -ForegroundColor Cyan
if ($hasCookie) { Write-Host "      已带 Cookie（可请求高画质）" -ForegroundColor DarkGray }
else { Write-Host "      未带 Cookie —— 只能拿到 720p；如需 1080p 请用 -CookieFile" -ForegroundColor Yellow }

try {
    $page = Invoke-WebRequest -Uri $Url -Headers $headers -UseBasicParsing -TimeoutSec 30
} catch {
    Write-Host "页面抓取失败: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "若提示需要验证，说明该链接的 xsec_token 已过期，重新从 App/客户端复制分享链接再试。" -ForegroundColor Yellow
    exit 1
}
$html = $page.Content
if ($html -notmatch 'mediaV2') {
    Write-Host "页面里没有 mediaV2，可能被风控页拦截了。重新复制链接试试。" -ForegroundColor Red
    exit 1
}

# ---------- 2. 解析 mediaV2 ----------
# mediaV2 在 HTML 里是一个被 JSON 转义过的字符串，两次解析才能拿到对象。
# 正则只匹配那个字符串字面量，避开内层的转义引号。
function Get-MediaV2 {
    param([string]$Html)
    $m = [regex]::Match($Html, '"mediaV2"\s*:\s*"((?:[^"\\]|\\.)*)"')
    if (-not $m.Success) { return $null }
    try {
        $unescaped = ('"' + $m.Groups[1].Value + '"') | ConvertFrom-Json
        return ($unescaped | ConvertFrom-Json)
    } catch { return $null }
}

$mv = Get-MediaV2 -Html $html
if (-not $mv) { Write-Host "mediaV2 解析失败。" -ForegroundColor Red; exit 1 }

# stream 下的键名随版本变化（EF4/EF5/h264/h265...），所以按值枚举而不是按名字。
$tiers = @()
foreach ($prop in $mv.stream.PSObject.Properties) {
    foreach ($e in @($prop.Value)) {
        if (-not $e) { continue }
        if (-not $e.master_url) { continue }
        $tiers += [pscustomobject]@{
            StreamType = $e.stream_type
            Desc       = $e.stream_desc
            Codec      = $e.video_codec
            Format     = $e.format
            Width      = [int]$e.width
            Height     = [int]$e.height
            Size       = [int64]$e.size
            Bitrate    = [int64]$e.avg_bitrate
            Weight     = $e.weight
            Master     = $e.master_url
            Backups    = @($e.backup_urls)
        }
    }
}
if (-not $tiers) { Write-Host "mediaV2 里没有可用视频流。" -ForegroundColor Red; exit 1 }

Write-Host "      可用画质 ($($tiers.Count) 档):" -ForegroundColor DarkGray
$tiers | Sort-Object -Property @{Expression = 'Height'; Descending = $true}, @{Expression = 'Bitrate'; Descending = $true} | ForEach-Object {
    Write-Host ("        st={0,-5} {1,-20} {2,4}x{3,-4} {4,-5} {5,7:N1} MB  {6,7:N0} kbps" -f `
        $_.StreamType, $_.Desc, $_.Width, $_.Height, $_.Format, ($_.Size / 1MB), ($_.Bitrate / 1000)) -ForegroundColor DarkGray
}

if ($ListQuality) { Write-Host "`n--ListQuality 模式，不下载。" -ForegroundColor Green; exit 0 }

# -CheckCookie：跑完真实请求后给出结论（字段齐全 ≠ 一定有效，以实际下发档位为准）
if ($CheckCookie) {
    $maxH = ($tiers | Measure-Object -Property Height -Maximum).Maximum
    Write-Host ""
    if ($maxH -ge 1080) {
        Write-Host ("✓ Cookie 有效 —— 服务端下发了 1080p 档位（最高 {0}p，共 {1} 档）" -f $maxH, $tiers.Count) -ForegroundColor Green
        exit 0
    }
    Write-Host ("✗ Cookie 无效或已过期 —— 只拿到 {0}p（共 {1} 档），拿不到 1080p。" -f $maxH, $tiers.Count) -ForegroundColor Red
    Write-Host "  解决：重新用 CDP Network.getAllCookies 导出完整 Cookie，覆盖 xhs_cookie.txt。" -ForegroundColor Yellow
    exit 2
}

# ---------- 3. 选档 ----------
# 默认 auto = 要最高档；不允许静默降级。
$pool = $tiers
if ($Quality -eq '1080') { $pool = $tiers | Where-Object { $_.Height -ge 1080 } }
elseif ($Quality -eq '720') { $pool = $tiers | Where-Object { $_.Height -eq 720 } }

if (-not $pool) {
    Write-Host ""
    Write-Host "✗ 没有 $Quality 档位可用。" -ForegroundColor Red
    Write-Host "  服务端只下发了这些档位：$(($tiers | ForEach-Object { "$($_.Height)p" } | Sort-Object -Unique) -join ', ')" -ForegroundColor Red
    if (-not $hasCookie) {
        Write-Host "  原因：未带 Cookie。小红书对匿名请求只给 720p。" -ForegroundColor Yellow
        Write-Host "  解决：用 -CookieFile 传入完整 Cookie（需含 HttpOnly 的 web_session / acw_tc）。" -ForegroundColor Yellow
    } else {
        Write-Host "  原因：Cookie 已失效或不全（缺 web_session / acw_tc 会只剩 720p）。" -ForegroundColor Yellow
        Write-Host "  解决：重新从浏览器导出完整 Cookie（含 HttpOnly）。" -ForegroundColor Yellow
    }
    if (-not $AllowFallback) {
        Write-Host "  如确实接受低画质，加 -AllowFallback 重跑。" -ForegroundColor DarkGray
        exit 2
    }
    Write-Host "  已指定 -AllowFallback，降级到现有最高档。" -ForegroundColor Yellow
    $pool = $tiers
}
# mp4 优先（fmp4 的 .m4s 是缺 init 的分片，单文件下载后不一定能播）
$chosen = $pool | Sort-Object -Property `
    @{Expression = { if ($_.Format -eq 'mp4') { 0 } else { 1 } } }, `
    @{Expression = 'Height'; Descending = $true}, `
    @{Expression = 'Bitrate'; Descending = $true} | Select-Object -First 1

# auto 档的兜底守卫：能拿到的最高画质若低于 1080，也要硬失败，避免静默降级。
if ($Quality -eq 'auto' -and $chosen.Height -lt 1080 -and -not $AllowFallback) {
    Write-Host ""
    Write-Host ("✗ 该笔记最高只有 {0}p，拿不到 1080p。" -f $chosen.Height) -ForegroundColor Red
    if (-not $hasCookie) {
        Write-Host "  原因：未带 Cookie。小红书对匿名请求只给 720p。" -ForegroundColor Yellow
        Write-Host "  解决：用 -CookieFile 传入完整 Cookie（需含 HttpOnly 的 web_session / acw_tc）。" -ForegroundColor Yellow
    } else {
        Write-Host "  原因：Cookie 已失效或不全（缺 web_session / acw_tc 会只剩 720p）。" -ForegroundColor Yellow
        Write-Host "  解决：重新从浏览器导出完整 Cookie（含 HttpOnly）。" -ForegroundColor Yellow
    }
    Write-Host "  如确实接受低画质，加 -AllowFallback 重跑。" -ForegroundColor DarkGray
    exit 2
}

Write-Host ("      选定: st={0} {1} {2}x{3} {4} {5:N1} MB" -f $chosen.StreamType, $chosen.Desc, $chosen.Width, $chosen.Height, $chosen.Format, ($chosen.Size / 1MB)) -ForegroundColor Green
if ($chosen.Height -lt 1080) {
    Write-Host "      ⚠ 降级下载中（-AllowFallback 生效）：这不是 1080p。" -ForegroundColor Yellow
}

# 笔记标题（用于命名文件）
$title = 'xhs_video'
if ($html -match '<title>([^<]+)</title>') {
    $t = $matches[1] -replace '\s*[-|]\s*小红书.*$', '' -replace '[\\/:*?"<>|]', ''
    if ($t.Trim()) { $title = $t.Trim() }
}
$fileName = "{0}_{1}x{2}{3}" -f $title, $chosen.Width, $chosen.Height, $(if ($chosen.Format -eq 'mp4') { '.mp4' } else { '.m4s' })

# ---------- 4. 下载视频 ----------
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$outPath = Join-Path $OutDir $fileName

# 候选直链：master（带签名）优先，再依次回退 backup（免签）
$candidates = @($chosen.Master) + @($chosen.Backups)
$ok = $false
foreach ($cu in $candidates) {
    $host_ = ([uri]$cu).Host
    Write-Host "[2/4] 下载 -> $fileName  ($host_)" -ForegroundColor Cyan
    try {
        Invoke-WebRequest -Uri $cu -Headers @{ 'User-Agent' = $UA; 'Referer' = 'https://www.xiaohongshu.com/' } `
            -OutFile $outPath -UseBasicParsing -TimeoutSec 600
        $len = (Get-Item $outPath).Length
        if ($len -lt 1024) { Write-Host "      响应过小 ($len B)，换下一个直链" -ForegroundColor Yellow; continue }
        Write-Host ("      完成: {0:N2} MB" -f ($len / 1MB)) -ForegroundColor Green
        $ok = $true
        break
    } catch {
        Write-Host "      失败: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
if (-not $ok) {
    Write-Host "所有直链都失败了。签名可能已过期，重跑脚本会拿到新签名。" -ForegroundColor Red
    exit 1
}

# ---------- 5. 字幕（可选） ----------
if ($Subtitle) {
    Write-Host "[3/4] 下载官方字幕 ..." -ForegroundColor Cyan
    # 页面里的 URL 有两种写法：正常斜杠，或 \u002F 转义（内嵌 JSON 里的路径）
    $norm = $html -replace '\\u002F', '/'
    $subs = @([regex]::Matches($norm, 'https?:[^"''\\\s]+?\.srt[^"''\\\s]*') | ForEach-Object { $_.Value } | Select-Object -Unique)
    $zh = $subs | Where-Object { $_ -match 'subtitle' } | Select-Object -First 1
    if ($zh) {
        $srtPath = Join-Path $OutDir ("{0}.srt" -f $title)
        try {
            Invoke-WebRequest -Uri $zh -Headers @{ 'User-Agent' = $UA; 'Referer' = 'https://www.xiaohongshu.com/' } -OutFile $srtPath -UseBasicParsing -TimeoutSec 60
            Write-Host "      字幕: $srtPath" -ForegroundColor Green
        } catch {
            Write-Host "      字幕下载失败（非必需）: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    } else {
        Write-Host "      该笔记没有官方字幕" -ForegroundColor Yellow
    }
} else {
    Write-Host "[3/4] 跳过字幕（加 -Subtitle 可下载）" -ForegroundColor DarkGray
}

# ---------- 6. 校验 ----------
Write-Host "[4/4] 校验文件 ..." -ForegroundColor Cyan
$ffprobe = 'C:\ffmpeg\bin\ffprobe.exe'
if (Test-Path $ffprobe) {
    $info = & $ffprobe -v error -show_entries format=duration,size -show_entries stream=codec_name,codec_type,width,height,avg_frame_rate,bit_rate -of default=noprint_wrappers=1 $outPath 2>&1
    $info | ForEach-Object { "      $_" }
    Write-Host ("      MD5: " + (Get-FileHash $outPath -Algorithm MD5).Hash.ToLower()) -ForegroundColor DarkGray
} else {
    Write-Host "      （未找到 ffprobe，跳过校验）" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "完成 -> $outPath" -ForegroundColor Green
