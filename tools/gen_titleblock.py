#!/usr/bin/env python3
"""Generate the neutral ISO 7200 A3 title block template for QET.

Full-width bottom band at 4 px/mm (A3 inner width 400 mm = 1600 px):

- Left: revision table (header + 6 rows) — 版次|日期|坐标|修改内容|修改|核准.
- Upper layer: 修订索引|文件类别|技术参考|绘制|审核|核准|文件状态|发行日期.
- Lower layer: 所有者(%{owner}) | 文件识别号 + 图名 | 分页图名 | 图幅/页次 | 备注.

No company logo or company name is baked in: the owner cell is the
%{owner} variable, filled per project (empty by default). All labels are
Simplified Chinese + English.

标题语意(ISO 7200 主标题 + 补充标题):图名 = %{projecttitle}(项目标题,
全项目每页一致);分页图名 = %{title}(每页自己的标题)。

Variables — built-ins: %{projecttitle} %{title} %{author} %{date} %{indexrev}
%{folio}; custom via diagram <properties>: %{owner} %{techref} %{checked-by}
%{approved-by} %{doc-type} %{doc-status} %{doc-id} %{remarks} rev{n}-*.
"""
import xml.etree.ElementTree as ET
from pathlib import Path

NAME = "iso7200_a3_zhcn"
ROOT_DIR = Path(__file__).resolve().parents[1]
OUT = ROOT_DIR / "data" / "titleblocks" / f"{NAME}.titleblock"
# 同步安装到 QET「公司图框」集合(若该目录存在),GUI 手动绘图也能选到。
COMPANY_TB_DIR = (Path.home() / "Library/Application Support/QElectroTech"
                  "/QElectroTech/titleblocks-company")
COMPANY_NAME = "ISO7200-A3-横式"

# 左区修订记录表 6 栏:版次40|日期50|座标50|修改内容r100%(吃掉剩余宽)
# |修改80|核准80。右侧 8 个栏位一律 120px(上下两层共用格线)。
COLS = "40;50;50;r100%;80;80;" + ";".join(["120"] * 8)
REV_ROWS = 6   # 修订记录表的资料列数(版次 A~F)
# 列高 16px:上层 48px(标签16+值32)+ 下层 64px = 112px
# = 表头+6 列修订记录(7 x 16)
ROWS = ";".join(["16"] * 7)   # 7 x 16 px = 112 px

LBL = 8   # label font


LBL_BG = "#d9d9d9"     # 栏位标签底色(浅灰)


def field(row, col, rowspan, colspan, text, fontsize=10, align="center",
          valign="center", name="", bgcolor=""):
    return (row, col, rowspan, colspan, text, fontsize, align, valign,
            name, bgcolor)


