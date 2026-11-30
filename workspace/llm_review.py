"""LLM vision review package for folio PNG vs PDF reference."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_CHECKLIST: List[str] = [
    "导线是否为连续竖直线（无多余折线/jog）",
    "端子是否已连接（无孤立红色未连接点）",
    "文字是否与导线/符号重叠",
    "字号可读、列间距舒适",
    "与 PDF 参考图相比：符号齐全、线号一致、版式合理",
]

FOLIO_CHECKLISTS: Dict[str, List[str]] = {
    "p20": [
        "L1/L2/L3/N/PE 五条端子排是否并排、母线是否在列中央",
        "各端子上下线号是否与 PDF 一致",
        "文字是否在引线走廊外，竖排是否可读",
        "PE/N 密集列是否无叠字",
    ],
}


def build_review_prompt(
    *,
    project_code: str = "DEMO001",
    folio_title: str = "",
    folio_key: str = "",
    pdf_page: Optional[int] = None,
    checklist: Optional[List[str]] = None,
    extra_context: str = "",
) -> str:
    items = checklist or FOLIO_CHECKLISTS.get(folio_key) or DEFAULT_CHECKLIST
    pdf_hint = f"（PDF p{pdf_page}）" if pdf_page else ""
    lines = [
        f"项目：{project_code}",
        f"页：{folio_title}{pdf_hint}",
        "",
        "请逐项检查并给出 pass/fail 及具体差异：",
    ]
    for i, item in enumerate(items, 1):
        lines.append(f"{i}. {item}")
    if extra_context:
        lines.extend(["", "附加上下文：", extra_context])
    lines.extend(
        [
            "",
            "输出 JSON（不要 markdown 代码块）：",
            '{"verdict":"pass|fail","score":0-100,"issues":[{"severity":"critical|major|minor","item":"...","detail":"..."}],"summary":"一句话"}',
        ]
    )
    return "\n".join(lines)


def prepare_llm_review(
    image_path: Path,
    *,
    reference_image_path: Optional[Path] = None,
    project_code: str = "DEMO001",
    folio_title: str = "",
    folio_key: str = "",
    pdf_page: Optional[int] = None,
    checklist: Optional[List[str]] = None,
    extra_context: str = "",
) -> Dict[str, Any]:
    if not image_path.is_file():
        return {"ok": False, "error": f"Image not found: {image_path}"}

    prompt = build_review_prompt(
        project_code=project_code,
        folio_title=folio_title,
        folio_key=folio_key,
        pdf_page=pdf_page,
        checklist=checklist,
        extra_context=extra_context,
    )
    refs: List[str] = [str(image_path.resolve())]
    if reference_image_path and reference_image_path.is_file():
        refs.append(str(reference_image_path.resolve()))

    return {
        "ok": True,
        "verdict": "pending_llm",
        "image_path": str(image_path.resolve()),
        "reference_image_path": str(reference_image_path.resolve())
        if reference_image_path and reference_image_path.is_file()
        else None,
        "image_paths_for_llm": refs,
        "review_prompt": prompt,
        "checklist": checklist or FOLIO_CHECKLISTS.get(folio_key) or DEFAULT_CHECKLIST,
        "folio_key": folio_key,
        "agent_instructions": (
            "【强制读图】用 Read/视觉打开 image_paths_for_llm（QET 导出 + PDF 参考），"
            "按 review_prompt 逐条对照，禁止只读 JSON。"
            "完成后调用 qet_record_visual_verdict 写入 pass/fail。"
        ),
    }


def save_review_artifact(workspace_root: Path, package: Dict[str, Any]) -> Path:
    path = workspace_root / "knowledge" / "runs" / "_latest_review.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    package["review_artifact"] = str(path)
    return path
