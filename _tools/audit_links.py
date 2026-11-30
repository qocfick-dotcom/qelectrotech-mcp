"""Read-only audit of QET native folio reports and exported PDF GoTo links.

Usage:
  py -3.14 audit_links.py PROJECT.qet [--pdf FINAL.pdf]
      [--output REPORT.json] [--require-native-links]

Only --output is written. The QET and PDF inputs are never modified.
Dependencies: Python standard library; PyMuPDF (fitz) when --pdf is supplied.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

NATIVE_TYPES = {"next_report", "previous_report"}
OPPOSITE = {"next_report": "previous_report", "previous_report": "next_report"}
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
REFERENCE = re.compile(r"^\s*(\d+)\s+(\d+)\s+R\s*$")


def issue(rule, **details):
    return {"rule": rule, **details}


def embedded_definitions(root):
    result = {}

    def walk(node, prefix=""):
        for child in node:
            if child.tag == "category":
                walk(child, prefix + child.get("name", "") + "/")
            elif child.tag == "element" and child.find("definition") is not None:
                result[prefix + child.get("name", "")] = child.find("definition")

    collection = root.find("collection")
    if collection is not None:
        walk(collection)
    return result


def label_binding(element, definition):
    dynamic = element.find("dynamic_texts")
    nodes = list(dynamic) if dynamic is not None else list(definition.findall(".//dynamic_text"))
    for node in nodes:
        source = node.get("text_from", "")
        if source == "ElementInfo" and node.findtext("info_name", "") == "label":
            return "ElementInfo/label"
        body = " ".join(node.itertext()) + " " + " ".join(node.attrib.values())
        if source == "CompositeText" and "%{label}" in body:
            return "CompositeText/%{label}"
    return None


def audit_qet(path):
    root = ET.parse(path).getroot()
    defs = embedded_definitions(root)
    instances, duplicates, all_elements = {}, set(), []
    errors, warnings = [], []
    for page_index, diagram in enumerate(root.findall("diagram")):
        for element in diagram.findall("elements/element"):
            eid = element.get("uuid", "").strip()
            uri = element.get("type", "")
            definition = defs.get(uri.removeprefix("embed://"))
            if definition is None:
                warnings.append(issue("definition_not_embedded_or_missing", uuid=eid, type=uri,
                                      page=page_index + 1))
            kind = definition.get("link_type", "simple") if definition is not None else "unknown"
            links = [(n.get("uuid") or n.text or "").strip()
                     for n in element.findall("links_uuids/link_uuid")]
            record = {"uuid": eid, "page": page_index + 1,
                      "folio_title": diagram.get("title", ""), "definition": uri,
                      "link_type": kind,
                      "label": element.findtext("elementInformations/elementInformation[@name='label']", ""),
                      "links": links,
                      "label_binding": label_binding(element, definition) if definition is not None else None}
            all_elements.append(record)
            if not eid:
                errors.append(issue("element_uuid_missing", page=page_index + 1, type=uri))
            elif eid in instances:
                duplicates.add(eid)
                errors.append(issue("element_uuid_duplicate", uuid=eid))
            else:
                instances[eid] = record
    native = {key: value for key, value in instances.items() if value["link_type"] in NATIVE_TYPES}
    incoming = defaultdict(list)
    for eid, record in native.items():
        for target in record["links"]:
            incoming[target].append(eid)
    paired, unpaired, invalid = [], [], []
    for eid, record in native.items():
        reasons = []
        links = record["links"]
        if not links:
            unpaired.append(eid)
        elif len(links) != 1:
            reasons.append(issue("native_report_requires_one_partner", count=len(links)))
        if eid in duplicates:
            reasons.append(issue("native_uuid_ambiguous"))
        for target in links:
            other = instances.get(target)
            if other is None:
                reasons.append(issue("native_partner_missing", target=target))
                continue
            if target in duplicates:
                reasons.append(issue("native_partner_uuid_ambiguous", target=target))
            if other["link_type"] != OPPOSITE[record["link_type"]]:
                reasons.append(issue("native_partner_type_not_opposite", target=target,
                                     expected=OPPOSITE[record["link_type"]], actual=other["link_type"]))
            if other["links"] != [eid]:
                reasons.append(issue("native_link_not_reciprocal_one_to_one", target=target,
                                     reverse_links=other["links"]))
            if len(incoming.get(target, [])) != 1:
                reasons.append(issue("native_partner_has_multiple_sources", target=target,
                                     sources=incoming.get(target, [])))
            if target == eid:
                reasons.append(issue("native_report_self_link"))
        if links and len(incoming.get(eid, [])) != 1:
            reasons.append(issue("native_report_incoming_not_one", sources=incoming.get(eid, [])))
        if reasons:
            invalid.append({"uuid": eid, "page": record["page"], "reasons": reasons})
        elif len(links) == 1:
            paired.append(eid)
    # Exclude both sides if either side has an invalid graph relation.
    paired_set = set(paired)
    paired = [eid for eid in paired if native[eid]["links"][0] in paired_set]
    pairs = sorted({tuple(sorted((eid, native[eid]["links"][0]))) for eid in paired})
    expected_directions = Counter((native[eid]["page"], instances[native[eid]["links"][0]]["page"])
                                  for eid in paired)
    if unpaired:
        warnings.append(issue("unpaired_native_reports", count=len(unpaired), uuids=unpaired))
    if invalid:
        errors.append(issue("invalid_native_report_relations", count=len(invalid)))
    if not native:
        status = "not_implemented"
    elif errors:
        status = "fail"
    elif unpaired:
        status = "incomplete"
    else:
        status = "pass"
    missing_bindings = [r for r in native.values() if not r["label_binding"]]
    if missing_bindings:
        warnings.append(issue("native_reports_without_dynamic_label_binding",
                              uuids=[r["uuid"] for r in missing_bindings]))
    return {"status": status, "pages": len(root.findall("diagram")), "instances": len(all_elements),
            "native_report_elements": len(native), "paired_native_elements": len(paired),
            "valid_native_pairs": len(pairs), "unpaired_native_reports": len(unpaired),
            "invalid_native_reports": invalid, "pairs": [list(p) for p in pairs],
            "native_reports": list(native.values()),
            "expected_pdf_directions": [{"source_page": a, "target_page": b, "count": n}
                                        for (a, b), n in sorted(expected_directions.items())],
            "dynamic_label_audit": {"scope": "hint_only_not_electrical_review",
                                    "all_instances_with_binding": sum(bool(r["label_binding"]) for r in all_elements),
                                    "native_instances_without_binding": len(missing_bindings)},
            "errors": errors, "warnings": warnings}


def numeric_array(raw):
    if not raw.strip().startswith("["):
        return None
    content = raw.strip()[1:-1].strip()
    tokens = content.split()
    if not all(re.fullmatch(NUMBER, token) for token in tokens):
        return None
    return [float(token) for token in tokens]


def valid_rectangle(values, bounds):
    if values is None or len(values) != 4 or not all(math.isfinite(v) for v in values):
        return False, "rectangle_requires_four_finite_numbers", None
    x0, y0, x1, y1 = values
    if x0 >= x1 or y0 >= y1:
        return False, "rectangle_has_no_positive_area", False
    bx0, by0, bx1, by1 = bounds
    if x1 <= bx0 or x0 >= bx1 or y1 <= by0 or y0 >= by1:
        return False, "rectangle_outside_page", False
    inside = x0 >= bx0 - 0.01 and y0 >= by0 - 0.01 and x1 <= bx1 + 0.01 and y1 <= by1 + 0.01
    return True, None, inside


def pdf_key(doc, xref, key):
    try:
        return doc.xref_get_key(xref, key)
    except (RuntimeError, ValueError):
        return "null", "null"


def audit_pdf(path):
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("PDF audit requires PyMuPDF: py -3.14 -m pip install pymupdf") from exc
    records, errors, warnings = [], [], []
    ignored_external = 0
    with fitz.open(path) as doc:
        if doc.needs_pass:
            raise ValueError("PDF is encrypted and requires a password")
        page_xrefs = {page.xref: i for i, page in enumerate(doc)}
        for source_index, page in enumerate(doc):
            extracted = {link.get("xref"): link for link in page.get_links() if link.get("xref")}
            # Inspect raw link annotations, including kind 4 /FitR links and links
            # whose broken targets are omitted by the high-level link resolver.
            xrefs = {item[0] for item in page.annot_xrefs()}
            xrefs.update(extracted)
            for xref in sorted(xrefs):
                if pdf_key(doc, xref, "Subtype")[1] != "/Link":
                    continue
                raw_object = doc.xref_object(xref, compressed=False)
                action_kind, action_value = pdf_key(doc, xref, "A")
                action_xref = xref
                action_prefix = "A/"
                if action_kind == "xref":
                    match = REFERENCE.match(action_value)
                    if match:
                        action_xref, action_prefix = int(match.group(1)), ""
                action = pdf_key(doc, action_xref, action_prefix + "S")[1]
                dest_kind, destination = pdf_key(doc, action_xref, action_prefix + "D")
                direct_kind, direct_destination = pdf_key(doc, xref, "Dest")
                if action == "/GoTo":
                    pass
                elif direct_kind != "null":
                    dest_kind, destination = direct_kind, direct_destination
                    action = "/Dest"
                else:
                    ignored_external += 1
                    continue
                info = {"source_page": source_index + 1, "annotation_xref": xref,
                        "pymupdf_kind": extracted.get(xref, {}).get("kind"),
                        "action": action, "destination_raw": destination,
                        "annotation_raw": raw_object, "valid": False, "problems": []}
                source_rectangle = numeric_array(pdf_key(doc, xref, "Rect")[1])
                valid, reason, inside = valid_rectangle(source_rectangle, list(page.mediabox))
                info["source_rectangle_pdf"] = source_rectangle
                if not valid:
                    info["problems"].append(issue("invalid_source_rectangle", reason=reason))
                elif not inside:
                    warnings.append(issue("source_rectangle_partially_outside_page", annotation_xref=xref))
                if dest_kind == "xref":
                    match = REFERENCE.match(destination)
                    if match:
                        destination = doc.xref_object(int(match.group(1)), compressed=False).strip()
                        dest_kind = "array" if destination.startswith("[") else "unknown"
                        info["resolved_destination_raw"] = destination
                target_index, mode, values = None, None, None
                match = re.fullmatch(r"\[\s*(\d+)\s+\d+\s+R\s*/([A-Za-z]+)\s*(.*?)\s*\]",
                                     destination, re.DOTALL)
                if match:
                    target_xref, mode = int(match.group(1)), match.group(2)
                    target_index = page_xrefs.get(target_xref)
                    info["target_page_xref"] = target_xref
                    values = match.group(3).split()
                    if target_index is None:
                        info["problems"].append(issue("destination_is_not_a_page_object", xref=target_xref))
                elif dest_kind in {"name", "string"}:
                    # Named destinations are accepted only if MuPDF resolves the
                    # actual internal link to an existing page, never from kind 4
                    # numeric-looking page strings (which are often one-based).
                    resolved = extracted.get(xref, {})
                    if resolved.get("kind") == fitz.LINK_GOTO and isinstance(resolved.get("page"), int):
                        target_index = resolved["page"]
                        mode = "NamedResolved"
                        info["named_destination"] = destination
                    else:
                        info["problems"].append(issue("named_destination_not_resolved"))
                else:
                    info["problems"].append(issue("unsupported_or_invalid_local_destination"))
                info["destination_mode"] = mode
                if target_index is not None:
                    if not 0 <= target_index < len(doc):
                        info["problems"].append(issue("target_page_out_of_range", page_index=target_index))
                    else:
                        info["target_page"] = target_index + 1
                        if mode == "FitR":
                            rect = [float(v) for v in values] if all(re.fullmatch(NUMBER, v) for v in values) else None
                            valid, reason, inside = valid_rectangle(rect, list(doc[target_index].mediabox))
                            info["target_rectangle_pdf"] = rect
                            info["target_rectangle_in_bounds"] = inside
                            if not valid:
                                info["problems"].append(issue("invalid_target_rectangle", reason=reason))
                            elif not inside:
                                warnings.append(issue("target_rectangle_partially_outside_page", annotation_xref=xref))
                        elif mode not in {"Fit", "FitB", "FitH", "FitV", "FitBH", "FitBV", "XYZ", "NamedResolved"}:
                            info["problems"].append(issue("unsupported_destination_mode", mode=mode))
                        elif mode != "NamedResolved":
                            required = {"Fit": 0, "FitB": 0, "FitH": 1, "FitV": 1,
                                        "FitBH": 1, "FitBV": 1, "XYZ": 3}[mode]
                            if len(values) != required or any(
                                    v != "null" and (not re.fullmatch(NUMBER, v) or not math.isfinite(float(v)))
                                    for v in values):
                                info["problems"].append(issue("invalid_destination_parameters", mode=mode, values=values))
                info["valid"] = not bool(info["problems"])
                if not info["valid"]:
                    errors.append(issue("invalid_internal_pdf_link", annotation_xref=xref,
                                        source_page=source_index + 1, problems=info["problems"]))
                records.append(info)
        page_count = len(doc)
    valid_count = sum(r["valid"] for r in records)
    return {"status": "fail" if errors else ("pass" if valid_count else "not_implemented"),
            "pages": page_count, "internal_links": len(records), "valid_internal_links": valid_count,
            "invalid_internal_links": len(records) - valid_count,
            "ignored_external_or_other_links": ignored_external,
            "links": records, "errors": errors, "warnings": warnings}


def audit(qet_path, pdf_path=None, require_native_links=False):
    qet = audit_qet(qet_path)
    pdf = audit_pdf(pdf_path) if pdf_path else {"status": "not_checked", "valid_internal_links": None}
    errors = list(qet["errors"])
    errors.extend(pdf.get("errors", []))
    missing = []
    if require_native_links and qet["status"] != "pass":
        errors.append(issue("required_native_links_not_complete", native_status=qet["status"]))
    if pdf_path:
        expected = qet["paired_native_elements"]
        actual = pdf["valid_internal_links"]
        if expected > actual:
            errors.append(issue("missing_pdf_links", expected_native_directed_links=expected,
                                valid_pdf_internal_links=actual, missing_at_least=expected - actual))
        actual_directions = Counter((link["source_page"], link["target_page"])
                                    for link in pdf["links"] if link["valid"])
        for direction in qet["expected_pdf_directions"]:
            key = direction["source_page"], direction["target_page"]
            if actual_directions[key] < direction["count"]:
                missing.append({**direction, "available": actual_directions[key],
                                "missing": direction["count"] - actual_directions[key]})
        if missing:
            errors.append(issue("missing_pdf_page_pair_directions", directions=missing))
        if qet["pages"] != pdf["pages"]:
            errors.append(issue("qet_pdf_page_count_mismatch", qet=qet["pages"], pdf=pdf["pages"]))
    if errors:
        status = "fail"
    elif qet["status"] == "not_implemented":
        status = "not_implemented"
    elif qet["status"] == "incomplete":
        status = "incomplete"
    elif not pdf_path:
        status = "native_pass_pdf_not_checked"
    else:
        status = "pass"
    return {"schema": "qet-native-link-audit/1.0", "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "qet_path": str(qet_path.resolve()), "pdf_path": str(pdf_path.resolve()) if pdf_path else None,
            "require_native_links": require_native_links, "status": status,
            "limits": ["Only native next_report/previous_report relations are treated as folio links; simple Bxx elements are excluded.",
                       "The PDF is inspected through raw link/action objects, not only PyMuPDF LINK_GOTO kind 1.",
                       "FitR rectangles use PDF page coordinates. Partial page overlap is a warning; empty or wholly external rectangles are invalid.",
                       "Link counts and page directions cannot by themselves prove the intended electrical signal identity.",
                       "Dynamic label binding is a display hint, not an electrical design review."],
            "qet": qet, "pdf": pdf, "missing_pdf_directions": missing, "errors": errors,
            "exit_code": 1 if errors else 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-native-links", action="store_true")
    args = parser.parse_args()
    if args.output and args.output.resolve() in {args.project.resolve(), args.pdf.resolve() if args.pdf else None}:
        parser.error("--output must not overwrite the QET or PDF input")
    try:
        result = audit(args.project, args.pdf, args.require_native_links)
    except (OSError, ValueError, RuntimeError, ET.ParseError) as exc:
        result = {"schema": "qet-native-link-audit/1.0", "status": "error",
                  "errors": [issue("audit_failed", message=str(exc))], "exit_code": 2}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        brief = {"status": result["status"], "report": str(args.output.resolve()),
                 "native_report_elements": result.get("qet", {}).get("native_report_elements"),
                 "valid_native_pairs": result.get("qet", {}).get("valid_native_pairs"),
                 "valid_pdf_internal_links": result.get("pdf", {}).get("valid_internal_links"),
                 "exit_code": result["exit_code"]}
        print(json.dumps(brief, ensure_ascii=True))
    else:
        print(json.dumps(result, ensure_ascii=True, indent=2))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
