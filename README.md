# QElectroTech MCP — 电气图工程工具集

Python toolkit and MCP server for QElectroTech: editable electrical schematics, layout checks, cross-page links and PDF export.

仓库：[qelectrotech-mcp](https://github.com/qocfick-dotcom/qelectrotech-mcp)（原名 `qet-toolkit`，原展示名 QET Toolkit）。Python 模块、`server.py` 入口和环境变量沿用原名称，已有安装无需因仓库改名而重新配置。

面向 QElectroTech 的 Python / MCP 电气图工具集，包含可编辑工程建模、
布局与语义检查、工作区模板、真实 QET 导出、原生跨页关联审查，以及保留 PDF 跳转的 A3 转换。

本公开版本仅包含通用工具和中性示例，脱敏范围见 [SANITIZATION.md](SANITIZATION.md)。
代码来源及许可状态见 [NOTICE.md](NOTICE.md)。

## 安装与配置

建议 Python 3.10+；当前验证环境为 Windows / Python 3.14。

```powershell
python -m pip install -r requirements-workspace.txt
Copy-Item _tools/environment.example.json _tools/environment.json
```

编辑本机配置，填写实际 Python、QET CLI、PDF 导出程序、元件库与 Poppler 路径，随后运行：

```powershell
python _tools/qet_workspace.py doctor
python _tools/qet_workspace.py init DEMO001 --title "示例设备"
```

原始资料放 DEMO001/01_inputs，分析放 02_analysis，唯一编辑源放 03_source。
生成工程、导出、复核和交付依次放 04_qet 至 07_delivery。
新建业务目录与本机配置默认不进入 Git。

QET 不随仓库分发：加载检查需要支持 --cli-validate / --cli-netlist 的构建，
PDF 导出需要支持 --export-pdf 的构建。普通发行版未必提供这些接口。
可参考来源工程 [jolinjo/QET](https://github.com/jolinjo/QET)。

## MCP 接入

将客户端的 stdio 服务 command 设为本机 Python 绝对路径，args 设为 server.py 的绝对路径。
配置 QET_BINARY、QET_ELEMENTS_DIR；可选 QET_EXPORT_BINARY、QET_WORKSPACE_ROOT。
不要将密钥或本机客户端配置提交到仓库。

## 目录

| 目录 | 用途 |
| --- | --- |
| qet_xml | QET XML 建模与 parts 拆分合并 |
| qet_review / qet_semantic / qet_layout | 几何、语义、布局和事务审查 |
| workspace | 导出、参考 PDF 和视觉对照流程 |
| _tools | 初始化、输入清单、导出、PDF A3 转换与链接审查 |
| _knowledge / _templates | 工作方法、验收清单和项目模板 |
| _examples/native_links | 两页原生跨页关联最小示例 |

## 验证

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
python _tools/audit_links.py _examples/native_links/native_links.qet --require-native-links
```

元件库相关测试需配置 QET_REPO 与 QET_ELEMENTS_DIR，否则自动跳过；
可选外部 parts 回归工程通过 QET_PARTS_TEST_FIXTURE 指定，不纳入公共仓库。
自动检查不能替代逐页视觉复核或电气设计审核。
本次发布的实际验证范围见 [VALIDATION.md](docs/VALIDATION.md)。

## 相关工程工具

- [SuperPLC — Siemens TIA Portal MCP](https://github.com/qocfick-dotcom/siemens-tia-portal-mcp)：西门子博图 PLC、硬件、VCI 与 HMI 工程自动化。
- [SuperEBPro — Weintek EasyBuilder Pro MCP](https://github.com/qocfick-dotcom/weintek-easybuilder-mcp)：威纶通 HMI 工程生成、界面改版、JS 接入与离线验证。
