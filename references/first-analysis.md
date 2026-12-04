# 首次分析

在已安装 NumPy、SciPy 的 Python 3.11+ 环境运行。条件工作簿还需 openpyxl。直接读取 Waters RAW 需 32 位 Windows PowerShell 和可用的 Waters DAC。只提供用户授权的采集、条件和参照资料，输出到新目录。

```powershell
python -X utf8 scripts/first_analysis.py "<输入目录>" --prompt-file "<用户原话.txt>" --out "<新的运行目录>"
```

输入也可为批次 JSON、单针 Waters RAW 目录、数值 CSV 或 DAC 导出。助手可直接传入用户原话 `--prompt`，对任务明确但程序未识别的表述，用 `--task` 登记同一个任务。原话和清单都未明确目的时，先向用户询问。自动入口的识别范围和方法参数随技能代码版本发布。

## 解析前统一输入

[空白模板](batch-template.json)列出逐针字段，一针一行。独立进样使用 `individual`，孔板使用 `plate`。孔位和板号成对登记。反应物、目标和内标按 `reaction_id` 关联，具体写法见[已知目标示例](input-manifest.example.json)和[未知峰示例](tracking-manifest.example.json)。填模板是助手的工作，用户可直接交付已有资料。

- 已有 JSON、支持的逐针 Excel/UTF-8 CSV 或板图，按进样标识和采集文件对应。同一名称可对应不同样品时，需补明确映射。
- 用户原话中的明确声明可以直接填入，例如“本批所有进样的采集方法为 LC1。进样 I01 的添加剂为 DBU。”每句声明一个字段。方法可明确适用于全批，反应条件须注明进样或已关联的反应。
- 对自由叙述、聊天记录或陌生表格，助手从本次指定资料中摘录事实，记录文件与原文位置，用 `--evidence evidence.json` 随原话一起交给程序。仅录入能够定位到该针或反应的陈述。结构猜测、含糊的“第一管”和未给单位的温度保留原文，待澄清后再填。以下示例摘自假设的记录。

```json
[
  {"injection_id":"I01","source":"实验记录第 2 段","quote":"I01 来自反应 R01，反应温度 80 °C。","values":{"reaction_id":"R01","conditions":{"temperature_C":80}}},
  {"reaction_id":"R01","source":"实验记录第 3 段","quote":"R01 未加内标。","values":{"internal_standard":{"status":"none"}}}
]
```

要先核对再解析，在技能目录运行下面两条命令。第一条只整理输入并检查登记情况，第二条从已核对的清单读取采集数据。直接运行常规入口也会经过同一整理步骤。没有额外摘录时省去 `--evidence`。

```powershell
python -X utf8 scripts/first_analysis.py "<输入目录或批次JSON>" --prompt-file "<用户原话.txt>" --evidence "<evidence.json>" --prepare-only --out "<新的核对目录>"
python -X utf8 scripts/first_analysis.py "<核对目录>/batch.json" --prompt-file "<用户原话.txt>" --out "<新的解析目录>"
```

`input_review.json` 的 `fields` 保存规范字段，`facts` 保留补录来源，`sample_sources` 记录逐针文件、原表位置和临时编号来源。只有采集文件时暂用文件名作为样品编号。按 `preflight`、`conflicts` 和 `clarification` 向用户询问具体缺项。若输入布局本身有歧义，记录会直接指出相关文件。状态为 `needs_information` 时，常规入口和 `--prepare-only` 都只保存输入核对记录，可生成清单时同时保存清单；退出码为 2。

收到补充后，将原始请求和已确认答复一起作为需求，注明答复对应的进样、反应或全批范围。仅缺少字段时可从已有清单补录。若有冲突，保留原始资料及用户更正记录，在工作副本中明确采用值和依据，再从新目录运行。任一所选任务仍缺必需资料时继续询问。两次 `method_input_sha256` 相同表示已登记的方法、任务和规范字段相同；采集内容在正式读谱时另算哈希。

**输入识别。** 支持平铺采集和条件表，以及分开放置采集、板图和历史结果的归档布局。样品按采集标识匹配，标准品以资料中的明确声明为据，保留源表位置。不会将历史推荐和已算面积混作本次原始观测。各次使用的补充资料影响目标身份或计算定义时，须作为分析输入登记。陌生板图、多个有效清单、相互冲突的身份声明需要澄清。原始包装路径与用于横向比较的样品、条件分开保存。

