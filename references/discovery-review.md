# 未知峰的结构假说、分离与鉴定

以[追踪结果](feature-tracking.md)为入口，单个样品也可评估。每个特征组对应一个检测通道。选择分离对象前，核对 UV、正负离子、加合物、同位素及源内碎片之间的关系，避免将同一组分重复计数。

## 建立可检验的假说

1. **定位观测。** 回查峰前、峰顶、峰后扫描及边界，核对邻峰、检测器延迟、极性、同位素、加合物和同批空白、试剂、底物对照。注明文件、函数、扫描、RT 及图页。混合谱单列干扰。单四极杆的共洗脱离子仅作关联信号，碎片解释须有前体选择或归属依据。
2. **列出候选。** 按底物、试剂、添加剂和反应条件推导可并入的片段、净元素变化、竞争转化及背景来源，考虑区域和连接异构体。逐一核对价态、分子式、中性质量、电荷、离子形式及预期 m/z，按实测分辨率匹配。仅有相同名义质量的候选并列。证据不足时可保留结构类别或空候选。
3. **检索文献。** 对优先候选先查底物类别、试剂与转化，再查骨架、异构体和表征（含支持信息）。记录数据库、检索词、日期、文献 DOI 或其他定位信息、页码、图号及适用条件。分别列出已报道先例和该样品的实测证据。暂无法检索时记录缺口。
4. **指出判别实验。** 写出各候选能解释的观测、反证和仍未区分的结构，并选一项能区分最接近候选的实验。低分辨质量匹配、条件相关性和文献先例均支持提出假说。提高鉴定置信度须有判别性实测证据，如适用的 HRMS 同位素与分子式分析、前体明确的 MS/MS 比对。[小分子高分辨质谱鉴定置信度分级](https://doi.org/10.1021/es5002105)

## 选择分离样品

先判断特征的研究价值，再从同一特征的真实进样中选样。比较响应、剩余样品量、邻峰与共洗脱、背景、重复性及对条件选择的影响。在 `sample_reason` 记录指标及来源。估计可回收质量需定量依据。若空白、复进样或 HRMS 更能区分解释，可先补测。

将实际判断写入 `assessment.json`。脚本用追踪结果核对编号、排序并保存版本。以下虚构示例展示字段与填写方式，`group_id` 和 `selected_observation_id` 需替换为本批编号。

```json
{
  "reason": "首次评估",
  "features": [{
    "group_id": "G1", "selected_observation_id": "o2",
    "sample_reason": "I2 的峰与邻峰分开，剩余样品量和空白待核实。",
    "decision_value": "high", "material": "unknown", "separation": "resolved", "background": "unknown",
    "reaction_source": "反应记录 R1，苄醇底物",
    "spectrum_source": "I2，扫描 25–28",
    "literature_review": "待检索苄醇在该反应条件下氧化的先例。",
    "novelty_assessment": "unassessed", "expected_novelty": "unassessed",
    "next_action": "核对试剂空白和剩余样品量。",
    "candidates": [{
      "candidate_id": "C1", "structure_or_class": "苯甲醛",
      "reaction_basis": "苄醇氧化为醛净失去 H₂。另需核查背景来源。",
      "evidence": [{"kind":"ms1", "direction":"ambiguous", "source":"I2，扫描 26",
                    "finding":"名义 m/z 107 与 [M+H]+ 相容，也有其他候选。"}],
      "next_test": "用苯甲醛对照品同方法比对并加标，核对 RT 和共洗脱谱。"
    }]
  }],
  "feedback": []
}
```

```powershell
python -X utf8 scripts/review_discovery.py tracking.json assessment.json -o review-v1.json
python -X utf8 scripts/check_delivery.py --task structure_hypothesis review-v1.json --tracking tracking.json --write-report review-v1.md
```

| 字段 | 取值及用途 |
| --- | --- |
| `decision_value`、`material` | 决策价值取 `high/medium/low`，样品量取 `available/insufficient/unknown`。 |
| `separation`、`background` | 分离度取 `resolved/overlap/unknown`，背景取 `checked/suspect/unknown`。无合适进样时，`selected_observation_id` 填 `null`。 |
| `candidates` | 按当前证据强弱排列。证据方向取 `supports/contradicts/ambiguous`。没有可检验的候选时填空列表。 |
| `novelty_assessment`（可选） | 文献检索状态取 `unassessed/precedent_found/no_close_precedent_in_search`。 |
| `expected_novelty`（可选） | 预期新颖性取 `high/medium/low/unassessed`。已评级时须在 `novelty_reason` 说明检索来源、最接近的转化及与候选的差别。仅检索无结果不足以评高。 |

若归组待修订，先重新归组。所选观测已有鉴定时记录其状态。样品量不足或决策价值低时暂缓。没有可行候选，或选样、信号质量、分离度、背景、库存待核实时，先补证据。其余特征优先分离。同一行动类别先按预期新颖性、再按决策价值排序，两者相同视为并列。新颖性与结构置信度分别评估。输出列出本轮未评估的组。

## 鉴定反馈与重新评估

保留上一版，在新版评估中填写本轮完整特征决策和新增 `feedback`。每条反馈含唯一 `event_id`、原始 `observation_id`、`candidate_id`、`outcome`、`method`、可定位的 `source` 和实测 `finding`。记录分离管或馏分、回注与原峰的对应、表征数据及排除其他候选的依据。

- 支持、推翻或证据不足分别用 `supported`、`rejected`、`inconclusive`。标为 `identified` 须有能区分候选的实测证据。可记录分离物 NMR（`isolated_nmr`）、对照品（`authentic_standard`）或单晶衍射（`single_crystal_xrd`）。晶体须注明来源、回注归属、结构解析和立体化学等限制。其他正交证据用 `other_orthogonal`，并填 `alternatives_excluded` 和 `limitations`。
- 鉴定绑定具体观测的来源哈希、采集通道和峰位，新进样用新编号。邻峰未分开时先核对馏分或调整分离方法。竞争结构保留为假说。新证据推翻旧鉴定时修订原候选状态。候选结构变更须另用 `candidate_id`。该观测的鉴定只适用于对应样品。
- 若需重新归组，在反馈中加 `"assignments":{"o2":"G_split"}`。脚本列出应暂停引用条件比较的原组和目标组。带上原因和映射，按[鉴定后重算](feature-tracking.md#鉴定后重算)生成新版追踪结果并复核趋势，再用新组号和上版评估生成新版评估。

```powershell
python -X utf8 scripts/review_discovery.py tracking-v2.json assessment-v2.json --previous review-v1.json -o review-v2.json
```

盲回放时隔离最终结构与含答案记录。每轮先冻结候选、分离顺序和判别实验，再释放新证据。输出保留各轮评估与摘要，复核时使用对应版本的追踪数据。
