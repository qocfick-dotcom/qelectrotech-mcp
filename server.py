#!/usr/bin/env python3
"""qet-mcp — MCP stdio server letting an AI draw QElectroTech schematics.

Zero-dependency implementation of the MCP stdio transport (newline-delimited
JSON-RPC 2.0), so it runs on the system Python 3.9. Tools are thin adapters
over qet_xml (file authoring) and the QET fork's --cli-* commands
(render / validate / netlist).

Configuration (env):
  QET_BINARY        path to qelectrotech executable (with --cli support)
  QET_ELEMENTS_DIR  root of the .elmt library used by qet_search_elements
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from math import hypot
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qet_xml import ElementDefinition, QetProject  # noqa: E402
from qet_xml import index as elmt_index  # noqa: E402
from qet_xml.model import FOLIO_A3_LANDSCAPE  # noqa: E402
from qet_rpc import ping as rpc_ping, scene_snapshot as rpc_scene_snapshot  # noqa: E402
from qet_review import (points_to_segments, preview_route, review_snapshot,
                        snapshot_folio, suggest_route)  # noqa: E402
from qet_review.transactions import TransactionManager  # noqa: E402
from qet_semantic import extract_project as extract_semantic_project  # noqa: E402
from qet_semantic import bind_io_records, parse_io_list  # noqa: E402
from qet_semantic import review_project as review_semantic_project  # noqa: E402
from qet_layout import plan_folio as plan_semantic_folio  # noqa: E402
from qet_layout import render_svg as render_layout_svg  # noqa: E402
from qet_layout import review_plan as review_layout_plan  # noqa: E402

ROOT = Path(__file__).resolve().parent
TITLEBLOCK_FILE = ROOT / "data" / "titleblocks" / "iso7200_a3_zhcn.titleblock"
# QET company titleblock collection: the user maintains templates there with
# the QET template editor; it is the source of truth (data/ is only a fallback)
_QET_USER_DIR = (Path(os.environ.get("APPDATA", Path.home())) / "QElectroTech/QElectroTech"
                 if sys.platform == "win32" else
                 Path.home() / "Library/Application Support/QElectroTech/QElectroTech")
COMPANY_TB_DIR = Path(os.environ.get(
    "QET_COMPANY_TB_DIR", _QET_USER_DIR / "titleblocks-company"))
QET_BINARY = Path(os.environ.get(
    "QET_BINARY", ROOT.parent / "QET-qeletrotech/build/qelectrotech.app/Contents/MacOS/qelectrotech"))
ELEMENTS_DIR = Path(os.environ.get(
    "QET_ELEMENTS_DIR", ROOT.parent / "QET-qeletrotech/elements"))
# user's company element collection (QET writes it here on macOS)
COMPANY_DIR = Path(os.environ.get(
    "QET_COMPANY_DIR", _QET_USER_DIR / "elements-company"))

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "qet-mcp", "version": "0.4.0"}

_current_project: "Path | None" = None  # file-first: state lives on disk
_gui_revision: "str | None" = None
_transactions = TransactionManager()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _project() -> QetProject:
    if _current_project is None:
        raise RuntimeError("no project open — call qet_new_project or "
                           "qet_open_project first")
    return QetProject.open(_current_project)


def _disk_revision() -> str:
    if _current_project is None or not _current_project.is_file():
        return ""
    digest = hashlib.sha256()
    with _current_project.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _save(prj: QetProject) -> None:
    global _gui_revision
    prj.save(_current_project)
    _gui_revision = None


def _find_instance(diagram, ref: str):
    """Resolve an element instance by label (e.g. '-B1') or uuid."""
    for inst in diagram.elements:
        if ref in (inst.label, inst.uuid):
            return inst
    raise KeyError(f"no element with label/uuid {ref!r} "
                   f"(have: {[e.label or e.uuid for e in diagram.elements]})")


def _terminals_info(definition: ElementDefinition):
    return [{"index": i, "name": t.name, "uuid": t.uuid, "x": t.x, "y": t.y,
             "orientation": t.orientation}
            for i, t in enumerate(definition.terminals)]


def _run_cli(*args: str) -> dict:
    proc = subprocess.run(
        [str(QET_BINARY), *args],
        capture_output=True, text=True, timeout=180)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(
            f"qet-cli produced no JSON (exit {proc.returncode}): "
            f"{proc.stdout[:400]} / stderr: {proc.stderr[-400:]}")


def _element_names(path: Path) -> "dict[str, str]":
    try:
        import xml.etree.ElementTree as ET
        dom = ET.fromstring(path.read_text(encoding="utf-8"))
        return {n.get("lang", "?"): n.text or ""
                for n in dom.iter("name") if n.tag == "name"}
    except Exception:
        return {}


_index_cache: "dict | None" = None
_synonyms: "dict | None" = None
_aliases: "dict | None" = None


def _index() -> dict:
    global _index_cache
    if _index_cache is None:
        _index_cache = elmt_index.load_index(
            ELEMENTS_DIR, ROOT / ".cache" / "elements_index.json")
    return _index_cache


def _load_data(name: str) -> dict:
    try:
        return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _get_synonyms() -> dict:
    global _synonyms
    if _synonyms is None:
        _synonyms = _load_data("synonyms.json")
    return _synonyms


def _get_aliases() -> dict:
    global _aliases
    if _aliases is None:
        _aliases = {k: v for k, v in _load_data("aliases.json").items()
                    if not k.startswith("_")}
    return _aliases


def _alias_hits(query: str) -> "list[dict]":
    q = query.lower()
    hits = []
    for role, info in _get_aliases().items():
        haystack = (role + " " + info.get("zh", "")).lower()
        if all(tok in haystack for tok in q.split()):
            hits.append({"alias": role, "path": info["path"],
                         "terminals_note": info.get("terminals", ""),
                         "verified": info.get("verified", False)})
    return hits


GUIDE_TOPICS = {
    "guide": "docs/AI-GUIDE.md",
    "iec": "docs/QET绘图规范_IEC_AI执行版_3.md",
    "pdf_replica": "docs/PDF-REPLICA-PLAYBOOK.md",
    "compare_loop": "docs/COMPARE-LOOP.md",
    "layout": "docs/WHOLE-PAGE-LAYOUT.md",
    "review": "docs/REVIEW-TRANSACTIONS.md",
    "ir": "docs/ELECTRICAL-IR.md",
    "parts": "docs/QET-PARTS-WORKFLOW.md",
}


def _instructions() -> str:
    try:
        return (ROOT / "data" / "mcp_instructions.md").read_text(encoding="utf-8")
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# tools
# --------------------------------------------------------------------------- #

def tool_guide(topic: str = "guide", section: int = -1) -> dict:
    if topic not in GUIDE_TOPICS:
        raise ValueError(f"unknown topic {topic!r}; choose from {sorted(GUIDE_TOPICS)}")
    text = (ROOT / GUIDE_TOPICS[topic]).read_text(encoding="utf-8")
    parts = re.split(r"(?m)^(?=## )", text)
    head, sections = parts[0], parts[1:]
    toc = [s.splitlines()[0][3:].strip() for s in sections]
    if section < 0:
        if len(text) <= 12000:
            return {"topic": topic, "text": text}
        return {"topic": topic, "intro": head, "sections": toc,
                "hint": "call again with section=<number in the heading>"}
    for s, title in zip(sections, toc):
        if re.match(rf"{section}\b", title):
            return {"topic": topic, "section": title, "text": s}
    raise ValueError(f"section {section} not found; sections: {toc}")


def tool_new_project(path: str, title: str = "") -> dict:
    global _current_project, _gui_revision
    prj = QetProject.new(title or Path(path).stem)
    _current_project = Path(path).expanduser().resolve()
    _gui_revision = None
    _current_project.parent.mkdir(parents=True, exist_ok=True)
    prj.save(_current_project)
    return {"project": str(_current_project), "title": prj.title}


def tool_open_project(path: str) -> dict:
    global _current_project, _gui_revision
    p = Path(path).expanduser().resolve()
    prj = QetProject.open(p)          # raises if unreadable
    _current_project = p
    _gui_revision = None
    return {
        "project": str(p), "title": prj.title,
        "folios": [{"index": i, "title": d.attrs.get("title", ""),
                    "elements": len(d.elements),
                    "conductors": len(d.conductors)}
                   for i, d in enumerate(prj.diagrams)],
    }


def tool_search_elements(query: str, limit: int = 12,
                         min_terminals: int = 0) -> dict:
    records = elmt_index.search(_index(), query, _get_synonyms(),
                                limit=limit, min_terminals=min_terminals)
    hits = [{
        "path": r["path"],
        "name_en": r["names"].get("en", ""),
        "name_zh": r["names"].get("zh", ""),
        "terminals": [{"index": i, "name": t["name"], "x": t["x"],
                       "y": t["y"], "orientation": t["orientation"]}
                      for i, t in enumerate(r["terminals"])],
        "pitch": r["pitch"],
    } for r in records]
    return {"query": query,
            "aliases": _alias_hits(query),   # curated, verified roles first
            "hits": hits}


def tool_list_categories(prefix: str = "") -> dict:
    return elmt_index.categories(_index(), prefix)


def tool_list_aliases() -> dict:
    return {"aliases": [{"role": k, **v} for k, v in _get_aliases().items()]}


def tool_describe_element(elmt_path: str) -> dict:
    path = (ELEMENTS_DIR / elmt_path) if not Path(elmt_path).is_absolute() \
        else Path(elmt_path)
    definition = ElementDefinition.load(path)
    dom = definition.dom
    return {
        "path": elmt_path,
        "names": _element_names(path),
        "size": {"width": int(dom.get("width", "0")),
                 "height": int(dom.get("height", "0")),
                 "hotspot_x": int(dom.get("hotspot_x", "0")),
                 "hotspot_y": int(dom.get("hotspot_y", "0"))},
        "terminals": _terminals_info(definition),
    }


def tool_place_element(elmt_path: str, x: float, y: float, label: str = "",
                       orientation: int = 0, folio: int = 0) -> dict:
    path = (ELEMENTS_DIR / elmt_path) if not Path(elmt_path).is_absolute() \
        else Path(elmt_path)
    prj = _project()
    inst = prj.diagram(folio).place_element(
        path, x=x, y=y, label=label, orientation=orientation)
    _save(prj)
    return {"uuid": inst.uuid, "label": inst.label,
            "terminals": _terminals_info(inst.definition)}


def tool_draw_conductor(from_element: str, from_terminal: str,
                        to_element: str, to_terminal: str, num: str = "",
                        color: str = "", path: "list | None" = None,
                        folio: int = 0) -> dict:
    prj = _project()
    d = prj.diagram(folio)
    a = _find_instance(d, from_element).terminal(from_terminal)
    b = _find_instance(d, to_element).terminal(to_terminal)
    props = {"num": num}
    if color:
        props["color"] = color
    route = [(seg[0], float(seg[1])) for seg in path] if path else None
    d.connect(a, b, path=route, **props)
    _save(prj)
    return {"from": {"element": a.element_uuid, "terminal": a.terminal.uuid},
            "to": {"element": b.element_uuid, "terminal": b.terminal.uuid},
            "num": num}


def tool_set_label(element: str, label: str, folio: int = 0) -> dict:
    prj = _project()
    inst = _find_instance(prj.diagram(folio), element)
    old = inst.label
    inst.set_label(label)
    _save(prj)
    return {"uuid": inst.uuid, "old_label": old, "label": label}


def tool_move_element(element: str, x: float, y: float,
                      folio: int = 0) -> dict:
    prj = _project()
    inst = _find_instance(prj.diagram(folio), element)
    inst.x, inst.y = x, y
    _save(prj)
    return {"uuid": inst.uuid, "label": inst.label, "x": x, "y": y}


def tool_rotate_element(element: str, orientation: int,
                        folio: int = 0) -> dict:
    prj = _project()
    inst = _find_instance(prj.diagram(folio), element)
    inst.orientation = orientation % 4
    _save(prj)
    return {"uuid": inst.uuid, "label": inst.label,
            "orientation": inst.orientation}


def tool_delete_element(element: str, folio: int = 0) -> dict:
    prj = _project()
    d = prj.diagram(folio)
    inst = _find_instance(d, element)
    removed = d.remove_element(inst)
    _save(prj)
    return {"deleted": inst.label or inst.uuid,
            "conductors_removed": removed}


def tool_add_diagram(title: str = "") -> dict:
    prj = _project()
    d = prj.add_diagram(title)
    from qet_xml.model import FOLIO_A3_LANDSCAPE
    d.attrs.update(FOLIO_A3_LANDSCAPE)
    _save(prj)
    return {"folio_index": len(prj.diagrams) - 1, "title": title,
            "folios": len(prj.diagrams)}


def tool_set_folio_title(folio: int, title: str = "", doc_type: str = "",
                         doc_id: str = "") -> dict:
    """Set one folio's 分页图名 (%title), its 文件类别/DCC (%doc-type, e.g.
    '&EFS 电路图'), and/or 文件识别号 (%doc-id). Targets a single page (unlike
    qet_apply_titleblock which fills all folios identically). Normally set
    title + doc_type per page, then call qet_auto_docid to number doc-ids."""
    prj = _project()
    d = prj.diagrams[folio]
    if title:
        d.attrs["title"] = title
    if doc_type:
        d.properties["doc-type"] = doc_type
    if doc_id:
        d.properties["doc-id"] = doc_id
    _save(prj)
    return {"folio": folio, "title": d.attrs.get("title", ""),
            "doc_type": d.properties.get("doc-type", ""),
            "doc_id": d.properties.get("doc-id", "")}


def tool_auto_docid(project_no: str) -> dict:
    """Regenerate every folio's 文件识别号 (%doc-id) from the project number
    and each folio's 文件类别/DCC (%doc-type): doc-id = <project_no>-<DCC>-nn,
    where the DCC is the '&XXX' code in doc-type and nn counts per DCC in
    folio order (01, 02…). Folios with no DCC (cover/index) get just the
    project number. Idempotent — re-run whenever a folio's doc-type changes
    or after re-applying the titleblock."""
    prj = _project()
    counters: "dict[str, int]" = {}
    assigned = []
    for i, d in enumerate(prj.diagrams):
        m = re.search(r"&\w+", d.properties.get("doc-type", ""))
        if m:
            dcc = m.group(0)
            counters[dcc] = counters.get(dcc, 0) + 1
            doc_id = f"{project_no}-{dcc}-{counters[dcc]:02d}"
        else:
            dcc, doc_id = "", project_no
        d.properties["doc-id"] = doc_id
        assigned.append({"folio": i, "dcc": dcc, "doc_id": doc_id})
    _save(prj)
    return {"project_no": project_no, "folios": len(assigned),
            "assigned": assigned}


def tool_auto_designate(prefix_map: "dict | None" = None,
                        only_unlabelled: bool = True,
                        folio: int = 0) -> dict:
    """Assign IEC 81346 designations (-<letter><seq>) by category.

    Conservative by default: only numbers un-labelled elements, so existing
    cross-references (parts already sharing -KM1) are never broken. The
    class letter comes from the element's prefix (or prefix_map override
    keyed by embed path). Sequence continues past designations already in
    use for that letter.
    """
    prefix_map = prefix_map or {}
    prj = _project()
    d = prj.diagram(folio)
    counters: "dict[str, int]" = {}
    for e in d.elements:
        m = re.match(r"^-([A-Z]+)(\d+)", e.label or "")
        if m:
            counters[m.group(1)] = max(counters.get(m.group(1), 0),
                                       int(m.group(2)))
    assigned = []
    for e in d.elements:
        if only_unlabelled and e.label:
            continue
        letter = prefix_map.get(e.definition.embed_path) or e.prefix or "E"
        letter = letter.upper()
        counters[letter] = counters.get(letter, 0) + 1
        new = f"-{letter}{counters[letter]}"
        e.set_label(new)
        assigned.append({"uuid": e.uuid, "label": new,
                         "type": e.definition.embed_path})
    _save(prj)
    return {"assigned": assigned, "count": len(assigned)}


def _resolve_wire(d, from_element, from_terminal, to_element, to_terminal):
    a = _find_instance(d, from_element).terminal(from_terminal)
    b = _find_instance(d, to_element).terminal(to_terminal)
    c = d.find_conductor(a, b)
    if c is None:
        raise KeyError(f"no conductor between {from_element}:{from_terminal} "
                       f"and {to_element}:{to_terminal}")
    return c


def tool_set_wire(from_element: str, from_terminal: str, to_element: str,
                  to_terminal: str, num: "str | None" = None,
                  color: str = "", folio: int = 0) -> dict:
    """Change an existing conductor's wire number and/or colour."""
    prj = _project()
    c = _resolve_wire(prj.diagram(folio), from_element, from_terminal,
                      to_element, to_terminal)
    if num is not None:
        c.props["num"] = str(num)
    if color:
        c.props["color"] = color
    _save(prj)
    return {"num": c.props.get("num", ""), "color": c.props.get("color", "")}


