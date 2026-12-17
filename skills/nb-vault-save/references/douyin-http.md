# 抖音纯 HTTP 抓取配方（形态 D1 / D2 元数据共用）

> 2026-09-22 实测验证（9 张图文全量比对通过）。原则：元数据与图文抓取优先纯 HTTP；Playwright（`capture.py`）只作视频兜底。
>
> **2026-09-28 起优先用 `scripts/fetch_http.py`**：本配方第 1-3 步已脚本化，直接产出 `detail.json` + `meta.json`（schema 与 capture.py 一致），不必再手工拼。本文档保留作为配方原理与判错依据。
>
> 原理：分享页 SSR 不需要 `a_bogus` 签名，只需要一个设备凭证 `ttwid`。抖音把条目数据留给客户端渲染，但会 SSR 给带 ttwid 的移动端请求——所以纯 curl 就能拿到完整图片列表和视频信息。

## 1. 解析短链

```bash
curl -sL -o /dev/null -w "%{url_effective}" "https://v.douyin.com/xxxxxx/"
```

落地 URL 取 aweme id：`share/note/<id>` 或 `douyin.com/note/<id>` = 图文笔记；`share/video/<id>` = 视频。

## 2. 注册 ttwid（设备凭证，公开接口，无需登录）

```bash
POST https://ttwid.bytedance.com/ttwid/union/register/
Content-Type: application/json

{"region":"cn","aid":1768,"needFid":false,"service":"www.douyin.com","migrate_info":{"ticket":"","source":"node"},"cbUrlProtocol":"https","union":true}
```

响应**顶层** `redirect_url` 是一个带 ticket 的回调地址（注意：不在 `data` 下，2026-09-28 实测）→ GET 它 → 从响应头 `Set-Cookie` 提取 `ttwid`（约 127 字符）。有时效（数天），失效就重注册一次。

## 3. 抓分享页 SSR 数据

```bash
GET https://www.iesdouyin.com/share/note/<id>/    # 图文
GET https://www.iesdouyin.com/share/video/<id>/   # 视频
User-Agent: Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1
Cookie: ttwid=<ttwid>
```

HTML 内嵌 `window._ROUTER_DATA = {...}` JSON（注意 `\u002F` 转义，需正常 JSON 解析）。解析要点（2026-09-28 实测）：

- **别用正则硬切 JSON 尾部**——用 `json.JSONDecoder().raw_decode` 从 `{` 起始处解析，兼容其后内容
- 条目不在固定 key 下：loaderData 的 key 形如 `video_(id)/page`、`note_(id)/page`（带转义的怪名字）。**递归找第一个含非空 `item_list` 的节点**最稳
- **图文**：`images[].url_list[0]`（9 张图约 123KB 响应）
- **视频**：`video` 对象（封面 / 播放地址）。注意分享页 SSR 给的 `play_addr` 是 `playwm`（**带水印**）地址；无水印变体 = 把 URL 里 `playwm` 换成 `play`（download.py 已自动处理）
- **两种都有**：作者昵称、发布时间、文案 desc、话题标签、赞/评/藏/转发数

### 判错信号

| 响应特征 | 含义 |
|---|---|
| ≈2397 字节，含 `wafchallenge` | 触发 WAF 质询页——UA 用了爬虫系（Googlebot/Baiduspider 都会中招），换回手机 UA |
| ≈33KB，`_ROUTER_DATA` 无条目数据 | 漏了 ttwid，或 ttwid 已失效——回步骤 2 重注册 |
| 46 字节 `Blocked by ArgusSecurityPlugin` | 打了 `/aweme/v1/web/aweme/detail/` 接口——那条路需要签名，别走，用分享页 SSR |

## 4. 下载图片

**先看环境再动手**：`env | grep -i proxy`。宿主机代理软件常注入 `http_proxy` / `https_proxy`，bash 里的 curl 会**静默继承** → 请求从海外出口发出 → 抖音国内 CDN 失败。表象：单条 `curl -v` 可能显示 HTTP 200，循环下载却全是 **0 字节文件**或连接重置——**状态码正常 + 内容为空 = 先怀疑代理路径**，不是权限或链接问题。

**2026-10-18 起（v0.5.2）**：取回脚本（resolve / fetch_http / capture / download / transcribe）入口已内置 `scripts/netenv.py`——对环境变量声明的代理端点做 TCP 探测，**全部拒连/超时即自动摘除代理变量直连**（死代理 WinError 10061 那类失败清零）；任一端点可达则环境原样不动。本节保留作为原理与手工排障依据。

- `curl --noproxy '*'` 实测不总可靠（环境变量组合、脚本循环里仍可能漏）
- **正解：Python `urllib.request` + `os.environ['NO_PROXY'] = '*'`**，显式接管（2026-10-07 实证：curl 循环两轮失败后，Python 一轮全中 9 张）
- 原理与 BitBrowser 排障同构：同一台机器两套出口（系统代理 vs 直连），工具默认走哪条不可见——**显式声明，别赌默认**

`url_list` 逐张下载。CDN 会返回 **WebP** 而扩展名假为 `.jpeg`（内容相同，分辨率一致）。**2026-12-05 实测：`Accept: image/jpeg` 被 CDN 忽略，仍回 WebP**——别指望改请求头就能拿到 JPEG。正解是**按 magic bytes 定扩展名**（`scripts/note_images.py` 已实现：jpeg / png / webp / gif / heic），引用按真实扩展名写；也不要拿 Pillow 转码补救——重编码有损，且体积反而变大（同 11 图：WebP 合计 1.26MB，转 JPEG 后 3.7MB）。

## 5. meta.json 交接契约（脚本间约定）

`capture.py` 与 `fetch_http.py` 产出的 `meta.json` 同 schema，`download.py` / `compose.py` 消费它。关键字段：

```
aweme_id / desc / author / create_time / statistics{} / duration_ms
play_url     播放地址（fetch_http/capture 从 play_addr.url_list[0] 取）
subtitles    官方字幕原始结构（有才写；download.py 解析 text 或 url）
```

**不要手写 meta.json**——纯 HTTP 路径直接跑 `fetch_http.py`，它内部 import `capture.extract_meta` 保证 schema 一致。

## 6. 已验证等价性

同一图文笔记：浏览器渲染抓到的 9 图与本配方的 9 图，内容 ID（URI stem）逐张一致、顺序一致——是同一批原图的不同封装。放心用本配方替代真浏览器。
