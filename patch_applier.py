"""Apply and roll back AI-generated patches safely."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Mapping, Tuple

from verification import PatchInstruction, locate_patch_span, normalize_patch_payload


class PatchApplier:
    """Back up files, apply replacements, and restore originals if needed."""

    def __init__(self) -> None:
        """Create an empty backup registry for the current run."""

        self._backups: dict[str, str] = {}

    def backup_file(self, file_path: str) -> str:
        """Copy a file into a backup location and return the backup path."""

        source = Path(file_path)
        backup_root = Path("/tmp") / "github_issue_fixer_backups"
        backup_dir = backup_root / source.parent.as_posix().lstrip("/").replace("/", "__")
        backup_dir.mkdir(parents=True, exist_ok=True)

        backup_path = backup_dir / source.name
        shutil.copy2(source, backup_path)
        self._backups[str(source)] = str(backup_path)

        return str(backup_path)

    def apply_patch(
        self,
        repo_dir: str,
        patch: Mapping[str, Any],
    ) -> Tuple[bool, str, str]:
        """Apply a single `find` and `replace` patch to a repository file."""

        try:
            instruction = PatchInstruction.model_validate(normalize_patch_payload(patch))
        except Exception as exc:
            return False, f"Invalid patch payload: {exc}", ""

        file_path = Path(repo_dir) / instruction.file

        if not file_path.exists():
            return False, f"File does not exist: {instruction.file}", ""

        try:
            original = file_path.read_text(encoding="utf-8")
        except Exception as exc:
            return False, f"Unable to read file: {exc}", ""

        span = locate_patch_span(original, instruction.find)
        if span is None:
            return False, f"Find text not found in {instruction.file}", ""

        self.backup_file(str(file_path))
        start, end = span
        updated = f"{original[:start]}{instruction.replace}{original[end:]}"

        try:
            file_path.write_text(updated, encoding="utf-8")
        except Exception as exc:
            self.restore_backup(str(file_path))
            return False, f"Unable to write file: {exc}", ""

        return True, f"Applied patch to {instruction.file}", str(file_path)

    def restore_backup(self, file_path: str) -> Tuple[bool, str]:
        """Restore a file from the most recent backup copy."""

        source = Path(file_path)
        backup_path = self._backups.get(str(source))

        if not backup_path:
            return False, f"No backup recorded for {file_path}"

        backup = Path(backup_path)

        if not backup.exists():
            return False, f"Backup file missing: {backup_path}"

        try:
            shutil.copy2(backup, source)
        except Exception as exc:
            return False, f"Unable to restore backup: {exc}"

        return True, f"Restored backup for {file_path}"

    def restore_all_backups(self) -> Tuple[bool, str]:
        """Restore every backed-up file in reverse order of application."""

        messages: list[str] = []

        for file_path in list(self._backups.keys()):
            restored, message = self.restore_backup(file_path)
            messages.append(message)

            if not restored:
                return False, "\n".join(messages)

        return True, "\n".join(messages) if messages else "No backups to restore"

    def clear_backups(self) -> None:
        """Forget all recorded backups after a run finishes or is reset."""

        self._backups.clear()
