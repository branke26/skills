---
name: nb-xhs-download
description: 小红书视频原片下载。用户粘贴小红书链接（xiaohongshu.com/discovery/item、/explore、xhslink 短链、或「标题 😆 adyxh... 😆 https://...」这种分享文案）并说「下载这个视频 / 要原片 / 存下来 / 要最高画质 / 帮我扒下来」时使用。纯 HTTP 直取 CDN，不需要 yt-dlp、不需要 Python、不装浏览器插件；默认要 1920x1080，拿不到就报错退出、绝不静默退回 720p。只负责取片，不做转写、不做文案、不做复刻。
version: 1.0.0
date: 2026-11-17
tags: [xiaohongshu, video-download, powershell, cdn]
compatibility: Windows + PowerShell 7（pwsh）。可选 ffprobe 做校验。
metadata:
  hermes:
    tags: [xiaohongshu, video-download, powershell, cdn]
---

# nb-xhs-download

## Role

**取片层**：把一个小红书笔记的**原始视频文件**落到本地，并如实报告画质。

不做的事：转写（→ `nb-vault-save`）、复刻提示词（→ `video-replica-prompt`）、文案整理。

## 核心事实（先记住这几条，能省掉 90% 的坑）

1. **画质由 Cookie 决定，不由链接决定。**
   - 匿名请求 → 服务端只下发 1 档 `stream_types=[258]` = 1280x720
   - 带完整 Cookie → 下发 4 档 `[258,3090,268,3091]`，含 `268` = **1920x1080**
2. **不同档位的 CDN 文件名哈希也不同**，不可推导。`258` 是 `...39f_258.mp4`，`268` 是 `...df73_268.mp4`。拿一个档的文件名去拼另一个档的路径，必然全 404——这是最容易误判成「1080p 不存在」的地方。
3. **必须拿到 HttpOnly 的 `web_session` 和 `acw_tc`**。`document.cookie` 读不到它们，所以「在控制台复制 document.cookie」这一步拿到的 Cookie 是残的，用它照样只有 720p。必须用 CDP `Network.getAllCookies` 或浏览器 DevTools 的 Cookie 面板导出。
4. `ets` 字段**不是有效期判据**（实测过期 0.9 小时仍能拿 1080p）。真正的判据是 `a1 + web_session + websectiga + sec_poison_id`。

细节、四档对照表、已排除的错误路径见 `references/xhs-http-notes.md`。

## 快速使用

```powershell
# 最高画质，下到「当前所在目录」
pwsh -File <SKILL>/scripts/xhs_download.ps1 -Url "<小红书链接>"

# 带 Cookie（拿 1080p 的唯一途径）
pwsh -File <SKILL>/scripts/xhs_download.ps1 -Url "<链接>" -CookieFile .\xhs_cookie.txt -Subtitle

# 只看有哪些画质，不下载
pwsh -File <SKILL>/scripts/xhs_download.ps1 -Url "<链接>" -ListQuality

# 只体检 Cookie 还能不能拿 1080p（不下载，适合定期自查）
pwsh -File <SKILL>/scripts/xhs_download.ps1 -Url "<任意链接>" -CookieFile .\xhs_cookie.txt -CheckCookie
```

`<SKILL>` = `~/.agents/skills/nb-xhs-download`（Windows 为 `%USERPROFILE%\.agents\skills\nb-xhs-download`）

## 执行协议（agent 按这个流程走，别自创）

### 第 1 步：拿到 Cookie（决定成败的一步）

按顺序试：

1. 会话里已有可用 Cookie 文件（如 `xhs_cookie.txt`）→ 直接 `-CheckCookie` 验一下。
2. 否则用 ego-browser 抓：`ego_navigate` 打开该笔记页 → `ego_cdp` 调 `Network.getAllCookies` → 过滤 `domain` 含 `xiaohongshu` → 拼成 `k=v; k=v` 写临时文件。
   拼装（在 pwsh 里，把 CDP 返回的 JSON 存成 `$cdpJson`）：
   ```powershell
   $c = ($cdpJson | ConvertFrom-Json).cookies | Where-Object { $_.domain -like '*xiaohongshu*' }
   ($c | ForEach-Object { "$($_.name)=$($_.value)" }) -join '; ' | Set-Content .\xhs_cookie.txt -NoNewline
   ```
3. 都没有 → **直接问用户**：是登录一下拿 1080p，还是先接受 720p。不要自己决定降级。

### 第 2 步：下载

带 Cookie 跑，不加 `-AllowFallback`。脚本自己会：选 mp4 档 → 按高度降序 → 按码率降序 → 先试 `master_url` → 失败回退免签的 `sns-bak-v1/v6`。

### 第 3 步：校验并如实汇报

```powershell
ffprobe -v error -select_streams v:0 -show_entries stream=width,height,bit_rate,codec_name -show_entries format=duration,size -of default=nw=1 "<文件>"
```

给用户的汇报里必须写清：**文件绝对路径、分辨率、码率、时长、文件大小、MD5、用的是哪一档（`fhd_268` / `hd_258`）、以及有没有降级**。拿到 720p 就明说 720p，不要把 720p 说成「1080p」。

## 退出码（脚本与调用方的契约）

| 码 | 含义 | 该怎么办 |
|----|------|----------|
| 0 | 成功，且画质达标 | 汇报 |
| 1 | 抓页面失败（链接失效 / 风控 / 需要新 `xsec_token`） | 让用户重发新鲜分享链接 |
| 2 | 画质不达标（Cookie 缺 / 失效 / 没给） | 回到第 1 步，或经用户同意后加 `-AllowFallback` |

**`exit 2` 是设计出来的，不是 bug。** 旧版最坑的行为就是 Cookie 失效时静默下 720p 还报成功——已废掉。

## 参数速查

| 参数 | 说明 |
|------|------|
| `-Url` | 必填。带 `xsec_token` 的分享链接最稳 |
| `-OutDir` | 默认 = 当前目录 |
| `-Cookie` / `-CookieFile` | Cookie 串 / Cookie 文件（相对路径先找当前目录，再找脚本目录） |
| `-Quality` | `auto`（默认取最高）/ `1080` / `720` |
| `-Subtitle` | 顺带下官方字幕（zh-CN 优先，退 en-US） |
| `-ListQuality` | 只列画质不下载 |
| `-CheckCookie` | 只体检 Cookie |
| `-AllowFallback` | 显式允许降级，默认关 |

## 依赖

- `pwsh`（PowerShell 7）
- 可选 `ffprobe`：PATH 里有就用，没有则回退 `C:\ffmpeg\bin\ffprobe.exe`
- **不需要 Python**、不需要 yt-dlp、不需要浏览器插件

## 失败排查顺序

1. `-ListQuality` 看下发了几档 → 只有 `[258]` 就是 Cookie 问题，不是链接问题，更不是「小红书没有 1080p」。
2. `-CheckCookie` 看缺哪几个字段 → 缺 `web_session`/`acw_tc` 说明拿的是残 Cookie。
3. 403/404 且档位正常 → 签名过期。重跑一次拿新 `master_url`；备份主机免签，脚本会自动回退。
4. 302 到 `/login?redirectPath=...` → 服务端不认这个会话。别用 `curl.exe` 硬拼，用脚本的 `Invoke-WebRequest` 路径。
