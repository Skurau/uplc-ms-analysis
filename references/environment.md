# 运行环境与依赖

| 工作 | 实际需要 |
| --- | --- |
| 输入预检、清单及复跑对照 | Python 3.11 或更新版本，使用标准库 |
| 数值导出找峰 | 需要 NumPy 和 SciPy，使用项目已有分析环境；支持的导出和采集范围见[数值提取](feature-extraction.md)。执行前记录实际依赖版本 |
| 未知峰匹配、条件比较和结构假说登记 | Python 3.11 或更新版本；冻结提取参数、方法、批次清单、逐峰结果、归组和候选评估版本 |
| Excel/PDF 结构验收 | Python 3.11 或更新版本，随包提供 openpyxl、et-xmlfile、pypdf 的固定版本 wheel 及原分发许可。支持有对应 Python 的 Windows、macOS、Linux |
| 厂商 RAW 提取 | 需要支持该仪器和文件版本的原生读取工具或 SDK。例如 Waters MassLynx RAW 使用合适的 Waters 读取接口，核对 Windows、厂商接口、驱动和进程位数。厂商软件、DLL、驱动和许可由实验室按其授权安装 |
| 正式 Excel 和 PDF 制作 | 使用项目已验证的工作簿写入器与固定 PDF 渲染器/模板。复杂 Excel 对象使用确认保真的写入方式，并在 Windows 桌面 Microsoft Excel 正常只读核查。渲染前检查字体及模板，锁定字体文件、版本和布局 |

## 原始数据读取提醒

预检为厂商原始输入给出 `vendor_reader` 提醒，并列出受影响的进样。对 Waters 常见的 `.raw` 目录，Windows 预检只读查询 32 位和 64 位注册表中的 DAC 函数信息接口。发现注册记录后，仍须用相应位数的读取器试读一针，核对采集函数和一条实际曲线；若该接口未注册，也可以使用已经验证可读本批数据的其他读取器。单个 `.raw` 文件和其他厂商格式应先确认仪器来源。预检通过只表示文件和样品映射符合预检要求。

分析环境无法读原始文件时，用匿名进样编号说明影响范围和原因。可以在配有相应软件的仪器工作站导出[支持的数值格式](feature-extraction.md)，再继续分析。若任务要从整个质量范围找未知峰，应导出相应的全扫描数据；只有指定离子的色谱 CSV 时，只能分析已导出的离子。

## 离线安装报告验收依赖

在 Skill 根目录运行以下命令，为验收创建隔离环境。

```text
python -m venv .venv
```

Windows 用 `.\.venv\Scripts\python.exe`，macOS/Linux 用 `./.venv/bin/python` 替换下面的 `<venv-python>`。

```text
<venv-python> -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements.txt
<venv-python> -m pip check
<venv-python> -X utf8 scripts/check_delivery.py "<交付目录>"
```

这些 wheel 用于 Excel/PDF 验收。使用实际 RAW 批处理时先验证读取器、计算执行器和报告组件是否适用。跨电脑运行时冻结解释器、依赖和数值后端、厂商 DLL、方法、模板、字体及输入哈希。源文件和已有运行环境保持只读，新增配置以本次结果目录为准。
