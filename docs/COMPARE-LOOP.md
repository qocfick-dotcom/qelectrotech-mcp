# 图纸对照复核

配置 QET_BINARY、QET_EXPORT_BINARY、QET_ELEMENTS_DIR 和 QET_WORKSPACE_ROOT。
workspace 子系统的项目目录为 QET_WORKSPACE_ROOT/projects/<项目编号>，
与根目录工作区 CLI 的 <仓库>/<项目编号> 约定独立；调用时传入实际路径。

使用 qet_export_render 导出当前页，qet_compare_loop 准备参考图和复核信息。
实际打开导出图与参考图逐页对照，再记录视觉结论。
工具生成待审查包不等于已执行视觉检查。
