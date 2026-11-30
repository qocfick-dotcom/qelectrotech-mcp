"""Split / merge QET diagram XML from local fragment files.

A folio is stored as a folder of small XML parts plus a manifest.yaml.
A fixed merge script assembles them into a full <diagram> and patches the
target .qet (or writes a standalone project).

Fragment files use a neutral root::

    <fragment>
      <element .../>
      <conductor .../>
      <input .../>
    </fragment>

``diagram.xml`` is special: its root is ``<diagram>`` with diagram-level
attributes and optional ``<defaultconductor>`` / ``<properties>`` children
(but no ``<elements>`` / ``<conductors>`` / ``<inputs>`` wrappers).
"""
from __future__ import annotations

import copy
import html
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore

# QET rewrites these on save; omit when merging fragments.
_CONDUCTOR_DERIVED = frozenset({
    "element1_label", "element2_label", "element1_name", "element2_name",
    "terminalname1", "terminalname2",
})

# Other diagram children preserved when splitting (empty wrappers included).
_DIAGRAM_EXTRA_TAGS = (
    "shapes", "images", "independent_texts", "texts_groups",
)

_DECOR_ELMT = re.compile(
    r"folio_referencing|coming_arrow|going_arrow|junction|simple_text|(?:^|/)line\.elmt",
    re.I,
)
_DEVICE_ELMT = re.compile(
    r"breaker|fuse|disjonct|borne_continuite|relay|contact|switch|motor|transform|disconnector",
    re.I,
)
_DEVICE_PAGE_INPUT = re.compile(
    r"^(-(?:FC|X|U|SV|QA|A|V|H|TB|FJ|SQ)\d+)$",
    re.I,
)


@dataclass
class LayerSpec:
    name: str
    wrapper: str
    path: Optional[Path] = None
    dir: Optional[Path] = None
    pattern: str = "*.xml"


@dataclass
class PartsManifest:
    version: int = 1
    order: int = 1
    title: str = ""
    folio_key: str = ""
    diagram: Path = Path("diagram.xml")
    layers: List[LayerSpec] = field(default_factory=list)
    target_qet: Optional[Path] = None
    split: Dict[str, Any] = field(default_factory=dict)
    base_dir: Path = Path(".")

    @classmethod
    def load(cls, path: Path) -> "PartsManifest":
        if yaml is None:
            raise RuntimeError("PyYAML required: pip install pyyaml")
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        base = path.parent
        layers: List[LayerSpec] = []
        for item in data.get("layers") or []:
            layers.append(LayerSpec(
                name=str(item.get("name") or item.get("wrapper") or "layer"),
                wrapper=str(item["wrapper"]),
                path=(base / item["file"]) if item.get("file") else None,
                dir=(base / item["dir"]) if item.get("dir") else None,
                pattern=str(item.get("pattern") or item.get("glob") or "*.xml"),
            ))
        if not layers:
            layers = _default_layers(data, base)
        target = data.get("target_qet")
        return cls(
            version=int(data.get("version") or 1),
            order=int(data.get("order") or 1),
            title=str(data.get("title") or ""),
            folio_key=str(data.get("folio_key") or ""),
            diagram=base / str(data.get("diagram") or "diagram.xml"),
            layers=layers,
            target_qet=Path(str(target)) if target else None,
            split=dict(data.get("split") or {}),
            base_dir=base,
        )

    def save(self, path: Optional[Path] = None) -> None:
        if yaml is None:
            raise RuntimeError("PyYAML required: pip install pyyaml")
        out = path or (self.base_dir / "manifest.yaml")
        rel = lambda p: _posix_relpath(p, self.base_dir) if p else None
        payload: Dict[str, Any] = {
            "version": self.version,
            "order": self.order,
            "title": self.title,
            "folio_key": self.folio_key,
            "diagram": rel(self.diagram),
            "layers": [
                {
                    "name": layer.name,
                    "wrapper": layer.wrapper,
                    **({"file": rel(layer.path)} if layer.path else {}),
                    **({"dir": rel(layer.dir)} if layer.dir else {}),
                    **({"pattern": layer.pattern} if layer.dir else {}),
                }
                for layer in self.layers
            ],
        }
        if self.target_qet:
            proj = _project_root_from_parts(self.base_dir)
            try:
                payload["target_qet"] = _posix_relpath(
                    resolve_target_qet(self, None), proj)
            except ValueError:
                payload["target_qet"] = self.target_qet.as_posix()
        if self.split:
            payload["split"] = self.split
        out.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )


