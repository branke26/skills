# 快跑视频接口笔记

记录于 2026-12-11，均为实测结果，不是转述文档。

## 站点与鉴权

| 项 | 值 |
|---|---|
| Base URL | `https://kuaipao.pro` |
| OpenAI 兼容前缀 | `https://kuaipao.pro/v1` |
| Anthropic 前缀 | `https://kuaipao.pro`（不带 `/v1`） |
| 鉴权头 | `Authorization: Bearer <token>` |
| 网关 | new-api（错误体里带 `"type":"new_api_error"`） |

实测：无 key 请求 `GET /v1/models` 返回 401；带有效 key 返回 22 个模型。

## 官方文档站状态

`https://kuaipao.apifox.cn/` 于 2026-12-10 晚开始整站 302 到 `https://www.apifox.cn/help/`，所有文档页（含 `llms.txt`）都只剩一段跳转脚本。Wayback 只有首页快照，没有内页。

**所以下面的字段是拿真实接口探出来的**，不是抄文档。文档恢复后可以再核对一遍。

## 视频接口

| 用途 | 方法 | 路径 |
|---|---|---|
| 模型能力 | GET | `/v2/videos/models` |
| 创建任务 | POST | `/v2/videos` |
| 查询任务 | GET | `/v2/videos/{task_id}` |
| 下载成品 | GET | 结果里的直链，或 `/v2/videos/{task_id}/content` |

### 请求体（seedance-2.5-按次）

```json
{
  "model": "seedance-2.5-按次",
  "prompt": "镜头缓慢推进，人物回头微笑",
  "reference_images": ["data:image/png;base64,..."],
  "seconds": 5,
  "aspect_ratio": "16:9",
  "resolution": "720p"
}
```

要点：

- 图片字段是 **`reference_images`**，**数组**，最多 30 张；元素可以是 `data:` URL、公网 http 直链。
- `input_reference`（首帧）在该模型上是 `unknown`，不要用。
- 单请求体上限 128 MB。
- `draft: true` 可出草稿（更快更便宜，质量低），该模型能力表未标注，用前先试。

### 能力表（`GET /v2/videos/models` 实测）

`seedance-2.5-按次`：

| 参数 | 支持 |
|---|---|
| `reference_images` | supported，max 30 |
| `reference_videos` | supported，max 10 |
| `reference_audios` | supported，max 10 |
| `seconds` | supported，4–30 |
| `resolution` | supported，仅 `720p` |
| `aspect_ratio` | supported：`16:9` `9:16` `1:1` `4:3` `3:4` |
| `input_reference` / `last_frame` / `seed` / `draft` | unknown |

### 模型名（`/v1/models` 实测，22 个）

视频相关：

```
seedance-2.5-按次        ← 一条一次计价，¥3.34/次
doubao-seedance-2.5
doubao-seedance-2.5-官转
doubao-seedance-2.5-flash-官转
doubao-seedance-2.5-特价
seedance-2.0-按次
doubao-seedance-2.0
doubao-seedance-2.0-fast
doubao-seedance-2.0-mini
（另有对应的 -官转 / -特价 后缀）
```

同代里 `-官转` 走官方渠道、`-特价` 更便宜、`按次` 按条计费。别互相替换，价格和稳定性差很多。

## 计费

- 提交即预扣，失败/超时自动退费。
- 实测 5 秒 720p 预扣 **$8.35**，而标价是 **¥3.34/次** —— 预扣远高于标价，按最坏情况估，结算退差额。
- 余额不足时返回：

```json
{"error":{"message":"预扣费额度失败, 用户剩余额度: $6.600000, 需要预扣费额度: $8.350000",
          "type":"new_api_error","code":"insufficient_user_quota"}}
```

对应 HTTP 403。

- 计费查询：`GET /v1/dashboard/billing/usage`（返回 `total_usage`，单位美分）；`/api/user/self` 需要网页端 session，API key 打不通。

## 错误码

| HTTP | code | 含义 |
|---|---|---|
| 400 | `missing_required_parameter` | 缺 `model` / `prompt` |
| 400 | `unsupported_parameter` | 参数超出该模型档位，返回里会附可选范围 |
| 401 | — | 令牌无效/过期/额度耗尽 |
| 403 | `insufficient_user_quota` | 预扣额度不足 |
| 429 | — | 限流 |

## 其它接口（未细测）

- 图像：`POST /v2/images/generations`、`/v2/images/edits`，异步版 `/async` + `GET /v2/images/tasks/{id}`；同步受网关 600 秒超时。
- 音频：`/v1/audio/*`（TTS/ASR）、`WSS /v1/realtime`。
