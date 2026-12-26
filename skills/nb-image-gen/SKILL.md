---
name: nb-image-gen
description: 把「我要一张图」直接跑到成品图。用户只给意图（要什么）和素材（有的话），skill 自己查平台要求、自己定比例/分辨率/张数/模型/通道，上传参考图 → 提交 → 等待 → 下载 → 在对话里直接显示。默认走献丑（xianchou），支持 `--platform jimeng` 切换即梦官方 CLI（含生成前 `--quote` 0 扣费精准报价），只做图片（文生图 + 参考图生图）。当用户说「生成一张图」「帮我画」「做几张图」「把这张图改成…」「用这个参考图生成」「用即梦生成一张图」时使用。
---

# nb-image-gen

一句话：**用户给意图和素材，剩下的参数由你定，你来跑，你返图。**

## 铁律：参数是你的事，不是用户的事

用户明确要求过（原话）：「（prompt / 素材 / 比例 / 分辨率 / 张数 / 模型 / 通道）这些是献丑要求的，每个平台不一样，你先根据上下文或者资料文件 和你的判断给一个结论，而不是每个每次我都要提供」

所以：

- **不要**把参数清单甩给用户让他填。
- **不要**为了保险逐项问「你要什么比例？几K？几张？」。
- **要**自己查清这个平台这次需要哪几项 → 自己从用户意图、上下文、素材、历史偏好里定出结论 → 只把结论告诉用户，并说明依据。
- **只有**真推不出来的才问，而且一次只问一个。

判断依据优先级：用户这次明说了 > 这次材料的场景（竖屏短视频 / PPT / 头像 / 打印）> 用户以往同类需求 > 平台默认值。

---

## 三步走

### 第 1 步：确认平台要什么、默认是什么

```bash
python scripts/nbgen.py describe        # 平台能力 + 必填字段清单
python scripts/nbgen.py models --brief  # 模型一行一个，省 token
```

### 第 2 步：你自己把参数定下来

献丑的必填七项，每一项怎么定：

| 字段 | 怎么定 | 不指定时的兜底 |
|---|---|---|
| `prompt` | 按用户意图写。**用户说中文就用中文写**，这批模型都吃中文；只补必要的画面信息，不要替用户加戏 | — 必填 |
| `ratio` | 看交付场景：竖屏短视频/手机 用 `9-16`；横版/PPT/网页 用 `16-9`；头像/封面 `1-1`；海报 `4-5` | 平台默认 `16-9` ⚠️ **横版，做竖屏内容必须显式指定** |
| `resolution` | 只在对话里看 → `1K`；要上大屏/打印/二次裁切 → `2K`/`4K` | 平台默认 `1K` |
| `number` | 默认 1；用户说「几个方案」→ 3；**上限 4**，超了脚本会拒绝，需要先跟用户确认消耗再加 `--force` | 1 |
| `provider_id` + `model_id` | 见下面「模型怎么选」 | 平台默认 `openai/gpt-image-2.6-sunburst` |
| `channel` | **先查该模型的 `channels` 列表和每个通道的 `credits`**，按下面「通道怎么选」定；该模型 `channels` 是空数组就不传（脚本已自动处理） | 见下 |
| `image_urls` | 用户给了参考图就传。本地路径直接给 `--ref`，脚本自动上传换 URL | 无 |

**想先看一眼自己定的对不对**，加 `--dry-run`：只打印最终请求体，不花额度。

### 第 3 步：跑，然后返图

```bash
python scripts/nbgen.py generate \
  --prompt "提示词" \
  --ref "C:\path\参考图.jpg" \
  --ratio 9-16 --resolution 2K --number 1 \
  --outdir "C:\path\交付目录" --name 封面
```

脚本会依次做完：上传参考图 → 提交 → 轮询 → 结算 → 下载到 `--outdir` → stdout 打一个 JSON（含 `images[].path` 和 `images[].url`）。

**返图给用户时：把图片内联显示出来（`![](本地路径)`），不要把 URL 丢给用户让他自己点。** 同时用一句话说清你定了什么参数、为什么。

---

## 模型怎么选（40 个可用，按用途挑）

