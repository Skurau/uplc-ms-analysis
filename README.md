# UPLC-MS 谱图解析

用于孔板筛选和独立进样的 UPLC-MS / LC-MS 数据分析。根据要回答的问题选择流程。

| 研究问题 | 分析结果 |
| --- | --- |
| 哪些底物有理论目标质量线索，换添加剂后同峰信号怎样变化？ | 双极性候选与单极性线索、逐针覆盖和可比条件，输出 Excel 与结论摘要。 |
| 已知产物是否检出？哪些条件下响应更高？ | 逐针判定、目标峰和内标的积分、结果 Excel 和复核谱图 PDF。有适用的独立实测校准时可报告绝对收率。 |
| 哪些未知峰随条件或底物变化？ | 逐峰观测、跨样品检出与响应矩阵、仅一个已登记因素不同的条件配对。每项差异都可回查原峰。 |
| 未知峰可能是什么？优先分离哪份样品？ | 结合反应物、谱图和文献列出结构假说、区分候选的实验及分离顺序。鉴定后可更新归属、排序和条件比较。 |

本技能提供输入预检、数值导出找峰、未知峰追踪与评审脚本，以及报告验收工具。读取厂商原始数据需有兼容读取器。已知目标的定量计算和 Excel/PDF 制作需使用经验证的分析与报表工具。[环境与依赖](references/environment.md)

## 安装与更新

### 从 GitHub 安装

