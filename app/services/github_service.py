"""GitHub Repository Integration service.

Supports URL validation, repository accessibility verification, branch listing,
latest commit SHA lookup, and top-level file listing for pre-deployment checks.
Private repositories use encrypted Personal Access Tokens that are NEVER logged
or exposed to frontend responses.
"""

from __future__ import annotations

import hashlib
import requests
from flask import current_app

from app.utils.security import validate_github_url, validate_branch_name, sanitize_log_text


class GitHubService:
    API_BASE = "https://api.github.com"

    def __init__(self, token: str | None = None):
        self._token = (token or "").strip()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "DeployEase-Platform/1.0",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _timeout(self) -> int:
        try:
            return int(current_app.config.get("GITHUB_API_TIMEOUT", 10))
        except RuntimeError:
            return 10

    def inspect_repository(self, repo_url: str, branch: str = "main") -> dict:
        """Validate URL and query GitHub API for repo details, branch, and files.

        If outbound network access is unavailable (e.g., offline lab/sandbox), returns
        a structured warning rather than crashing so users see clear actionable info.
        """
        ok, msg, owner, repo = validate_github_url(repo_url)
        if not ok:
            return {
                "valid": False,
                "accessible": False,
                "status": "failed",
                "message": msg,
                "owner": None,
                "repo": None,
                "branches": [],
                "commit_id": None,
                "files": [],
                "is_private": False,
                "offline": False,
            }

        b_ok, b_msg = validate_branch_name(branch)
        if not b_ok:
            return {
                "valid": False,
                "accessible": False,
                "status": "failed",
                "message": b_msg,
                "owner": owner,
                "repo": repo,
                "branches": [],
                "commit_id": None,
                "files": [],
                "is_private": False,
                "offline": False,
            }

        try:
            repo_resp = requests.get(
                f"{self.API_BASE}/repos/{owner}/{repo}",
                headers=self._headers(),
                timeout=self._timeout(),
            )
            if repo_resp.status_code == 404:
                return {
                    "valid": True,
                    "accessible": False,
                    "status": "failed",
                    "message": (
                        "Repository not found or private without a valid GitHub access token. "
                        "Verify the URL or configure a repository access token."
                    ),
                    "owner": owner,
                    "repo": repo,
                    "branches": [],
                    "commit_id": None,
                    "files": [],
                    "is_private": True,
                    "offline": False,
                }
            if repo_resp.status_code == 401:
                return {
                    "valid": True,
                    "accessible": False,
                    "status": "failed",
                    "message": "GitHub authentication failed. Check that your access token is valid and not expired.",
                    "owner": owner,
                    "repo": repo,
                    "branches": [],
                    "commit_id": None,
                    "files": [],
                    "is_private": True,
                    "offline": False,
                }
            if repo_resp.status_code == 403:
                return {
                    "valid": True,
                    "accessible": False,
                    "status": "warning",
                    "message": "GitHub API rate limit reached or insufficient token permissions.",
                    "owner": owner,
                    "repo": repo,
                    "branches": [],
                    "commit_id": None,
                    "files": [],
                    "is_private": False,
                    "offline": False,
                }
            if repo_resp.status_code >= 400:
                return {
                    "valid": True,
                    "accessible": False,
                    "status": "failed",
                    "message": f"GitHub API returned HTTP {repo_resp.status_code}.",
                    "owner": owner,
                    "repo": repo,
                    "branches": [],
                    "commit_id": None,
                    "files": [],
                    "is_private": False,
                    "offline": False,
                }

            repo_data = repo_resp.json()
            default_branch = repo_data.get("default_branch", "main")
            is_private = bool(repo_data.get("private", False))

            # Branches
            branches_resp = requests.get(
                f"{self.API_BASE}/repos/{owner}/{repo}/branches?per_page=50",
                headers=self._headers(),
                timeout=self._timeout(),
            )
            branches = []
            if branches_resp.status_code == 200:
                branches = [b.get("name") for b in branches_resp.json() if b.get("name")]

            branch_exists = branch in branches if branches else True
            commit_id = None
            files = []

            if branch_exists:
                b_resp = requests.get(
                    f"{self.API_BASE}/repos/{owner}/{repo}/branches/{branch}",
                    headers=self._headers(),
                    timeout=self._timeout(),
                )
                if b_resp.status_code == 200:
                    commit_sha = b_resp.json().get("commit", {}).get("sha", "")
                    commit_id = commit_sha[:12] if commit_sha else None

                contents_resp = requests.get(
                    f"{self.API_BASE}/repos/{owner}/{repo}/contents?ref={branch}",
                    headers=self._headers(),
                    timeout=self._timeout(),
                )
                if contents_resp.status_code == 200 and isinstance(contents_resp.json(), list):
                    files = [item.get("name") for item in contents_resp.json() if item.get("name")]

            return {
                "valid": True,
                "accessible": branch_exists,
                "status": "passed" if branch_exists else "failed",
                "message": (
                    f"Repository accessible. Default branch: {default_branch}."
                    if branch_exists
                    else f"Branch '{branch}' was not found. Available branches: {', '.join(branches[:8]) or 'none'}."
                ),
                "owner": owner,
                "repo": repo,
                "default_branch": default_branch,
                "branches": branches,
                "branch_exists": branch_exists,
                "commit_id": commit_id,
                "files": files,
                "is_private": is_private,
                "description": repo_data.get("description") or "",
                "stars": repo_data.get("stargazers_count", 0),
                "offline": False,
            }

        except requests.RequestException as exc:
            err_msg = sanitize_log_text(str(exc), [self._token])
            return {
                "valid": True,
                "accessible": False,
                "status": "warning",
                "message": (
                    "Could not reach GitHub API from this environment (network offline or restricted). "
                    f"URL syntax is valid. Details: {err_msg[:120]}"
                ),
                "owner": owner,
                "repo": repo,
                "default_branch": branch,
                "branches": [branch],
                "branch_exists": None,
                "commit_id": None,
                "files": [],
                "is_private": False,
                "offline": True,
            }

    @staticmethod
    def build_safe_clone_command(repo_url: str, branch: str, target_dir: str, use_token_env: bool = False) -> str:
        """Build a git clone command that NEVER embeds plaintext tokens in command strings."""
        if use_token_env:
            return (
                f'GIT_ASKPASS=/etc/deployease/git-askpass.sh '
                f'git clone --depth 1 --branch "{branch}" "{repo_url}" "{target_dir}"'
            )
        return f'git clone --depth 1 --branch "{branch}" "{repo_url}" "{target_dir}"'

    @staticmethod
    def deterministic_mock_commit(repo_url: str, branch: str) -> str:
        digest = hashlib.sha256(f"{repo_url}:{branch}".encode("utf-8")).hexdigest()
        return digest[:10]
