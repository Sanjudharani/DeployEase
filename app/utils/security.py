"""Security utilities: encryption, masking, URL/CIDR validation, log sanitization."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import re
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


GITHUB_REPO_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)
ENV_VAR_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,120}$")

# Sensitive key patterns used to auto-flag environment variables
SENSITIVE_KEY_HINTS = (
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "TOKEN",
    "API_KEY",
    "PRIVATE_KEY",
    "AWS_ACCESS",
    "AWS_SECRET",
    "CREDENTIAL",
    "AUTH",
    "JWT",
)

# Patterns stripped from logs
_LOG_SECRET_PATTERNS = [
    re.compile(r"(ghp_[A-Za-z0-9]{20,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"(AKIA[0-9A-Z]{16})"),
    re.compile(r"(ASIA[0-9A-Z]{16})"),
    re.compile(r"((?:password|passwd|secret|token|api_key)\s*[=:]\s*)([^\s'\",;]+)", re.I),
]


def _get_fernet() -> Fernet:
    """Return a Fernet instance derived from FERNET_KEY or SECRET_KEY."""
    configured = (current_app.config.get("FERNET_KEY") or "").strip()
    if configured:
        return Fernet(configured.encode("utf-8"))

    secret = current_app.config.get("SECRET_KEY", "deployease-default-key")
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    derived_key = base64.urlsafe_b64encode(digest)
    return Fernet(derived_key)


def encrypt_value(plaintext: str) -> str:
    """Encrypt a string value for safe storage at rest."""
    if plaintext is None:
        return ""
    fernet = _get_fernet()
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_value(ciphertext: str) -> str:
    """Decrypt a previously encrypted value. Returns empty string on error."""
    if not ciphertext:
        return ""
    try:
        fernet = _get_fernet()
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError):
        return ""


def mask_value(value: str | None, is_sensitive: bool = True) -> str:
    """Mask sensitive values for safe UI/API display."""
    if not value:
        return ""
    if not is_sensitive:
        return value
    if len(value) <= 4:
        return "••••••••"
    return "••••••••" + value[-2:]


def is_probably_sensitive_key(var_name: str) -> bool:
    upper = (var_name or "").upper()
    return any(hint in upper for hint in SENSITIVE_KEY_HINTS)


def sanitize_log_text(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact known secrets and token formats before persisting or displaying logs."""
    cleaned = str(text or "")
    for secret in extra_secrets or []:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for idx, pattern in enumerate(_LOG_SECRET_PATTERNS):
        if idx < 4:
            cleaned = pattern.sub("[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def validate_github_url(url: str) -> tuple[bool, str, str | None, str | None]:
    """Validate that a URL is a clean HTTPS GitHub repository URL.

    Returns: (is_valid, message, owner, repo)
    """
    if not url or not isinstance(url, str):
        return False, "GitHub repository URL is required.", None, None
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
        return (
            False,
            "Only HTTPS GitHub repository URLs (https://github.com/owner/repo) are allowed.",
            None,
            None,
        )
    if parsed.username or parsed.password:
        return (
            False,
            "Do not embed credentials or tokens directly inside the repository URL.",
            None,
            None,
        )
    match = GITHUB_REPO_RE.match(url)
    if not match:
        return (
            False,
            "Invalid GitHub URL format. Expected https://github.com/<owner>/<repository>.",
            None,
            None,
        )
    owner, repo = match.group(1), match.group(2)
    return True, "Valid GitHub repository URL.", owner, repo


def validate_branch_name(branch: str) -> tuple[bool, str]:
    if not branch or not isinstance(branch, str):
        return False, "Branch name is required."
    branch = branch.strip()
    if ".." in branch or branch.endswith("/") or branch.endswith(".lock"):
        return False, "Branch name contains disallowed Git reference sequences."
    if not BRANCH_NAME_RE.match(branch):
        return False, "Branch name contains invalid characters."
    return True, "Valid branch name."


def validate_env_var_name(name: str) -> tuple[bool, str]:
    if not name or not isinstance(name, str):
        return False, "Variable name is required."
    cleaned = name.strip()
    if not ENV_VAR_NAME_RE.match(cleaned):
        return (
            False,
            "Variable name must start with an uppercase letter or underscore and contain only A-Z, 0-9, and _.",
        )
    return True, "Valid variable name."


def validate_ssh_cidr(cidr: str) -> tuple[bool, str]:
    """Validate SSH ingress CIDR and forbid unrestricted 0.0.0.0/0 or ::/0."""
    if not cidr or not isinstance(cidr, str):
        return False, "Authorized SSH CIDR is required."
    cidr = cidr.strip()
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False, "Invalid IPv4/IPv6 CIDR notation (example: 203.0.113.10/32)."
    if net.prefixlen == 0:
        return (
            False,
            "SSH port 22 cannot be open to 0.0.0.0/0 or ::/0. Specify an authorized IP or subnet.",
        )
    return True, f"SSH access restricted to {str(net)}."


def validate_port(port: int | str | None, default: int = 80) -> tuple[bool, int, str]:
    if port in (None, ""):
        return True, default, "Using default port."
    try:
        port_num = int(port)
    except (ValueError, TypeError):
        return False, default, "Port must be an integer between 1 and 65535."
    if not (1 <= port_num <= 65535):
        return False, default, "Port must be between 1 and 65535."
    return True, port_num, "Valid port."


def validate_password_strength(password: str) -> tuple[bool, str]:
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return False, "Password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return False, "Password must include at least one lowercase letter."
    if not re.search(r"\d", password):
        return False, "Password must include at least one number."
    return True, "Password meets strength requirements."


def is_safe_redirect_target(target: str | None) -> bool:
    if not target:
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == "" and target.startswith("/") and not target.startswith("//")
