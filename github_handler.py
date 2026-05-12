"""GitHub and git command helpers for cloning, pushing, forking, and PR creation."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Iterable

from github import Github, GithubIntegration

from config import settings


class GitHubHandler:
    """Wrap GitHub API access and git commands in one small beginner-friendly helper."""

    def __init__(self) -> None:
        """Create auth clients once and prepare the first GitHub API client."""

        self._integration: GithubIntegration | None = None
        self._installation_login: str = ""
        self._auth_mode = self._detect_auth_mode()
        self.client = self._create_client()

    def get_repo(self, repo_name: str) -> Any:
        """Return the PyGithub repository object for `owner/repo`."""

        self._refresh_client()
        return self.client.get_repo(repo_name)

    def list_open_issues(self, repo_name: str) -> Any:
        """Return the repository's open issues iterator."""

        repo = self.get_repo(repo_name)
        return repo.get_issues(state="open")

    def get_issue(self, repo_name: str, issue_number: int) -> Any:
        """Return a single GitHub issue by number for the given repository."""

        repo = self.get_repo(repo_name)
        return repo.get_issue(number=issue_number)

    def clone_repository(self, repo_name: str) -> str:
        """Clone the repository into the configured local workspace."""

        repo_url = self._build_authenticated_url(repo_name)
        repo_dir = os.path.join(settings.workspace_dir, repo_name.replace("/", "_"))

        Path(settings.workspace_dir).mkdir(parents=True, exist_ok=True)

        if not os.path.exists(repo_dir):
            subprocess.run(["git", "clone", repo_url, repo_dir], check=True)
        else:
            self._reset_existing_clone(repo_dir, repo_url, repo_name)

        return repo_dir

    def create_branch(self, repo_dir: str, branch_name: str) -> None:
        """Create and switch to a dedicated fix branch."""

        self._run_git_command(repo_dir, ["checkout", "-B", branch_name])
        self._run_git_command(repo_dir, ["config", "user.name", settings.git_user_name])
        self._run_git_command(repo_dir, ["config", "user.email", settings.git_user_email])

    def commit_changes(self, repo_dir: str, message: str) -> None:
        """Stage only meaningful source edits and create a git commit."""

        paths_to_stage = self._collect_commit_paths(repo_dir)

        if not paths_to_stage:
            raise RuntimeError("No changes found to commit")

        self._run_git_command(repo_dir, ["add", "--", *paths_to_stage])
        self._run_git_command(repo_dir, ["commit", "-m", message])

    def push_branch(self, repo_dir: str, branch_name: str) -> None:
        """Push the current branch to origin and set the upstream."""

        self.push_branch_to_remote(repo_dir, branch_name, "origin")

    def push_branch_to_remote(self, repo_dir: str, branch_name: str, remote_name: str) -> None:
        """Push the current branch to the named remote and set the upstream."""

        self._run_git_command(repo_dir, ["push", "-u", remote_name, branch_name])

    def push_branch_as_remote_ref(
        self,
        repo_dir: str,
        local_branch_name: str,
        remote_branch_name: str,
        remote_name: str,
    ) -> None:
        """Push a local branch to a differently named branch on the target remote."""

        refspec = f"{local_branch_name}:{remote_branch_name}"
        self._run_git_command(repo_dir, ["push", "-u", remote_name, refspec])

    def create_pull_request(
        self,
        repo_name: str,
        branch_name: str,
        issue_number: int,
        issue_title: str,
        head_owner: str | None = None,
    ) -> Any:
        """Create a pull request from the fix branch back into the default branch."""

        repo = self.get_repo(repo_name)
        title = f"Fix issue #{issue_number}: {issue_title}"
        body = (
            f"Autonomous fix for issue #{issue_number}.\n\n"
            f"Branch: {branch_name}\n"
            f"Repository: {repo_name}\n"
            f"Auth mode: {self.describe_auth_mode()}"
        )
        head = f"{head_owner}:{branch_name}" if head_owner else branch_name

        return repo.create_pull(
            title=title,
            body=body,
            head=head,
            base=repo.default_branch,
        )

    def create_fork(self, repo_name: str) -> str:
        """Create a fork of the repository and return the fork's full name."""

        repo = self.get_repo(repo_name)
        fork = repo.create_fork()
        fork_full_name = str(getattr(fork, "full_name", "")).strip()

        if not fork_full_name:
            raise RuntimeError("Unable to determine fork repository name")

        return fork_full_name

    def add_remote(self, repo_dir: str, remote_name: str, remote_url: str) -> None:
        """Add or update a git remote in the working repository."""

        result = subprocess.run(
            ["git", "-C", repo_dir, "remote"],
            capture_output=True,
            text=True,
            check=False,
        )
        remotes = {line.strip() for line in result.stdout.splitlines() if line.strip()}

        if remote_name in remotes:
            self._run_git_command(repo_dir, ["remote", "set-url", remote_name, remote_url])
            return

        self._run_git_command(repo_dir, ["remote", "add", remote_name, remote_url])

    def build_authenticated_url(self, repo_name: str) -> str:
        """Expose the authenticated clone URL for other workflow steps."""

        return self._build_authenticated_url(repo_name)

    def describe_auth_mode(self) -> str:
        """Return a human-readable description of the active GitHub auth strategy."""

        if self._auth_mode == "github_app":
            installation = self._installation_login or str(settings.github_app_installation_id)
            return f"GitHub App installation ({installation})"

        if self._auth_mode == "personal_access_token":
            return "Personal access token"

        return "Unauthenticated public access"

    def explain_direct_push_failure(self, exc: Exception, repo_name: str) -> str:
        """Convert a raw direct-push error into a message the user can act on."""

        message = str(exc)

        if "Permission to" in message and "denied" in message:
            return (
                f"Direct push to {repo_name} was denied. "
                "Your GitHub account needs collaborator or write access to push directly. "
                f"Current auth mode: {self.describe_auth_mode()}."
            )

        if "Authentication failed" in message or "403" in message:
            return (
                f"Direct push to {repo_name} was blocked by GitHub authentication or permissions. "
                "Check that your PAT has Contents read/write or that your GitHub App is installed "
                "on the target repository with write access."
            )

        return f"Direct push failed: {message}"

    def explain_fork_failure(self, exc: Exception, repo_name: str) -> str:
        """Convert a raw fork-publish error into a message the user can act on."""

        message = str(exc)

        if "Resource not accessible by personal access token" in message:
            return (
                f"Fork creation for {repo_name} was blocked by your PAT permissions. "
                "You need broader token permissions for fork creation "
                "(Administration write and Contents read) or collaborator access on the target repo."
            )

        if "Resource not accessible by integration" in message:
            return (
                f"Fork creation for {repo_name} was blocked by GitHub App permissions. "
                "Install the App on the destination account and source repository, or use collaborator access."
            )

        if "404" in message or "Not Found" in message:
            return (
                f"Fork publishing for {repo_name} could not access the repository. "
                "Check repository visibility and make sure the token or App installation can read it."
            )

        return (
            f"Fork publish failed for {repo_name}: {message}. "
            "You need collaborator access, broader PAT permissions, or a GitHub App installed on the target repo."
        )

    def _run_git_command(self, repo_dir: str, args: Iterable[str]) -> None:
        """Run a git command inside a repository directory and surface stderr on failure."""

        result = subprocess.run(
            ["git", "-C", repo_dir, *args],
            capture_output=True,
            text=True,
            check=False,
        )

        if result.returncode == 0:
            return

        details = result.stderr.strip() or result.stdout.strip() or "git command failed"
        raise RuntimeError(details)

    def _build_authenticated_url(self, repo_name: str) -> str:
        """Build a clone URL that can also be used for pushing when credentials exist."""

        token = self._get_active_token()

        if token:
            return f"https://x-access-token:{token}@github.com/{repo_name}.git"

        return f"https://github.com/{repo_name}.git"

    def _reset_existing_clone(self, repo_dir: str, repo_url: str, repo_name: str) -> None:
        """Reset an existing clone to a clean checkout of the default branch."""

        self._run_git_command(repo_dir, ["remote", "set-url", "origin", repo_url])
        self._run_git_command(repo_dir, ["fetch", "origin"])

        default_branch = self._get_default_branch(repo_name)

        self._run_git_command(repo_dir, ["checkout", default_branch])
        self._run_git_command(repo_dir, ["reset", "--hard", f"origin/{default_branch}"])
        self._run_git_command(repo_dir, ["clean", "-fd"])

    def _get_default_branch(self, repo_name: str) -> str:
        """Return the repository's default branch name."""

        try:
            repo = self.get_repo(repo_name)
            branch_name = str(repo.default_branch).strip()
            if branch_name:
                return branch_name
        except Exception:
            pass

        return "main"

    def _collect_commit_paths(self, repo_dir: str) -> list[str]:
        """Collect only real source changes so caches and bytecode are not staged."""

        result = subprocess.run(
            ["git", "-C", repo_dir, "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )

        paths: list[str] = []

        for line in result.stdout.splitlines():
            if len(line) < 4:
                continue

            path = line[3:].strip()
            if not path:
                continue

            if path.endswith(".pyc") or "__pycache__" in path:
                continue

            paths.append(path)

        return sorted(set(paths))

    def _detect_auth_mode(self) -> str:
        """Choose PAT auth by default and GitHub App auth when all App settings are present."""

        if (
            settings.github_app_id > 0
            and settings.github_app_installation_id > 0
            and settings.github_app_private_key_path.strip()
        ):
            return "github_app"

        if settings.github_token.strip():
            return "personal_access_token"

        return "public"

    def _create_client(self) -> Github:
        """Create a PyGithub client for the active auth mode."""

        if self._auth_mode == "github_app":
            return self._create_github_app_client()

        if self._auth_mode == "personal_access_token":
            return Github(settings.github_token)

        return Github()

    def _refresh_client(self) -> None:
        """Refresh the client before API calls so App installation tokens stay current."""

        if self._auth_mode == "github_app":
            self.client = self._create_github_app_client()

    def _create_github_app_client(self) -> Github:
        """Create a GitHub App installation client from the configured App settings."""

        private_key = self._read_github_app_private_key()
        self._integration = GithubIntegration(settings.github_app_id, private_key)
        installation = self._integration.get_app_installation(settings.github_app_installation_id)
        self._installation_login = str(getattr(getattr(installation, "account", None), "login", "")).strip()
        access_token = self._integration.get_access_token(settings.github_app_installation_id)
        return Github(access_token.token)

    def _get_active_token(self) -> str:
        """Return the token that should be used for git clone and push commands."""

        if self._auth_mode == "github_app":
            private_key = self._read_github_app_private_key()
            self._integration = GithubIntegration(settings.github_app_id, private_key)
            access_token = self._integration.get_access_token(settings.github_app_installation_id)
            return access_token.token

        return settings.github_token.strip()

    def _read_github_app_private_key(self) -> str:
        """Load the GitHub App private key from disk."""

        private_key_path = Path(settings.github_app_private_key_path)
        if not private_key_path.exists():
            raise RuntimeError(f"GitHub App private key file not found: {private_key_path}")

        return private_key_path.read_text(encoding="utf-8")
