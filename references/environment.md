# 运行环境与依赖

| 工作 | 实际需要 |
| --- | --- |
| 输入预检、清单及复跑对照 | Python 3.11 或更新版本，使用标准库 |
| Excel/PDF 结构验收 | Python 3.11 或更新版本，随包提供 openpyxl、et-xmlfile、pypdf 的固定版本 wheel 及原分发许可。支持有对应 Python 的 Windows、macOS、Linux |
| 厂商 RAW 提取 | 需要支持该仪器和文件版本的原生读取工具或 SDK。例如 Waters MassLynx RAW 使用合适的 Waters 读取接口，核对 Windows、厂商接口、驱动和进程位数。厂商软件、DLL、驱动和许可由实验室按其授权安装 |
| 正式 Excel 和 PDF 制作 | 使用项目已验证的工作簿写入器与固定 PDF 渲染器/模板。复杂 Excel 对象使用确认保真的写入方式，并在 Windows 桌面 Microsoft Excel 正常只读核查。渲染前检查字体及模板，锁定字体文件、版本和布局 |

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

依赖用于读取和验收，不会保存源 Excel 或重写 PDF。安装包提供资料预检、带锁结果对照和报告检查。使用实际 RAW 批处理时先验证读取器、计算执行器和报告组件是否适用。跨电脑运行时冻结解释器、依赖和数值后端、厂商 DLL、方法、模板、字体及输入哈希。源文件和已有运行环境保持只读，新增配置以本次结果目录为准。
