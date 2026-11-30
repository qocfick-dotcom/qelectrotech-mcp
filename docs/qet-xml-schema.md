# QET 专案档 (.qet) XML Schema 笔记 — M0

依据:QET fork `QT6-MCP` 分支(基准 `32b66c94a`,版本 0.100.4)原始码 + `examples/` 真实专案档反推。
主要佐证档:`examples/photovoltaique.qet`(新格式,version 0.100.0)、`examples/741.qet`(旧格式对照)。

## 1. 专案档整体结构

```xml
<project title="..." version="0.100.0">
    <properties>                    <!-- 专案层属性 (saveddate 等) -->
    <newdiagrams>                   <!-- 新增 folio 的预设值 -->
    <diagram ...>                   <!-- 每页一个 folio,可多个 -->
        <defaultconductor .../>
        <elements>                  <!-- wrapper 必要!直接子节点会被静默忽略 -->
            <element .../>          <!-- 元件「实例」 -->
        </elements>
        <conductors>                <!-- 同上(diagram.cpp:1367, 1489) -->
            <conductor .../>
        </conductors>
        <shapes><shape .../></shapes>
        <independent_texts/> <images/>
    </diagram>
    <collection>                    <!-- 内嵌元件库(自包含关键!) -->
        <category name="import">
            <category name="...">…巢状分类…
                <element name="xxx.elmt">
                    <definition ...> <!-- 元件「定义」= .elmt 内容 -->
                </element>
```

- **自包含**:实例的 `type="embed://import/..."` 指向 `<collection>` 内路径。放元件时必须同时把定义塞进 collection(路径对齐),专案跨机器不缺符号。→ 印证「内嵌 collection」决策。

## 2. diagram(folio)节点

属性(photovoltaique.qet 实测):`title`、`order`(页序)、`cols`/`rows`、`colsize`/`rowsize`、`width`/`height`、`author`、`date`、`displaycols`/`displayrows` 等。
座标系:场景座标,**格点 10px**(`Diagram::xGrid/yGrid`),元素 x/y 建议落格点。

## 3. 元件定义 `<definition>`(collection 内 / .elmt)

```xml
<definition hotspot_x="11" hotspot_y="34" width="20" height="60"
            version="0.90" type="element" link_type="master">
    <names><name lang="en">…</name></names>
    <informations/> <description>…图形原语…</description>
    <terminal uuid="{…}" name="" orientation="n|s|e|w" x="0" y="-2" type="Generic"/>
</definition>
```

- **terminal uuid 定义在「定义层」**(photovoltaique.qet:5105)。同一定义的多个实例共享同组 terminal uuid → 导线需「实例 uuid + 端子 uuid」双键定位。
- `hotspot_x/y`:定义局部原点;实例 x/y 即 hotspot 对齐点的场景座标。
- 端子 `orientation`: n/s/e/w(定义层字母;实例层旧栏位是 0-3 整数)。

## 4. 元件实例 `<element>`(diagram 内)

```xml
<element uuid="{实例uuid}" type="embed://import/...(.elmt)"
         x="330" y="260" orientation="0" prefix="F" z="10" freezeLabel="false">
    <terminals>  <!-- 仅向后相容,新版逻辑不靠它 -->
        <terminal id="0" orientation="0" x="0" y="-17"/>
    </terminals>
    <elementInformations>
        <elementInformation show="1" name="label">-K1</elementInformation>
    </elementInformations>
    <dynamic_texts><dynamic_elmt_text …/></dynamic_texts>
</element>
```

- `uuid` = 实例识别(`Element::uuid()`,element.h:157)。
- `orientation`:0/1/2/3 = 0°/90°/180°/270°。
- 标签走 `elementInformations` 的 `name="label"` + `dynamic_texts` 显示。

## 5. 导线 `<conductor>` — 风险最高处,已拆弹

新格式(≥0.7,diagram.cpp:1178-1188):

```xml
<conductor element1="{实例uuid}" terminal1="{端子uuid}"
           element2="{实例uuid}" terminal2="{端子uuid}"
           type="multi" num="201" color="#ff0000" condsize="1" …>
    <segment orientation="horizontal|vertical" length="…"/>  <!-- 可省略! -->
</conductor>
```

**关键事实(conductor.cpp:1147-1151)**:`<segment>` 全部省略时,`pathFromXml()` 直接
`generateConductorPath(...)` **自动布线并回传成功**;segment 与端子位置不一致(误差>1px)
也 fallback 自动布线(1164-1170)。

→ **结论:qet-xml(Python)写导线只需双键 uuid + 属性,完全不写 segment,
QET 载入时自动布线。Python 永远不用实作 autorouter。**
canonicalize(headless load→save 回填 segment)降级为「美化/稳定 diff」用途,非正确性必需。

旧格式对照(741.qet):`terminal1="0"` 整数 id,靠 diagram 层 `<terminals>` 注册表;
**qet-xml 只写新格式**,读取时两者都要认得(retro-compat 见 diagram.cpp:1178 起)。

- `type`:`multi`(一般)/ `single`(单线图)。常用属性:`num`(线号)、`color`、
  `condsize`、`formula`、`function`、`tension_protocol`。

## 6. round-trip 注意事项(黄金档实证,skeleton/golden/min_qet_saved.qet)

黄金档 = Python 生成的 min.qet 由 QET 0.100.4 开启后 Cmd+S 重存。实测差异:

- **QET 存档也不写 `<segment>`**:未被手动修改的直线导线,QET 自己的输出同样无
  segment(只有 `<sequentialNumbers/>` 子节点)。省略 segment 是常态而非 hack。
- **衍生属性**:QET 补 `element1_label` / `element1_name` / `terminalname1/2`
  (冗余快取,读取时不必提供)+ 全套预设属性(bicolor/cable/formula…)。
- **legacy `<terminals>`**:实例层回填 `id` 为「全 diagram 连号」(元件A: 0,1;
  元件B: 2,3),且 y 是 dock 点(±16)非定义座标(±20)。纯相容用,生成时可省。
- **空节点**:`<inputs/>`、`<dynamic_texts/>`、`<texts_groups/>` 会被补上。
- **属性按字母排序**输出;`<elements>` 内元件顺序可能改变(无语意)。
- 专案层会补 `<newdiagrams>`、`<xrefs>`、autonum 等预设章节。
- diff 策略:canonical 化(属性排序 + 忽略衍生属性/预设章节)后比对「语意核心」:
  实例 uuid/type/x/y/orientation/label、导线双键 uuid + num/color、collection 定义。
- 专案 `version` 属性影响 retro-compat 分支;锁定生成 `version="0.100.0"`。