**未知峰搜索范围。** 对 RAW 或完整扫描导出，先指定采集函数和搜索范围。例如第 1 个函数为正离子低分辨轮廓扫描时，`"functions":[{"function":1,"detector":"MS","polarity":"+","discover_nominal":[100,350]}]` 搜索含两端的名义 m/z 100 至 350。也可用 `masses` 列出离子、用 `wavelengths_nm` 指定 PDA 通道，或直接提供已导出的指定色谱。未给范围时，入口暂停并询问。用户明确同意只筛代表离子后，才在清单写入 `"representative_ions_confirmed":true`。每针每个已核实的低分辨轮廓函数最多选三个代表离子。`tracking_report.md` 首行列出各针采集边界内跳过的名义 m/z 区间。参照峰与内标均可定位时，共同 UV 波长仍按二者较弱的相对突出度选择。

已知目标可用样品的 `role: standard`、`reference_compound` 对应反应清单中的产物及内标。若来源资料明确给出参考关系，还可用 `reference_for` 或如下 `reference_targets` 记录。窗取自来源资料，每个参考窗内需有唯一可用峰。样品有多个目标时分别登记。没有实测依据时不补猜峰位。

```json
{"reference_targets":[{"target_id":"P","method_id":"LC1","product":{"reference_injection_id":"P-STD"},"internal_standard":{"reference_injection_id":"IS-STD"}}]}
```

**结果和验收。** `scientific.json` 保存完整精度的逐针结果、判定、条件和选样。`run_receipt.json` 保存原话、任务、语言、来源映射、预检、运行环境、程序和交付文件哈希。按任务生成候选比较 Excel 与摘要、追踪报告或 `target_screen.md` 筛查与选样报告。正式定量 Excel、证据 PDF、模板回填和完整四文件格式按[交付规则](delivery.md)制作、验收。提取和报告在本次专用的临时目录中完成；发布成功或生成失败后均清理本次暂存文件。

保留完整运行目录及清单引用的采集数据。需要复算时，运行 `python -X utf8 scripts/first_analysis.py "<首次解析目录>" --rerun --out "<新的复算目录>"`，使用已确认的任务和方法重新读谱，并核对科学结果。

核磁选样优先考虑同一目标的单因素配对和响应范围，再覆盖实验条件。缺少目标专属响应时，能给出的名额仅用于条件覆盖和核磁鉴别。结构假说、文献新颖性和绝对产率须另有对应证据。

## 候选峰比较

候选比较是独立任务。可用 `--task candidate_comparison` 或清单的同名 `task` 指定，也可按研究目的识别。需同时定量时，再传 `--task known_target`；两项共用一次读谱，各自预检。反应可登记 `product.mz_positive`、`product.mz_negative` 中的一项或两项，也支持按反应、目标、极性登记离子。自动选通道时，批次中有标准品也会提取目标离子。显式通道计划限定实际提取范围。逐孔工作簿支持按 RAW 相对路径关联底物、添加剂和理论 m/z；其他布局可使用批次 JSON。

协议 `dual-polarity-candidates-v3` 在目标正负通道上寻找唯一配对，峰顶差不超过 0.010 min，彼此落入对方积分窗。单极性信号保留该侧线索。同底物、同方法、同目标的跨针容差为 0.030 min。登记离子的找峰按噪声判定，实际突出度阈值随通道覆盖记录保存。比较前可在清单的 `candidate_comparison.min_leader_fold` 登记大于 1 的最小倍数。没有登记、比较有限制、空白共洗脱或任一极性未达标时，主表的最高进样留空，条件对表保留实测倍数。加合物、源内碎片和同质量异构体的身份须靠独立证据确认。

候选结果保存在 `scientific.json` 的 `candidate_comparison` 中。首次入口自动从中生成 `candidate_results.xlsx` 和 `candidate_summary.md`。常规逐针谱图仍按原交付流程制作。单独复核候选主表和文字可运行 `python scripts/check_delivery.py "<运行目录>" --scientific "<运行目录>/scientific.json"`。

评价候选关联是否准确，需要独立参照与盲评窗口。可用 `evaluate_candidate_labels.py` 分别统计配对、单极线索及空白通道峰的结果。[独立标注与评分格式](candidate-validation.md)