def tool_delete_wire(from_element: str, from_terminal: str, to_element: str,
                     to_terminal: str, folio: int = 0) -> dict:
    prj = _project()
    d = prj.diagram(folio)
    c = _resolve_wire(d, from_element, from_terminal, to_element, to_terminal)
    d.conductors.remove(c)
    _save(prj)
    return {"deleted": True, "remaining": len(d.conductors)}


def tool_auto_xref(folio: int = 0) -> dict:
    """Cross-reference parts sharing a designation (link each contact to
    its coil of the same label). QET then shows the coil's contact table
    and each contact's parent reference. Run after placing all parts."""
    prj = _project()
    result = prj.diagram(folio).auto_xref()
    _save(prj)
    return result


def tool_list_content(folio: int = 0) -> dict:
    d = _project().diagram(folio)
    return {
        "elements": [{"uuid": e.uuid, "label": e.label,
                      "type": e.definition.embed_path,
                      "x": e.x, "y": e.y, "orientation": e.orientation}
                     for e in d.elements],
        "conductors": [{"element1": c.element1, "terminal1": c.terminal1,
                        "element2": c.element2, "terminal2": c.terminal2,
                        "num": c.props.get("num", "")}
                       for c in d.conductors],
    }


def tool_render(folio: int = 0, width: int = 1200) -> "list":
    out = Path(tempfile.mkstemp(suffix=".png", prefix="qet_render_")[1])
    result = _run_cli("--cli-render", str(_current_project),
                      "--out", str(out), "--folio", str(folio),
                      "--width", str(width))
    if not result.get("ok"):
        raise RuntimeError(f"render failed: {result}")
    data = base64.b64encode(out.read_bytes()).decode("ascii")
    out.unlink(missing_ok=True)
    return [
        {"type": "text", "text": json.dumps(result["rendered"])},
        {"type": "image", "data": data, "mimeType": "image/png"},
    ]