CELLS = [
    # ── 左区:修订记录表(表头 + 6 数据行),col 0-5 ──────────────
    # 每列绑「不同」变数 rev{n}-*,可累积完整修订历史(而非只显示当前
    # 版次的单一组值);位置栏记录本次修改在图面的座标/区域。
    field(0, 0, 1, 1, "版次 Rev.", LBL, bgcolor=LBL_BG),
    field(0, 1, 1, 1, "日期 Date", LBL, bgcolor=LBL_BG),
    field(0, 2, 1, 1, "坐标 Coord.", LBL, bgcolor=LBL_BG),
    field(0, 3, 1, 1, "修改内容 Description of revision", LBL, bgcolor=LBL_BG),
    field(0, 4, 1, 1, "修改 By", LBL, bgcolor=LBL_BG),
    field(0, 5, 1, 1, "核准 Appd", LBL, bgcolor=LBL_BG),
    *[f for n in range(1, REV_ROWS + 1) for f in (
        field(n, 0, 1, 1, f"%{{rev{n}-idx}}", 8),
        field(n, 1, 1, 1, f"%{{rev{n}-date}}", 8),
        field(n, 2, 1, 1, f"%{{rev{n}-zone}}", 8),
        field(n, 3, 1, 1, f"%{{rev{n}-desc}}", 8, "left"),
        field(n, 4, 1, 1, f"%{{rev{n}-by}}", 8),
        field(n, 5, 1, 1, f"%{{rev{n}-appd}}", 8))],

    # ── 上层 8 栏位(每栏 120px),col 6-13 ─────────────────────
    field(0, 6, 1, 1, "修订索引 Revision index", LBL, "center", bgcolor=LBL_BG),
    field(0, 7, 1, 1, "文件类别 Document type", LBL, "center", bgcolor=LBL_BG),
    field(0, 8, 1, 1, "技术参考 Technical reference", LBL, "center", bgcolor=LBL_BG),
    field(0, 9, 1, 1, "绘制 Created by", LBL, "center", bgcolor=LBL_BG),
    field(0, 10, 1, 1, "审核 Checked by", LBL, "center", bgcolor=LBL_BG),
    field(0, 11, 1, 1, "核准 Approved by", LBL, "center", bgcolor=LBL_BG),
    field(0, 12, 1, 1, "文件状态 Document status", LBL, "center", bgcolor=LBL_BG),
    field(0, 13, 1, 1, "发行日期 Date of issue", LBL, "center", bgcolor=LBL_BG),
    field(1, 6, 2, 1, "%{indexrev}", 10),
    field(1, 7, 2, 1, "%{doc-type}", 10),
    field(1, 8, 2, 1, "%{techref}", 10),
    field(1, 9, 2, 1, "%{author}", 10, "center", "center", "author"),
    field(1, 10, 2, 1, "%{checked-by}", 10),
    field(1, 11, 2, 1, "%{approved-by}", 10),
    field(1, 12, 2, 1, "%{doc-status}", 10),
    field(1, 13, 2, 1, "%{date}", 10, "center", "center", "date"),

    # ── 下层,col 6-13 ────────────────────────────────────────
    # 所有者:标签 + 3 行高的值格,内容由 %{owner} 按项目填写(默认空)
    field(3, 6, 1, 2, "所有者 Owner", LBL, "center", bgcolor=LBL_BG),
    field(4, 6, 3, 2, "%{owner}", 12),
    # col8-9:文件编号 + 图名 上下堆叠(各一列)
    field(3, 8, 1, 2, "文件识别号 Identification number", LBL, "center", bgcolor=LBL_BG),
    field(4, 8, 1, 2, "%{doc-id}", 11),
    field(5, 8, 1, 2, "图名 Title", LBL, "center", bgcolor=LBL_BG),
    field(6, 8, 1, 2, "%{projecttitle}", 10, "center", "center", "projecttitle"),
    # col10-11:分页图名 占满 4 列高(标签 + 3 列值)
    field(3, 10, 1, 2, "分页图名 Supplementary title", LBL, "center", bgcolor=LBL_BG),
    field(4, 10, 3, 2, "%{title}", 10, "center", "center", "title"),
    # col12 / col13:图幅、页次(原位不动)
    field(3, 12, 1, 1, "图幅 Size", LBL, "center", bgcolor=LBL_BG),
    field(4, 12, 1, 1, "A3", 10),
    field(3, 13, 1, 1, "页次 Sheet", LBL, "center", bgcolor=LBL_BG),
    field(4, 13, 1, 1, "%{folio}", 10, "center", "center", "folio"),
    # col12-13:备注(原位不动)
    field(5, 12, 1, 2, "备注 Remarks", LBL, "center", bgcolor=LBL_BG),
    field(6, 12, 1, 2, "%{remarks}", 10),
]


def build_tree(template_name: str) -> ET.Element:
    root = ET.Element("titleblocktemplate", {"name": template_name})
    ET.SubElement(root, "information").text = (
        "Neutral ISO 7200 A3 full-width title block (Simplified Chinese), "
        "generated by tools/gen_titleblock.py")
    grid = ET.SubElement(root, "grid", {"cols": COLS, "rows": ROWS})

    for (row, col, rowspan, colspan, text, fontsize, align, valign,
         name, bgcolor) in CELLS:
        if text.startswith("LOGO:"):
            f = ET.SubElement(grid, "logo", {
                "row": str(row), "col": str(col),
                "resource": text[len("LOGO:"):],
            })
        else:
            f = ET.SubElement(grid, "field", {
                "row": str(row), "col": str(col),
                "fontsize": str(fontsize), "align": align, "valign": valign,
                "displaylabel": "false", "hadjust": "true", "name": name,
            })
        if bgcolor:
            f.set("bgcolor", bgcolor)
        # QET span semantics: number of EXTRA cells covered
        if rowspan > 1:
            f.set("rowspan", str(rowspan - 1))
        if colspan > 1:
            f.set("colspan", str(colspan - 1))
        if f.tag == "logo":
            continue
        value = ET.SubElement(f, "value")
        ET.SubElement(value, "translation", {"lang": "en"}).text = text
        label = ET.SubElement(f, "label")
        ET.SubElement(label, "translation", {"lang": "en"}).text = ""
    return root


def write_tree(root: ET.Element, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree := ET.ElementTree(root))
    tree.write(path, encoding="utf-8", xml_declaration=False)
    print(f"wrote {path}")


def main() -> None:
    # tracked repo copy (used by the MCP qet_apply_titleblock tool)
    write_tree(build_tree(NAME), OUT)
    # company-collection copy so it shows under QET's「公司图框」
    if COMPANY_TB_DIR.exists():
        write_tree(build_tree(COMPANY_NAME),
                   COMPANY_TB_DIR / f"{COMPANY_NAME}.titleblock")


if __name__ == "__main__":
    main()
