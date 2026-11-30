"""Single-process transaction manager for safe agent edits."""
from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TransactionManager:
    def __init__(self) -> None:
        self._active: dict[str, Any] | None = None

    @property
    def active(self) -> bool:
        return self._active is not None

    def begin(self, project_path: Path, baseline: dict[str, Any]) -> dict:
        if self._active is not None:
            raise RuntimeError("a transaction is already active")
        if not project_path.is_file():
            raise FileNotFoundError(project_path)
        handle, backup_name = tempfile.mkstemp(
            suffix=".qet", prefix="qet_transaction_")
        import os
        os.close(handle)
        backup = Path(backup_name)
        shutil.copy2(project_path, backup)
        self._active = {
            "project": project_path,
            "backup": backup,
            "baseline": baseline,
            "base_sha256": _digest(project_path),
        }
        return {
            "active": True,
            "project": str(project_path),
            "base_sha256": self._active["base_sha256"],
        }

    def preview(self, current: dict[str, Any]) -> dict:
        if self._active is None:
            raise RuntimeError("no active transaction")
        baseline = self._active["baseline"]
        before = {item["key"]: item for item in baseline.get("findings", [])}
        after = {item["key"]: item for item in current.get("findings", [])}
        introduced = [after[key] for key in sorted(after.keys() - before.keys())]
        resolved = [before[key] for key in sorted(before.keys() - after.keys())]
        unchanged = len(before.keys() & after.keys())
        return {
            "active": True,
            "project": str(self._active["project"]),
            "changed": _digest(self._active["project"]) !=
                       self._active["base_sha256"],
            "before": baseline.get("summary", {}),
            "after": current.get("summary", {}),
            "introduced": introduced,
            "resolved": resolved,
            "unchanged": unchanged,
            "safe_to_commit": (
                not introduced
                and current.get("summary", {}).get("errors", 0)
                <= baseline.get("summary", {}).get("errors", 0)
            ),
        }

    def commit(self) -> dict:
        if self._active is None:
            raise RuntimeError("no active transaction")
        result = {
            "active": False,
            "committed": True,
            "project": str(self._active["project"]),
            "sha256": _digest(self._active["project"]),
        }
        self._active["backup"].unlink(missing_ok=True)
        self._active = None
        return result

    def rollback(self) -> dict:
        if self._active is None:
            raise RuntimeError("no active transaction")
        project = self._active["project"]
        backup = self._active["backup"]
        shutil.copy2(backup, project)
        backup.unlink(missing_ok=True)
        result = {
            "active": False,
            "rolled_back": True,
            "project": str(project),
            "sha256": _digest(project),
        }
        self._active = None
        return result