def tool_netlist() -> dict:
    return _run_cli("--cli-netlist", str(_current_project))


def tool_validate() -> dict:
    return _run_cli("--cli-validate", str(_current_project))


def tool_gui_ping() -> dict:
    """Check whether QElectroTech GUI is running and RPC is reachable."""
    try:
        return rpc_ping()
    except (ConnectionError, OSError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc)}


def tool_gui_reload(path: str = "") -> dict:
    """Reload .qet in GUI; launch QET with the project if GUI/RPC is offline."""
    global _gui_revision
    from workspace.gui import ensure_gui_project

    target = path or (str(_current_project) if _current_project else "")
    if not target:
        raise RuntimeError("no project path — open a project or pass path=")
    result = ensure_gui_project(Path(target).expanduser().resolve())
    synchronized_actions = {"reload", "launch_and_reload"}
    if result.get("ok") and result.get("action") in synchronized_actions:
        _gui_revision = _disk_revision()
        result["scene_sync"] = "synchronized"
        result["document_revision"] = _gui_revision
    else:
        _gui_revision = None
        result["scene_sync"] = "unknown"
    return result


def tool_scene_snapshot(folio: int = 0) -> dict:
    """Prefer final GUI geometry; fall back to an explicit XML estimate."""
    disk_revision = _disk_revision()
    try:
        result = rpc_scene_snapshot(
            int(folio),
            str(_current_project) if _current_project else "",
        )
        if _gui_revision and _gui_revision == disk_revision:
            result["scene_sync"] = "synchronized"
        else:
            result["scene_sync"] = "unknown"
            result["sync_warning"] = (
                "GUI scene revision is not confirmed. Call qet_gui_reload "
                "before treating geometry as the latest saved document."
            )
        result["document_revision"] = disk_revision
        return result
    except (ConnectionError, OSError, RuntimeError, ValueError) as exc:
        result = snapshot_folio(_project().diagram(folio), folio)
        result["fallback_reason"] = str(exc)
        result["scene_sync"] = "disk_fallback"
        result["document_revision"] = disk_revision
        return result


def tool_review_folio(folio: int = 0, clearance: float = 5.0,
                      max_bends: int = 4) -> dict:
    """Run deterministic geometry checks and return actionable findings."""
    return review_snapshot(
        tool_scene_snapshot(folio),
        clearance=float(clearance),
        max_bends=int(max_bends),
    )


def tool_review_project(clearance: float = 5.0,
                        max_bends: int = 4) -> dict:
    """Review every folio and retain per-folio actionable findings."""
    folios = [
        tool_review_folio(
            index,
            clearance=float(clearance),
            max_bends=int(max_bends),
        )
        for index, _diagram in enumerate(_project().diagrams)
    ]
    return {
        "source": (
            folios[0]["source"] if folios and
            all(item["source"] == folios[0]["source"] for item in folios)
            else "mixed"
        ),
        "summary": {
            "passed": all(item["summary"]["passed"] for item in folios),
            "folios": len(folios),
            "errors": sum(item["summary"]["errors"] for item in folios),
            "warnings": sum(item["summary"]["warnings"] for item in folios),
            "findings": sum(item["summary"]["findings"] for item in folios),
        },
        "folios": folios,
    }


def tool_semantic_extract(folio: int = -1) -> dict:
    """Extract a stable, tool-neutral electrical IR from the QET project."""
    selected = None if int(folio) < 0 else [int(folio)]
    model = extract_semantic_project(
        _project(),
        source_path=str(_current_project) if _current_project else "",
        folios=selected,
    )
    result = model.to_dict()
    result["document_revision"] = _disk_revision()
    return result


def tool_semantic_review(folio: int = -1) -> dict:
    """Run conservative semantic/ERC checks independently of page geometry."""
    selected = None if int(folio) < 0 else [int(folio)]
    model = extract_semantic_project(
        _project(),
        source_path=str(_current_project) if _current_project else "",
        folios=selected,
    )
    result = review_semantic_project(model)
    result["document_revision"] = _disk_revision()
    result["scope"] = {"folio": int(folio)}
    return result


