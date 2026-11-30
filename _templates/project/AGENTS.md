# 项目局部约定

遵循工作区根目录的 `AGENTS.md`；创建项目后该规则位于 `../AGENTS.md`。开始前读本项目 `project.json`。

- 输入只读：`01_inputs`。先生成`02_analysis/source_inventory.json`并逐页理解资料。
- 新项目默认`source_mode=script`；构建入口放`03_source/build_project.py`。
  如采用parts，先更新project.json的source_mode/entry，避免两套源互相覆盖。
- 先完善`02_analysis`中的设备、网络、中断点、页码映射与问题表，再批量绘图。
- 默认交付可编辑QET工程和可点击的PDF。已配对中断点必须具备原生双向关联。
- 输出分别放入04_qet、05_exports、06_review、07_delivery，不散落到输入目录。
- 这里可以补充本项目经用户确认的编号惯例、器件型号、纸幅和特殊要求。
  不要把其它项目的参数、公司信息或未经核对的接线带入本项目。
