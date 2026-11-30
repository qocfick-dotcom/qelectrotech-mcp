# QET 工具使用指南

先阅读根目录 AGENTS.md 和 _knowledge/00_工作流.md。

- MCP 入口：server.py；运行前配置 QET_BINARY 和 QET_ELEMENTS_DIR。
- qet_xml：可编辑工程、内嵌元件和真实导线；外部 XML 先做往返测试。
- qet_review：几何检查、布线预览和可回滚事务。
- qet_semantic：设备、端口、网络和 I/O 语义。
- qet_layout：整页布局规划和 SVG 预览。
- workspace：QET 导出、参考 PDF 对照和视觉复核包。
- _tools：工作区初始化、输入清单、真实 QET 导出及链接检查。

图框默认使用仓库中性模板。用户公司集合只在明确授权时使用或修改。
软件检查不能证明电气设计合格；需区分加载、结构、跨页关联、视觉和设计审核。
QET_BINARY 需要支持 --cli-validate / --cli-netlist 的兼容构建；
PDF 导出程序需要支持 --export-pdf。工具仓库不包含这些程序。

## 参考

- [XML 模型](qet-xml-schema.md)
- [事务审查](REVIEW-TRANSACTIONS.md)
- [布局规划](WHOLE-PAGE-LAYOUT.md)
- [语义模型](ELECTRICAL-IR.md)
- [原生跨页关联](../_knowledge/03_中断点与跨页跳转.md)