def tool_semantic_export(output_path: str, folio: int = -1) -> dict:
    """Write the electrical IR as deterministic UTF-8 JSON."""
    target = Path(output_path).expanduser().resolve()
    if target.suffix.lower() != ".json":
        raise ValueError("semantic export path must end with .json")
    selected = None if int(folio) < 0 else [int(folio)]
    model = extract_semantic_project(
        _project(),
        source_path=str(_current_project) if _current_project else "",
        folios=selected,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(model.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "ok": True,
        "path": str(target),
        "schema": model.schema,
        "folios": len(model.folios),
        "devices": len(model.devices),
        "ports": len(model.ports),
        "plc_channels": len(model.plc_channels),
        "connections": len(model.connections),
        "nets": len(model.nets),
        "document_revision": _disk_revision(),
    }


def tool_import_io_list(path: str, folio: int = -1,
                        include_records: bool = True) -> dict:
    """Normalize a legacy IO list and report deterministic QET port binding."""
    parsed = parse_io_list(path)
    selected = None if int(folio) < 0 else [int(folio)]
    model = extract_semantic_project(
        _project(),
        source_path=str(_current_project) if _current_project else "",
        folios=selected,
    )
    result = {
        "source": parsed["source"],
        "io_summary": parsed["summary"],
        "duplicates": parsed["duplicates"],
        "invalid": parsed["invalid"],
        "binding": bind_io_records(model, parsed),
        "scope": {"folio": int(folio)},
        "document_revision": _disk_revision(),
        "mutated": False,
    }
    if include_records:
        result["records"] = parsed["records"]
    return result


def _layout_plan(folio: int, archetype: str, width: float,
                 height: float):
    model = extract_semantic_project(
        _project(),
        source_path=str(_current_project) if _current_project else "",
        folios=[int(folio)],
    )
    return plan_semantic_folio(
        model, int(folio), archetype=archetype or "auto",
        width=float(width), height=float(height),
    )


def tool_plan_layout(folio: int = 0, archetype: str = "auto",
                     width: float = 1600.0,
                     height: float = 900.0) -> dict:
    """Return a non-mutating whole-page macro layout plan."""
    plan = _layout_plan(folio, archetype, width, height)
    result = plan.to_dict()
    result["review"] = review_layout_plan(plan)
    result["document_revision"] = _disk_revision()
    return result


def tool_review_layout(folio: int = 0, archetype: str = "auto",
                       width: float = 1600.0,
                       height: float = 900.0) -> dict:
    """Plan and validate page coverage, bounds, overlaps and PLC lanes."""
    plan = _layout_plan(folio, archetype, width, height)
    result = review_layout_plan(plan)
    result["plan_summary"] = {
        "zones": len(plan.zones),
        "placements": len(plan.placements),
        "port_lanes": len(plan.port_lanes),
        "corridors": len(plan.corridors),
        "constraints": len(plan.constraints),
    }
    result["document_revision"] = _disk_revision()
    return result


def tool_preview_layout(folio: int = 0, archetype: str = "auto",
                        width: float = 1600.0,
                        height: float = 900.0) -> list:
    """Render the proposed macro layout without touching the QET document."""
    plan = _layout_plan(folio, archetype, width, height)
    review = review_layout_plan(plan)
    svg = render_layout_svg(plan).encode("utf-8")
    return [
        {
            "type": "text",
            "text": json.dumps({
                "schema": plan.schema,
                "folio": plan.folio,
                "archetype": plan.archetype,
                "placements": len(plan.placements),
                "port_lanes": len(plan.port_lanes),
                "review": review["summary"],
                "non_mutating": True,
            }, ensure_ascii=False),
        },
        {
            "type": "image",
            "data": base64.b64encode(svg).decode("ascii"),
            "mimeType": "image/svg+xml",
        },
    ]


def tool_apply_layout(folio: int = 0, archetype: str = "auto",
                      width: float = 1600.0,
                      height: float = 900.0,
                      expected_revision: str = "",
                      apply: bool = False) -> dict:
    """Preview or transactionally save a reviewed macro layout."""
    plan = _layout_plan(folio, archetype, width, height)
    review = review_layout_plan(plan)
    preview = {
        "schema": plan.schema,
        "folio": plan.folio,
        "archetype": plan.archetype,
        "placements": len(plan.placements),
        "review": review,
        "document_revision": _disk_revision(),
    }
    if not apply:
        return {
            "applied": False,
            "preview_only": True,
            "plan": plan.to_dict(),
            "review": review,
            "document_revision": _disk_revision(),
            "next": (
                "begin a transaction, synchronize the GUI, then call again "
                "with expected_revision and apply=true"
            ),
        }
    if not review["summary"]["passed"]:
        return {
            "applied": False,
            "reason": "layout plan failed deterministic review",
            "preview": preview,
        }
    if not _transactions.active:
        return {
            "applied": False,
            "reason": "active transaction required; call qet_transaction_begin",
            "preview": preview,
        }
    if not expected_revision:
        return {
            "applied": False,
            "reason": "expected_revision is required for layout mutation",
            "preview": preview,
        }
    snapshot = tool_scene_snapshot(folio)
    if snapshot["source"] != "qet_gui_scene":
        return {
            "applied": False,
            "reason": "exact GUI scene required for layout mutation",
            "preview": preview,
        }
    if snapshot["scene_sync"] != "synchronized":
        return {
            "applied": False,
            "reason": "GUI scene is not synchronized; call qet_gui_reload",
            "preview": preview,
        }
    if expected_revision != snapshot["document_revision"]:
        return {
            "applied": False,
            "reason": "document revision changed since layout planning",
            "expected_revision": expected_revision,
            "actual_revision": snapshot["document_revision"],
            "preview": preview,
        }

    project = _project()
    diagram = project.diagram(int(folio))
    by_id = {item.uuid: item for item in diagram.elements}
    moved = []
    for placement in plan.placements:
        element = by_id.get(placement.device_id)
        if element is None:
            raise KeyError(
                f"planned element disappeared from XML: {placement.device_id}")
        old = [element.x, element.y]
        element.x, element.y = placement.x, placement.y
        moved.append({
            "element": element.uuid,
            "label": element.label,
            "from": old,
            "to": [element.x, element.y],
        })
    # Explicit QET segment lengths are relative to terminal positions. Once
    # symbols move they are stale, so let QET recompute all affected routes.
    moved_ids = set(by_id)
    autorouted = 0
    for conductor in diagram.conductors:
        if (conductor.element1 in moved_ids or
                conductor.element2 in moved_ids):
            if conductor.path is not None:
                autorouted += 1
            conductor.path = None
    _save(project)
    return {
        "applied": True,
        "folio": int(folio),
        "archetype": plan.archetype,
        "moved": len(moved),
        "elements": moved,
        "conductors_reset_for_autoroute": autorouted,
        "previous_revision": expected_revision,
        "document_revision": _disk_revision(),
        "next": (
            "call qet_gui_reload, inspect qet_preview_layout and the actual "
            "qet_render, then qet_transaction_preview before commit"
        ),
    }


def tool_suggest_route(conductor_id: str, folio: int = 0,
                       grid: float = 10.0,
                       clearance: float = 5.0,
                       max_bends: int = 4) -> dict:
    """Plan and review a non-mutating orthogonal route candidate."""
    snapshot = tool_scene_snapshot(folio)
    if snapshot["source"] != "qet_gui_scene":
        return {
            "found": False,
            "conductor": conductor_id,
            "reason": "exact GUI scene required for route planning",
            "source": snapshot["source"],
            "scene_sync": snapshot["scene_sync"],
        }
    suggestion = suggest_route(
        snapshot,
        conductor_id,
        grid=float(grid),
        clearance=float(clearance),
    )
    if not suggestion["found"]:
        suggestion["scene_sync"] = snapshot["scene_sync"]
        return suggestion
    result = preview_route(
        snapshot,
        suggestion,
        lambda candidate: review_snapshot(
            candidate,
            clearance=float(clearance),
            max_bends=int(max_bends),
        ),
    )
    result["source"] = snapshot["source"]
    result["scene_sync"] = snapshot["scene_sync"]
    result["document_revision"] = snapshot["document_revision"]
    return result


def _normalized_uuid(value: str) -> str:
    return str(value).strip().strip("{}").lower()


def _xml_conductor_for_scene(diagram, scene_conductor: dict):
    wanted = {
        _normalized_uuid(scene_conductor["terminal1"]),
        _normalized_uuid(scene_conductor["terminal2"]),
    }
    for conductor in diagram.conductors:
        actual = {
            _normalized_uuid(conductor.terminal1),
            _normalized_uuid(conductor.terminal2),
        }
        if actual == wanted:
            return conductor
    raise KeyError(
        "scene conductor terminals are not present in the saved XML")


def tool_apply_route(conductor_id: str, points: list,
                     folio: int = 0,
                     expected_revision: str = "",
                     require_safe: bool = True,
                     clearance: float = 5.0,
                     max_bends: int = 4) -> dict:
    """Validate and save an explicitly supplied GUI route candidate."""
    snapshot = tool_scene_snapshot(folio)
    if snapshot["source"] != "qet_gui_scene":
        return {"applied": False, "reason": "exact GUI scene required"}
    if snapshot["scene_sync"] != "synchronized":
        return {
            "applied": False,
            "reason": "GUI scene is not synchronized; call qet_gui_reload",
        }
    if expected_revision and expected_revision != snapshot["document_revision"]:
        return {
            "applied": False,
            "reason": "document revision changed since route planning",
            "expected_revision": expected_revision,
            "actual_revision": snapshot["document_revision"],
        }

    scene_conductor = next(
        (item for item in snapshot["conductors"]
         if item["id"] == conductor_id),
        None,
    )
    if scene_conductor is None:
        raise KeyError(f"conductor not found: {conductor_id}")
    candidate_points = [
        [float(point[0]), float(point[1])] for point in points
    ]
    if len(candidate_points) < 2:
        raise ValueError("points must contain at least two positions")
    current_points = scene_conductor.get("points", [])
    if not current_points:
        raise ValueError("current GUI conductor has no route")
    for supplied, current, name in (
            (candidate_points[0], current_points[0], "start"),
            (candidate_points[-1], current_points[-1], "end")):
        if hypot(supplied[0] - current[0],
                 supplied[1] - current[1]) > 1.0:
            raise ValueError(
                f"candidate {name} does not match conductor endpoint")

    segments = points_to_segments(
        [tuple(point) for point in candidate_points])
    suggestion = {
        "found": True,
        "conductor": conductor_id,
        "points": candidate_points,
        "segments": segments,
        "bend_count": max(0, len(candidate_points) - 2),
    }
    preview = preview_route(
        snapshot,
        suggestion,
        lambda candidate: review_snapshot(
            candidate,
            clearance=float(clearance),
            max_bends=int(max_bends),
        ),
    )
    if require_safe and not preview["safe_candidate"]:
        return {
            "applied": False,
            "reason": "candidate route failed review gate",
            "preview": preview,
        }

    project = _project()
    conductor = _xml_conductor_for_scene(
        project.diagram(folio), scene_conductor)
    conductor.path = [
        (segment[0], float(segment[1])) for segment in segments
    ]
    _save(project)
    return {
        "applied": True,
        "conductor": conductor_id,
        "segments": segments,
        "preview": preview,
        "document_revision": _disk_revision(),
        "next": "call qet_gui_reload, then qet_transaction_preview",
    }


def tool_transaction_begin(folio: int = 0, clearance: float = 5.0,
                           max_bends: int = 4) -> dict:
    """Start a safe edit transaction and capture its review baseline."""
    if _current_project is None:
        raise RuntimeError("no project open")
    baseline = tool_review_folio(folio, clearance, max_bends)
    result = _transactions.begin(_current_project, baseline)
    result["folio"] = folio
    result["baseline"] = baseline["summary"]
    return result


def tool_transaction_preview(folio: int = 0, clearance: float = 5.0,
                             max_bends: int = 4) -> dict:
    """Compare current findings with the transaction baseline."""
    current = tool_review_folio(folio, clearance, max_bends)
    result = _transactions.preview(current)
    result["folio"] = folio
    result["scene_sync"] = current["scene_sync"]
    result["document_revision"] = current["document_revision"]
    if current["scene_sync"] != "synchronized":
        result["safe_to_commit"] = False
        result["sync_gate"] = {
            "passed": False,
            "reason": (
                "Final GUI geometry is not synchronized with the current "
                "document revision. Call qet_gui_reload, then preview again."
            ),
        }
    else:
        result["sync_gate"] = {"passed": True}
    return result


def tool_transaction_commit(folio: int = 0, clearance: float = 5.0,
                            max_bends: int = 4,
                            require_safe: bool = True) -> dict:
    """Commit the transaction, optionally enforcing a no-regression gate."""
    preview = tool_transaction_preview(folio, clearance, max_bends)
    if require_safe and not preview["safe_to_commit"]:
        return {
            "committed": False,
            "reason": "review gate rejected the transaction",
            "preview": preview,
        }
    result = _transactions.commit()
    result["preview"] = preview
    return result


def tool_transaction_rollback() -> dict:
    """Restore the exact project bytes captured at transaction begin."""
    global _gui_revision
    result = _transactions.rollback()
    _gui_revision = None
    return result


# --------------------------------------------------------------------------- #
# titleblock
# --------------------------------------------------------------------------- #

def _resolve_titleblock(template: str = "") -> Path:
    """Template source, in priority order: explicit file path > name in the
    QET company collection > sole/default company template > bundled data/
    copy.  The company collection is what the user edits inside QET, so it
    always wins over the copy shipped with qet-mcp."""
    if template:
        p = Path(template).expanduser()
        if p.is_file():
            return p
        p = COMPANY_TB_DIR / f"{template}.titleblock"
        if p.is_file():
            return p
        raise ValueError(
            f"titleblock '{template}' not found (checked file path and "
            f"{COMPANY_TB_DIR})")
    candidates = sorted(COMPANY_TB_DIR.glob("*.titleblock"))
    if len(candidates) == 1:
        return candidates[0]
    for c in candidates:  # several templates: prefer the company A3 one
        if "A3" in c.stem:
            return c
    return candidates[0] if candidates else TITLEBLOCK_FILE


def tool_apply_titleblock(title: str = "", doc_id: str = "",
                          subtitle: str = "", doc_type: str = "",
                          doc_status: str = "正式发行 Released",
                          author: str = "", indexrev: str = "A",
                          date: str = "", techref: str = "",
                          checked_by: str = "", approved_by: str = "",
                          remarks: str = "", owner: str = "", a3: bool = True,
                          template: str = "") -> dict:
    """Embed a titleblock template into every folio and fill it.

    `template` = template name in the QET company collection (or a file
    path); empty = the default company template.  qet-mcp does not keep
    its own authoritative copy: whatever the user edited in QET is used.

    Per ISO 7200: 图名 = %projecttitle (project-level, shown on every page)
    ← `title`; 补充图名 = %title (per-page) ← `subtitle`."""
    prj = _project()
    tb_file = _resolve_titleblock(template)
    prj.embed_titleblock(ET.fromstring(
        tb_file.read_text(encoding="utf-8")))
    if title:
        prj.title = title                 # 图名 (main title, project-level)
    attrs = {"author": author, "indexrev": indexrev,
             "date": date, "folio": "%id / %total"}
    if subtitle:
        attrs["title"] = subtitle          # 补充图名 (per-page title)
    # shared fields written to every folio (blanks too, so no %{...} shows)
    shared = {"techref": techref, "checked-by": checked_by,
              "approved-by": approved_by, "doc-status": doc_status,
              "remarks": remarks, "owner": owner}
    # doc-type (DCC) and doc-id are PER-FOLIO: only overwrite when a value is
    # given; otherwise just ensure the key exists, never clobber per-folio
    # values (so re-applying the titleblock keeps each page's DCC / doc-id)
    per_folio = {"doc-type": doc_type, "doc-id": doc_id}
    for d in prj.diagrams:
        if a3:
            d.attrs.update(FOLIO_A3_LANDSCAPE)
        d.attrs.update({k: v for k, v in attrs.items() if v})
        d.properties.update(shared)
        for k, v in per_folio.items():
            if v:
                d.properties[k] = v
            else:
                d.properties.setdefault(k, "")
        if not any(k.startswith("rev1-") for k in d.properties):
            d.set_revisions([])   # blank out rev1..6 placeholders
    _save(prj)
    return {"applied_to_folios": len(prj.diagrams), "title": title,
            "template": str(tb_file)}


def tool_set_revisions(revisions: list, folio: int = 0) -> dict:
    """Fill the revision-history table (accumulates every version).

    Each revision: {idx, date, desc, zone, by, appd}. zone = the drawing
    coordinate of the change (e.g. 'D5').
    """
    prj = _project()
    prj.diagram(folio).set_revisions(
        [{k: str(v) for k, v in r.items()} for r in revisions])
    _save(prj)
    return {"revisions": len(revisions)}


# --------------------------------------------------------------------------- #
# IEC compliance check
# --------------------------------------------------------------------------- #

_LABEL_RE = re.compile(r"^-([A-Z]+)(\d+)$")


def tool_check_iec_compliance(folio: int = 0) -> dict:
    """Check a folio against the company IEC ruleset (81346 / 60204-1).

    Findings carry level MUST/SHOULD; empty findings = compliant.
    """
    rules = _load_data("iec_rules.json")
    valid = set(rules.get("valid_categories", {}))
    forbidden = set(rules.get("forbidden_abbrev", []))
    d = _project().diagram(folio)
    findings = []

    def add(level, rule, target, message):
        findings.append({"level": level, "rule": rule,
                         "target": target, "message": message})

    # R1/R2 — element designations (IEC 81346)
    by_category: "dict[str, list[int]]" = {}
    for e in d.elements:
        label = e.label.strip()
        if not label:
            add("MUST", "81346-label", e.uuid,
                f"元件 {e.definition.embed_path} 无代号")
            continue
        if not label.startswith("-"):
            add("MUST", "81346-prefix", label, f"代号 {label} 缺少产品面前缀 '-'")
        m = _LABEL_RE.match(label)
        if not m:
            add("MUST", "81346-format", label,
                f"代号 {label} 不符 -<类别字母><序号> 格式")
            continue
        letters, num = m.group(1), int(m.group(2))
        if letters in forbidden:
            add("MUST", "81346-abbrev", label,
                f"代号 {label} 使用禁用缩写(JIS/JIC),应改用 IEC 类别字母")
        elif letters[0] not in valid:
            add("MUST", "81346-category", label,
                f"代号 {label} 类别字母 '{letters[0]}' 不在 IEC 81346 类别表")
        else:
            by_category.setdefault(letters, []).append(num)

    # NB: a repeated designation is NOT an error — one device's parts (a
    # contactor's power poles, coil, aux contacts) legitimately share -KM1
    # via cross-referencing. We only flag sequence gaps.
    for letters, nums in by_category.items():
        expected = set(range(1, max(nums) + 1))
        for gap in sorted(expected - set(nums)):
            add("SHOULD", "81346-sequence", f"-{letters}",
                f"类别 -{letters} 序号跳号(缺 {gap})")

    # R3 — every conductor must carry a wire number (both ends)
    for c in d.conductors:
        if not str(c.props.get("num", "")).strip():
            add("MUST", "60204-wirenum",
                f"{c.props.get('num','')}@{c.element1[:8]}",
                "导线未标线号(等电位编号,两端皆须)")

    # R4 — dangling terminals (element terminals with no conductor)
    used: "dict[str, set]" = {}
    for c in d.conductors:
        used.setdefault(c.element1, set()).add(c.terminal1)
        used.setdefault(c.element2, set()).add(c.terminal2)
    for e in d.elements:
        total = {t.uuid for t in e.definition.terminals}
        free = total - used.get(e.uuid, set())
        if free:
            add("SHOULD", "connectivity-dangling", e.label or e.uuid,
                f"{e.label or '元件'} 有 {len(free)}/{len(total)} 个端子未接线")

    # R5 — control conductors should not all be plain black
    colors = {str(c.props.get("color", "#000000")).upper()
              for c in d.conductors}
    if d.conductors and colors == {"#000000"}:
        add("SHOULD", "60204-color",
            "(all)", "全部导线为黑色;控制回路应依回路类型上色(AC红/DC蓝…)")

    levels = {"MUST": 0, "SHOULD": 0}
    for f in findings:
        levels[f["level"]] = levels.get(f["level"], 0) + 1
    return {"folio": folio, "compliant": levels["MUST"] == 0,
            "counts": levels, "findings": findings}


# --------------------------------------------------------------------------- #
# BOM
# --------------------------------------------------------------------------- #

def _def_names(definition: ElementDefinition) -> "dict[str, str]":
    return {n.get("lang", "?"): (n.text or "")
            for n in definition.dom.iter("name")}


def tool_generate_bom(all_folios: bool = True, folio: int = 0) -> dict:
    """Bill of materials: one line per designation = one physical device.

    Cross-referenced parts sharing a designation (a contactor's poles +
    coil all -KM1) are the SAME device, so grouping is by designation, not
    by symbol type. 'parts' lists the symbols used for that device.
    Un-labelled elements (annotations) are excluded.
    """
    prj = _project()
    diagrams = prj.diagrams if all_folios else [prj.diagram(folio)]
    by_desig: "dict[str, dict]" = {}
    unlabelled = 0
    for d in diagrams:
        for e in d.elements:
            if not e.label:
                unlabelled += 1
                continue
            names = _def_names(e.definition)
            part = names.get("zh") or names.get("en") \
                or e.definition.embed_path.rsplit("/", 1)[-1]
            g = by_desig.setdefault(e.label, {"designation": e.label,
                                              "parts": []})
            if part not in g["parts"]:
                g["parts"].append(part)

    def sort_key(desig: str):
        m = re.match(r"^-?([A-Z]+)(\d+)", desig)
        return (m.group(1), int(m.group(2))) if m else (desig, 0)

    bom = []
    for i, desig in enumerate(sorted(by_desig, key=sort_key), 1):
        g = by_desig[desig]
        bom.append({
            "item": i, "designation": desig, "qty": 1,
            "name": " / ".join(g["parts"]),   # symbol(s) used; fill spec in &EPB
            "parts": g["parts"],
        })
    return {"bom": bom, "devices": len(bom), "unlabelled": unlabelled}


def tool_import_dxf(dxf_path: str, name: str, category: str = "outline",
                    name_en: str = "", filename: str = "",
                    pin_layer: str = "pin", scale: float = 4.0,
                    split: str = "block", line_weight: str = "thin",
                    out_path: str = "") -> dict:
    """Convert a DXF drawing into a QET .elmt and save it into the company
    element collection. Terminals come from the `pin_layer`; geometry from
    the rest. `split` = how many elements: "block" (one per DXF block, else
    single), "cluster" (split a flat drawing into spatially-separate parts →
    one each), or "none" (force single). `line_weight` = pen thickness
    thin(0.5px)/normal(1px)/hight(2px); thin suits dense CAD drawings."""
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        from dxf_to_elmt import convert
    except ImportError as e:
        raise RuntimeError(
            "DXF import needs the 'ezdxf' package: pip install ezdxf "
            f"({e})")
    if out_path:
        out = Path(out_path)
    else:
        stem = filename or Path(dxf_path).stem
        out = COMPANY_DIR / category / f"{stem}.elmt"
    out.parent.mkdir(parents=True, exist_ok=True)
    res = convert(dxf_path, str(out), name=name, scale=scale,
                  pin_layer=pin_layer, name_en=name_en or None, split=split,
                  line_weight=line_weight)
    res["dir"] = str(out.parent)
    # a DXF with block definitions yields one element per block (named by
    # the block); otherwise the whole drawing is one element at `out`
    if res["mode"] == "blocks":
        res["note"] = (f"{res['count']} block(s) → one element each in "
                       f"{out.parent}")
    elif res["mode"] == "clusters":
        res["note"] = (f"{res['count']} spatial cluster(s) (gap {res['gap']}) "
                       f"→ <name>_n.elmt in {out.parent}")
    if not any(e["pin_layer_found"] for e in res["elements"]):
        res["note"] = (f"no '{pin_layer}' layer found — "
                       f"element(s) built with 0 terminals; add a pin layer "
                       "and re-import, or add terminals in QET's editor. "
                       + res.get("note", ""))
    return res


# --------------------------------------------------------------------------- #
# compare-loop: export PNG ↔ PDF ↔ LLM vision (from qte-mcp workspace/)
# --------------------------------------------------------------------------- #

def tool_probe_export(path: str = "") -> dict:
    from workspace.env import default_project_dir, export_binary, gui_binary
    from workspace.export import probe_export

    qet = Path(path).expanduser() if path else _current_project
    if not qet or not qet.is_file():
        qet = default_project_dir() / "qet" / "DEMO001.qet"
    return {
        "gui_binary": str(gui_binary()),
        "export_binary": str(export_binary()),
        "headless": probe_export(export_binary(), qet if qet.is_file() else None),
    }


def tool_export_render(path: str = "", output_dir: str = "",
                       folio: int | None = None) -> dict:
    from workspace.env import export_binary, gui_binary, knowledge_runs_dir
    from workspace.export import export_folio_cli, export_png_batch, pick_folio_png

    qet = Path(path).expanduser() if path else _current_project
    if not qet or not qet.is_file():
        raise RuntimeError("no .qet — open project or pass path=")
    out = Path(output_dir).expanduser() if output_dir else knowledge_runs_dir() / "_render"
    batch = export_png_batch(export_binary(), qet, out)
    if batch.get("ok"):
        if folio is not None:
            picked = pick_folio_png([Path(p) for p in batch["files"]], page_index=int(folio))
            batch["folio_png"] = str(picked) if picked else None
        return batch
    if folio is not None:
        png = out / f"folio_{folio}.png"
        cli = export_folio_cli(gui_binary(), qet, png, folio=int(folio))
        if cli.get("ok"):
            return cli
    raise RuntimeError(f"export failed: {batch}")


def tool_pdf_analyze(pdf_page: int, pdf_path: str = "",
                     project_code: str = "DEMO001") -> dict:
    from workspace.env import default_project_dir, knowledge_runs_dir, workspace_root
    from workspace.pdf_ref import analyze_pdf_page, prepare_pdf_reference, render_pdf_page

    proj = default_project_dir(project_code)
    if pdf_path:
        p = Path(pdf_path).expanduser()
        png = knowledge_runs_dir() / f"_pdf_p{pdf_page}_ref.png"
        render = render_pdf_page(p, pdf_page=pdf_page, output_png=png)
        structure = analyze_pdf_page(p, pdf_page=pdf_page)
        return {
            "ok": render.get("ok") and structure.get("ok"),
            "render": render,
            "structure": structure,
            "reference_png": render.get("png_path"),
        }
    import yaml
    meta_path = proj / "project.yaml"
    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    return prepare_pdf_reference(
        project_dir=proj, meta=meta or {}, pdf_page=pdf_page, workspace_root=workspace_root())


def tool_compare_loop(folio: int = 0, path: str = "", pdf_page: int | None = None,
                      project_code: str = "DEMO001", screenshot_path: str = "",
                      include_pdf: bool = True, folio_key: str = "") -> dict:
    from workspace.env import default_project_dir
    from workspace.loop import run_compare_loop

    qet = Path(path).expanduser() if path else _current_project
    if not qet or not qet.is_file():
        raise RuntimeError("no .qet — open project or pass path=")
    shot = Path(screenshot_path).expanduser() if screenshot_path else None
    return run_compare_loop(
        qet_path=qet,
        folio_index=int(folio),
        pdf_page=pdf_page,
        project_code=project_code,
        project_dir=default_project_dir(project_code),
        screenshot_path=shot if shot and shot.is_file() else None,
        include_pdf=bool(include_pdf),
        folio_key=folio_key,
    )


def tool_visual_check(image_path: str, reference_image_path: str = "",
                      project_code: str = "DEMO001", folio_title: str = "",
                      folio_key: str = "", pdf_page: int | None = None,
                      extra_context: str = "") -> dict:
    from workspace.env import workspace_root
    from workspace.llm_review import prepare_llm_review, save_review_artifact
    from workspace.visual import analyze_render_image

    img = Path(image_path).expanduser()
    ref = Path(reference_image_path).expanduser() if reference_image_path else None
    pixel = analyze_render_image(img, include_wire_geometry=True)
    ctx = (extra_context or "") + f"\npixel: {pixel.get('verdict')} {pixel.get('issues')}"
    pkg = prepare_llm_review(
        img,
        reference_image_path=ref if ref and ref.is_file() else None,
        project_code=project_code,
        folio_title=folio_title,
        folio_key=folio_key,
        pdf_page=pdf_page,
        extra_context=ctx,
    )
    save_review_artifact(workspace_root(), pkg)
    pkg["pixel_visual"] = pixel
    return pkg


def tool_record_visual_verdict(verdict: str, summary: str = "",
                               issues: list | None = None,
                               score: int | None = None,
                               image_path: str = "",
                               project_code: str = "DEMO001") -> dict:
    from datetime import datetime, timezone
    from workspace.env import workspace_root
    from workspace.knowledge import KnowledgeStore

    store = KnowledgeStore(workspace_root())
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "project_code": project_code,
        "verdict": verdict,
        "summary": summary,
        "issues": issues or [],
        "score": score,
        "image_path": image_path,
        "source": "llm_agent",
    }
    path = store.record_verdict(record)
    return {"path": str(path), **record}


