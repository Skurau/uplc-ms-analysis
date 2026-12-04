# 更新与回退

本地更新器支持手工安装和离线工作站。需要 Python 3.11 或更高版本，仅使用标准库。先结束使用旧版本的分析作业。

## 从本地发布包更新

在 PowerShell 中进入新版项目根目录（含 `SKILL.md` 和 `scripts`）。如果收到 ZIP，先用资源管理器解压。本例从当前目录读取版本，以当前 Windows 用户的 Codex 技能目录为目标。

```powershell
$releaseDir = (Get-Location).Path
$skillDir = Join-Path $env:USERPROFILE ".agents\skills\uplc-ms-analysis"
$updater = Join-Path $releaseDir "scripts\update_skill.py"
py -3.11 $updater --target $skillDir
```

有其他 Python 3.11+ 环境时可将 `py -3.11` 替换为相应解释器。使用其他助手或项目安装时，把 `$skillDir` 改为其完整技能目录。也可通过 `--source <解包目录>` 指定独立的新版本来源。只使用来源可信的发布包。

首次接管旧手工安装、或检测到当前安装有本地改动时，程序停止并保留现有文件。确认要让新版接管后运行：

```powershell
py -3.11 $updater --target $skillDir --adopt
```

替换前会备份整个原目录，包括本地新增或修改的文件。新版从发布包干净安装；本地定制保存在备份中，可对照后再合入。更新器检查技能名与版本，将逐文件 SHA-256 写入安装目录的 `.uplc-install.json`。相同版本和内容重复执行会提示已安装。默认用户安装的备份在 `%USERPROFILE%\.agents\.skill-updates\uplc-ms-analysis\<备份 ID>\skill`。

## 验证与回退

校验命令会核对本机已安装版本、文件清单和每个文件的 SHA-256，并打印 `Installation SHA-256`。发布 ZIP 的哈希可用 `Get-FileHash -Algorithm SHA256 <发布包.zip>` 查看。

```powershell
py -3.11 $updater --target $skillDir --check
```

回退时，使用更新命令打印的 `Previous installation backup` 编号。程序会先校验该备份，并为当前版本再留一份备份。

```powershell
$backupId = Read-Host "输入上次更新打印的备份 ID"
py -3.11 $updater --target $skillDir --rollback $backupId
```

回退到未经接管的手工版本会恢复当时的文件和定制，该版本没有安装收据。完成更新后，新开一个助手会话再调用技能。Python 的数值依赖及 Waters 读取器沿用工作站现有环境。[环境与依赖](environment.md)

## Git 或 npx 安装

- 安装目录是 Git 检出时，在该仓库先查看 `git status --short`，再按项目选定的发布版本更新。追踪远端分支且工作区干净时可用 `git pull --ff-only`。本地更新器会拒绝替换带 `.git` 的目录。
- 通过 `npx skills add` 安装且要继续由该 CLI 管理时，在原安装范围使用 `npx skills --help` 查看当前 CLI 的更新命令，保持原来的项目或用户级安装位置。离线的 `--copy` 安装也可以用本文的 `--adopt` 转为本地更新器管理。符号链接安装应通过创建链接的工具更新其源目录。[Skills CLI 命令说明](https://github.com/vercel-labs/skills/blob/main/docs/commands.md)
