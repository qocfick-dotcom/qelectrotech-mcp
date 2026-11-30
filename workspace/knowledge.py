"""Knowledge runs under workspace/knowledge/."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


class KnowledgeStore:
    def __init__(self, workspace_root: Path):
        self.root = workspace_root / "knowledge"
        self.runs_dir = self.root / "runs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def record_run(self, report: Dict[str, Any]) -> Path:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_dir = self.runs_dir / ts
        run_dir.mkdir(parents=True, exist_ok=True)
        report_path = run_dir / "report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        index = self.root / "INDEX.md"
        if not index.exists():
            index.write_text("# QET compare-loop runs\n\n", encoding="utf-8")
        with index.open("a", encoding="utf-8") as fh:
            fh.write(
                f"- `{ts}` verdict={report.get('verdict')} "
                f"folio={report.get('folio_index')}\n"
            )
        return report_path

    def record_verdict(self, record: Dict[str, Any]) -> Path:
        path = self.runs_dir / "_latest_llm_verdict.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        learnings = self.root / "learnings.md"
        if not learnings.exists():
            learnings.write_text("# Learnings\n\n", encoding="utf-8")
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        with learnings.open("a", encoding="utf-8") as fh:
            fh.write(f"- **{ts}** — LLM {record.get('verdict')}: {record.get('summary', '')}\n")
        return path
