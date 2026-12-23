# Branke Skills

个人整理的 Agent Skills 仓库，收录 18 个自建 Skill（`nb-*`）和 115 个常用第三方 Skill 目录。

## 安装

```bash
# 选择安装
npx skills add branke26/skills

# 安装单个 Skill
npx skills add branke26/skills --skill nb-tool-guide
```

也可以直接把仓库地址发给 AI：

> 读取 `https://github.com/branke26/skills`，帮我安装 `<Skill 名称>`。

## 自建 Skill（18）

### 思维分析与内容创作

| Skill | 说明 |
|---|---|
| [nb-article-relation](./skills/nb-article-relation/SKILL.md) | 比对两篇或多篇文本/笔记的关系结构，提炼共识、冲突、独有命题与桥接点 |
| [nb-concept-decon](./skills/nb-concept-decon/SKILL.md) | 用维特根斯坦语言哲学将模糊概念拆解到原子级，明确每个词的边界与含义 |
| [nb-outline-distiller](./skills/nb-outline-distiller/SKILL.md) | 手动触发的大纲整理工具，支持按主线提炼结构化大纲或逐字保留原文 |
| [nb-precise-naming](./skills/nb-precise-naming/SKILL.md) | 反查精准命名：找出能用更准术语、概念重定义或自造精准词表达的地方，每处给 1 个最准的说法 |
| [nb-topic-contention](./skills/nb-topic-contention/SKILL.md) | 选题争点工作台：评估文章/口播想法是否值得讲、核心争点在哪、半成品哪里没打中 |

### AIGC 视觉与视频创作

| Skill | 说明 |
|---|---|
| [nb-aigc-direction](./skills/nb-aigc-direction/SKILL.md) | 写提示词前探寻 AIGC 图片/视频的画面方向：看图拆解、拉开方向对比并输出通用视觉简报 |
| [nb-image-gen](./skills/nb-image-gen/SKILL.md) | 一句话直出成品图：自动定比例/模型、上传参考图、提交轮询并下载展示（献丑平台） |
| [nb-kuaipao-video](./skills/nb-kuaipao-video/SKILL.md) | 将本地图片通过快跑 Seedance 2.5 一键生成视频，自动提交、轮询并下载 MP4 |
| [nb-storyboard-3x3gc](./skills/nb-storyboard-3x3gc/SKILL.md) | 把剧情/文案制作成 3×3 九宫格分镜，确认后重制独立关键帧并输出分段图生视频提示词 |

### 知识库与素材采集

| Skill | 说明 |
|---|---|
| [nb-obsidian-capture](./skills/nb-obsidian-capture/SKILL.md) | 记录对话中值得保留的问题、判断或表达，按库根授权纯追加写入 Obsidian 并回显位置 |
| [nb-obsidian-save](./skills/nb-obsidian-save/SKILL.md) | 抓取抖音视频/图文、转写本地录音或文稿，整理成文案落入 Obsidian 00-Inbox/Raw 并登记索引 |
| [nb-obsidian-tender](./skills/nb-obsidian-tender/SKILL.md) | 基于 Obsidian 库内材料查找、起草正式笔记、消化 Inbox、维护导读与归档，先只读预览再获批执行 |
| [nb-xhs-download](./skills/nb-xhs-download/SKILL.md) | 纯 HTTP 直取小红书 1080p 高清原片视频，不依赖 yt-dlp 或浏览器插件 |

### AI 工具与开发运维

