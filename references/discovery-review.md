# 从未知峰到分离和鉴定

本任务以 `track_features.py` 的追踪结果为入口。单个样品也可建立特征并评审结构。每组代表特定通道的色谱特征；同物的 UV、正负离子、加合物、同位素和源内碎片可保留为关联证据。选择分离对象时核对此类关系，避免将多个信号分别列为多个产物。

## 产生可检验的结构假说

1. 选定观测与峰边界，回查峰前、峰顶、峰后扫描、同批空白/试剂/底物对照、相邻峰、同位素和加合关系、质谱极性与检测器时间差。注明来源文件、函数/扫描、时间与图片或数据页。混合谱单列干扰。单四极杆的共洗脱离子保留为相关信号，只有经过前体选择或有归属证据的碎片才能按相应证据解释。
2. 从具体底物、试剂、添加剂和条件出发，列出可能并入的片段、净元素变化、竞争反应、区域/连接异构体和背景解释。对具体结构核对价态、分子式、中性质量、电荷、各极性的离子形式与预期 m/z。按实测分辨率匹配，名义质量相同的候选保持并列。约束不足时停在结构类别，或保留空候选和有判别力的补测建议。
3. 助手对靠前候选检索实际文献，先查底物类别 + 试剂 + 转化，再查具体骨架、异构体和表征（包括 SI）。记录检索库、检索词、日期、原文 DOI/页/图及可迁移条件。将“已报道化学先例”和“本管样品的谱图支持”分别写入证据。资料范围受限时记录待查，不编造文献。新颖性用 `novelty_assessment` 单独表达。
4. 对每个候选写出能解释的事实、反证或尚未区分之处，并给出区分排名最接近候选的一项实验。只有可判别的实测证据才提高鉴定层级；任意数量的低分辨质量相符、条件相关性或文献先例均只提供假说。仪器支持时，可加入 HRMS 同位素/分子式分析和有明确前体的 MS/MS 比对。鉴定置信度可参考[高分辨质谱小分子鉴定的证据分级](https://doi.org/10.1021/es5002105)。

## 分离排序与选样

从追踪矩阵选择真实进样和观测。比较同一特征在不同管的量、可用剩余样品、邻峰/共洗脱、背景、重复性和对条件决策的价值。记录具体指标与来源；峰面积单独不足以估计制备可回收毫克数。选择的管可以与最高响应管不同，须写清原因。只为确认某条件效应而需要补空白、复进样或 HRMS 时，优先安排能区分解释的补测。

用本次真实检索与分析填入 `assessment.json`，再运行以下命令。输入是人工或助手基于实际证据整理的判断，脚本负责检查、排序和保存。观察对象写原始 `observation_id`，分组写追踪给出的 `group_id`。下面是**虚构的格式示例**，只用于说明输入，不得当作样品证据。

```json
{
  "reason": "首次盲评，只使用本轮已提供的证据",
  "features": [{
    "group_id": "G1",
    "selected_observation_id": "o2",
    "sample_reason": "示例：I2 的峰面积较高；样品库存和空白还未核实。",
    "decision_value": "high",
    "material": "unknown",
    "separation": "resolved",
    "background": "unknown",
    "reaction_source": "示例反应表 R1，实际应用中写可定位的底物、试剂和条件",
    "spectrum_source": "示例 I2 原始扫描 S25–S28",
    "literature_review": "示例不含文献，真实分析填写检索记录、可核实先例或未检索原因",
    "novelty_assessment": "unassessed",
    "expected_novelty": "unassessed",
    "next_action": "回查试剂空白和可供分离的反应液量。",
    "candidates": [{
      "candidate_id": "C1",
      "structure_or_class": "苄醇底物的氧化产物苯甲醛（示意假说）",
      "reaction_basis": "苄醇氧化为醛净失去 H₂；还应比较背景来源。",
      "evidence": [{"kind":"ms1","direction":"ambiguous","source":"示例 I2/S26",
                    "finding":"名义 m/z 107 与 [M+H]+ 相容，也可对应其他物质。"}],
      "next_test": "与苯甲醛对照品同方法比对并加标，重点核对 RT 与共洗脱谱。"
    }]
  }],
  "feedback": []
}
```

```powershell
python -X utf8 scripts/review_discovery.py tracking.json assessment.json -o review-v1.json
python -X utf8 scripts/check_delivery.py --task structure_hypothesis review-v1.json --tracking tracking.json --write-report review-v1.md
```

输入枚举可从上述例子替换。决策价值 `decision_value` 取 `high/medium/low`，样品量 `material` 取 `available/insufficient/unknown`，分离度 `separation` 取 `resolved/overlap/unknown`，背景 `background` 取 `checked/suspect/unknown`。在 `sample_reason` 写出这些判断的来源；无合适进样时选 `null`。候选按当前证据强弱列出，证据方向取 `supports/contradicts/ambiguous`。没有检验价值的具体候选时用空列表。`novelty_assessment` 可省略，或取 `unassessed/precedent_found/no_close_precedent_in_search`。

待重新归组的特征先处理归组。所选观测已有结构鉴定时记录鉴定状态。样品量不足或决策价值低者暂缓。没有候选、候选均已推翻，或选样、信号质量、背景、分离度、库存待核实者先补证据。其余进入优先分离队列。各档按化学判断的**预期新颖性**（`expected_novelty` 的 `high/medium/low/unassessed`）排序，再按条件决策价值排序，同档同值视作并列。评估过新颖性须写 `novelty_reason`，说明检索来源、最接近的转化和本候选差别。单凭未搜到结果不足以评高。该字段不改变归属证据。JSON 记录本轮未评的组。

## 接收真实鉴定和修订历史

当原谱显示邻峰未分开时，先核查目标组分对应的馏分或调整分离方法。对同一观测发现相互竞争的两个结构时，将未解决的结构列为假说；新增证据推翻原鉴定后，在反馈中修订原候选的状态。复评时，鉴定反馈继续绑定该采集文件的哈希、检测通道和峰位置；独立的新进样要用新编号。

保留上版，在新版评估中写本轮完整特征决策和本轮新增 `feedback`。每条反馈含唯一 `event_id`、原始 `observation_id`、`candidate_id`、`outcome`、`method`、可定位的 `source` 和 `finding`。记录实际分离管/馏分、回注与原峰的对应、新增 NMR/HRMS/标准品数据以及排除其他候选的判别依据。未解决写 `inconclusive`，支持或推翻写 `supported/rejected`。`identified` 需确有判别力的分离物 NMR（`isolated_nmr`）或对照品（`authentic_standard`）及相应实测记录。只有名义质量或文献时继续保留竞争候选。

单晶衍射（`single_crystal_xrd`）也可支持鉴定，须说明晶体来源、回注归属、结构解析及仍未解决的立体化学等限制。使用其他决定性的正交实测证据时写 `other_orthogonal`，并填写 `alternatives_excluded` 和 `limitations` 说明排除的替代结构和剩余限制。

若新证据显示两管归错组，为该反馈增加 `"assignments": {"o2":"G_split"}`。脚本列出暂停引用条件比较的原组/目标组。用该映射和原因按追踪命令的 `--overrides` 重新运行，再以新追踪结果、更新的组号和上一版评审运行下条命令。复核新生成的趋势表；旧版本保留当时输入和取舍。使用同一个候选 ID 时保持其化学含义；替换结构赋新 ID。新鉴定仅改变对应观测的候选状态；其他管仍需核对。

```powershell
python -X utf8 scripts/review_discovery.py tracking-v2.json assessment-v2.json --previous review-v1.json -o review-v2.json
```

做盲回放时逐轮释放材料，隔离最终结构和含答案记录，先冻结候选、分离顺序和区分实验，再释放鉴定结果。本版输出保存历次评估及其摘要，复核以同版数据为准。