def tool_parts_split(qet_path: str = "", order: int = 3, out_dir: str = "",
                     title: str = "", folio_key: str = "",
                     project_code: str = "DEMO001") -> dict:
    from qet_xml.parts import split_diagram
    from workspace.env import default_project_dir

    qet = Path(qet_path).expanduser() if qet_path else _current_project
    if not qet or not qet.is_file():
        proj = default_project_dir(project_code)
        import yaml
        meta = yaml.safe_load((proj / "project.yaml").read_text(encoding="utf-8"))
        rel = (meta.get("paths") or {}).get("qet_file", "qet/DEMO001.qet")
        qet = proj / rel
    if not out_dir:
        key = folio_key or str(order)
        out_dir = str(default_project_dir(project_code) / "qet_parts" / f"folio_{key}")
    return split_diagram(
        qet,
        order=int(order),
        out_dir=Path(out_dir).expanduser(),
        target_qet=qet,
        title=title,
        folio_key=folio_key,
    )


def tool_parts_merge(manifest_path: str = "", qet_path: str = "",
                     backup: bool = True, validate_only: bool = False,
                     auto_gui: bool = True) -> dict:
    from qet_xml.parts import PartsManifest, merge_parts, resolve_target_qet, validate_parts
    from workspace.gui import ensure_gui_project

    manifest = Path(manifest_path).expanduser()
    if not manifest.is_file():
        raise FileNotFoundError(f"manifest not found: {manifest}")
    if validate_only:
        return validate_parts(manifest)
    target = Path(qet_path).expanduser() if qet_path else None
    result = merge_parts(manifest, target_qet=target, backup=bool(backup))
    if auto_gui:
        m = PartsManifest.load(manifest)
        qet = resolve_target_qet(m, target)
        gui = ensure_gui_project(qet)
        result["gui"] = gui
        result["gui_ok"] = bool(gui.get("ok"))
    return result


