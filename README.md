# UPLC-MS 谱图解析

用于孔板筛选和独立进样的 UPLC-MS / LC-MS 数据分析。根据要回答的问题选择流程。

| 研究问题 | 分析结果 |
| --- | --- |
| 已知产物是否检出？哪些条件下响应更高？ | 逐针判定、目标峰和内标的积分、结果 Excel 和复核谱图 PDF。有适用的独立实测校准时可报告绝对收率。 |
| 哪些未知峰随条件或底物变化？ | 逐峰观测、跨样品检出与响应矩阵、仅一个已登记因素不同的条件配对。每项差异都可回查原峰。 |
| 未知峰可能是什么？优先分离哪份样品？ | 结合反应物、谱图和文献列出结构假说、区分候选的实验及分离顺序。鉴定后可更新归属、排序和条件比较。 |

本技能提供输入预检、数值导出找峰、未知峰追踪与评审脚本，以及报告验收工具。读取厂商原始数据需有兼容读取器。已知目标的定量计算和 Excel/PDF 制作需使用经验证的分析与报表工具。[环境与依赖](references/environment.md)

## 安装与调用

本项目采用 [Agent Skills 规范](https://agentskills.io/specification)。安装了 Node.js 22.20 或更高版本后，在要使用技能的项目目录运行以下命令。

```bash
npx skills add Skurau/uplc-ms-analysis --skill uplc-ms-analysis --agent codex --copy --yes
```

使用 Claude Code、OpenCode 或 Cursor 时，将 `codex` 换成 `claude-code`、`opencode` 或 `cursor`。添加 `-g` 可安装到用户目录。手动安装可将完整的 `uplc-ms-analysis` 文件夹放入对应助手的技能目录。[安装命令](https://github.com/vercel-labs/skills/blob/main/docs/commands.md#skills-add)

在 Codex 中可直接描述目的和数据位置。

> 用 $uplc-ms-analysis 分析这个目录中的进样。比较更换碱前后哪些未知峰的响应下降，列出对应的样品和峰。交付文件请用中文。

Claude Code 可用 `/uplc-ms-analysis` 调用。Excel、PDF 和 Markdown 报告默认使用英文。需要简体中文时，在请求中说明即可。[交付语言](references/delivery.md#交付语言)

## 准备数据

每批提供采集文件或数值导出、样品与进样的对应表、实际采集方法。孔板需注明板号和孔位，重测需注明采用哪一针。只有厂商 RAW 时，可在仪器工作站导出带时间轴、通道、强度及单位的色谱 CSV；从整个质量范围寻找未知离子需提供支持的全扫描导出。[支持的数值格式](references/feature-extraction.md)

- **已知目标**。提供目标和各底物的结构、SMILES 或分子式，以及实际加入的内标。多内标注明主内标，未加也请注明。分子式用于计算候选离子质量，峰归属另需谱图或参照支持。绝对收率需要适用的独立实测 ¹H NMR 校准，回填 Excel 需要原模板。[已知目标清单示例](references/input-manifest.example.json)
- **未知峰追踪**。提供逐针条件及单位，注明底物和所有变化因素。单波长 UV 可逐针找峰；跨针归组另需可比的 PDA 谱形、关联离子或共同的独立参照。结构推断还需反应物和已有结构证据。可一并登记空白、标准品和质控进样。[未知峰清单示例](references/tracking-manifest.example.json)

任务不明确且未提供本批目标时，助手会先询问研究目的。已知目标任务缺少必需资料时，先补齐再解析。未知峰任务可先处理通过预检的进样，并列明其余进样及受限结论。[输入要求](references/inputs.md)

## 命令行

从原始数据独立开始时，用 `first_analysis.py` 接收原始提示词和目录，随后可用 `compare_runs.py --scientific` 逐字段对照两个结果。这一入口也可读取现有批次清单。[首次分析、输入布局和异机核对](references/first-analysis.md)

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

默认结果工作簿每针一行，谱图 PDF 按清单顺序每针一页。条件比较另加 `--compare-conditions`，核对首页的可比响应和单条件检出结果。中文报告用 `--language zh`，完整四文件格式用 `--profile full`。复现包保存源文件映射、积分决定及校验记录，可用 `scripts/compare_runs.py` 对照两次运行。[交付与验收](references/delivery.md) · [复跑对照](references/method-contract.md)