本项目采用 [Agent Skills 规范](https://agentskills.io/specification)。准备好 Git 和 Node.js 22.20 或更高版本后，在要使用技能的项目目录运行以下命令。以 Codex 为例，如需在当前用户的所有项目中使用，在安装命令末尾加 `-g`。

```powershell
npx skills add Skurau/uplc-ms-analysis --skill uplc-ms-analysis --agent codex --copy --yes
```

使用其他助手时，替换 `--agent` 的值。Claude Code 用 `claude-code`，OpenCode 用 `opencode`。**Grok Build 桌面版（原 Cursor）仍用 `cursor`**，Grok Build 终端版用 `grok`。[更名公告](https://forum.cursor.com/t/cursor-is-now-grok-build/179623) · [Skills CLI 助手标识](https://github.com/vercel-labs/skills/blob/main/docs/agents.md)

按首次安装的范围执行下表命令。在安装列表中看到 `uplc-ms-analysis` 即可确认。更新命令只更新这个技能。[Skills CLI 命令说明](https://github.com/vercel-labs/skills/blob/main/docs/commands.md#skills-update)

| 首次安装范围 | 查看已安装技能 | 更新到 GitHub 最新版 |
| --- | --- | --- |
| 当前项目（在原项目目录运行） | `npx skills list` | `npx skills update uplc-ms-analysis -p` |
| 当前用户（安装时加了 `-g`） | `npx skills list -g` | `npx skills update uplc-ms-analysis -g` |

### 从本地发布包安装或更新

离线 Windows 工作站只需 Python 3.11+ 即可安装技能。将包含 `scripts/update_skill.py` 的发布包解压到独立目录，在含 `SKILL.md` 的那一层打开 PowerShell。第一条命令安装到当前用户的 Codex 技能目录，第二条校验已安装文件并打印版本和 SHA-256 指纹。

```powershell
python .\scripts\update_skill.py
python .\scripts\update_skill.py --check
```

下次更新时，先结束正在运行的分析，在**新版发布包目录**重复这两条命令。首次接管手动安装或遇到本地改动时，查看提示，确认要备份并替换后再加 `--adopt`。自定义安装路径和回退步骤见[更新与回退](references/update.md)，分析所需的 Python 包和 RAW 读取器见[环境与依赖](references/environment.md)。

## 调用

安装或更新完成后，新开一个助手会话。

在 Codex 中可直接描述目的和数据位置。

> 用 $uplc-ms-analysis 分析这个目录中的进样。比较更换碱前后哪些未知峰的响应下降，列出对应的样品和峰。交付文件请用中文。

Claude Code 可用 `/uplc-ms-analysis` 调用。Excel、PDF 和 Markdown 报告默认使用英文。需要简体中文时，在请求中说明即可。[交付语言](references/delivery.md#交付语言)

## 准备数据

技能会先把原话、采集文件和条件表整理成一份[标准批次清单](references/batch-template.json)。每针按进样 ID 对应样品、方法、反应、板位和条件。已有批次 JSON 可直接使用；只有零散文件和文字说明时，由助手从指定资料中提取有依据的值。比如“进样 I01 的添加剂为 DBU”会填入 I01 的添加剂，表格另填 DIPEA 时会列出冲突并暂停读谱。

只想先核对输入时，在技能目录运行以下命令。输出目录须尚未存在。

```powershell
python -X utf8 scripts/first_analysis.py "<输入目录或批次JSON>" --prompt-file "<用户原话.txt>" --prepare-only --out "<新的核对目录>"
```

查看 `input_review.json` 中的规范字段、来源、缺项和冲突。无字段冲突时生成可直接交给解析入口的 `batch.json`。比较两种整理方式时，先核对规范字段及其指纹；原始采集内容在正式读谱时另行校验。[输入模板、散文摘录及复用方法](references/first-analysis.md#解析前统一输入)

每批提供采集文件或数值导出、样品与进样的对应表、实际采集方法。孔板需注明板号和孔位，重测需注明采用哪一针。配置 Waters DAC 的 Windows 工作站可直接读取支持的 RAW，包括 SIR 离子色谱和 MRM 跃迁色谱。MRM 候选须登记极性、前体及产物离子。也可提供带时间轴、通道、强度及单位的色谱 CSV。[支持的采集与数值格式](references/feature-extraction.md)

- **已知目标**。提供目标和各底物的结构、SMILES 或分子式，以及实际加入的内标。多内标注明主内标，未加也请注明。分子式用于计算候选离子质量，峰归属另需谱图或参照支持。绝对收率需要适用的独立实测 ¹H NMR 校准，回填 Excel 需要原模板。[已知目标清单示例](references/input-manifest.example.json)
- **未知峰追踪**。提供逐针条件及单位，注明底物和所有变化因素。单波长 UV 可逐针找峰；跨针归组另需可比的 PDA 谱形、关联离子或共同的独立参照。结构推断还需反应物和已有结构证据。可一并登记空白、标准品和质控进样。[未知峰清单示例](references/tracking-manifest.example.json)

任务不明确时，助手先询问研究目的。任一所选任务或进样缺少必需资料时，整个批次停在核对阶段。助手根据缺项询问，记录答复并重新预检。用户明确缩小任务或样品范围后，可按新范围重新核对。[输入要求](references/inputs.md)

## 命令行

用 `first_analysis.py` 接收用户原话和原始数据目录，也可传入已有的批次清单。[首次分析与输入格式](references/first-analysis.md)

“分析这批”未说明目的且清单未指定任务时，入口返回可直接转述给用户的问题。用户要求比较理论离子线索时，登记 `candidate_comparison`。候选报告的“最高进样”要求两极性均达到预先登记的最小倍数、空白可核对且比较无限制；暂定面积的实测倍数保留在条件对表。[候选比较和报告](references/first-analysis.md#候选峰比较)

未知峰全扫描须指定名义 m/z 搜索范围或具体通道。只看每个函数的三个代表离子需用户确认，追踪报告首行注明采集范围内未搜索的质量区间。[搜索范围示例](references/first-analysis.md#解析前统一输入)

以下示例从技能目录运行，使用 Python 3.11+。将示例文件名替换为分析工作目录中的路径。预检读取批次清单，清单内的数据路径相对于清单所在目录。

```bash
python -X utf8 scripts/check_inputs.py batch.json
```

**追踪未知峰**需要 NumPy 和 SciPy 来提取数值峰。通过预检后，依次生成逐峰观测、跨针匹配结果和趋势报告。[匹配与条件比较](references/feature-tracking.md)

```bash
python -X utf8 scripts/extract_features.py batch.json --out observations.json
python -X utf8 scripts/track_features.py batch.json observations.json tracking.json
python -X utf8 scripts/check_delivery.py --task feature_tracking tracking.json --write-report tracking.md
```

**评估未知峰结构**时，将清单的 `task` 设为 `structure_hypothesis` 并预检。已有同批追踪结果可直接复用。根据反应物、实际谱图和文献填写 `assessment.json`，脚本据此核查评估记录，保存分离顺序及修订历史。[评估示例与鉴定反馈](references/discovery-review.md)

```bash
python -X utf8 scripts/review_discovery.py tracking.json assessment.json -o review-v1.json
python -X utf8 scripts/check_delivery.py --task structure_hypothesis review-v1.json --tracking tracking.json --write-report review-v1.md
```

**验收已知目标报告**前，先安装随包提供的 Excel/PDF 检查依赖，再执行验收命令。[离线安装说明](references/environment.md)

```bash
python -X utf8 scripts/check_delivery.py deliverables --profile compact --manifest batch.json --language en
```

默认结果工作簿每针一行，谱图 PDF 按清单顺序每针一页。条件比较另加 `--compare-conditions`，核对首页的可比响应和单条件检出结果。中文报告用 `--language zh`，完整四文件格式用 `--profile full`。复现包保存源文件映射、积分决定及校验记录。[交付与验收](references/delivery.md)