def _default_layers(data: dict, base: Path) -> List[LayerSpec]:
    layers: List[LayerSpec] = []
    if data.get("elements"):
        spec = data["elements"]
        if isinstance(spec, str):
            layers.append(LayerSpec("elements", "elements", path=base / spec))
        else:
            layers.append(LayerSpec(
                "elements", "elements",
                dir=base / spec.get("dir", "elements"),
                pattern=spec.get("pattern", "*.xml"),
            ))
    if data.get("conductors"):
        layers.append(LayerSpec(
            "conductors", "conductors", path=base / data["conductors"],
        ))
    if data.get("inputs"):
        spec = data["inputs"]
        if isinstance(spec, str):
            layers.append(LayerSpec("inputs", "inputs", path=base / spec))
        else:
            layers.append(LayerSpec(
                "inputs", "inputs",
                dir=base / spec.get("dir", "inputs"),
                pattern=spec.get("pattern", "*.xml"),
            ))
    return layers


def _posix_relpath(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def load_qet_root(qet_path: Path) -> ET.Element:
    raw = qet_path.read_bytes()
    if raw[:2] == b"PK":
        import zipfile
        with zipfile.ZipFile(qet_path) as zf:
            names = [n for n in zf.namelist()
                     if n.endswith(".qet") or n == "project.xml"]
            if not names:
                names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
            with zf.open(names[0]) as fh:
                return ET.fromstring(fh.read())
    return ET.fromstring(raw)


def save_qet_root(qet_path: Path, root: ET.Element) -> int:
    ET.indent(root, space="    ")
    body = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    qet_path.parent.mkdir(parents=True, exist_ok=True)
    qet_path.write_bytes(body)
    return len(body)


def find_diagram(root: ET.Element, *, order: int) -> Optional[ET.Element]:
    for diagram in root.findall("diagram"):
        if int(diagram.get("order") or 0) == order:
            return diagram
    return None


def _fragment_root(path: Path) -> ET.Element:
    tree = ET.parse(path)
    root = tree.getroot()
    if root.tag == "fragment":
        return root
    if root.tag in ("elements", "conductors", "inputs", "diagram"):
        return root
    raise ValueError(f"{path}: expected <fragment>, <diagram>, or layer wrapper")


def _fragment_children(root: ET.Element, expected_tag: str) -> List[ET.Element]:
    if root.tag == "fragment":
        children = list(root)
    elif root.tag == expected_tag:
        children = list(root)
    elif root.tag == "diagram":
        wrapper = root.find(expected_tag)
        children = list(wrapper) if wrapper is not None else []
    else:
        raise ValueError(f"unexpected root <{root.tag}> for {expected_tag}")
    for child in children:
        if child.tag != expected_tag.rstrip("s") and child.tag != expected_tag:
            # elements -> element, conductors -> conductor, inputs -> input
            want = expected_tag.rstrip("s") if expected_tag.endswith("s") else expected_tag
            if child.tag != want:
                raise ValueError(
                    f"expected <{want}> under {root.tag}, got <{child.tag}>"
                )
    return [copy.deepcopy(c) for c in children]


def _collect_layer(manifest: PartsManifest, layer: LayerSpec) -> List[ET.Element]:
    nodes: List[ET.Element] = []
    if layer.path is not None:
        if layer.path.is_file():
            nodes.extend(_fragment_children(_fragment_root(layer.path), layer.wrapper))
    if layer.dir is not None:
        if layer.dir.is_dir():
            files = sorted(layer.dir.glob(layer.pattern))
            for fp in files:
                nodes.extend(_fragment_children(_fragment_root(fp), layer.wrapper))
    return nodes


def renumber_terminal_ids(elements: Sequence[ET.Element]) -> None:
    """Assign diagram-wide sequential terminal ids (QET 0.100 legacy compat)."""
    tid = 0
    for element in elements:
        terminals_el = element.find("terminals")
        if terminals_el is None:
            continue
        for term in terminals_el.findall("terminal"):
            term.set("id", str(tid))
            tid += 1


def sanitize_conductor(conductor: ET.Element) -> ET.Element:
    c = copy.deepcopy(conductor)
    for key in _CONDUCTOR_DERIVED:
        c.attrib.pop(key, None)
    return c


def build_diagram(manifest: PartsManifest) -> ET.Element:
    if not manifest.diagram.is_file():
        raise FileNotFoundError(manifest.diagram)
    shell = copy.deepcopy(_fragment_root(manifest.diagram))
    if shell.tag != "diagram":
        raise ValueError(f"{manifest.diagram}: root must be <diagram>")

    for tag in ("elements", "conductors", "inputs"):
        old = shell.find(tag)
        if old is not None:
            shell.remove(old)

    layer_nodes: Dict[str, List[ET.Element]] = {}
    for layer in manifest.layers:
        layer_nodes[layer.wrapper] = _collect_layer(manifest, layer)

    elements = layer_nodes.get("elements", [])
    renumber_terminal_ids(elements)
    elements_el = ET.SubElement(shell, "elements")
    for node in elements:
        elements_el.append(node)

    conductors_el = ET.SubElement(shell, "conductors")
    for node in layer_nodes.get("conductors", []):
        conductors_el.append(sanitize_conductor(node))

    inputs = layer_nodes.get("inputs", [])
    if inputs:
        inputs_el = ET.SubElement(shell, "inputs")
        for node in inputs:
            inputs_el.append(node)

    if manifest.title:
        shell.set("title", manifest.title)
    shell.set("order", str(manifest.order))
    return shell


def _project_root_from_parts(base_dir: Path) -> Path:
    """``…/project/qet_parts/folio_xx`` → ``…/project``."""
    if base_dir.parent.name == "qet_parts":
        return base_dir.parent.parent
    return base_dir.parent


def resolve_target_qet(manifest: PartsManifest, override: Optional[Path] = None) -> Path:
    qet_path = override or manifest.target_qet
    if qet_path is None:
        raise ValueError("target_qet not set in manifest and not passed explicitly")
    if qet_path.is_absolute():
        return qet_path.resolve()
    local = (manifest.base_dir / qet_path).resolve()
    if local.is_file():
        return local
    return (_project_root_from_parts(manifest.base_dir) / qet_path).resolve()


def merge_parts(
    manifest_path: Path,
    *,
    target_qet: Optional[Path] = None,
    backup: bool = True,
) -> Dict[str, Any]:
    manifest = PartsManifest.load(manifest_path)
    diagram = build_diagram(manifest)
    qet_path = resolve_target_qet(manifest, target_qet)

    if backup and qet_path.is_file():
        bak = qet_path.with_suffix(qet_path.suffix + ".bak")
        bak.write_bytes(qet_path.read_bytes())

    root = load_qet_root(qet_path)
    existing = find_diagram(root, order=manifest.order)
    action = "replaced" if existing is not None else "inserted"
    if existing is not None:
        for i, child in enumerate(root):
            if child is existing:
                root.remove(child)
                root.insert(i, diagram)
                break
    else:
        collection = root.find("collection")
        if collection is not None:
            root.insert(list(root).index(collection), diagram)
        else:
            root.append(diagram)

    nbytes = save_qet_root(qet_path, root)
    return {
        "ok": True,
        "action": action,
        "order": manifest.order,
        "title": diagram.get("title") or manifest.title,
        "elements": len(diagram.findall(".//element")),
        "conductors": len(diagram.findall(".//conductor")),
        "inputs": len(diagram.findall("inputs/input")),
        "qet_path": str(qet_path),
        "bytes": nbytes,
        "parts_dir": str(manifest.base_dir),
    }


def _write_fragment(path: Path, nodes: Iterable[ET.Element]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    root = ET.Element("fragment")
    for node in nodes:
        root.append(copy.deepcopy(node))
    ET.indent(root, space="    ")
    body = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    path.write_bytes(body)


def _write_diagram_shell(path: Path, diagram: ET.Element) -> None:
    shell = ET.Element("diagram", dict(diagram.attrib))
    for child in diagram:
        if child.tag in ("elements", "conductors", "inputs"):
            continue
        shell.append(copy.deepcopy(child))
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(shell, space="    ")
    body = ET.tostring(shell, encoding="utf-8", xml_declaration=True)
    path.write_bytes(body)


def _group_by_x_column(
    nodes: Sequence[ET.Element],
    *,
    tag: str,
    columns: Sequence[Dict[str, Any]],
    default: str = "misc",
) -> Dict[str, List[ET.Element]]:
    groups: Dict[str, List[ET.Element]] = {c["name"]: [] for c in columns}
    groups[default] = []
    for node in nodes:
        try:
            x = float(node.get("x") or 0)
        except ValueError:
            x = 0.0
        name = default
        for col in columns:
            raw_min, raw_max = col.get("x_min"), col.get("x_max")
            xmin = float("-inf") if raw_min is None else float(raw_min)
            xmax = float("inf") if raw_max is None else float(raw_max)
            if xmin <= x < xmax:
                name = str(col["name"])
                break
        groups.setdefault(name, []).append(node)
    return {k: v for k, v in groups.items() if v}


def split_diagram(
    qet_path: Path,
    *,
    order: int,
    out_dir: Path,
    target_qet: Optional[Path] = None,
    title: str = "",
    folio_key: str = "",
    split_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    root = load_qet_root(qet_path)
    diagram = find_diagram(root, order=order)
    if diagram is None:
        raise ValueError(f"no diagram with order={order} in {qet_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_diagram_shell(out_dir / "diagram.xml", diagram)

    elements = [copy.deepcopy(e) for e in diagram.findall("elements/element")]
    conductors = [copy.deepcopy(c) for c in diagram.findall("conductors/conductor")]
    inputs = [copy.deepcopy(i) for i in diagram.findall("inputs/input")]

    cfg = split_cfg or {}
    mode = cfg.get("mode") or "by_x_column"

    element_files: List[str] = []
    input_files: List[str] = []

    if mode == "single_file":
        ep = out_dir / "elements.xml"
        _write_fragment(ep, elements)
        element_files.append(ep.name)
        ip = out_dir / "inputs.xml"
        if inputs:
            _write_fragment(ip, inputs)
            input_files.append(ip.name)
    else:
        columns = cfg.get("columns") or _default_p20_columns()
        el_groups = _group_by_x_column(elements, tag="element", columns=columns)
        elements_dir = out_dir / "elements"
        for name in sorted(el_groups):
            fp = elements_dir / f"{name}.xml"
            _write_fragment(fp, el_groups[name])
            element_files.append(_posix_relpath(fp, out_dir))

        in_groups = _group_by_x_column(inputs, tag="input", columns=columns)
        inputs_dir = out_dir / "inputs"
        for name in sorted(in_groups):
            fp = inputs_dir / f"{name}.xml"
            _write_fragment(fp, in_groups[name])
            input_files.append(_posix_relpath(fp, out_dir))

    cond_path = out_dir / "conductors.xml"
    _write_fragment(cond_path, conductors)

    manifest = PartsManifest(
        order=order,
        title=title or diagram.get("title") or "",
        folio_key=folio_key,
        diagram=out_dir / "diagram.xml",
        layers=[
            LayerSpec("elements", "elements", dir=out_dir / "elements", pattern="*.xml")
            if mode != "single_file"
            else LayerSpec("elements", "elements", path=out_dir / "elements.xml"),
            LayerSpec("conductors", "conductors", path=cond_path),
            LayerSpec(
                "inputs", "inputs",
                dir=out_dir / "inputs" if mode != "single_file" else None,
                path=out_dir / "inputs.xml" if mode == "single_file" and inputs else None,
                pattern="*.xml",
            ),
        ],
        target_qet=_resolve_target_qet(target_qet or qet_path, out_dir),
        split=cfg,
        base_dir=out_dir,
    )
    manifest.save()

    return {
        "ok": True,
        "order": order,
        "title": manifest.title,
        "out_dir": str(out_dir),
        "elements": len(elements),
        "conductors": len(conductors),
        "inputs": len(inputs),
        "element_files": element_files,
        "input_files": input_files,
        "conductors_file": cond_path.name,
    }


def _resolve_target_qet(qet_path: Path, out_dir: Path) -> Path:
    qet_path = qet_path.resolve()
    parts_root = out_dir.resolve().parent
    for base in (parts_root.parent, parts_root):
        try:
            return qet_path.relative_to(base)
        except ValueError:
            continue
    return qet_path


def _default_p20_columns() -> List[Dict[str, Any]]:
    """Five bus columns for DEMO001 P20 (L1|L2|L3|N|PE)."""
    return [
        {"name": "header", "x_min": None, "x_max": 80},
        {"name": "col_l1", "x_min": 80, "x_max": 220},
        {"name": "col_l2", "x_min": 220, "x_max": 380},
        {"name": "col_l3", "x_min": 380, "x_max": 540},
        {"name": "col_n", "x_min": 540, "x_max": 690},
        {"name": "col_pe", "x_min": 690, "x_max": 10000},
    ]


def validate_parts(manifest_path: Path, *, strict: bool = False) -> Dict[str, Any]:
    manifest = PartsManifest.load(manifest_path)
    diagram = build_diagram(manifest)
    issues: List[str] = []
    warnings: List[str] = []
    elements = diagram.findall("elements/element")
    element_uuids = {e.get("uuid") for e in elements if e.get("uuid")}

    for c in diagram.findall("conductors/conductor"):
        e1, e2 = c.get("element1"), c.get("element2")
        if e1 and e1 not in element_uuids:
            issues.append(f"conductor references missing element1 {e1}")
        if e2 and e2 not in element_uuids:
            issues.append(f"conductor references missing element2 {e2}")
        if not c.get("terminal1") or not c.get("terminal2"):
            issues.append("conductor missing terminal uuid")

    seen_ids: set[str] = set()
    for e in elements:
        uid = e.get("uuid")
        if uid in seen_ids:
            issues.append(f"duplicate element uuid {uid}")
        seen_ids.add(uid)

    binding = _audit_element_binding(diagram)
    warnings.extend(binding["warnings"])

    ok = not issues and (not strict or not any(
        w for w in warnings if not w.startswith("missing_element_for:")
    ))
    return {
        "ok": ok,
        "issues": issues,
        "warnings": warnings,
        "binding": binding,
        "elements": len(elements),
        "conductors": len(diagram.findall("conductors/conductor")),
        "inputs": len(diagram.findall("inputs/input")),
        "order": manifest.order,
        "title": manifest.title,
        "folio_key": manifest.folio_key,
        "parts_dir": str(manifest.base_dir),
    }


def _plain_input_text(raw: str) -> str:
    s = html.unescape(str(raw or ""))
    s = re.sub(r"<[^>]+>", "", s)
    return s.strip()


def _element_label(element: ET.Element) -> str:
    infos = element.find("elementInformations")
    if infos is None:
        return ""
    for info in infos.findall("elementInformation"):
        if (info.get("name") or "").lower() in ("label", "designation", "tag"):
            text = (info.text or "").strip()
            if text:
                return text
    return ""


def _is_decorative_element(element: ET.Element) -> bool:
    return bool(_DECOR_ELMT.search(element.get("type") or ""))


def _is_device_element(element: ET.Element) -> bool:
    if _is_decorative_element(element):
        return False
    typ = element.get("type") or ""
    if "borne_continuite" in typ:
        return False
    if "110_network_supplies/src" in typ:
        return False
    if _DEVICE_ELMT.search(typ):
        return True
    terminals = element.find("terminals")
    if terminals is not None and len(terminals.findall("terminal")) >= 2:
        return True
    return False


def _audit_element_binding(diagram: ET.Element) -> Dict[str, Any]:
    """Find device elements without label and page inputs that look like device tags."""
    unbound_devices: List[Dict[str, str]] = []
    orphan_device_inputs: List[str] = []
    missing_elements: List[str] = []
    labels_on_elements: set[str] = set()

    for element in diagram.findall("elements/element"):
        if not _is_device_element(element):
            continue
        label = _element_label(element)
        if label:
            labels_on_elements.add(label.upper())
            continue
        unbound_devices.append({
            "uuid": (element.get("uuid") or "")[:18],
            "type": (element.get("type") or "").split("/")[-1],
            "x": element.get("x") or "",
            "y": element.get("y") or "",
        })

    inputs_el = diagram.find("inputs")
    if inputs_el is not None:
        for inp in inputs_el.findall("input"):
            plain = _plain_input_text(inp.get("text") or "")
            if not plain or plain.upper() in {"L1", "L2", "L3", "N", "PE"}:
                continue
            if plain.startswith("PDF p"):
                continue
            if re.search(r"[\u4e00-\u9fff]", plain):
                continue
            token = plain
            if not _DEVICE_PAGE_INPUT.match(token):
                continue
            if re.match(r"^-U\d+$", token, re.I):
                missing_elements.append(token)
                continue
            if token.upper() not in labels_on_elements:
                orphan_device_inputs.append(plain)

    warnings: List[str] = []
    if missing_elements:
        warnings.append(f"missing_element_for:{','.join(missing_elements)}")
    if unbound_devices:
        warnings.append(f"unbound_devices:{len(unbound_devices)}")
    if orphan_device_inputs:
        warnings.append(f"orphan_device_inputs:{len(orphan_device_inputs)}")

    return {
        "unbound_devices": unbound_devices,
        "orphan_device_inputs": orphan_device_inputs,
        "missing_elements": missing_elements,
        "warnings": warnings,
    }


def load_project_manifest(project_yaml: Path) -> Dict[str, Any]:
    if yaml is None:
        raise RuntimeError("PyYAML required: pip install pyyaml")
    data = yaml.safe_load(project_yaml.read_text(encoding="utf-8")) or {}
    base = project_yaml.parent
    folios: List[Dict[str, Any]] = []
    for item in data.get("folios") or []:
        key = str(item.get("key") or "")
        folios.append({
            "key": key,
            "order": int(item.get("order") or 0),
            "title": str(item.get("title") or ""),
            "manifest": base / f"folio_{key}" / "manifest.yaml",
            "merge": bool(item.get("merge", True)),
        })
    target = data.get("target_qet")
    return {
        "project": str(data.get("project") or ""),
        "target_qet": Path(str(target)) if target else None,
        "parts_root": base,
        "folios": folios,
    }


def validate_project(project_yaml: Path, *, strict: bool = False) -> Dict[str, Any]:
    proj = load_project_manifest(project_yaml)
    folio_reports: List[Dict[str, Any]] = []
    total_warnings = 0
    total_unbound = 0
    total_orphan = 0
    for folio in proj["folios"]:
        manifest = folio["manifest"]
        if not manifest.is_file():
            folio_reports.append({
                "ok": False,
                "folio_key": folio["key"],
                "issues": [f"missing manifest: {manifest}"],
            })
            continue
        rep = validate_parts(manifest, strict=strict)
        rep["folio_key"] = folio["key"]
        folio_reports.append(rep)
        binding = rep.get("binding") or {}
        total_unbound += len(binding.get("unbound_devices") or [])
        total_orphan += len(binding.get("orphan_device_inputs") or [])
        total_warnings += len(rep.get("warnings") or [])

    ok = all(r.get("ok") for r in folio_reports)
    return {
        "ok": ok,
        "project": proj["project"],
        "parts_root": str(proj["parts_root"]),
        "folios": folio_reports,
        "summary": {
            "folios": len(folio_reports),
            "warnings": total_warnings,
            "unbound_devices": total_unbound,
            "orphan_device_inputs": total_orphan,
        },
    }


def merge_project(
    project_yaml: Path,
    *,
    target_qet: Optional[Path] = None,
    backup: bool = True,
    skip_keys: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    proj = load_project_manifest(project_yaml)
    skip = {k.lower() for k in (skip_keys or [])}
    merges: List[Dict[str, Any]] = []
    for folio in sorted(proj["folios"], key=lambda f: f["order"]):
        if not folio.get("merge", True):
            continue
        if folio["key"].lower() in skip:
            continue
        manifest = folio["manifest"]
        if not manifest.is_file():
            merges.append({
                "ok": False,
                "folio_key": folio["key"],
                "error": f"missing manifest: {manifest}",
            })
            continue
        qet_override = target_qet
        if qet_override is None and proj["target_qet"]:
            qet_override = _project_root_from_parts(manifest.parent) / proj["target_qet"]
        merges.append(merge_parts(manifest, target_qet=qet_override, backup=backup))
    ok = all(m.get("ok") for m in merges)
    qet_path = merges[-1].get("qet_path") if merges else ""
    return {
        "ok": ok,
        "project": proj["project"],
        "qet_path": qet_path,
        "merges": merges,
    }
