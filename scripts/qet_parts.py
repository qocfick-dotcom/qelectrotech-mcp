#!/usr/bin/env python3
"""CLI: split a QET folio into XML parts, or merge parts back into .qet."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qet_xml.parts import (  # noqa: E402
    merge_parts,
    merge_project,
    split_diagram,
    validate_parts,
    validate_project,
)


def _cmd_split(args: argparse.Namespace) -> int:
    result = split_diagram(
        Path(args.qet),
        order=args.order,
        out_dir=Path(args.out),
        target_qet=Path(args.target_qet) if args.target_qet else None,
        title=args.title or "",
        folio_key=args.folio_key or "",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    if args.validate:
        result = validate_parts(Path(args.manifest))
    else:
        result = merge_parts(
            Path(args.manifest),
            target_qet=Path(args.qet) if args.qet else None,
            backup=not args.no_backup,
        )
        if not args.no_gui:
            root = Path(__file__).resolve().parents[1]
            sys.path.insert(0, str(root))
            from qet_xml.parts import PartsManifest, resolve_target_qet
            from workspace.gui import ensure_gui_project

            m = PartsManifest.load(Path(args.manifest))
            qet = resolve_target_qet(m, Path(args.qet) if args.qet else None)
            gui = ensure_gui_project(qet)
            result["gui"] = gui
            result["gui_ok"] = bool(gui.get("ok"))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def _cmd_validate_all(args: argparse.Namespace) -> int:
    result = validate_project(Path(args.project_yaml), strict=args.strict)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def _cmd_merge_all(args: argparse.Namespace) -> int:
    result = merge_project(
        Path(args.project_yaml),
        target_qet=Path(args.qet) if args.qet else None,
        backup=not args.no_backup,
        skip_keys=args.skip or None,
    )
    if not args.no_gui and result.get("ok") and result.get("qet_path"):
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root))
        from workspace.gui import ensure_gui_project

        gui = ensure_gui_project(Path(result["qet_path"]))
        result["gui"] = gui
        result["gui_ok"] = bool(gui.get("ok"))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="QET diagram XML split/merge")
    sub = parser.add_subparsers(dest="command", required=True)

    p_split = sub.add_parser("split", help="extract one folio into qet_parts/")
    p_split.add_argument("qet", help="source .qet file")
    p_split.add_argument("-o", "--out", required=True, help="output parts directory")
    p_split.add_argument("--order", type=int, required=True, help="diagram order attr")
    p_split.add_argument("--target-qet", help="target .qet path stored in manifest")
    p_split.add_argument("--title", default="", help="folio title metadata")
    p_split.add_argument("--folio-key", default="", help="folio key metadata e.g. 20")
    p_split.set_defaults(func=_cmd_split)

    p_merge = sub.add_parser("merge", help="assemble parts into .qet")
    p_merge.add_argument("manifest", help="manifest.yaml inside parts folder")
    p_merge.add_argument("--qet", help="override target .qet")
    p_merge.add_argument("--no-backup", action="store_true")
    p_merge.add_argument("--no-gui", action="store_true",
                         help="do not auto-launch/reload QET GUI after merge")
    p_merge.add_argument(
        "--validate", action="store_true",
        help="build diagram in memory and check conductor refs only",
    )
    p_merge.set_defaults(func=_cmd_merge)

    p_va = sub.add_parser("validate-all", help="validate every folio in project.yaml")
    p_va.add_argument("project_yaml", help="qet_parts/project.yaml")
    p_va.add_argument("--strict", action="store_true",
                      help="fail on binding warnings (unbound devices / orphan inputs)")
    p_va.set_defaults(func=_cmd_validate_all)

    p_ma = sub.add_parser("merge-all", help="merge every folio in project.yaml into .qet")
    p_ma.add_argument("project_yaml", help="qet_parts/project.yaml")
    p_ma.add_argument("--qet", help="override target .qet")
    p_ma.add_argument("--no-backup", action="store_true")
    p_ma.add_argument("--no-gui", action="store_true")
    p_ma.add_argument("--skip", nargs="*", default=[], help="folio keys to skip e.g. cover")
    p_ma.set_defaults(func=_cmd_merge_all)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
