# QET 改动点评估 — M0

原则:QET fork(`QT6-MCP` 分支)只「开洞」,智慧在外部 Python 工具链。
本文件盘点 M2(qet-cli)/ M4(GUI RPC)要碰的 C++ 复用点与风险。

## 架构(定案)

```
Claude (MCP client)
   │ stdio
   ▼
qet-mcp   Python MCP server(规则引擎 / IEC 语意层)
   ├─► qet-xml   Python 读写 .qet/.elmt(不碰 QET 程式)
   ├─► qet-cli   headless 渲染/验证/netlist(QET fork 新增的 CLI 进入点)
   └─► QET GUI   使用者开著看结果;档案更新后 reload(M4 才做薄 RPC)
```

UX 决策(使用者已确认):**档案优先**,不做即时绘图 RPC;GUI 只负责刷新显示。

## M2 qet-cli 复用点(已核实)

| 功能 | 复用 API | 位置 |
|---|---|---|
| 开专案 | `QETProject(filepath)` | sources/qetproject.h |
| render PNG | `Diagram::toPaintDevice(QPaintDevice&, w, h, …)` | diagram.h:222 |
| render 参考 | `ExportDialog::generateImage/generateSvg/generateDxf` | exportdialog.h:93-95(UI 耦合,抽逻辑不抽类) |
| validate | 专案载入路径本身的错误侦测(missing element / xml error) | qetproject.cpp fromXml 路径 |
| netlist | 遍历 `Diagram::content()` 的 conductors:`terminal1/2` → `Terminal::uuid()`、parent `Element::uuid()` + label | conductor.h:67-68、terminal.cpp:746、element.h:157 |
| 离屏 | `QT_QPA_PLATFORM=offscreen`(本机已验证可跑) | — |

实作形态:新增 `sources/cli/` 目录 + main 进入点分流(`qet-cli render|validate|netlist`),
既有程式几乎不动;以「可提 PR 回上游」品质写。

### 已知坑
1. `--version` / QCommandLineParser 走 `::exit()` — CLI 模式须避免建 SingleApplication
   (直接 QApplication offscreen),否则触发单一实例逻辑。
   (macOS 残留锁问题已在 0.100.4 以 SysV 修正,但 CLI 本来就不该抢实例。)
2. 翻译/资源:0.100.2 已改内嵌 `:/lang/`,headless 无障碍。
3. render 尺寸上限:QPainter 2^15-1(exportdialog.h:82),大图要分页或限缩。

## M4 GUI RPC(延后)

QLocalServer JSON-RPC,仅四方法:`app.ping` / `project.reload` / `diagram.exportImage` /
`view.gotoElement`(跳页+置中+高亮)。全部 `QMetaObject::invokeMethod` 回主执行绪。
估计 <300 行,独立档案。

**已实作 (2026-07)**: `app.ping` + `project.reload` in `sources/rpc/qetrpc.cpp`.
Server name `qelectrotech-mcp` (env `QET_RPC_SERVER`). qet-mcp tools: `qet_gui_ping`, `qet_gui_reload`.

## 风险帐本(诚实记)

- **format-tracking**:qet-xml 是第二份序列化实作,上游 schema 演进会漂移。
  对策:锁 `version="0.100.0"` 生成;golden-file round-trip;canonicalize 工具稳定 diff。
- **fork 维护**:M2 CLI 是主要 rebase 面(新增档为主,冲突面小);提 PR 上游是归零策略。
- **导线布线**:已拆弹 — 省略 `<segment>` 由 QET 载入时自动布线(conductor.cpp:1147)。

## Walking Skeleton(M0 验证,下一步)

最小端到端:Python 生成含 2 元件 + 1 导线(无 segment)的 .qet
→ 用本 fork 的 QET 开启 → 元件正确显示、导线自动布线 → 证明档案优先管线可行。