| 用途 | 选 | 大致消耗 |
|---|---|---|
| 通用高质量、复杂提示词、默认首选 | `openai/gpt-image-2.6-sunburst` | 3~57.8 |
| 便宜快速试错、多出几张挑一张 | `gemini/nano-banana-2.1` | 2~4 |
| 多参考图、角色/产品一致性、图里要写字 | `gemini/nano-banana-pro` | 2~20 |
| 中文审美、国风、国人脸 | `bytedance/seedream-5.5`、`qwen/qwen-image-3-pro` | 2~5 |
| 艺术风格、氛围感、摄影感 | `midjourney/v8.2` | 8~10 |
| 矢量 / logo / 图标 | `recraft/recraft-4.1-vector` | 7~22 |
| 排版型图文、海报带字 | `ideogram/ideogram-3` | 5 |

用户没指定模型时，**默认走平台默认**；只有当任务明显属于上表某一行（比如明确要 logo、要国风、要便宜批跑）时，才主动换模型并说明原因。

---

## 通道怎么选（channel）

**别直接拿 `channels[0]`。** 脚本默认取列表第一项，那通常是 `economy`（省钱档），质量/调度不如 `official`。

查清楚再定：

```bash
python scripts/nbgen.py models --brief   # 看每个模型的 channels
```

献丑 `gpt-image` 系列（sunburst / flare）目前都是 `["economy", "official"]` 两个通道：

| 通道 | 含义 | 什么时候用 |
|---|---|---|
| `economy` | 省钱档 | 用户明确要省钱、或只是草稿试错 |
| `official` | 官方档 | **默认选这个**。用户说的「官方」「正式」「质量优先」都是它 |

已知真实消耗（`official` + `gpt-image-2.6-sunburst` + `4K`）= **6 积分/张**；`economy` 同样参数更便宜。

**每次跑之前，把「模型 / 通道 / 比例 / 分辨率 / 张数」用一句话报给用户**，让对方有机会喊停——但不要停下来等回复，除非消耗明显超出预期。

### gpt-image 系列的模型定位（OpenAI 官方文档）

同一代里 **sunburst = 质量/精细档，flare = 速度/迭代档**，两者单价相同（输出 $30/1M tokens），差别在出图速度与精细度。命名规则跨代一致（2.5、2.6 都如此）。

- `gpt-image-2.6-sunburst`：详细构图、精细图片编辑工作流
- `gpt-image-2.6-flare`：快速迭代、交互式出图
- `gpt-image-2.5-sunburst`：能力最强的图生图/文生图
- `gpt-image-2.5-flare`：日常快速高质量出图

**选 sunburst 的场景**：版式要求严（九宫格、拼贴）、要精细材质特写、要贴参考图保真、最终交付。
**选 flare 的场景**：批量试构图、一次出十几张挑感觉、要快不要精。

### 提示词里没有「参考图权重」

`reference-image weight ≈ 2.0` 这类是 **Midjourney 语法**（`--iw`），GPT-Image 的接口没有权重字段，参考图靠 `image_urls` 本身进视觉 token 表达。提示词里那句话留不留都行，别当参数解析。

### 分辨率档与真实像素

平台标的档位和实际输出不一定一致，**跑完要实测**（`PIL` 读 `Image.size`）。已知：

- `9-16` + `2K` → 实际 720×1280
- `9-16` + `4K` → 实际 2160×3840

比例本身一定要显式指定，平台默认是 `16-9`（横版），做竖屏必须改。

---

## 平台怎么选（默认献丑，可选即梦）

| 平台 (`--platform`) | 默认状态 | 底层通道 | 什么时候选 |
|---|---|---|---|
| `xianchou` | **默认** | 献丑 HTTP API | 未指定平台时的默认通道；或需要 GPT-Image / Nano Banana / Midjourney / Ideogram / Recraft |
| `jimeng` | 按需切换 | 本机 `dreamina-canvas` 官方 CLI | 用户明确要求走即梦、想消耗即梦会员积分、或要用即梦内 Seedream 5.0 Pro / 5.5 / 图片模型 2.6 Pro / N-3.0 |

**与 `dreamina-canvas-cli` 的分工**：单张/多张普通出图、需要统一落盘命名或在献丑与即梦间切通道，用 `nb-image-gen`；涉及无限画布多节点编排、主体（Element）一致性、视频/配音/3D/时间轴，交回 `dreamina-canvas-cli`。

### 走即梦（`--platform jimeng`）的生成前报价规则

**核心约定：生成前先让用户知道本次最多消耗多少积分。**

```bash
# 1) 查即梦模型（可选）
python scripts/nbgen.py --platform jimeng models --brief

# 2) 生成前精准报价（0 扣费，保存草稿并返回 max_credits、当前余额与 node_id）
python scripts/nbgen.py --platform jimeng generate \
  --prompt "提示词" --ref "C:\path\参考图.jpg" \
  --model seedream_5.0_pro --ratio 9:16 --resolution 2K --quote

# 3) 用户确认消耗后，复用原 node_id 续跑（不重复创建节点，且受 --credit-ceiling 保护）
python scripts/nbgen.py --platform jimeng generate \
  --node-id "<报价返回的 node_id>" --credit-ceiling <报价积分> \
  --outdir "C:\path\交付目录" --name 封面
```

