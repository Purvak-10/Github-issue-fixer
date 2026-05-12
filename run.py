"""Command-line entrypoint for the autonomous GitHub issue fixer."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from orchestrator import IssueFixOrchestrator


def normalize_repository_input(repository: str) -> str:
    """Convert a GitHub URL or owner/repo string into owner/repo format."""

    value = repository.strip()

    if value.startswith("http://") or value.startswith("https://"):
        parsed = urlparse(value)
        path = parsed.path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        parts = [part for part in path.split("/") if part]
        if len(parts) < 2:
            raise ValueError("GitHub URL must include owner and repository name")
        return f"{parts[0]}/{parts[1]}"

    if value.startswith("git@github.com:"):
        path = value.split("git@github.com:", 1)[1]
        if path.endswith(".git"):
            path = path[:-4]
        parts = [part for part in path.split("/") if part]
        if len(parts) < 2:
            raise ValueError("GitHub SSH URL must include owner and repository name")
        return f"{parts[0]}/{parts[1]}"

    match = re.fullmatch(r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", value)
    if not match:
        raise ValueError("Repository must look like owner/repo or a GitHub URL")

    return f"{match.group(1)}/{match.group(2)}"


def normalize_issue_input(issue_value: str) -> int:
    """Convert an issue number or issue URL into an issue number."""

    value = issue_value.strip()

    if not value:
        raise ValueError("Issue number is required")

    if value.startswith("http://") or value.startswith("https://"):
        parsed = urlparse(value)
        parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(parts) < 4 or parts[-2] != "issues":
            raise ValueError("GitHub issue URL must look like /owner/repo/issues/123")
        return int(parts[-1])

    if value.startswith("#"):
        value = value[1:]

    if not value.isdigit():
        raise ValueError("Issue number must be a positive integer")

    return int(value)


def main() -> None:
    """Read repository input, normalize it, and start the orchestration flow."""

    repo_input = input("Enter GitHub repository URL or owner/repo: ")
    repo_name = normalize_repository_input(repo_input)

    issue_input = input("Enter GitHub issue number or issue URL: ")
    issue_number = normalize_issue_input(issue_input)

    orchestrator = IssueFixOrchestrator()
    orchestrator.process_repository(repo_name, issue_number)


if __name__ == "__main__":
    main()
