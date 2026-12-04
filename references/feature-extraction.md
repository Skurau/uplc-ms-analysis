# 从数值色谱提取未知峰

在含 NumPy 和 SciPy 的环境中从技能目录运行。清单内路径相对于清单目录，输出须为新文件。沿用实验记录的进样和方法编号，预检、提取与追踪可共用一份清单。[批次清单示例](tracking-manifest.example.json)

```powershell
python -X utf8 scripts/extract_features.py batch.json --out observations.json
```

## 色谱曲线 CSV

每针提供一份 CSV，每行一个实测点。单波长 UV 或单离子提取色谱（XIC）均可独立处理，搜索范围限于所给通道和时段。

| 字段 | 内容 |
| --- | --- |
| `channel_id,detector,rt_min,intensity` | 通道编号、检测器（`UV` 或 `MS`）、保留时间（min）、原始强度。同一通道按时间严格递增，保留完整曲线。 |
| `wavelength_nm` 或 `mz,polarity` | UV 填波长（nm），MS 填 m/z 和极性（`+`、`-`、`unknown`）。 |
| `acquisition_type,precursor_mz,product_mz` | SIR 可填 `acquisition_type=SIR` 并给出 `mz`。MRM 填 `MRM`、母离子 m/z、子离子 m/z 和极性；同时给出的 `mz` 须与母离子一致。每个实测跃迁使用独立 `channel_id`。 |
| `scan`（可选） | 原始扫描号。省略时以从 1 开始的点号记录峰位（`apex_point_index`）。 |
| `timebase`、`intensity_unit`（可选） | 据采集记录填写时钟标识及强度单位，同一通道须一致。缺省时各通道使用自己的时钟标识，单位留空。 |

最小提取清单如下。每针可单独指定 `format`。若另填 `path`，提取时优先于 `data_file`。

```json
{
  "format": "trace_csv",
  "samples": [
    {"injection_id": "S01", "method_id": "M1", "data_file": "S01.csv"}
  ]
}
```

## DAC 数值导出

