# 排障（自主规避，不打扰用户）

按现象查。每条都是实测踩过的，不是推演。

## 取回

- **短链展开失败**：`resolve.py` 已内置 UA + 重定向跟随；仍失败则提示用户检查链接是否过期。抖音短链有有效期。
- **风控 / 需登录**：`capture.py` 拿不到 detail 时留 `raw_*.json` 调试文件；先重试一次（抖音偶尔抽风），仍失败再告知，不反复重试。WAF 质询页 / `ArgusSecurityPlugin` 的判错表见 `references/douyin-http.md` §3。
- **重复链接**：`extract_links.py` 自动去重；再次保存已存在的笔记 → 走查重规则（全量改写，索引不动）。

## 图片（形态 D1）

- **`read_image` 报 "extension declares image/jpeg, but the bytes use a different image format"**：CDN 返回的是 **WebP**，扩展名假成 `.jpeg`。这是 `note_images.py` 存在的理由——它按 magic bytes 定扩展名。**不要用 Pillow 转码当常规解法**（重编码有损，且 WebP 通常比同画质 JPEG 小 25–35%，转完反而更大）。
- **0 字节 / 连接重置 / HTTP 200 但内容为空**：代理污染。`http_proxy` 指向海外出口 → 请求抖音国内 CDN 必然失败；`curl --noproxy '*'` 实测不总可靠。正解是 Python `urllib` + 显式 Header，`note_images.py` 入口已调 `netenv.ensure_direct_if_proxy_dead()`。
- **代理进程没运行（WinError 10061）**：同上，`netenv` 自动探测并切直连（stderr 打 `[net]`），无需手工处理。
- **张数不足 / 某张失败**：`note_images.py` 非零退出并列明缺口。先重跑一次，仍缺再报告——不要拿 10 张写成 11 张。

## 音轨 / 视频

- **视频无字幕**：正常路径（大多数抖音视频），走 Whisper，不用问。
- **直抽失败走了兜底**：`[warn] 直抽失败原因已存: <工作目录>\dy-direct.err`，先看那个文件再重试。兜底只下低码率档并**自动删 mp4**，不需要人工清理。
- **下载慢（网络 1–4 MB/s）**：正常区间。默认路径只取音轨（几百 KB 到几十 MB）；看到 `[warn] 该档 720p < 源 2160p` 不用管——CDN 对长视频只给转码版，音轨不受影响。
- **`--save-video` 与幂等**：音轨已存在且合格时，普通调用直接返回；`--save-video` 仍会继续下载视频（v0.6.9 修）。

## 转写

- **CUDA driver insufficient**：本机 GPU 路径不可用，改 `--cpu --model medium`（见 `references/local-env.md`）。
- **漏段 / 语义断裂**：已内置兜底（关 VAD + 覆盖度核对 + turbo 补转）；若仍断裂，对该窗口调低 `--gap-sec` 重转一次。
- **同一句话重复刷屏**：turbo 在长静音/垫乐处会退化成复读（实测 "Lululemon" ×28、"导致" ×28）。转写后自动检测并换另一个模型局部重转；若仍残留，`--no-loop-fix` 关掉自检后手工处理，或直接 `--model medium` 重转。
- **转写为空或全是乱码**：内容可能不含人声（纯音乐 / 环境音），提示用户，不要硬编一篇。

## 输入形态

- **文稿是图片 / 截图**：不支持直接 OCR，提示先转文本；若图片来自抖音图文笔记，改走形态 D1。
- **纯文本无链接无文件**：当转写稿按形态 E 直接梳理，不追问来源。
