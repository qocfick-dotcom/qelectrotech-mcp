# Python 建图入口

从仓库根目录运行 Python，或把仓库绝对路径加入 sys.path。

```python
from qet_xml import QetProject, ElementDefinition
project = QetProject.new("示例工程")
diagram = project.add_diagram("电源与配电")
```

调用前阅读 qet_xml/model.py 的当前签名与所用符号的端子定义。
diagram.place_element 放元件，instance.terminal 查询端子，diagram.connect 建立真实导线。
设备位号属于元件，线号属于导线；装饰线不能替代电气连接。
原生跨页跳转见 03 文档；auto_xref 不能替代 next_report/previous_report 的 UUID 配对。
parts 入口为 scripts/qet_parts.py；最小建图入口为 skeleton/gen_min.py。