- 即梦通道默认自动使用独立专用画布（`nb-image-gen 出图库`），**不加 `--use`**，不会影响用户当前绑定的其他业务画布；也可通过 `--canvas <project_id>` 临时指定。
- 比例同时兼容 `9-16` 与 `9:16`，适配器内部自动转换；无参考图走 `t2i`，带 `--ref` 自动上传并切 `i2i`。
- 若遇到退出码 `10`（服务端要求积分确认）：草稿已保存且未扣费，向用户报出 `max_credits` 和当前余额，获批后传 `--node-id` + `--credit-ceiling` 续跑。
- 若遇到退出码 `11`（登录过期）：立即停止，提示运行 `dreamina-canvas auth login` 扫码续期。

---

## 命令速查

```bash
python scripts/nbgen.py [--platform xianchou|jimeng] describe           # 平台能力与必填项
python scripts/nbgen.py [--platform xianchou|jimeng] models [--brief]   # 模型与默认值
python scripts/nbgen.py [--platform xianchou|jimeng] upload <文件>       # 单传一个素材
python scripts/nbgen.py [--platform xianchou|jimeng] generate --prompt "..." [选项]
python scripts/nbgen.py [--platform xianchou|jimeng] task <task_id>     # 查任务（超时或 --no-wait 后用）
```

`generate` 的选项：`--prompt`、`--ref`（可重复）、`--ratio`、`--resolution`、`--format`、`--number`、`--model-provider`、`--model`、`--channel`、`--outdir`、`--name`、`--canvas`（即梦）、`--quote`（即梦先查积分）、`--node-id`（即梦续跑已报价节点）、`--credit-ceiling`（即梦积分上限）、`--dry-run`、`--no-wait`、`--force`。

**多张同批**：`--number 3` 一次提交，比分三次便宜也更快。

---

## 失败怎么处理

| 情况 | 谁处理 |
|---|---|
| 队列满 / 并发超限 / 429 / 5xx | **脚本自动退避重试**，5 次，45s 起、240s 封顶、带抖动。你不用管，也不要手动重跑 |
| 任务 `FAILURE` / `REVOKED` / `EXPIRED` | **不自动重跑**。把平台返回的 `detail` 原文报给用户，让他决定是改提示词还是重试 |
| 轮询超 600s（`poll_timeout_seconds`） | 报出 `task_id`，可用 `task <id>` 继续查。**不静默重提**（避免重复扣费） |
| 上传失败 | 检查文件是否存在、是否为空、格式是否被平台接受 |
| 张数超 4 | 脚本会拒绝，提示先确认消耗；确认后加 `--force` |

---

## 返回给用户什么

1. **一句话结论**：成了 / 没成、成了几张。
2. **参数摘要**：模型、比例、分辨率、张数、用了哪些参考图、定这些的依据。
3. **图片内联显示**。
4. 落盘路径（方便他后续用）。
5. 失败时：平台原始报错 + 你建议的下一步（一句话）。

不要输出脚本的完整 stdout JSON，也不要贴长 URL 列表。

---

## 扩展新平台

已内置 `xianchou`（献丑）与 `jimeng`（即梦官方 CLI）。如需继续接入其他平台：

1. 在 `scripts/providers/` 下新建 `<平台>.py`，继承 `base.Provider`，实现核心接口。
2. 在 `scripts/providers/__init__.py` 的 `REGISTRY` 挂一行。
3. 在 `config.yaml` 的 `providers:` 下加该平台配置。
4. 上层 `nbgen.py` 不用改。

每个平台的必填字段不一样，写在适配器的 `required_fields` 里——`describe` 会把它打出来，agent 据此决定要自己想清楚哪几项。

---

## 已知限制

- **只做图片**。视频（`/api/cli/videos/generate`）没接，契约字段已探明（`mode` ∈ text/first/first-last/reference 等），要加时直接扩适配器。
- `config.yaml` **含明文 Access Key**，已在 `.gitignore` 排除。不要把这个文件的内容贴到对话里、不要提交、不要随 skill 包分发。
- 平台默认 `ratio` 是 `16-9`（横版），做竖屏内容务必显式传 `--ratio 9-16`。