Windows 工作站安装并注册 32 位 Waters DAC 后，首次分析入口可从 MassLynx RAW 直接读取 **SIR 和 MRM**。SIR 保留监测质量，MRM 保留母离子 Q1、子离子 Q3 和采集极性。每条色谱按函数号及该函数中的通道号读取，沿用该通道的扫描号、实测保留时间和强度。一次进样内可同时处理这些通道、PDA 与已支持的全扫描函数。[Waters MassLynx 接口手册，第 7.2.4、7.2.9 节](https://help.waters.com/content/dam/waters/en/support/usermanuals/2006/71500123505/71500123505v01.pdf)

首次入口默认读取全部实测定向通道。若手动指定 `functions`，SIR 可填 `"masses":[534]`，MRM 可填 `"transitions":[{"precursor_mz":112.97,"product_mz":52.9}]`，均需填写对应的 `function`、`detector:"MS"` 和 `polarity`。也可用 `channel_indices` 指定从 1 开始的实际通道号。在 `targets` 中为 MRM 候选明确登记 `reaction_id`、`role:"candidate_product"`、`polarity`、`precursor_mz` 和 `product_mz`。只给单个 m/z 时，候选比较会报告缺少可匹配的 MRM 跃迁。定向色谱可定位已监测通道的信号，结构鉴定仍需相应参照或独立证据。

此处的 DAC 格式指同一针的数值 JSON（含 `functions`、`curves`）及可选扫描二进制（`profile`）。二进制每条记录按小端排列，依次为 int32 函数号、int32 扫描号、float32 RT（min）、int32 点数、float32 轴数组、float32 信号数组。厂商 RAW 须先用已验证的读取器导出。已有逐峰表可按[追踪指南](feature-tracking.md)整理后直接归组。

下例从全扫描提取指定通道，并用参考进样校正 UV–MS 延迟。函数、极性、搜索范围和 RT 窗须按实际方法填写。不同方法可在各针单独指定 `functions`，强度单位可在函数内填 `intensity_unit`。

```json
{
  "format": "dac",
  "samples": [
    {"injection_id": "REF", "method_id": "M1", "data_file": "ref.raw.json", "profile": "ref.raw.bin"},
    {"injection_id": "S01", "method_id": "M1", "data_file": "s01.raw.json", "profile": "s01.raw.bin"}
  ],
  "functions": [
    {"function": 3, "detector": "UV", "wavelengths_nm": [220, 280]},
    {"function": 1, "detector": "MS", "polarity": "+", "masses": [249], "discover_nominal": [159, 166]}
  ],
  "calibrations": [{
    "injection_id": "REF", "uv_channel_id": "F3:UV:280", "ms_channel_id": "F1:MS:161:+",
    "uv_window_min": [1.35, 1.38], "ms_window_min": [1.40, 1.45], "tolerance_min": 0.025
  }]
}
```

- **只有 JSON** 时省略 `profile`，用 `masses` 或 `wavelengths_nm` 指定已导出的曲线。程序按 m/z 或波长的完整数值匹配。
- **全波长 PDA** 取距目标波长最近的实测轴点，保留实际波长及扣基线的峰顶光谱。多个请求落在同一轴点时提取一次，记录通道别名。
- **低分辨 MS 轮廓数据** 可用 `masses` 提取指定整数 m/z，或用 `discover_nominal: [lo, hi]` 遍历含两端的整数区间。每一扫描累计 [m−0.5, m+0.5) 的强度。按实测范围设置区间并在报告中注明，范围越宽，运行时间越长。
- 用二进制旁的 `.bin.csv` 核对连续采集模式。无该文件时，核对采集记录后在函数内设 `"representation": "profile"`。质心谱、高分辨精确质量及 MS/MS 需相应处理器。如只分析色谱曲线，可导出适用的 XIC。

## 找峰、积分与通道覆盖

UV 和 MS 分别找局部峰。对已登记的目标离子（含显式登记的内标离子），突出度阈值为本条曲线一阶差分 MAD 估算的噪声乘 `noise_multiplier`。同方法的空白按同一组反应目标和相同规则找峰，分别估算本针噪声。有明确反应关联的空白仅核对该反应。目标应匹配实测极性和 m/z，MRM 还须匹配已登记的母离子与子离子。对 UV 和其他 MS 通道，阈值取绝对下限、噪声乘系数、曲线强度范围乘比例三者的最大值。

默认检测参数为 `noise_multiplier=6`、`min_prominence=0`、`relative_prominence=0.01`、`min_width_scans=1`（点）、`max_half_width_min=0.10`（min）。可在 `detection.UV` 或 `detection.MS` 调整。`coverage` 记录实测噪声、`prominence_threshold`、生效的各项 `threshold_terms`、选择依据 `threshold_basis` 与对应的 `registered_targets`。未采到曲线、点数不足或处理失败时，阈值和噪声留为 null，原因见该条 `status` 和 `error`。

程序以局部谷底为边界，扣除直线基线，按实测 RT 梯形积分。结果保留扫描号或点号、边界、基线端点、阈值、面积和质量状态。边界无效或净面积非正时留空。邻峰分离不足时，`unresolved_region_area` 标记需复核的区域面积。完全共洗脱仍可能只见单峰。面积单位为原信号单位乘 min。跨样比较另核对进样量、内标和制备可比性。

| 输出 | 解读 |
| --- | --- |
| `observations`、`coverage` | 分别记录逐通道峰及各针实际处理的通道、RT 区间。全扫描 MS 仅在有采样的连续区间积分。质量区间无轴点记为 `channel_not_sampled`，分段后不足三点记为 `insufficient_points`。 |
| `failures`、`channel_failures` | 整针和局部通道失败分别记录。局部失败同时进入 `coverage`。不同进样共用来源路径或数值导出逐字节相同时，都标为 `duplicate_export` 并列出冲突编号。配有 BIN 时比较 BIN 内容，否则比较 CSV 或 JSON。含上述失败的提取保留可用结果并以退出码 2 结束。 |
| `calibrations`、`associations` | 两个参考通道各自的 RT 窗内都须恰有一峰。以参考峰的 MS RT 减 UV RT 得延迟，限同方法、对应时钟和 MS 极性应用。校正后在容差内的唯一对应记为 `time_compatible`，多个对应记为 `ambiguous`。 |

多波长、相邻质量或不同加合物可分别产生观测。稀疏扫描、加合物或共有背景也可能给出相容时间。保留原 UV 面积，不以相关离子的强度拆分。复核输入哈希、依赖版本、检测参数、覆盖和失败记录后再比较样品。
