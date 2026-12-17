# 小红书视频下载 —— 避坑手册

面向 `tools/xhs_download.ps1`。记录**为什么会踩坑**和**怎么让坑不再犯**，不是使用教程。

---

## 一句话结论

> 小红书同一个视频在 CDN 上有 4 档转码，但 **服务端按会话 Cookie 决定下发哪几档直链**。
> 匿名请求只给 720p，且**不报错**。所以「下载到 720p」永远是 Cookie 问题，不是链接问题。

---

## 四个坑，以及现在的防御

### 坑 1：裸抓只有 720p，而且静默降级

| 请求方式 | 下发档位 |
|---|---|
| 匿名 / Cookie 不全 | `[258]` → 只有 1280x720 |
| 带完整 Cookie | `[258, 3090, 268, 3091]` → 含 1920x1080 |

**现在的防御**：脚本**默认硬失败**。拿不到 1080p 就 `exit 2` 并打印原因，绝不静默给 720p。
确实想要低画质时必须显式加 `-AllowFallback`。

**验证方式**：`-CheckCookie` 只体检不下载，直接告诉你 Cookie 还有没有效。

---

### 坑 2：`document.cookie` 读不到关键 Cookie

小红书判定画质依赖的 `web_session` 和 `acw_tc` 是 **HttpOnly**，JS 的 `document.cookie` 读不到。

- ❌ 从 DevTools Console 敲 `document.cookie` 复制 → 只有 720p
- ✅ 用 CDP `Network.getAllCookies` → 拿全 4 档

**现在的防御**：`-CheckCookie` 会检查 7 个关键字段（`a1 / web_session / websectiga / sec_poison_id / gid / webId / acw_tc`），缺一个就报出来。

**实测**：字段齐全 ≠ 一定有效。`web_session` 值被篡改后字段仍在，但线上探测只有 1 档 → 脚本仍能判定失败。所以**以实际下发档位为准**，不看字段。

---

### 坑 3：不同画质档的文件名哈希不同

这是当时探测 1080p 全部 404 的原因——我一直拿 258 的文件名去拼 268 的路径：

```
258 → 01eab4d907c051b3 4f037001a0d2a7039f_258.mp4
268 → 01eab4d907c051b3 01037001a0d2a6df73_268.mp4
                ^^^^ 前缀相同，后面完全不同
```

**教训**：hash **不能推导**，只能从 `mediaV2` 里读。

**现在的防御**：脚本解析 `mediaV2` 拿完整直链，不再拼路径。

---

### 坑 4：`mediaV2` 的解析有两个陷阱

**(a) 它是被转义的字符串，要解析两次**

HTML 里 `"mediaV2":"{\"video\":...}"`，先用正则取出字符串字面量 → `ConvertFrom-Json` 去转义 → 再 `ConvertFrom-Json` 成对象。

**(b) `stream` 下的键名随版本变**

实测见过两套：`EF4/EF5/EF6/EF7` 和 `h264/h265/h266/av1`。**不能按名字取**，必须遍历 `PSObject.Properties` 按值枚举。

同时字段名是 **snake_case**（`master_url` / `backup_urls` / `stream_type`），不是驼峰。

---

## 当前 4 档对照

| stream_type | desc | 分辨率 | 格式 | 码率 | 说明 |
|---|---|---|---|---|---|
| **268** | `fhd_268` | **1920x1080** | mp4 | ~3059 kbps | **通常首选** |
| 3091 | `FMP4_1080P_3091_web` | 1920x1080 | fmp4 | ~1231 kbps | `.m4s` 分片，缺 init |
| 258 | `hd_258` | 1280x720 | mp4 | ~1821 kbps | 匿名唯一能拿到的 |
| 3090 | `WEB_720P_3090` | 1280x720 | fmp4 | ~842 kbps | — |

**选档规则**：mp4 优先 → 高度降序 → 码率降序。fmp4 的 `.m4s` 是缺 `init` 的媒体分片，单独下载不一定能播。

---

## Cookie 有效期

- `ets` 只是生成时刻戳，**不是判定依据**（实测过期 0.9 小时后仍能拿 1080p）
- 真正的判定项：`a1` + `web_session` + `websectiga` + `sec_poison_id`
- **失效表现是静默的**（退到 720p），所以定期跑 `-CheckCookie` 比等出错更省事

**刷新方法**：用 CDP `Network.getAllCookies` 导出 xiaohongshu.com 域下全部 Cookie，写成 `name=value; name=value` 单行覆盖 `xhs_cookie.txt`。

---

## 还会不会犯？

| 场景 | 会不会静默出错 |
|---|---|
| Cookie 过期 | ❌ 不会——`exit 2` + 明确提示 |
| 忘带 Cookie | ❌ 不会——`exit 2` + 明确提示 |
| 小红书改档位编码 | ✅ **会**——但 `-ListQuality` 一看就知道 |
| 小红书改 `mediaV2` 字段名 | ⚠️ 可能——解析失败会报"mediaV2 解析失败" |
| 加新档位（如 4K） | ✅ 自动适配——按值枚举，不写死 |

**唯一无法自动防的**：小红书改了风控逻辑（比如以后匿名连 720p 都不给）。那时脚本会明确报错，不会给你一个错的文件。

---

## 常用命令

```powershell
# 体检 Cookie（不下载）
pwsh -File .\xhs_download.ps1 -Url "<链接>" -CookieFile .\xhs_cookie.txt -CheckCookie

# 看这个笔记有哪些档位
pwsh -File .\xhs_download.ps1 -Url "<链接>" -CookieFile .\xhs_cookie.txt -ListQuality

# 正常下载（默认要 1080p，拿不到就报错）
pwsh -File .\xhs_download.ps1 -Url "<链接>" -CookieFile .\xhs_cookie.txt -Subtitle

# 只想要 720p
pwsh -File .\xhs_download.ps1 -Url "<链接>" -Quality 720 -AllowFallback
```

---

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 页面抓取失败（链接失效 / 风控拦截） |
| 2 | 画质不达标（Cookie 缺失或失效） |
