# 原生跨页关联最小示例

native_links.qet 只有两页及一对 next_report/previous_report 双向 UUID 关联。
不包含真实业务电路。内嵌符号保留 QElectroTech 团队及许可来源说明。

```powershell
python _tools/audit_links.py _examples/native_links/native_links.qet --require-native-links
python _tools/qet_workspace.py export _examples/native_links/native_links.qet --pdf _local/native_links.pdf --require-native-links
```

第二条命令需要本机配置及支持相关 CLI 的 QET 安装。
程序级链接检查与 GUI 实际点击验证应分别记录。
