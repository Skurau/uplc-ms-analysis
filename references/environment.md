# 运行环境与依赖

脚本使用 Python 3.11 或更新版本。按任务准备相应工具。

| 工作 | 环境要求 |
| --- | --- |
| 输入预检、未知峰匹配、条件比较、结构假说登记 | 仅需 Python 标准库。追踪和结构评估需保存提取参数、方法、清单、逐峰结果、归组和评估各版本。 |
| 数值导出找峰 | 在分析环境中使用 NumPy 和 SciPy，记录实际版本。[支持的导出与采集范围](feature-extraction.md) |
| Excel/PDF 结构验收 | `wheelhouse/` 附 openpyxl、et-xmlfile、pypdf 的固定版本及各自许可，可在 Windows、macOS 或 Linux 离线安装。 |
| 厂商原始文件提取 | 实验室需按授权安装支持仪器和文件版本的读取器或 SDK。使用 Waters DAC 时，核对 Windows 环境、接口、驱动和进程位数。 |
| 正式 Excel/PDF 制作 | 使用已验证的工作簿写入工具、固定的 PDF 渲染器和模板。复杂 Excel 对象需确认写入保真，并在 Windows 桌面版 Microsoft Excel 中只读复核。渲染前核对模板，固定字体文件、版本及布局。 |

## 核实原始数据读取能力

本版自动读取范围包括支持的 Waters RAW、DAC 数值导出和带轴色谱 CSV。Waters 直接读取需 Windows、32 位 PowerShell 和注册的 DAC。SIR 按实测离子通道读取，MRM 按前体和产物离子跃迁读取。全扫描名义分箱适用于已核实的低分辨轮廓。质心、高分辨、非靶向 MS/MS 谱、mzML、Thermo 与 Agilent 原始格式尚无相应的直接分析流程。随包 `requirements.txt` 与 `wheelhouse` 供报表验收，找峰环境另需 NumPy 和 SciPy。

预检对识别出的厂商原始输入给出 `vendor_reader` 提醒和进样序号。对于 Waters 常用的 `.raw` 目录，Windows 预检在 32 位和 64 位注册表视图中查找 DAC 函数信息接口。检测到注册记录后，用位数相符的读取器只读试读一针，核对采集函数和至少一条实际曲线。也可使用经本批数据验证的其他读取器。对单个 `.raw` 文件及其他格式，先确认仪器来源。

试读失败时，用匿名进样编号说明影响和原因。可在仪器工作站导出[支持的数值格式](feature-extraction.md)再分析。按质量范围寻找未知峰需要该范围的全扫描数据。指定离子的色谱 CSV 仅覆盖已导出的离子。

## 离线安装报告验收依赖

离线工作站还需安装找峰依赖时，可在相同平台、架构和 Python 小版本的已验证环境中下载对应 wheel。把下载的目录交给离线工作站，在项目分析环境执行安装命令。使用 conda 的项目沿用已有环境配置。

```powershell
$num = python -c "import numpy; print(numpy.__version__)"
$sci = python -c "import scipy; print(scipy.__version__)"
python -m pip download --only-binary=:all: --dest numeric-wheels "numpy==$num" "scipy==$sci"
# 离线环境下指定 wheel 所在目录和已记录的版本号。
python -m pip install --no-index --find-links numeric-wheels "numpy==<NumPy版本>" "scipy==<SciPy版本>"
```

在技能根目录为验收创建独立环境。

```text
python -m venv .venv
```

Windows 用 `.\.venv\Scripts\python.exe`，macOS/Linux 用 `./.venv/bin/python` 替换下面的 `<venv-python>`。

```text
<venv-python> -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements.txt
<venv-python> -m pip check
<venv-python> -X utf8 scripts/check_delivery.py "<交付目录>"
```

RAW 批处理前需验证读取器、计算程序和报告组件。源文件与既有环境保持只读，本次新增配置存入结果目录。

在同时装有 NumPy、SciPy 和上述验收依赖的环境中，从技能目录运行 `python -B -m unittest discover -s tests` 可执行完整回归测试。
