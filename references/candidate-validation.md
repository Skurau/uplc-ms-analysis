# 独立标注窗口验证

这项评估检查 v2 或 v3 候选记录是否命中事先约定的观测，评价单位是一针的一处目标 RT 窗口。准备标签的人依据独立证据登记阳性、阴性或未知，并写明参照来源，例如对应纯品或加标的实测记录、已知干扰物定位结果。选择标签时应同时纳入弱信号、空白、近邻干扰和缺测场景，并记录选入依据。用于调参的批次留在开发集，评估批次在冻结方法后使用。未经验证的候选及未配对信号保留真实状态 `unknown`。

在查看模型输出前锁定预期通道、极性、窗口、端点和标签文件的 SHA-256。将原标签和摘要交给独立保管者或存入可审计的版本记录；标签不放入分析输入目录或样品清单，不向执行分析的人提供标签或窗口。分析完成后，再将已冻结的 `scientific.json` 交给评分脚本。程序检查标签字节和事先保存的摘要是否一致；独立来源和封存时间由实验或版本记录证明。

以下是**虚构的格式示例**，窗口、参照编号和结论均不能用于真实样品。

```json
{
  "schema": "candidate-window-labels-v1",
  "study_id": "synthetic-example",
  "labels": [
    {"label_id":"example-1","injection_id":"sample-1","target_id":"target-A",
     "context":"reaction","endpoint":"paired_candidate","expected":"present",
     "channels":{"+":"F1:MS:201:+","-":"F2:MS:199:-"},
     "rt_window_min":[1.20,1.23],"reference":"synthetic reference A"},
    {"label_id":"example-2","injection_id":"blank-1","target_id":"target-A",
     "context":"blank","endpoint":"ion_peak","expected":"absent",
     "channels":{"+":"F1:MS:201:+"},"rt_window_min":[1.20,1.23],"reference":"synthetic blank A"}
  ]
}
```

```powershell
python -X utf8 scripts/evaluate_candidate_labels.py run/scientific.json labels.json --labels-sha256 <预先封存的64位SHA256> --out evaluation.json
```

| 端点 | 预登记证据与命中条件 |
| --- | --- |
| `paired_candidate` | 填入正、负两个原始通道 ID。指定理论目标的一对唯一候选的两个峰顶均落在同一标注窗口。 |
| `single_polarity_lead` | 填入一个原始通道 ID。指定目标在该极性有未配对线索。另一针有双极性配对只可辅助追踪，本针双极性成员不会重复算作单极命中。 |
| `ion_peak` | 填入一个通道 ID，按实际检测到的离子峰评分；适用于空白、邻峰和单通道质控。这个端点评价检测能力，不能判定该离子来自哪一种化合物。 |

`context` 取 `reaction`、`blank` 或 `neighbor`。空白须在科学记录中登记为相应角色，使用 `ion_peak`。对同一针、同一端点和相同通道组合，窗口须互不重叠。应从独立证据确定窗口宽度，并保证两端能覆盖实际预期峰顶。窄窗口或过高的样品选择性会影响结果外推。

输出按端点和场景分别统计 TP、FN、FP、TN，并列出每个窗口的原始观测编号。标签为未知、进样或角色不符、规范无法评价目标、通道缺失、有效数据没有连续覆盖整个预登记窗口、多个候选或配对跨越窗口边缘时，分别登记原因。其中 `wrong_neighbor_assignments` 是已明确标成目标阴性的邻峰窗口中出现唯一阳性调用的次数，已计入 FP。报告性能时同时给出这些未定窗口的数量和原始标签总数；只在有真值且有效覆盖的窗口计算条件性指标。

结果衡量登记窗口和端点的命中情况。没有标注的保留时间区域不进入计数。质量、峰位和信号方向不能单独检验结构归属、新颖性、实验产率或添加剂效果的可重复性。

## 条件主表的响应倍数

分析前可在清单顶层的 `candidate_comparison.min_leader_fold` 登记本方法的最小响应倍数，使用大于 1 的有限数值。程序没有默认倍数。v3 将登记值写入科学记录及 Excel 条件主表；缺少登记时，主表的达标进样留空。

同峰组的所有成员须有同一变量的完整两两比较，且每对均无比较限制。须有同方法空白，所有已登记的同方法空白都须在同一正、负通道上覆盖候选峰顶及两侧 0.030 min，并计入已登记的 RT 对齐偏移。缺针、读取失败、通道或时间窗覆盖不足、任一极性在空白中有共洗脱信号时，主表留空。一个进样的正、负两极性响应分别除以每个其他成员的对应响应，所有倍数均达到门槛（含等于）时，主表才列出该进样。条件对表始终按右侧除以左侧报告已获得的实测倍数及限制。单极性线索只进入对应明细。

自动提取的区域面积带有 `provisional_region_area` 标记，该限制使主表留空。实际倍数、峰面积及空白观测编号可用于人工复核。确定条件优势还需要独立反应重复。

用已复核的逐峰观测重新运行 `compare_candidates` 时，对实测积分填写 `area_status = "reviewed_region_area"` 和 `area_review` 对象，其中 `reviewer` 标明复核人，`evidence_ref` 指向该峰的积分边界、基线及复核记录。内标归一化时内标峰也须有复核依据。保留自动提取版本以供回查。
