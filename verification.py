"""Small verification helpers for patch application and Git status."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field


class PatchInstruction(BaseModel):
    """Describe one exact file replacement returned by Ollama."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(..., min_length=1)
    find: str = Field(..., min_length=1)
    replace: str = Field(..., min_length=1)


def normalize_patch_payload(payload: Any) -> dict[str, str]:
    """Convert model output into the exact `file`, `find`, and `replace` shape."""

    if not isinstance(payload, Mapping):
        raise TypeError("Patch payload must be a mapping")

    normalized: dict[str, str] = {}
    key_map = {
        "file": "file",
        "path": "file",
        "filename": "file",
        "find": "find",
        "search": "find",
        "old": "find",
        "match": "find",
        "replace": "replace",
        "replacement": "replace",
        "new": "replace",
        "new_text": "replace",
        "patch": "replace",
    }

    for key, value in payload.items():
        normalized_key = key_map.get(str(key).strip().lower())
        if normalized_key is None:
            continue

        if value is None:
            continue

        normalized[normalized_key] = str(value)

    return normalized


def locate_patch_span(content: str, needle: str) -> Optional[Tuple[int, int]]:
    """Find a patch target using exact matching first and whitespace-tolerant fallback."""

    if not needle:
        return None

    exact_index = content.find(needle)
    if exact_index != -1:
        return exact_index, exact_index + len(needle)

    tokens = [token for token in re.split(r"\s+", needle.strip()) if token]
    if not tokens:
        return None

    pattern = r"\s+".join(re.escape(token) for token in tokens)
    match = re.search(pattern, content, flags=re.DOTALL)
    if not match:
        return None

    return match.start(), match.end()


def validate_repository(repo_dir: str) -> bool:
    """Return `True` when the cloned repository path exists on disk."""

    return os.path.isdir(repo_dir)


def validate_patch(patch: Mapping[str, Any], repo_dir: str) -> Tuple[bool, str]:
    """Check that a patch points at a real file and can be applied safely."""

    try:
        instruction = PatchInstruction.model_validate(normalize_patch_payload(patch))
    except Exception as exc:
        return False, f"Invalid patch payload: {exc}"

    file_path = Path(repo_dir) / instruction.file

    if not file_path.exists():
        return False, f"Target file does not exist: {instruction.file}"

    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception as exc:
        return False, f"Unable to read target file: {exc}"

    if not content.strip():
        return False, f"Target file is empty: {instruction.file}"

    if locate_patch_span(content, instruction.find) is None:
        return False, f"Find text was not found in {instruction.file}"

    return True, "Patch validated"


def validate_modified_file(file_path: str) -> Tuple[bool, str]:
    """Check that an edited file exists and still contains content."""

    path = Path(file_path)

    if not path.exists():
        return False, f"Modified file missing: {file_path}"

    try:
        content = path.read_text(encoding="utf-8")
    except Exception as exc:
        return False, f"Unable to read modified file: {exc}"

    if not content.strip():
        return False, f"Modified file is empty: {file_path}"

    return True, "Modified file validated"


def get_git_diff(repo_dir: str) -> str:
    """Return the current git diff for the repository."""

    result = subprocess.run(
        ["git", "-C", repo_dir, "diff"],
        capture_output=True,
        text=True,
        check=False,
    )

    return result.stdout


def has_changes(repo_dir: str) -> bool:
    """Return `True` when `git diff` reports local modifications."""

    return bool(get_git_diff(repo_dir).strip())
