# UPLC-MS 谱图解析

按研究问题和采集数据选择分析流程，适用于孔板和独立进样。可按理论质量复核已知目标，也可追踪多个未知组分的条件响应，或根据反应物、谱图和文献提出结构假说、选管分离并回查鉴定结果。

当前版本为 **v0.4.2**。技能附带数值导出找峰、跨样品匹配、条件配对、结构假说及鉴定反馈记录工具。已知目标的定量和正式报表继续使用项目已有工具。

**读取厂商原始数据需要对应的软件。** Waters 的原始 RAW 目录可通过 MassLynx/DAC 或兼容读取器导出。若分析环境缺少可用读取器，可在配有相应软件的仪器工作站导出带时间轴、通道和强度单位的色谱 CSV，或导出本技能支持的 DAC 扫描数据。使用这些数值导出时无需安装 MassLynx。[运行环境与依赖](references/environment.md)

## 安装到 Codex、Claude Code、OpenCode 或 Cursor

本项目遵循 [Agent Skills 规范](https://agentskills.io/specification)。装有 Node.js 22.20+ 的用户可以在目标项目目录运行以下命令，将 `REPOSITORY_URL` 替换为有读取权限的仓库地址。只用其中一个助手时，在 `--agent` 后保留对应名称。Codex 的名称为 `codex`。

```bash
npx skills add REPOSITORY_URL --skill uplc-ms-analysis --agent claude-code opencode cursor --copy --yes
```

从私有仓库安装需要相应的 Git 读取权限。默认安装到当前项目，添加 `-g` 可安装到用户级目录。[安装命令和支持的 Agent](https://github.com/vercel-labs/skills/blob/main/docs/commands.md#skills-add)

安装后，在助手中输入：

> 用 uplc-ms-analysis 预检我提供的这批数据。请列出缺失资料、受影响的样品以及需要补充的文件。

> 用 uplc-ms-analysis 查同一未知峰在哪些反应条件下响应降低。给出能回到原始峰的条件配对。

> 根据这批反应的底物、试剂、谱图和文献，列出未知峰的结构假说、优先分离的样品，以及能区分候选的实验。

Codex 可通过 `$uplc-ms-analysis` 调用，Claude Code 可用 `/uplc-ms-analysis`。手动安装时，把完整的 `uplc-ms-analysis` 目录放入对应助手的 Skill 目录，保留脚本、参考资料和依赖文件。[Skill 入口](SKILL.md)

## 准备资料

可以直接用自己的话说明目的。只说“帮我解析这批数据”，且材料里没有指定任务或本批目标产物时，助手会先询问你想解决什么问题，收到回复后再开始对应分析。

先按[技能入口](SKILL.md)选择任务。未知峰任务准备采集文件、样品映射、实际采集方法及反应条件；做结构推断时补反应物和已有结构证据。[输入与任务清单](references/inputs.md)

以下为已知目标流程的资料要求。

| 资料 | 提供内容 |
| --- | --- |
| 仪器数据 | RAW 或经过核实的数值导出，带实际采集时间轴、通道和单位 |
| 目标产物与底物 | 每种化合物的结构、分子式或 SMILES。只有分子式时，用于查找候选质量，结构归属仍需证据 |
| 内标 | 实际加入的内标及其身份。多内标时指明主内标，未加时明确记录 |
| 样品对应关系 | 样品与采集文件或进样 ID 的映射。孔板还需板号和物理孔位，重测需明确采用哪针 |

需要正式收率时，提供相容的独立实测校准。需要回填项目 Excel 时，提供原工作簿。缺少本次任务的必需资料时，预检会列出缺项和受影响的样品或结论。用户补齐并通过预检后再开始解析。[输入要求与清单示例](references/inputs.md)

## 命令行工具

下列命令从技能目录运行；将输入和输出路径指向本次分析的独立工作目录。预检、找峰和追踪可以共用一份[批次清单](references/tracking-manifest.example.json)。按实际导出填写通道和提取参数，见[数值找峰](references/feature-extraction.md)。有缺失或读取失败的进样时按[输入要求](references/inputs.md)登记原因及可执行范围。结构评估由助手结合反应物、谱图及检索到的文献整理。[条件比较](references/feature-tracking.md) · [结构评估和反馈](references/discovery-review.md)

```text
python scripts/check_inputs.py batch.json
python scripts/extract_features.py batch.json --out observations.json
python scripts/track_features.py batch.json observations.json tracking.json
python scripts/check_delivery.py --task feature_tracking tracking.json --write-report tracking.md
python scripts/review_discovery.py tracking.json assessment.json -o review-v1.json
python scripts/check_delivery.py --task structure_hypothesis review-v1.json --tracking tracking.json --write-report review-v1.md
```

从仓库根目录运行。输入预检和复跑对照使用 Python 3.11+ 标准库。

```bash
python -X utf8 scripts/check_inputs.py "batch.json"
python -X utf8 scripts/compare_runs.py "reference-run" "comparison-run"
```

`batch.json` 可按 [清单示例](references/input-manifest.example.json) 填写。复跑对照读取两个目录的产物哈希清单，区分实际核验的文件与回执中的哈希记录。[分析规则与复跑对照说明](references/method-contract.md)

Excel/PDF 检查使用仓库 `wheelhouse/` 中的固定版本依赖，可离线安装。以下为 Windows PowerShell 示例。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 scripts/check_delivery.py "deliverables"
```

[运行环境与依赖](references/environment.md)

## 已知目标交付文件

| 文件 | 内容 |
| --- | --- |
| `01_Template_Results.xlsx` | 在项目模板副本中填写本次 UPLC-MS 结果，保留历史记录及原有对象 |
| `02_Sample_Evidence.pdf` | 逐样谱图、峰归属依据、实际积分边界、基线与复核状态 |
| `03_Plate_Summary.pdf` | 板级结果、方法、数据覆盖、定量限制与待核查项 |
| `04_Client_Summary.xlsx` | 每条进样的结构、核心数值、状态、证据页码和字段字典 |

四份文件使用同一套完整精度的结果。检查脚本核验文件结构、数字格式和证据页码。正式发布还需检查原生 Excel 对象保真、PDF 谱图可读性，以及实际需要的跨机复现范围。[完整交付规范](references/delivery.md)
