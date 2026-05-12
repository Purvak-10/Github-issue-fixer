"""Lightweight test execution helper for small repositories."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple


class TestRunner:
    """Run pytest when available, otherwise fall back to plain Python files."""

    def run_tests(self, repo_dir: str) -> Tuple[bool, str]:
        """Execute the best available test command and return logs."""

        repo_path = Path(repo_dir).resolve()
        pytest_available = importlib.util.find_spec("pytest") is not None
        test_files = self._discover_test_files(repo_path)

        if pytest_available and test_files:
            return self._run_command([sys.executable, "-m", "pytest"], repo_path)

        if test_files:
            return self._run_python_test_files(test_files, repo_path)

        return self._run_compile_check(repo_path)

    def _discover_test_files(self, repo_path: Path) -> List[Path]:
        """Find small pytest-style test files in the repository."""

        discovered: List[Path] = []

        for path in repo_path.rglob("test_*.py"):
            discovered.append(path)

        for path in repo_path.rglob("*_test.py"):
            if path not in discovered:
                discovered.append(path)

        return sorted(discovered)

    def _run_command(self, command: List[str], repo_path: Path) -> Tuple[bool, str]:
        """Run a shell command and capture stdout and stderr together."""

        result = subprocess.run(
            command,
            cwd=repo_path,
            capture_output=True,
            text=True,
            check=False,
        )

        output = f"{result.stdout}\n{result.stderr}".strip()
        return result.returncode == 0, output

    def _run_python_test_files(self, test_files: List[Path], repo_path: Path) -> Tuple[bool, str]:
        """Execute each discovered test file with the current Python interpreter."""

        logs: List[str] = []

        for test_file in test_files:
            ok, output = self._run_command([sys.executable, str(test_file.resolve())], repo_path)
            logs.append(f"{test_file.name}:\n{output}")

            if not ok:
                return False, "\n\n".join(logs)

        return True, "\n\n".join(logs) if logs else "No test output"

    def _run_compile_check(self, repo_path: Path) -> Tuple[bool, str]:
        """Fall back to a simple Python compile check when no tests exist."""

        python_files = [path for path in repo_path.rglob("*.py") if ".github_issue_fixer_backups" not in str(path)]

        if not python_files:
            return True, "No Python files found for validation"

        command = [sys.executable, "-m", "py_compile", *[str(path.resolve()) for path in python_files]]
        return self._run_command(command, repo_path)