def _schema(props: dict, required: "list[str]") -> dict:
    return {"type": "object", "properties": props, "required": required}

S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer"}
P = {"type": "array", "minItems": 2,
     "items": {"type": "array", "minItems": 2, "maxItems": 2,
               "items": N}}

TOOLS = {
    "qet_new_project": (
        tool_new_project, "Create a new empty QET project file and make it "
        "the current project.",
        _schema({"path": S, "title": S}, ["path"])),
    "qet_open_project": (
        tool_open_project, "Open an existing .qet project file and make it "
        "the current project. Returns folio summaries.",
        _schema({"path": S}, ["path"])),
    "qet_search_elements": (
        tool_search_elements, "Search the QET element library (indexed; "
        "zh/en/fr synonyms understood). Hits include full terminal info and "
        "pole pitch, so qet_describe_element is usually unnecessary. "
        "'aliases' lists curated, verified role matches — prefer them. "
        "Use min_terminals=2 to exclude decorative symbols.",
        _schema({"query": S, "limit": I, "min_terminals": I}, ["query"])),
    "qet_list_categories": (
        tool_list_categories, "Browse the element library taxonomy: list "
        "sub-categories and element counts under a path prefix (empty = "
        "root). Useful when keyword search misses.",
        _schema({"prefix": S}, [])),
    "qet_guide": (
        tool_guide, "Read qet-mcp drawing rules before working. topic: guide "
        "(operating guide, default), iec (company IEC drawing standard, MUST "
        "rules), pdf_replica, compare_loop, layout, review, ir, parts. "
        "Long docs return a section list first; pass section=N to read one.",
        _schema({"topic": S, "section": I}, [])),
    "qet_list_aliases": (
        tool_list_aliases, "List curated element aliases: verified "
        "role-to-element mappings (motor_3ph, contactor_coil, "
        "pushbutton_no, ...) with terminal notes. Fastest way to pick "
        "elements for standard circuits.",
        _schema({}, [])),
    "qet_describe_element": (
        tool_describe_element, "Describe one .elmt element definition: "
        "localized names, size/hotspot, and its terminals (name, uuid, "
        "position, orientation).",
        _schema({"elmt_path": S}, ["elmt_path"])),
    "qet_place_element": (
        tool_place_element, "Place an element instance on a folio of the "
        "current project at scene coordinates (10px grid). Returns the "
        "instance uuid and its terminals.",
        _schema({"elmt_path": S, "x": N, "y": N, "label": S,
                 "orientation": I, "folio": I}, ["elmt_path", "x", "y"])),
    "qet_draw_conductor": (
        tool_draw_conductor, "Connect two element terminals with a "
        "conductor. Elements are referenced by label (e.g. '-K1') or uuid; "
        "terminals by name, or by numeric index for unnamed terminals "
        "(see qet_describe_element). Routing is automatic unless 'path' "
        "gives explicit manhattan segments from terminal1, e.g. "
        "[[\"v\",20],[\"h\",-130],[\"v\",39]] — segments must sum to the "
        "terminal offset (1px tolerance) or QET falls back to autoroute. "
        "Use paths when several same-height conductors would overlap "
        "(phase swaps, parallel feeders).",
        _schema({"from_element": S, "from_terminal": S, "to_element": S,
                 "to_terminal": S, "num": S, "color": S,
                 "path": {"type": "array",
                          "items": {"type": "array",
                                    "prefixItems": [S, N]}},
                 "folio": I},
                ["from_element", "from_terminal", "to_element",
                 "to_terminal"])),
    "qet_set_label": (
        tool_set_label, "Change an element's designation (label). Element "
        "referenced by current label or uuid.",
        _schema({"element": S, "label": S, "folio": I},
                ["element", "label"])),
    "qet_move_element": (
        tool_move_element, "Move an element to new scene coordinates "
        "(10px grid).",
        _schema({"element": S, "x": N, "y": N, "folio": I},
                ["element", "x", "y"])),
    "qet_rotate_element": (
        tool_rotate_element, "Rotate an element: orientation 0/1/2/3 = "
        "0°/90°/180°/270°.",
        _schema({"element": S, "orientation": I, "folio": I},
                ["element", "orientation"])),
    "qet_delete_element": (
        tool_delete_element, "Delete an element and any conductor attached "
        "to it.",
        _schema({"element": S, "folio": I}, ["element"])),
    "qet_add_diagram": (
        tool_add_diagram, "Add a new (A3 landscape) folio to the current "
        "project; returns its index.",
        _schema({"title": S}, [])),
    "qet_set_folio_title": (
        tool_set_folio_title, "Set ONE folio's per-page title (分页图名 / "
        "%title), its document category/DCC (文件类别 / %doc-type, e.g. "
        "'&EFS 电路图'), and/or its document id (文件识别号 / %doc-id). Use "
        "for multi-folio packages where each sheet differs (qet_apply_"
        "titleblock fills all folios identically). Set title+doc_type per "
        "page, then call qet_auto_docid to number the doc-ids.",
        _schema({"folio": I, "title": S, "doc_type": S, "doc_id": S},
                ["folio"])),
    "qet_auto_docid": (
        tool_auto_docid, "Regenerate every folio's 文件识别号 (%doc-id) from "
        "the project number + each folio's DCC (%doc-type): "
        "<project_no>-<DCC>-nn, nn counting per DCC in folio order. Folios "
        "with no DCC (cover) get just the project number. Idempotent — re-run "
        "after changing any folio's doc-type or re-applying the titleblock.",
        _schema({"project_no": S}, ["project_no"])),
    "qet_auto_designate": (
        tool_auto_designate, "Auto-assign IEC 81346 designations "
        "(-<letter><seq>) by category letter (from each element's prefix). "
        "Conservative: only labels un-labelled elements by default, never "
        "breaking existing cross-references.",
        _schema({"prefix_map": {"type": "object"},
                 "only_unlabelled": {"type": "boolean"}, "folio": I}, [])),
    "qet_set_wire": (
        tool_set_wire, "Change an existing conductor's wire number and/or "
        "colour (IEC 60204-1: control circuits should be coloured by type — "
        "AC #FF0000, DC #00008B, PE #008000). Identify the conductor by its "
        "two terminals (same refs as qet_draw_conductor).",
        _schema({"from_element": S, "from_terminal": S, "to_element": S,
                 "to_terminal": S, "num": S, "color": S, "folio": I},
                ["from_element", "from_terminal", "to_element",
                 "to_terminal"])),
    "qet_delete_wire": (
        tool_delete_wire, "Delete a conductor identified by its two "
        "terminals.",
        _schema({"from_element": S, "from_terminal": S, "to_element": S,
                 "to_terminal": S, "folio": I},
                ["from_element", "from_terminal", "to_element",
                 "to_terminal"])),
    "qet_auto_xref": (
        tool_auto_xref, "Cross-reference (IEC 61082) parts sharing a "
        "designation: link each slave contact to its master coil of the "
        "same label. QET then renders the coil's contact-location table. "
        "Run once all of a device's parts are placed.",
        _schema({"folio": I}, [])),
    "qet_list_content": (
        tool_list_content, "List all element instances and conductors on a "
        "folio of the current project.",
        _schema({"folio": I}, [])),
    "qet_render": (
        tool_render, "Render a folio of the current project to an image and "
        "return it, so you can visually inspect what you have drawn.",
        _schema({"folio": I, "width": I}, [])),
    "qet_netlist": (
        tool_netlist, "Terminal-level connection list (JSON) of the current "
        "project — check wiring by data instead of by image.",
        _schema({}, [])),
    "qet_validate": (
        tool_validate, "Load-check the current project with the real QET "
        "engine; returns per-folio element/conductor counts.",
        _schema({}, [])),
    "qet_gui_ping": (
        tool_gui_ping, "Ping the QElectroTech GUI RPC server (app.ping). "
        "Use to verify QET is running with MCP RPC enabled.",
        _schema({}, [])),
    "qet_gui_reload": (
        tool_gui_reload, "Reload a .qet in QElectroTech GUI, or launch GUI "
        "with the project if not running (project.reload RPC).",
        _schema({"path": S}, [])),
    "qet_scene_snapshot": (
        tool_scene_snapshot,
        "Return stable element/conductor ids, final GUI bounding boxes, "
        "terminals and route points. Falls back to a clearly marked XML "
        "estimate when the QET GUI RPC is unavailable.",
        _schema({"folio": I}, [])),
    "qet_review_folio": (
        tool_review_folio,
        "Run deterministic geometry review. Returns addressable findings "
        "with rule, severity, involved object ids, measured region and "
        "machine-readable repair suggestions; no opaque beauty score.",
        _schema({"folio": I, "clearance": N, "max_bends": I}, [])),
    "qet_review_project": (
        tool_review_project,
        "Review every folio with the same deterministic rules and return "
        "both project totals and complete per-folio actionable findings.",
        _schema({"clearance": N, "max_bends": I}, [])),
    "qet_semantic_extract": (
        tool_semantic_extract,
        "Extract the current QET project into qet-electrical-ir/0.1: "
        "folios, typed devices and ports, wires and connectivity nets. "
        "Use folio=-1 for the whole project.",
        _schema({"folio": I}, [])),
    "qet_semantic_review": (
        tool_semantic_review,
        "Run conservative semantic/ERC checks over the electrical IR, "
        "including unresolved terminal references, self loops, missing "
        "device designations, isolated devices and conflicting net types.",
        _schema({"folio": I}, [])),
    "qet_semantic_export": (
        tool_semantic_export,
        "Export the tool-neutral electrical IR to deterministic UTF-8 JSON "
        "for layout planning, comparison or another CAD adapter.",
        _schema({"output_path": S, "folio": I}, ["output_path"])),
    "qet_import_io_list": (
        tool_import_io_list,
        "Read a legacy .xls or .csv IO list without mutation, normalize I/Q "
        "addresses and functions, detect duplicates/invalid rows and report "
        "exact, unmatched or ambiguous bindings to QET PLC terminal names.",
        _schema({"path": S, "folio": I,
                 "include_records": {"type": "boolean"}}, ["path"])),
    "qet_plan_layout": (
        tool_plan_layout,
        "Create a non-mutating whole-page macro layout plan from the "
        "electrical IR. Auto-detects power, PLC IO, terminal or generic "
        "layered pages and returns zones, device placements, routing "
        "corridors, PLC port lanes, constraints and a deterministic review.",
        _schema({"folio": I, "archetype": S, "width": N, "height": N}, [])),
    "qet_review_layout": (
        tool_review_layout,
        "Validate a generated whole-page layout plan for complete device "
        "coverage, page bounds, planned overlaps and unique PLC lanes. "
        "This does not move or save QET elements.",
        _schema({"folio": I, "archetype": S, "width": N, "height": N}, [])),
    "qet_preview_layout": (
        tool_preview_layout,
        "Render the proposed whole-page macro layout as an SVG image so the "
        "agent can inspect zones, device boxes, routing corridors and PLC "
        "channel lanes before any QET mutation.",
        _schema({"folio": I, "archetype": S, "width": N, "height": N}, [])),
    "qet_apply_layout": (
        tool_apply_layout,
        "Preview by default, or apply a reviewed whole-page plan when "
        "apply=true. Mutation requires an active exact-byte transaction, "
        "synchronized GUI geometry and matching expected_revision. Moved "
        "wires are reset for QET autorouting; reload and review before commit.",
        _schema({"folio": I, "archetype": S, "width": N, "height": N,
                 "expected_revision": S, "apply": {"type": "boolean"}}, [])),
    "qet_suggest_route": (
        tool_suggest_route,
        "Generate a non-mutating orthogonal route candidate for one GUI "
        "conductor id. Uses element clearance, minimizes turns, then runs "
        "the normal review engine and reports resolved/introduced findings "
        "plus safe_candidate.",
        _schema({"conductor_id": S, "folio": I, "grid": N,
                 "clearance": N, "max_bends": I}, ["conductor_id"])),
    "qet_apply_route": (
        tool_apply_route,
        "Validate and save a supplied orthogonal route for a GUI conductor "
        "id. Requires synchronized GUI geometry, checks the planned document "
        "revision and refuses candidates that introduce findings by default. "
        "Call qet_gui_reload and transaction preview after applying.",
        _schema({"conductor_id": S, "points": P, "folio": I,
                 "expected_revision": S, "require_safe": {"type": "boolean"},
                 "clearance": N, "max_bends": I},
                ["conductor_id", "points"])),
    "qet_transaction_begin": (
        tool_transaction_begin,
        "Begin a safe edit transaction by backing up the exact .qet bytes "
        "and recording a deterministic review baseline.",
        _schema({"folio": I, "clearance": N, "max_bends": I}, [])),
    "qet_transaction_preview": (
        tool_transaction_preview,
        "Compare the current folio review with the active transaction "
        "baseline. Returns resolved, introduced and unchanged findings plus "
        "a safe_to_commit decision. The commit gate requires a synchronized "
        "GUI scene; call qet_gui_reload after edits before preview.",
        _schema({"folio": I, "clearance": N, "max_bends": I}, [])),
    "qet_transaction_commit": (
        tool_transaction_commit,
        "Commit an active transaction. By default the deterministic review "
        "gate rejects new findings or an increased error count.",
        _schema({"folio": I, "clearance": N, "max_bends": I,
                 "require_safe": {"type": "boolean"}}, [])),
    "qet_transaction_rollback": (
        tool_transaction_rollback,
        "Rollback the active transaction and restore the exact project "
        "bytes captured at begin.",
        _schema({}, [])),
    "qet_apply_titleblock": (
        tool_apply_titleblock, "Embed a titleblock template into every "
        "folio (A3 landscape) and fill its fields. Default template = the "
        "user's QET company collection; `template` picks another by name "
        "or file path. Use once a project is drawn.",
        _schema({"title": S, "doc_id": S, "subtitle": S, "doc_type": S,
                 "doc_status": S, "author": S, "indexrev": S, "date": S,
                 "techref": S, "checked_by": S, "approved_by": S,
                 "remarks": S, "owner": S, "a3": {"type": "boolean"},
                 "template": S}, [])),
    "qet_set_revisions": (
        tool_set_revisions, "Fill the revision-history table (accumulates "
        "every version, not just the current one). Each revision: "
        "{idx,date,desc,zone,by,appd}; zone = drawing coordinate of the "
        "change (e.g. 'D5'). Unused rows auto-blank.",
        _schema({"revisions": {"type": "array", "items": {"type": "object"}},
                 "folio": I}, ["revisions"])),
    "qet_check_iec_compliance": (
        tool_check_iec_compliance, "Audit a folio against the company IEC "
        "ruleset (81346 designations, 60204-1 wire numbers/colours, "
        "connectivity). Returns findings with level MUST/SHOULD; check "
        "wiring by rules instead of by eye.",
        _schema({"folio": I}, [])),
    "qet_generate_bom": (
        tool_generate_bom, "Bill of materials: group placed elements by "
        "type with their designations and quantity (cross-referenced parts "
        "sharing a designation count as one device). Spans all folios by "
        "default.",
        _schema({"all_folios": {"type": "boolean"}, "folio": I}, [])),
    "qet_import_dxf": (
        tool_import_dxf, "Convert a DXF drawing into a QET .elmt element and "
        "save it into the company collection. Reproduces the geometry exactly "
        "(polylines/arcs/circles → polygons, axis-aligned ellipses kept). "
        "Terminals are read from a dedicated DXF layer (default 'pin'): each "
        "POINT/CIRCLE/short line becomes a terminal, named by the nearest "
        "TEXT (its pin number). Without that layer the element has no "
        "terminals. split='block' (default): one element per DXF block, else "
        "single. split='cluster': split a flat drawing (no blocks) into "
        "spatially-separate parts → one element each (<name>_1..). "
        "split='none': force single. Adds a dynamic label so the designation "
        "shows on a folio. Requires the 'ezdxf' package.",
        _schema({"dxf_path": S, "name": S, "category": S, "name_en": S,
                 "filename": S, "pin_layer": S, "scale": N,
                 "split": {"type": "string",
                           "enum": ["block", "cluster", "none"]},
                 "line_weight": {"type": "string",
                                 "enum": ["thin", "normal", "hight"]},
                 "out_path": S},
                ["dxf_path", "name"])),
    "qet_probe_export": (
        tool_probe_export, "Detect headless --export-png (nightly) vs GUI --cli-render.",
        _schema({"path": S}, [])),
    "qet_export_render": (
        tool_export_render, "Export project folio(s) to PNG (batch --export-png or single --cli-render).",
        _schema({"path": S, "output_dir": S, "folio": I}, [])),
    "qet_pdf_analyze": (
        tool_pdf_analyze, "Rasterize one PDF page to PNG + extract column/text structure.",
        _schema({"pdf_page": I, "pdf_path": S, "project_code": S}, ["pdf_page"])),
    "qet_compare_loop": (
        tool_compare_loop, "Closed-loop: export folio PNG → PDF ref → layout gate → LLM vision package.",
        _schema({"folio": I, "path": S, "pdf_page": I, "project_code": S,
                 "screenshot_path": S, "include_pdf": {"type": "boolean"},
                 "folio_key": S}, [])),
    "qet_visual_check": (
        tool_visual_check, "LLM vision review package for existing PNG (+ optional PDF ref).",
        _schema({"image_path": S, "reference_image_path": S, "project_code": S,
                 "folio_title": S, "folio_key": S, "pdf_page": I, "extra_context": S},
                ["image_path"])),
    "qet_record_visual_verdict": (
        tool_record_visual_verdict, "Record agent LLM pass/fail after reading compare images.",
        _schema({"verdict": S, "summary": S,
                 "issues": {"type": "array", "items": {"type": "object"}},
                 "score": I, "image_path": S, "project_code": S},
                ["verdict"])),
    "qet_parts_split": (
        tool_parts_split,
        "Split one folio from .qet into editable XML fragments under qet_parts/.",
        _schema({"qet_path": S, "order": I, "out_dir": S, "title": S,
                 "folio_key": S, "project_code": S}, [])),
    "qet_parts_merge": (
        tool_parts_merge,
        "Merge qet_parts/ fragments (manifest.yaml) back into target .qet; auto-opens GUI.",
        _schema({"manifest_path": S, "qet_path": S,
                 "backup": {"type": "boolean"},
                 "validate_only": {"type": "boolean"},
                 "auto_gui": {"type": "boolean"}},
                ["manifest_path"])),
}


