# UPLC-MS 谱图解析

一套面向已知目标产物的 Codex Skill，适用于 UPLC-MS / LC-MS 孔板和独立样品。它帮助你在分析前发现缺失资料，在复核时追踪峰归属与积分依据，并检查不同电脑的复跑记录和最终交付文件。

当前版本为 **v0.2.0**。仓库附带输入预检、复跑对照和 Excel/PDF 结构检查脚本。原始数据读取、峰积分和正式报表制作使用项目已有且经过验证的工具。厂商 RAW 需要相应的读取器和授权。只有谱图截图时，可以复核图上可见证据，正式面积、响应比和收率需有可追溯的数据支持。

## 在 Codex 使用

把整个仓库目录放到用户的 `~/.codex/skills/` 下，目录名使用 `uplc-ms-analysis`，并保留 `SKILL.md`、`references/`、`scripts/` 和依赖文件。在新的 Codex 对话中输入：

> 用 $uplc-ms-analysis 预检我提供的这批数据。请列出缺失资料、受影响的样品，以及现有资料能支持的分析和交付。

[Skill 入口](SKILL.md)

## 准备资料

| 资料 | 提供内容 |
| --- | --- |
| 仪器数据 | RAW 或经过核实的数值导出，带实际采集时间轴、通道和单位 |
| 目标产物与底物 | 每种化合物的结构、分子式或 SMILES。只有分子式时，用于查找候选质量，结构归属仍需证据 |
| 内标 | 实际加入的内标及其身份。多内标时指明主内标，未加时明确记录 |
| 样品对应关系 | 样品与采集文件或进样 ID 的映射。孔板还需板号和物理孔位，重测需明确采用哪针 |

需要正式收率时，提供相容的独立实测校准。需要回填项目 Excel 时，提供原工作簿。资料不足时，预检会说明缺什么、影响哪些样品和哪些结论。[输入要求与清单示例](references/inputs.md)

## 命令行工具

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

## 交付文件

| 文件 | 内容 |
| --- | --- |
| `01_Template_Results.xlsx` | 在项目模板副本中填写本次 UPLC-MS 结果，保留历史记录及原有对象 |
| `02_Sample_Evidence.pdf` | 逐样谱图、峰归属依据、实际积分边界、基线与复核状态 |
| `03_Plate_Summary.pdf` | 板级结果、方法、数据覆盖、定量限制与待核查项 |
| `04_Client_Summary.xlsx` | 每条进样的结构、核心数值、状态、证据页码和字段字典 |

四份文件使用同一套完整精度的结果。检查脚本核验文件结构、数字格式和证据页码。正式发布还需检查原生 Excel 对象保真、PDF 谱图可读性，以及实际需要的跨机复现范围。[完整交付规范](references/delivery.md)
