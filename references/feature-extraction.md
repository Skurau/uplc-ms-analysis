# 从数值扫描提取未知峰

在技能根目录运行 `python -B -m unittest discover -s tests` 可执行包括数值提峰在内的回归测试。

用已验证的 NumPy/SciPy 环境运行 `python scripts/extract_features.py batch.json --out observations.json`。相对路径按清单所在目录解析，输出路径须为新文件。清单可与预检、追踪共用。进样 ID 与方法 ID 应对应原实验映射。单针读取失败会写入 `failures`，其他针继续处理；有失败时程序退出码为 2。

## 只有数值色谱曲线

每个进样对应独立数值导出。不同进样编号共用同一来源路径，或数值文件内容逐字节相同时，受影响的进样均标记为 `duplicate_export`，列出有冲突的编号。DAC 同时提供 BIN 时核对二进制扫描内容；CSV 和单独 DAC JSON 按数值导出本身核对。

CSV 可用 `intensity_unit` 列填写仪器或导出记录中的强度单位。同一通道的单位须一致。DAC 在相应函数设置中选填 `intensity_unit`。观测和通道覆盖保留该值，来源未注明时留空。

最小提取清单如下。每针可以覆盖顶层 `format`，也可用 `path` 指向数值导出；同时有 `path` 和 `data_file` 时优先读 `path`。

```json
{
  "format": "trace_csv",
  "samples": [
    {"injection_id": "S01", "method_id": "M1", "data_file": "S01.csv"}
  ]
}
```

每个 CSV 对应一次进样；长表每行一个实测数据点，含 `channel_id,detector,rt_min,intensity`。UV 行另含 `wavelength_nm`，MS 行另含 `mz,polarity`，极性可为 `+`、`-` 或 `unknown`。选填的 `scan` 是原仪器扫描号；没有时记录从 1 开始的 `apex_point_index`。选填的 `timebase` 标识共享采集时钟的函数，应据导出信息赋值，缺省为各自通道。同一通道时间须严格递增，记录完整色谱曲线，保留原强度单位。单波长 UV、单个 XIC 均可独立处理；搜索范围限于提供的通道和时段。

## 有 DAC 扫描导出

这里的 DAC 格式特指带 `functions`、`curves` 的数值 JSON，以及可选的配套全扫描二进制。每条二进制记录按小端排列：int32 函数号、int32 原始扫描号、float32 RT（min）、int32 点数、float32 轴数组、float32 信号数组。JSON 和 BIN 须来自同一次进样。厂商原始目录需先通过对应的已验证读取器导出；已有峰表只有峰级信息时直接走追踪或假说流程。

下面展示如何指定搜索范围与实测延迟。窗口、范围和极性按实际采集方法设定。要求 `F3:UV:280` 和 `F1:MS:161:+` 各自在指定参考区间中恰有一个可用峰。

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

按实际函数类型、极性和方法选择 `functions`。多种采集方法可在各针内分别指定。全 PDA 在最靠近所选波长的实测轴点提峰并保留实际波长及扣基线的峰顶光谱。MS 全扫描目前支持低分辨轮廓数据，`discover_nominal: [lo, hi]` 表示遍历含端点的整数质量区间，每个 m/z 通道逐扫描累计半开区间 [m−0.5, m+0.5) 的强度。适当收窄区间以控制运行时间，并在报告中写明覆盖范围。只写 `masses` 时按所列质量提取。完整 MS 二进制默认用旁边的 `.bin.csv` 核对连续模式；没有 sidecar 时，须经采集记录确认并在该函数写 `"representation": "profile"`。质心谱、高分辨精确质量、MS/MS 需要相应处理器，或先导出适用 XIC。只有 DAC JSON 时省略 `profile`，指定已列的 `masses` 或 `wavelengths_nm`。

## 找峰和解释结果

DAC 已导出曲线按完整数值匹配 m/z 或波长。全 PDA 的多个请求若落在同一实测轴点，只提取一次，同时记录其余请求的通道别名。全扫描 MS 对每个质量桶逐扫描核对轴点：无轴点的扫描段记为 `channel_not_sampled`，仅在有采样的连续区间内找峰、积分。少于三点的区间记为 `insufficient_points`。CSV 或 DAC 有可用通道时，其余受损或缺少的通道记录在 `channel_failures` 和 `coverage`；发生局部失败时也保留结果并以状态码 2 结束。检查这些状态和时间范围后再比较样品。

UV 和 MS 分别找局部峰。每通道要求突出度达到绝对下限、全迹强度范围的比例下限、基于一阶差分 MAD 的噪声下限三者中的最大值。最小峰宽按扫描点数。默认 `min_prominence=0`、`relative_prominence=0.01`、`noise_multiplier=6`、`min_width_scans=1`、`max_half_width_min=0.10`。按方法在 `detection.UV` 或 `detection.MS` 中覆盖并用参考样、空白和低响应样核查；相对阈值受同通道大峰影响。单针多波长、相邻质量和不同加合物会产生多个观测。

局部谷底作边界，峰内扣直线基线后按真实 RT 梯形积分。保留扫描号或点号、边界、基线端点、实测阈值、面积及质量状态。无法可靠取边界或净面积非正时面积留空。相邻峰间谷底较高时，`area_status=unresolved_region_area` 提示复核；完全共洗脱仍可能表现为单峰。面积单位为原信号单位乘 min，跨样需要另核对进样量、内标及有效性。

`observations` 是逐通道峰，`coverage` 是实际处理的每针对应通道和 RT 范围。只有测得单一参考配对时才建立同方法、同采集时钟、同 MS 极性的跨检测器关联。计算 MS RT − UV RT，再比较各样品剩余 RT 差；`time_compatible` 表示在容差内，`ambiguous` 保留同窗多个候选，共洗脱的 UV 面积始终留在原 UV 观测上。稀疏扫描、离子加合物或共有背景都可能导致时间相容。输入哈希、实际软件版本和检测参数随结果保留。