# --------------------------------------------------------------------------- #
# MCP stdio transport (newline-delimited JSON-RPC 2.0)
# --------------------------------------------------------------------------- #

def _reply(msg_id, result=None, error=None) -> None:
    msg = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def _handle(request: dict) -> None:
    method = request.get("method", "")
    msg_id = request.get("id")
    params = request.get("params") or {}

    if msg_id is None:          # notification — nothing to answer
        return
    if method == "initialize":
        _reply(msg_id, {
            "protocolVersion": params.get("protocolVersion",
                                          PROTOCOL_VERSION),
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
            "instructions": _instructions(),
        })
    elif method == "ping":
        _reply(msg_id, {})
    elif method == "tools/list":
        _reply(msg_id, {"tools": [
            {"name": name, "description": desc, "inputSchema": schema}
            for name, (_, desc, schema) in TOOLS.items()]})
    elif method == "tools/call":
        name = params.get("name", "")
        if name not in TOOLS:
            _reply(msg_id, error={"code": -32601,
                                  "message": f"unknown tool {name}"})
            return
        func = TOOLS[name][0]
        try:
            result = func(**(params.get("arguments") or {}))
            content = (result if isinstance(result, list) else
                       [{"type": "text",
                         "text": json.dumps(result, ensure_ascii=False,
                                            indent=1)}])
            _reply(msg_id, {"content": content, "isError": False})
        except Exception as exc:  # tool errors go back in-band
            _reply(msg_id, {"content": [{"type": "text", "text": str(exc)}],
                            "isError": True})
    else:
        _reply(msg_id, error={"code": -32601,
                              "message": f"unknown method {method}"})


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            _handle(json.loads(line))
        except json.JSONDecodeError as exc:
            sys.stderr.write(f"bad json: {exc}\n")


if __name__ == "__main__":
    main()
