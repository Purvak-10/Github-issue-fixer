"""Main orchestration flow for the autonomous GitHub issue fixer."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, List, Sequence, Tuple

from approval_manager import ApprovalManager
from config import settings
from fix_strategies import OllamaFixStrategy
from github_handler import GitHubHandler
from patch_applier import PatchApplier
from test_runner import TestRunner
from verification import (
    get_git_diff,
    validate_modified_file,
    validate_patch,
    validate_repository,
)


logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(message)s")


class IssueFixOrchestrator:
    """Coordinate cloning, patching, testing, approval, and PR creation."""

    def __init__(self) -> None:
        """Create all service objects used in the workflow."""

        self.github_handler = GitHubHandler()
        self.approval_manager = ApprovalManager()
        self.fix_strategy = OllamaFixStrategy()
        self.patch_applier = PatchApplier()
        self.test_runner = TestRunner()

    def process_repository(self, repo_name: str, issue_number: int | None = None) -> None:
        """Fetch a specific issue or fall back to the first open issue."""

        if issue_number is not None:
            logging.info("Fetching issue #%s for %s", issue_number, repo_name)
            try:
                issue = self.github_handler.get_issue(repo_name, issue_number)
            except Exception as exc:
                logging.error("Unable to fetch issue #%s: %s", issue_number, exc)
                return

            if getattr(issue, "pull_request", None):
                logging.info("Issue #%s is a pull request, not a normal issue.", issue_number)
                return

            if getattr(issue, "state", "").lower() != "open":
                logging.info("Issue #%s is not open.", issue_number)
                return

            logging.info("Selected issue #%s: %s", issue.number, issue.title)
            self.process_issue(repo_name, issue)
            return

        logging.info("Fetching open issues for %s", repo_name)

        try:
            issues = [
                issue
                for issue in self.github_handler.list_open_issues(repo_name)
                if not getattr(issue, "pull_request", None)
            ]
        except Exception as exc:
            logging.error("Unable to fetch issues: %s", exc)
            return

        if not issues:
            logging.info("No open issues found.")
            return

        issue = issues[0]
        logging.info("Selected issue #%s: %s", issue.number, issue.title)
        self.process_issue(repo_name, issue)

    def process_issue(self, repo_name: str, issue: Any) -> None:
        """Process one GitHub issue from clone through approval and PR creation."""

        try:
            repo_dir = self.github_handler.clone_repository(repo_name)
            if not validate_repository(repo_dir):
                logging.error("Repository clone is invalid: %s", repo_dir)
                return

            branch_name = self._build_branch_name(issue.number)
            logging.info("Creating branch %s", branch_name)
            self.github_handler.create_branch(repo_dir, branch_name)

            issue_title = getattr(issue, "title", "")
            issue_body = getattr(issue, "body", "") or ""

            relevant_files, code_context = self.collect_code_context(repo_dir, issue_title, issue_body)
            logging.info("Relevant files selected:\n%s", relevant_files or "None")
        except Exception as exc:
            logging.error("Issue processing failed: %s", exc)
            return

        tests_passed, test_logs, patch = self._resolve_issue_with_retries(
            repo_dir=repo_dir,
            issue_title=issue_title,
            issue_body=issue_body,
            relevant_files=relevant_files,
            code_context=code_context,
        )

        if not tests_passed:
            logging.error("Issue could not be resolved after %s attempt(s).", settings.max_fix_attempts)
            self.patch_applier.restore_all_backups()
            self.patch_applier.clear_backups()
            return

        diff = get_git_diff(repo_dir)
        if not diff.strip():
            logging.warning("No diff found after patch application.")

        approval_preview = self._build_diff_preview(diff)
        try:
            approved, approval_message = self.approval_manager.request_approval(
                issue_number=int(getattr(issue, "number", 0)),
                diff_preview=approval_preview,
                test_logs=test_logs,
            )
        except Exception as exc:
            logging.error("Approval flow failed: %s", exc)
            self.patch_applier.restore_all_backups()
            return

        logging.info("Approval result: %s", approval_message)

        if not approved:
            logging.info("Approval rejected. Restoring backups.")
            self.patch_applier.restore_all_backups()
            self.patch_applier.clear_backups()
            return

        logging.info("Approval received. Committing and pushing branch.")
        commit_message = f"Fix issue #{issue.number}: {issue_title}"

        try:
            self.github_handler.commit_changes(repo_dir, commit_message)
        except Exception as exc:
            logging.error("Commit failed: %s", exc)
            return

        try:
            self.github_handler.push_branch(repo_dir, branch_name)
            pull_request = self.github_handler.create_pull_request(
                repo_name=repo_name,
                branch_name=branch_name,
                issue_number=int(getattr(issue, "number", 0)),
                issue_title=issue_title,
            )
            logging.info("Pushed branch directly to origin")
            logging.info("Created pull request: %s", pull_request.html_url)
            return
        except Exception as exc:
            logging.warning(
                "Direct push failed, trying fork fallback: %s",
                self.github_handler.explain_direct_push_failure(exc, repo_name),
            )

        try:
            fork_full_name = self.github_handler.create_fork(repo_name)
            fork_owner = fork_full_name.split("/", 1)[0]
            fork_remote_url = self.github_handler.build_authenticated_url(fork_full_name)
            self.github_handler.add_remote(repo_dir, "fork", fork_remote_url)
            fork_branch_name = self._build_fork_branch_name(issue.number)
            self.github_handler.push_branch_as_remote_ref(
                repo_dir=repo_dir,
                local_branch_name=branch_name,
                remote_branch_name=fork_branch_name,
                remote_name="fork",
            )

            pull_request = self.github_handler.create_pull_request(
                repo_name=repo_name,
                branch_name=fork_branch_name,
                issue_number=int(getattr(issue, "number", 0)),
                issue_title=issue_title,
                head_owner=fork_owner,
            )
            logging.info("Pushed to fork %s on branch %s", fork_full_name, fork_branch_name)
            logging.info("Created pull request: %s", pull_request.html_url)
        except Exception as fork_exc:
            logging.error(
                "Fork publish failed: %s",
                self.github_handler.explain_fork_failure(fork_exc, repo_name),
            )
            return

    def _resolve_issue_with_retries(
        self,
        repo_dir: str,
        issue_title: str,
        issue_body: str,
        relevant_files: str,
        code_context: str,
    ) -> Tuple[bool, str, dict[str, str]]:
        """Keep asking Ollama for a better patch until tests pass or retries run out."""

        max_attempts = max(1, int(getattr(settings, "max_fix_attempts", 1)))
        last_test_logs = ""
        last_patch: dict[str, str] = {}
        failure_feedback = ""

        for attempt in range(1, max_attempts + 1):
            logging.info("Fix attempt %s of %s", attempt, max_attempts)
            self.patch_applier.restore_all_backups()

            try:
                logging.info("Generating JSON patch from Ollama")
                patch = self.fix_strategy.generate_patch(
                    issue_title=issue_title,
                    issue_body=issue_body,
                    code_context=code_context,
                    relevant_files=relevant_files,
                    feedback_context=failure_feedback,
                )
                last_patch = patch
            except Exception as exc:
                last_test_logs = str(exc)
                failure_feedback = f"Patch generation failed on attempt {attempt}: {exc}"
                logging.error("%s", failure_feedback)
                if attempt >= max_attempts:
                    return False, last_test_logs, last_patch
                continue

            is_valid, validation_message = validate_patch(patch, repo_dir)
            if not is_valid:
                last_test_logs = validation_message
                failure_feedback = f"Patch validation failed on attempt {attempt}: {validation_message}"
                logging.error("%s", failure_feedback)
                if attempt >= max_attempts:
                    return False, last_test_logs, last_patch
                continue

            logging.info("Applying patch")
            applied, apply_message, modified_file = self.patch_applier.apply_patch(repo_dir, patch)
            if not applied:
                last_test_logs = apply_message
                failure_feedback = f"Patch application failed on attempt {attempt}: {apply_message}"
                logging.error("%s", failure_feedback)
                self.patch_applier.restore_all_backups()
                self.patch_applier.clear_backups()
                if attempt >= max_attempts:
                    return False, last_test_logs, last_patch
                continue

            logging.info(apply_message)

            file_valid, file_message = validate_modified_file(modified_file)
            if not file_valid:
                last_test_logs = file_message
                failure_feedback = f"Modified file validation failed on attempt {attempt}: {file_message}"
                logging.error("%s", failure_feedback)
                self.patch_applier.restore_all_backups()
                self.patch_applier.clear_backups()
                if attempt >= max_attempts:
                    return False, last_test_logs, last_patch
                continue

            logging.info(file_message)

            logging.info("Running tests")
            tests_passed, test_logs = self.test_runner.run_tests(repo_dir)
            logging.info("Tests finished with status: %s", tests_passed)
            if test_logs.strip():
                if tests_passed:
                    logging.info("Test output:\n%s", test_logs)
                else:
                    logging.warning("Test failure output:\n%s", test_logs)

            if tests_passed:
                return True, test_logs, patch

            last_test_logs = test_logs
            failure_feedback = (
                f"Tests failed on attempt {attempt}. "
                f"Fix the repository so the failing test output goes away.\n{test_logs}"
            )
            self.patch_applier.restore_all_backups()
            self.patch_applier.clear_backups()

            if attempt >= max_attempts:
                self.patch_applier.restore_all_backups()
                self.patch_applier.clear_backups()
                return False, last_test_logs, last_patch

        self.patch_applier.restore_all_backups()
        self.patch_applier.clear_backups()
        return False, last_test_logs, last_patch

    def collect_code_context(
        self,
        repo_dir: str,
        issue_title: str,
        issue_body: str,
    ) -> Tuple[str, str]:
        """Select relevant files and build a compact code context for the model."""

        repo_path = Path(repo_dir)
        keywords = self._extract_keywords(issue_title, issue_body)
        source_files = self._discover_source_files(repo_path)

        scored_files: List[Tuple[int, Path]] = []

        for file_path in source_files:
            score = self._score_file(file_path, keywords)
            scored_files.append((score, file_path))

        scored_files.sort(key=lambda item: item[0], reverse=True)
        selected_files = [path for score, path in scored_files[:5] if score > 0]

        if not selected_files:
            selected_files = source_files[:5]

        relevant_file_list = "\n".join(str(path.relative_to(repo_path)) for path in selected_files)
        code_chunks = []

        for file_path in selected_files:
            try:
                content = file_path.read_text(encoding="utf-8")
            except Exception:
                continue

            relative_path = file_path.relative_to(repo_path)
            code_chunks.append(f"FILE: {relative_path}\n{content[:4000]}")

        return relevant_file_list, "\n\n".join(code_chunks)

    def _discover_source_files(self, repo_path: Path) -> List[Path]:
        """Find small source files that are useful for issue fixing."""

        files: List[Path] = []
        allowed_suffixes = {".py", ".md", ".txt", ".toml", ".ini", ".cfg", ".json"}

        for path in repo_path.rglob("*"):
            if not path.is_file():
                continue

            if ".github_issue_fixer_backups" in path.parts:
                continue

            if path.suffix.lower() in allowed_suffixes:
                files.append(path)

        return sorted(files)

    def _extract_keywords(self, issue_title: str, issue_body: str) -> List[str]:
        """Turn the issue text into a small keyword list."""

        text = f"{issue_title} {issue_body}".lower()
        words = [word.strip(".,:;!?()[]{}<>\"'") for word in text.split()]
        return [word for word in words if len(word) > 3]

    def _score_file(self, file_path: Path, keywords: Sequence[str]) -> int:
        """Score a file by how many issue keywords appear in its name or content."""

        score = 0
        haystack = file_path.name.lower()

        try:
            content = file_path.read_text(encoding="utf-8").lower()
        except Exception:
            content = ""

        haystack = f"{haystack}\n{content}"

        for keyword in keywords:
            if keyword in haystack:
                score += 1

        return score

    def _build_branch_name(self, issue_number: int) -> str:
        """Build a short fix branch name for the selected issue."""

        return f"fix/issue-{issue_number}"

    def _build_fork_branch_name(self, issue_number: int) -> str:
        """Build a unique branch name for fork publishing to avoid branch collisions."""

        timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        return f"fix/issue-{issue_number}-{timestamp}"

    def _build_diff_preview(self, diff: str, limit: int = 3000) -> str:
        """Trim the diff so the local approval prompt stays readable."""

        if len(diff) <= limit:
            return diff

        return f"{diff[:limit]}\n\n... diff truncated ..."
