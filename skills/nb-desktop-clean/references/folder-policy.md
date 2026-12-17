# 固定与文件夹策略

## 为什么文件夹默认不动

桌面上的文件夹性质差别很大：Git 仓库、Obsidian 知识库、正在用的工程目录，移动后会断链；而下载残留、临时素材包则是该收走的。靠名字猜不可靠，所以采用**白名单登记**：

- 只有 `folders.txt` 里明确写 `move` 的文件夹才会整体移动
- 写 `固定` 的原地不动
- 没登记的（`ask`）只列进待确认区，不执行

第一次遇到新文件夹时，最坏结果是它被列出来问你，而不是被搬走。

## 三种模式怎么选

| 场景 | 用哪个 |
|---|---|
| 项目、代码仓库、知识库、工具目录 | `固定` |
| 一整个素材包 / 下载目录，内部结构要保留 | `move` |
| 工作目录里混着成品文件，但目录还要继续用 | `extract` |
| 拿不准 | 不登记，让它进入待确认 |

`extract` 只处理第一层的媒体和文档（视频、音频、图片、md、txt、pdf、office、csv、zip），不递归，不碰程序文件和快捷方式。

## 匹配顺序

1. 硬排除（目标自身、系统项、快捷方式、程序）
2. `keep.txt`（绝对路径 / 文件名 / 通配符，不区分大小写）——命中即固定
3. `folders.txt`（先按绝对路径匹配，再按文件夹名）
4. 其余文件 → 移动

`keep.txt` 高于 `folders.txt`：即使文件夹登记了 `move`，只要它在 `keep.txt` 里就固定。

## 怎么加固定

用户说「保留 X」时，不要手改文件，运行：

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action AddKeep -Names "X"
```

- 文件 → 写入 `keep.txt`
- 文件夹 → 在 `folders.txt` 写 `X = 固定`
- 已经固定 → 不重复
- 程序/快捷方式 → 本来就固定
- 找不到 → 报未找到

## 固定项不默认展示

演练输出只报「固定 N 项」和一行原因汇总，不逐条列出，避免每次刷屏。用户明确要看时：

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action Plan -ShowFixed
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action ShowConfig
```

## 通配符

`keep.txt` 支持 `*` 和 `?`，例如：

- `客户_*` — 所有以「客户_」开头的名字
- `*.psd` — 所有 PSD 文件
- `<Desktop>\临时*` — 按绝对路径前缀匹配

`folders.txt` 不做通配符，只支持精确的文件夹名或绝对路径，避免误伤。

## 旧写法兼容

`folders.txt` 里原来的 `skip` 仍然有效，脚本按 `固定` 处理；新写入的一律用 `固定`。
