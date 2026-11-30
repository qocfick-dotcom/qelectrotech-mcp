# 分析先于绘图

先运行workspace工具的`inventory`命令，然后补充：

1. `page_mapping.csv`：源文件、物理页、原图页/标题、新图页/标题、范围。
2. `devices.csv`：唯一设备身份、位号、功能、型号与来源。
3. `nets.csv`：电气网络身份与端点；不能把不同工站同名信号合并。
4. `interruptions.csv`：逐端点记录网络身份、唯一对端、两端UUID、证据和配对状态。
5. `issues.csv`：输入矛盾、截断、缺页及解决依据；有疑点不猜接。

中断点范围`scope`使用`internal`、`external`或`spare`，状态`status`使用`confirmed`、`unresolved`或`ambiguous`。
CSV一行描述一个端点，一对关联有两行，并共享稳定的`pair_id`。只有确认的内部端点允许建立关联，
用`target_endpoint_id`和`target_element_uuid`记录唯一对端，不用一个端点多个目标冒充原生一对多。
详细字段和XML见根目录`_knowledge/03_中断点与跨页跳转.md`。
