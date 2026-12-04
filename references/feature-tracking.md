# 未知峰的跨样品追踪与条件比较

从[逐峰观测](feature-extraction.md)出发，按方法、检测器和通道归组。用代表样品、近邻峰和空白核对保留时间（RT）漂移及质量误差，再固定输入、方法、样品集合和阈值。命令仅需 Python 标准库，输出须为新文件。

```powershell
python -X utf8 scripts/track_features.py batch.json observations.json tracking.json --rt-tolerance 0.03 --mz-tolerance 0.3 --uv-similarity 0.98
```

示例阈值依次为 RT 容差（min）、m/z 容差（Da）和 UV 谱形余弦相似度。高分辨数据按实测质量误差设置。有共同参照时，可在各针加入 `"rt_alignment":{"offset_min":0.012,"source":"标准品峰及扫描索引"}`。偏移量等于该针锚点 RT 减参考锚点 RT。程序保留原始 RT，用扣除偏移的 RT 比较。UV–MS 检测器间延迟在提取阶段单独校正。

## 样品与条件清单

- 用唯一的 `injection_id` 关联观测，填写 `sample_id`、实测方法 `method_id`。根据样品记录核实从目录或明细表整理的进样角色。手工清单中省略 `role` 按原约定表示 `reaction`。参照可用 `blank`、`reagent_blank`、`substrate_blank`、`standard` 或 `qc`。组内有空白信号时记录 `observed_in_blank`。缺空白时，反应来源待核实。
- 在 `conditions` 记录所有比较因素，统一名称、单位和底物编号，如 `{"substrate_id":"S01","base":"DIPEA","temperature_C":25,"time_h":2}`。反应默认值可填在 `reactions[reaction_id].conditions`，样品值优先。也可用 `substrates` 登记底物集合。程序同时核对反应或样品顶层的 `reagents`、`additives`、`catalysts` 和 `solvent`。
- 条件未知时留空。配对要求两份不同反应样品的已登记因素都齐全，仅一项取值不同，并有明确的底物对应或共同的反应编号。未登记的变量须在解释差异前核实。
- 核实取样、前处理、进样、稀释及仪器响应可比后，在各针填同一 `comparison_set` 并保存依据。可另填数值型 `injection_volume_ul` 和 `dilution_factor`。两针的上述三项中任一不一致即跳过比较。均未填 `comparison_set` 时，比较标为暂定（`provisional`）。

## 归组与检出

同组内每对观测均须在同方法、同检测器、同通道及 RT 容差内匹配，每针至多一个观测。匹配依据如下。

| 观测 | 归组证据 |
| --- | --- |
| MS | 已知且相同的极性，实测 m/z 在容差内。有可比的伴随 UV 谱时同时核对谱形。 |
| UV | 实测波长一致（容差 0.05 nm），另有同波长网格的 PDA 谱形、匹配的伴随离子或同一独立参照支持。人工确认参照时填写 `reference_id` 并保存来源。 |
| 跨底物 | 除上述要求，还须有同一独立参照，或同时有离子与 UV 谱形支持。仅有固定波长 UV、相近 RT 或同名义质量时分开追踪。类似转化可在结构假说中关联。 |

若多个近邻峰竞争，或 A 与 B、B 与 C 匹配而 A 与 C 不匹配，程序保留 `match_edges`，将相关观测标为 `ambiguous`，响应留空。不同通道分别编号。`associations` 保留 UV–MS 对应及竞争峰。复核底物、加合物、源内碎片及其他共洗脱信号后再统计化合物数。共洗脱 UV 面积保留在原观测上。

`matrix` 按特征组和进样记录状态、响应和来源。实际覆盖且无匹配峰记为 `no_matched_peak`。覆盖未知、超出 RT 范围、方法不同及读取失败分别记录。痕量、共洗脱等观测保留原状态，缺失或不合格的数值留空。用 `observations`、`inputs`、`coverage`、`failures`、`channel_failures` 和扫描号回查原因。

若同一进样的同一通道既有有效峰，又有未采样或点数不足的分段，追踪程序会报 `peak overlaps a failed acquisition` 并停止。保留原提取结果。可用覆盖完整的通道另建提取清单，记录排除的通道和区间。

## 面积与条件差异

同一轨迹可比较原面积。两针已知强度单位不同时跳过，单位缺失时标记 `intensity_unit_unverified`。未分开区域（`unresolved_region_area`）保留边界和原面积，单组分响应及涉及该区域的内标比值留空。

使用内标时，在各针的 `normalizers` 中，按分析通道填写实测内标峰编号、内标编号和取样加标方案编号。

```json
{"F1:MS:161:+":{"observation_id":"IS_PEAK_ID","standard_id":"IS1","addition_id":"P1"}}
```

分析峰与内标须来自同一针，强度单位一致。UV 须同通道且实测波长相符（容差 0.05 nm）。MS 须同极性。跨函数须有经验证的响应比方法，在两针填写相同的 `cross_function_validation_id`。采集函数未知时比较标记 `standard_acquisition_function_unverified`。跨针比较还须核对内标身份、方案、通道及基质响应可比性。内标无效时比值留空。

`comparisons` 记录两端的条件值、观测编号、响应定义与响应值、差值（右减左）、比值（右除左）和限制。区域面积暂定、空白共现或制备可比性未核实时标记 `provisional`。响应仅用于同组比较。缺少重复或独立校准时，用于选择复验条件。

## 鉴定后重算

输出保留峰编号、边界、面积、匹配关系和条件比较。改变样品集合、阈值或积分边界可能改变自动组号。分离鉴定或标准品回注支持拆分、合并时，在 `reason` 记录鉴定与原峰的对应依据，在 `assignments` 登记全部受影响的观测（含竞争峰）与复核后的组号。同组须同方法、同检测器、同通道、同极性且每针最多一峰。同一化合物的不同通道在鉴定记录中关联。

```json
{
  "reason": "分离鉴定及回注记录，填写样品、扫描和对应依据",
  "assignments": {"OBS_ID_A":"U017", "OBS_ID_B":"U017", "OBS_ID_C":"U024"}
}
```

沿用上一版输入及提取、匹配参数，另存新版。下例沿用首条命令的阈值。

```powershell
python -X utf8 scripts/track_features.py batch.json observations.json tracking-v2.json --rt-tolerance 0.03 --mz-tolerance 0.3 --uv-similarity 0.98 --overrides reviewed_groups.json
```

复核新版 `matrix` 与 `comparisons`，保留旧版，再更新[结构假说与分离顺序](discovery-review.md)。