| Skill | 说明 |
|---|---|
| [nb-desktop-clean](./skills/nb-desktop-clean/SKILL.md) | 按固定名单与文件夹策略清理 Windows 桌面并移入归档盒，先演练确认再执行、支持撤销 |
| [nb-skill-fit](./skills/nb-skill-fit/SKILL.md) | 结合具体任务评估某个 Skill 值不值得走、该用哪一段，输出「取舍单」和「使用单」 |
| [nb-skills-sync](./skills/nb-skills-sync/SKILL.md) | 维护全局与项目级 Skill 双端 junction 挂载，并一键安检发布自建 Skill 到 GitHub 仓库 |
| [nb-tool-guide](./skills/nb-tool-guide/SKILL.md) | 用大白话介绍 AI 工具/Skill/CLI/GitHub 项目，给出有依据、可照抄的常规与非常规用法 |
| [nb-workspace-rules](./skills/nb-workspace-rules/SKILL.md) | 为项目或文件夹设计、诊断和精简长期规则文件（AGENTS.md、CLAUDE.md、Cursor rules 等），先勘察再提案 |

## 第三方 Skill（115）

仅记录名称、用途与来源链接/说明，源码归原作者所有。

<details>
<summary>思维分析与内容创作（5）</summary>

| Skill | 说明 | 来源 |
|---|---|---|
| hv-analysis | 横纵分析法深度研究技能（卡兹克方法论）：横向对比竞品/生态、纵向拆解演进逻辑 | [khazix-skills](https://github.com/kkkkhazix/khazix-skills) |
| i-have-adhd | ADHD 友好输出模式：结论和下一步置顶、步骤编号、抑制跑题并给出时间预估 | [i-have-adhd](https://github.com/ayghri/i-have-adhd) |
| khazix-writer | 按数字生命卡兹克风格将素材/链接/brief 撰写为公众号深度长文 | [khazix-skills](https://github.com/kkkkhazix/khazix-skills) |
| prioritization-advisor | 根据团队阶段与利益方场景选择 RICE / ICE / 价值成本等优先级排序框架 | [product-manager-skills](https://github.com/deanpeters/product-manager-skills) |
| user-story | 按 Mike Cohn 格式与 Gherkin 验收标准编写可开发测试的用户故事 | [product-manager-prompts](https://github.com/deanpeters/product-manager-prompts) |

</details>

<details>
<summary>AIGC 视觉与视频创作（29）</summary>

| Skill | 说明 | 来源 |
|---|---|---|
| aigc-video-script | 按投放目的（带货 UGC/口播/剧情/情绪片等）产出 AIGC 视频结构表、镜头表与逐镜提示词 | 自建·未发布到独立仓库 |
| blender-workflow | 在 Blender 中制作或修改 3D 模型、场景、动画与运镜，交付可编辑工程及渲染成果 | MiniMax Design 官方 Skill（无公开仓库） |
| cinematic-director | 影视导演与预演总监角色，规划电影感镜头语言、分镜与视觉叙事 | [DirectorSKILL](https://github.com/wuwangzhang1216/DirectorSKILL) |
| dreamina-canvas-cli | 通过即梦（Dreamina）CLI 完成图片、视频、音频、3D 模型生成与即梦画布管理 | [dreamina-skills](https://github.com/full-aigc-skills/dreamina-skills) |
| frame-smith | 将需求编排为 Remotion 宣传片/竖屏动效合成代码，规划节拍时间轴并注册合成组件 | [frame-smith](https://github.com/mouse-lin/frame-smith) |
| h3-prompt-expert | 将视频创意、关键帧与多模态参考整理为官方 MiniMax H3 视频提示词 | MiniMax Design 官方 Skill（无公开仓库） |
| higgsfield-brandkit | 通过 Higgsfield CLI 生成完整品牌视觉系统（配色、Logo、包装、物料与品牌手册） | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-faceless-video | 制作无人出镜的解说片、纪录片、绘本故事或儿童音乐视频 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-generate | 通过 Higgsfield 生成图片、视频、3D、音频、UGC 广告与爆款潜力分析 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-marketplace-cards | 生成电商平台合规主图、卖点详情卡与 A+ 展示图套组 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-product-photoshoot | 生成品牌级商品棚拍与场景目录产品摄影图 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-soul-id | 训练个人面部一致性模型（Soul Character），用于固定人物形象的图/视频生成 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-video-explainer | 兼容旧版 Higgsfield 解说视频工作流的入口技能 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-websites | 通过 Higgsfield CLI 构建与部署全栈网站、应用、多人小游戏及游戏美术资产 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| higgsfield-youtube-thumbnail | 制作高点击率 YouTube 横版缩略图与竖版短视频封面 | [Higgsfield](https://github.com/higgsfield-ai/skills) |
| jianying-editor | 剪映 AI 自动化剪辑封装 API，支持录屏、素材导入、字幕生成、Web 动效合成与导出 | [jianying-editor-skill](https://github.com/isYangs/jianying-editor-skill) |
| kid-papercraft | 儿童折纸定格动画生日祝福视频生成器，含风格锚图、三段剧情首帧与配音字幕方案 | [kid-papercraft](https://github.com/kaomei/kid-papercraft) |
| lemo-opuscar | 用纯代码导演并制作短片（代码动画/信息图/视觉叙事渲染流水线） | [lemo-opuscar](https://github.com/lemomo-ai/lemo-opuscar) |
| opus55-video-prompts | 本地可检索的 703 条爆款代码视频提示词库（动效/3D/信息图/小游戏，按技术栈标注） | [awesome-opus5-5-videos](https://github.com/yihui-dev/awesome-opus5-5-videos) |
| rea-video | 逆向拆解参考视频的拍摄/AI/动画构成、后期叠加层、音效卡点与可执行复刻方案 | [rea-video](https://github.com/juneyaooo/rea-video) |
| sculta | 纯 Rust 无头 3D 建模引擎，毫秒级生成与导出可 3D 打印的水密模型（GLB/STEP/STL/SVG 等） | [sculta](https://github.com/wrong-nebula/sculta) |
| seedance-20 | Seedance 2.0 多平台视频生成与排障指南（文/图/参考生视频、首尾帧、口型音频与提示词） | [seedance-2.0](https://github.com/Emily2040/seedance-2.0) |
| seedance-25-prompt-helper | Seedance 2.5 视频生成/编辑前的结构化 Prompt 编译器，梳理事件、素材职责与主体映射 | [Flova](https://flova.tv/zh-CN/skill/?category_id=cat_short&id=779a4f12506e410bab236f24d4258aea) |
| seedance-storyboard-generator | 将文章/小说/大纲转为 Seedance 2.0 完整剧本、资产提示词与分镜脚本 | [seedance2-storyboard-generator](https://github.com/liangdabiao/seedance2-storyboard-generator) |
| shortfilm-prompt | 五段式电影感 AI 短片提示词生成器，适用于变形、战斗、亲情催泪等多镜头叙事 | [ai-shortfilm-prompts](https://github.com/jnmetacode/ai-shortfilm-prompts) |
| transcript-broll-planner | 将口播逐字稿/数据讲稿按语义拆分为 B-roll 副镜头规划方案并确认后生成 | MiniMax Design 官方 Skill（无公开仓库） |
| video-replica-prompt | 根据参考视频/白膜与角色参考图生成中英对照 AI 视频复刻与换角色提示词 | 自建·未发布到独立仓库 |
| video-subtitle-remover | 基于 AI 修复算法去除视频与图片中的硬字幕、花字与水印（支持本机 GPU/CPU） | [video-subtitle-remover](https://github.com/YaoFANGUK/video-subtitle-remover) |
| wedding-video-guided-wizard | 14 步定制婚礼视频向导：从故事采集卡、旁白脚本、生图/生视频提示词到配乐字幕剪辑 | [wedding-video-guided-wizard](https://github.com/aaronyi97/wedding-video-guided-wizard) |

</details>

<details>
<summary>知识库与素材采集（6）</summary>

| Skill | 说明 | 来源 |
|---|---|---|
| book-to-skill | 将电子书与文档（PDF/EPUB/DOCX/MD 等）提炼为结构化 Agent Skill，沉淀思维模型与原则 | [book-to-skill](https://github.com/virgiliojr94/book-to-skill) |
| file-organizer | 扫描混乱目录（桌面/下载/文档），提出整理方案并在人工确认后分批归类移动 | [agent-skills](https://github.com/moonlight-lupin/agent-skills) |
| kb-retriever | 面向本地知识库目录的分层渐进式检索问答助手（支持 Markdown/PDF/Excel） | [garden-skills](https://github.com/conardli/garden-skills) |
| krouter | 基于确定性本地检索将任务精准路由到 Obsidian 知识库中的最小有效证据集 | 自建·未发布到独立仓库 |
| obsidian-cli | 通过 Obsidian CLI 命令行读写、检索、管理笔记与属性，并支持插件/主题开发调试 | [obsidian-skills](https://github.com/obsidianmd/obsidian-skills) |
| officecli | 命令行创建、解析、校对与修改 Word / Excel / PPT（.docx/.xlsx/.pptx）办公文档 | [OfficeCLI](https://github.com/iOfficeAI/OfficeCLI) |

</details>

<details>
<summary>前端与视觉设计（14）</summary>

| Skill | 说明 | 来源 |
|---|---|---|
| design-photoshop | 在 Photoshop 中完成排版、精修与合成，交付可编辑的分层 PSD/PSB 工程 | MiniMax Design 官方 Skill（无公开仓库） |
| design-taste-frontend | 反模板化前端审美技能：用于落地页、作品集与改版，先审计再产出有质感界面 | [taste-skill](https://github.com/leonxlnx/taste-skill) |
| design-ui-designer | 从零定义产品界面设计系统、视觉方向、组件规范与交付规格 | 自建·未发布到独立仓库 |
| finesse-brief | 将模糊的界面/工作台想法整理为可直接开工的 Workbench Spec 规格文档 | [Finesse](https://github.com/mouse-lin/finesse-brief) |
| finesse-term | 把口语化的网页/H5 界面描述翻译成准确的专业设计术语与 Agent 指令 | [Finesse](https://github.com/mouse-lin/finesse-term) |
| finesse-ui | 高质感 Web 与移动界面构建、苹果风/克制美学打磨、动效与视觉审计工作流 | [Finesse](https://github.com/mouse-lin/finesse-skill) |
| fx-home-bigtype-layout | 由家居产品图或参考版式生成杂志极简风大字排版家具品牌海报与文案 | 自建·未发布到独立仓库 |
| fx-project-cover-poster | 将建筑/室内/空间效果图策展为杂志封面、展览主视觉或小红书海报方案 | 自建·未发布到独立仓库 |
| guizang-ppt-skill | 生成横向翻页单文件网页 PPT（含电子杂志风与瑞士国际主义风、WebGL 背景与模板） | [guizang-ppt-skill](https://github.com/op7418/guizang-ppt-skill) |
| html-export | 将 HTML 页面或文件夹高质量渲染导出为 PNG 图片或 PPTX 幻灯片 | 自建·未发布到独立仓库 |
| image-to-code | 先生成高可读性网页视觉设计图，再深度拆解并高保真还原为前端页面代码 | [imagegen-skills](https://github.com/leonxlnx/imagegen-skills) |
| impeccable | 全维度前端界面设计、审计、打磨、动效、可访问性与设计 Token 优化套件 | [impeccable](https://github.com/pbakaus/impeccable) |
| ui-ux-pro-max | 带可检索设计知识库的 UI/UX 设计智能辅助技能 | [ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) |
| ux-writer | 以 UX Writer 视角制定产品语气表并撰写、审校按钮/提示/空状态等界面文案 | 自建·未发布到独立仓库 |

</details>

<details>
<summary>AI 工具与开发运维（15）</summary>

| Skill | 说明 | 来源 |
|---|---|---|
| astra-prompt-optimizer | 诊断、精简与改写 Agent 提示词，修复规则冲突并保留权限边界 | MiniMax Design 官方 Skill（无公开仓库） |
| code-review | 多专职 Agent 协同自动化 Pull Request 代码评审，带置信度打分过滤误报 | [claude-plugins-official](https://github.com/anthropics/claude-plugins-official) |
| code-simplifier | Anthropic 官方代码简化技能，专注提升代码复用性、简洁性与执行效率 | [claude-plugins-official](https://github.com/anthropics/claude-plugins-official) |
| darwin-skill | 达尔文 Skill 自动优化器：按 8 维度量表评测 SKILL.md，并用版本迭代验证优化效果 | [darwin-skill](https://github.com/alchaincyf/darwin-skill) |
| ego-browser | 默认浏览器操控技能，用于网页导航、交互与页面抓取 | [ego-lite](https://github.com/citrolabs/ego-lite) |
| github-repo-search | 按需求搜索与筛选 GitHub 开源项目，输出结构化对比推荐报告 | [yunshu_skillshub](https://github.com/yunshu0909/yunshu_skillshub) |
| git-workflow-master | Git 分支策略、约定式提交、变基、工作树与 CI 友好版本管理指南 | [agency-agents](https://github.com/msitarzewski/agency-agents) |
| lark-suite | 飞书/Lark 聚合能力入口，管理文档、审批、妙搭应用、部署与消息协同 | [飞书官方](https://open.feishu.cn/lark-cli/skills/isolated) |
| oil-skill-creator | 创建、评审、整改、发布与商业化规划 Agent Skill 的完整工作流 | [oil-skill-creator](https://github.com/oil-oil/oil-skill-creator) |
| orca-cli | 通过 orca CLI 操作工作树、终端、仓库、自动化、评论与内置浏览器 | [Orca](https://github.com/stablyai/orca) |
| orca-computer-use | 通过 orca computer 后台操控本地桌面应用与外部浏览器 GUI 界面 | [Orca](https://github.com/stablyai/orca) |
| orchestration | 派发与编排多个 Orca Worker Agent 并行干活、汇报结果与跨 Agent 协作 | [Orca](https://github.com/stablyai/orca) |
| planning-with-files-zh | 持久化文件规划系统，用 task_plan / findings / progress 三个文件管理长程任务 | [planning-with-files](https://github.com/othmanadi/planning-with-files) |
| ralph | 将产品需求文档（PRD）转换为 Ralph 自主 Agent 系统可执行的 prd.json | [ralph](https://github.com/snarktank/ralph) |
| skill-creator | 官方 Skill 创建、评测、基准对比与触发词描述优化工具 | [skills](https://github.com/anthropics/skills) |

</details>

<details>
<summary>商业诊断与内容增长（dbskill）（46）</summary>

| Skill | 说明 | 来源 |
|---|---|---|
| db-chatroom-austrian | 奥派聊天室（旧前缀兼容版）：哈耶克 × 米塞斯 × Claude 三人辩论 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| db-first-principles | 「元理」第一性原理分析引擎：质疑隐含假设、拆解到底层要素并从零重构结论 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| db-noai-check | AI 写作痕迹检测（旧前缀兼容版）：扫描并输出诊断报告 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs | dontbesilent 商业工具箱总调度台，根据问题路由、组合或切换具体诊断技能 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-action | 用阿德勒心理学框架诊断执行阻滞、拖延与行动中断 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-agent-migration | 审计规则文件与桥接关系，整理多端一致的 Agent 工作台 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-ai-check | 扫描文案中的 AI 写作特征与机器感并出诊断报告，按需引导逐条去 AI 味 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-benchmark | 用五重过滤法筛选值得模仿的对标对象，排除主体差异噪音 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-bridge | 将 Skill 目录批量桥接到 Claude Code / Codex / Grok 等多端 Agent | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-chatroom | 根据话题召集多角色专家模拟辩论并总结核心分歧 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-chatroom-austrian | 哈耶克 × 米塞斯 × Claude 从奥派经济学视角展开多角色讨论 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-content | 围绕已确定选题诊断内容组织、论证结构与表达方案 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-content-risk-check | 发布前逐句排查平台违规风险并给最小修改动作，可生成三行视频语境贴片声明 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-content-system | 把零散文稿、选题、案例整理为可重组复用的长期内容资产工程 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-content-value | 评估发布前或低流量内容会吸引谁、开头留存力及商业价值 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-decision | 将长期业务/职业/投资决策建成本地跟踪知识工程，支持立案、回填与复盘 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-deconstruct | 用维特根斯坦与奥派经济学方法拆解模糊商业概念与概念混用 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-diagnosis | 商业模式全面体检或具体商业困境拆解诊断 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-goal | 提取已有约束，把模糊愿望收束为可执行、可验收的交付目标 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-good-question | 把模糊提问改写成 Agent 可推理、可验证的问题说明书并评估自动化可解度 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-hook | 短视频开头诊断与黄金前几秒优化方案生成 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-human-dispatch | 结合团队资料选人派单、明确验收标准并跟进协作结果（支持飞书 CLI） | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-install-skill | 跨 Agent 批量安装、同步、查重与卸载 Skill | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-jtbd | 用 Jobs to Be Done 框架剖析用户真实购买动机、切换推力与替代方案 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbskill-upgrade | 将 dbskill 套件升级到最新版本（旧入口兼容） | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-knowledge | 把本地文件夹建为 Agent 可稳定检索和维护的分层知识库与健康巡检体系 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-learning | 将复杂课题拆为连续学习文章，并根据阅读反馈动态调整深度与节奏 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-plain-writing | 按事实与功能平铺直叙撰写产品/功能说明，去营销腔、核对指代与承诺边界 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-report | 合并多次 dbs-save 存档为结构化、可分享的 Markdown 诊断报告 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-resonate | 结合原句诊断成稿共鸣断点并提出具体删改建议 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-restore | 恢复由 dbs-save 保存的最近诊断状态与上下文 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-save | 将当前商业诊断关键状态存档到本地，便于跨会话续接 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-script-flow | 检查短视频逐字稿段落衔接、信息密度与口播流畅度，定位观众划走风险点 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-skill-cleaner | 扫描本地 Skill 中的广告导流、任务劫持与可疑外部调用，确认后隔离 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-skill-maker | 制作新 Skill 或按失败案例改进已有 Skill，并用真实任务对比效果 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-slowisfast | 慢就是快诊断：帮创业者找到用摩擦沉淀长期资产的方法 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-spread | 复盘已有内容为何引发情绪、共鸣与转发，拆解传播机制与有效立场 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-standard-answer | 结合可信理论与历史同构成功/失败反例，为复杂问题提炼带条件的标准答案 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-theory-grounding | 审查 PPT/文案中的经验判断，匹配核实可信理论并标明适用边界 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-title-cover-intro | 一屏生成适配小红书、B 站、抖音、视频号的标题、封面文案与冷开场 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-update | 更新官方 dbskill 套件并保留用户自定义 Skill 与存档 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-video-extract | 解析抖音/小红书/视频号链接的数据与语音文字稿并归档为 Markdown | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-video-navigation | 为本地视频按章节生成可导入剪辑软件的顶部进度条/章节导航条 MP4 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-wechat-html | 将 Markdown 转为可粘贴到微信公众号后台的排版 HTML（内置 15 种风格） | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| dbs-xhs-title | 从 75 个验证过的小红书爆款标题公式中选型并生成标题 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |
| db-thinking-assistant | 首席思维架构师：系统性拆解复杂问题、探究底层逻辑与构建认知框架 | [dontbesilent/dbskill](https://github.com/dontbesilent2025/dbskill) |

</details>

## 其他

- [更新日志](./CHANGELOG.md)
- [registry.json](./registry.json)（[Raw](https://raw.githubusercontent.com/branke26/skills/main/registry.json)）
