# XML parts 工作流

使用 python scripts/qet_parts.py --help 查看 split、validate、merge 等入口。
将 XML 片段和 manifest 作为唯一源码，合并的 .qet 为生成物。
外部工程先检查往返完整性；保留元件 UUID、原生 report 关联与端子身份。
合并后执行真实 QET 加载、网表和最终 PDF 链接检查。
