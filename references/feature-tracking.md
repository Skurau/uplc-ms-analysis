# 未知组分的跨样品追踪和条件比较

从原始谱图或数值导出生成 [逐峰观测](feature-extraction.md)。先选代表样品，在实测漂移、近邻峰、空白与采集分辨率上复核匹配参数。在每次运行中固定方法、样品集合、参数和输入。以下 CLI 只依赖 Python 标准库，输出路径须是新文件。

```powershell
python -X utf8 scripts/track_features.py batch.json observations.json tracking.json --rt-tolerance 0.03 --mz-tolerance 0.3 --uv-similarity 0.98
```

阈值依次为分钟、Da、UV 谱形余弦相似度。示例值仅作起点，高分辨数据应按实测质量误差选参数。若有各针的共同参照，可在对应样品添加 `"rt_alignment":{"offset_min":0.012,"source":"标准品峰及扫描索引"}`。offset 为该针锚点 RT 减去参考锚点 RT。程序保留原 RT，用减去偏移的时间进行跨针比较。各检测器之间的时间差需另在提取时校正。

## 样品与条件

清单中的 `samples` 按唯一 `injection_id` 关联观测。为每针填写 `sample_id` 和实际色谱/采集方法 `method_id`。反应样品使用 `role: reaction`（缺省），其余角色如 `blank`、`reagent_blank`、`substrate_blank`、`standard`、`qc` 用作参照。组内出现空白信号会记录 `observed_in_blank`。缺失空白时，对反应来源的判断需补对照。

将需要比较的完整因素置于样品 `conditions`，也可以登记在 `reactions[reaction_id].conditions` 作为默认值。采用一致的变量名、单位和类别编码，例如 `{"substrate_id":"substrate_1","base":"DIPEA","temperature_C":25,"time_h":2}`。所有底物采用一致编号；还可用反应条目中已登记的 `substrates` 描述识别底物集合。条件未知留空，程序只输出各个已记录因素齐全且恰有一项不同的样品对。存在其他未登记的变量时，须在解释条件差异前补全记录。

如已查实取样、前处理、进样、稀释及仪器响应可比，在各针填写共同 `comparison_set`，保留判定依据。可填 `injection_volume_ul`、`dilution_factor`（用数字）；这些字段或 `comparison_set` 在两针间不一致时跳过比较。未给可比组时，数值差异标为 `provisional`。每个条件差异包括左右两针的原值、差值、右/左比值、响应定义、两个观测编号和限制。在没有重复或独立校准的情况下，将其用于挑选复验条件。

## 匹配和响应

跨反应条目比较时，程序也会核对登记在反应或样品顶层的 `reagents`、`additives`、`catalysts` 和 `solvent`。同一因素采用统一字段和表述。单变量条件对需有明确的底物对应或共同的已知反应编号。只有通道失败时，状态 `channel_processing_failed` 可在 `channel_failures` 中找到对应原因，其余通道仍可使用。

MS 内标响应比按采集函数核对。不同函数确有经验证的响应比方法时，各针在 `normalizers` 条目中填写相同的 `cross_function_validation_id`，指向该方法的验证记录。函数信息缺失时，相关比值比较标记 `standard_acquisition_function_unverified`。UV 内标与分析峰还须使用相同实测波长（容差 0.05 nm）。

- 在同一方法、检测器、通道中比较时间接近的峰。MS 需要极性和实测 m/z 一致。UV 需要同波长，并有同网格 PDA 谱形、一致的伴随离子或已有的同一独立参照证据。可在经人工确认的观测中保留同一 `reference_id` 和相应来源。某个反应体系的常见底物、加合离子、源内碎片可各自形成轨迹，汇总为化合物或计算组分总数前应复核其关系。
- 跨底物匹配要求同一独立参照，或同时具备离子与 UV 谱形支持。只有固定波长 UV、相近 RT 或相同名义质量时，保留各自的轨迹。相似反应类型可在结构假说中关联。各检测通道保留独立编号，峰的 UV–MS 对应见 `associations`。时序相符支持进一步核对，遇到多个可能对应时保留所有关联。
- 一个组的每一对成员均须满足匹配条件，每针至多一个观测。多个邻峰竞争同一观测，或仅有 A→B、B→C 的链式相似时，保留 `match_edges` 及各观测，成员以 `ambiguous` 暂存，响应留空。禁止依据多义的离子面积拆分共洗脱的 UV 区域。
- `matrix` 含组分 × 进样的检出状态、数值和来源。覆盖范围内未匹配到峰为 `no_matched_peak`，覆盖未知、超出所登记 RT、方法不同、读取失败各有独立状态。痕量、共洗脱等观测保留其来源状态。缺失或面积不合格的数值留空。提取的暂定区域面积、空白共现和制备可比性未经核验都会在条件比较中标为 `provisional`。单次观测和候选匹配均可回查 `observations`、`inputs`、`coverage`、`failures` 和实测扫描编号。
- 无内标时可比较同一轨迹的原面积。经复核的实际内标可按样品为某个分析通道配置 `normalizers`，例如 `{"F1:MS:161:+":{"observation_id":"实际内标峰编号","standard_id":"IS1","addition_id":"同一加入量和取样方案编号"}}`。程序从该针内标观测取面积，核对两针内标身份、方案和通道。UV 须同波长同通道，MS 须极性相同，另由分析者核实响应和基质可比性。无有效内标响应时该比值留空。表内各组响应仅用于同组比较。

## 鉴定后重算

已知强度单位不同的两针不比较原面积。单位未登记时，数值差异标为暂定（`intensity_unit_unverified`）。内标与待测峰在同一针内须使用相同的强度单位。标为 `unresolved_region_area` 的区域可回看其积分边界和原面积，单组分及涉及该区域的内标响应留空。

输出保留原谱峰编号、检测器、边界、面积、匹配边、归组与比较。自动组编号基于固定输入中的成员观测；改变进样集合、参数或峰边界可能改变组编号。采用分离鉴定或标准回注结果修正时，登记更新文件，其中 `assignments` 的键为已有的具体观测，值为复核后的组号。拆分、合并时列出所有受影响的归属，包括竞争峰。组内方法/通道须一致且每针最多一个观测。对同一化合物的不同通道，在后续假说/鉴定记录中关联各轨迹。

```json
{
  "reason": "填写实际鉴定记录、样品对应和重看谱图的依据",
  "assignments": {
    "OBS_ID_A": "U017",
    "OBS_ID_B": "U017",
    "OBS_ID_C": "U024"
  }
}
```

```powershell
python -X utf8 scripts/track_features.py batch.json observations.json tracking_v2.json --overrides reviewed_groups.json
```

用上一版的输入、提取和匹配参数重跑，保留两个版本。从新 `matrix` 与 `comparisons` 更新条件判断，再交给[结构假说、分离与鉴定反馈](discovery-review.md)更新候选排名。
