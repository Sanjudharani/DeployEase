"""Python unittest suite for security validation utilities and AWS Mock Adapter."""

import unittest

from app import create_app
from app.aws.provider import MockAWSAdapter
from app.utils.security import (
    decrypt_value,
    encrypt_value,
    is_safe_redirect_target,
    mask_value,
    sanitize_log_text,
    validate_branch_name,
    validate_env_var_name,
    validate_github_url,
    validate_password_strength,
    validate_ssh_cidr,
)


class SecurityAndAWSUnitTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        self.ctx.pop()

    def test_encryption_roundtrip_and_masking(self):
        secret = "TopSecretValue!2026"
        cipher = encrypt_value(secret)
        self.assertNotEqual(cipher, secret)
        self.assertEqual(decrypt_value(cipher), secret)
        self.assertEqual(mask_value(secret, is_sensitive=True), "••••••••26")
        self.assertEqual(mask_value("production", is_sensitive=False), "production")

    def test_log_sanitization_redacts_tokens(self):
        raw = "Cloning with ghp_1234567890abcdefghijklmnop and password=mysecretpass"
        cleaned = sanitize_log_text(raw, ["extra_secret_xyz"])
        self.assertNotIn("ghp_1234567890", cleaned)
        self.assertNotIn("mysecretpass", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_github_url_validation(self):
        ok, _, owner, repo = validate_github_url("https://github.com/org-name/my-app.git")
        self.assertTrue(ok)
        self.assertEqual((owner, repo), ("org-name", "my-app"))

        self.assertFalse(validate_github_url("http://github.com/org/repo")[0])
        self.assertFalse(validate_github_url("https://user:token@github.com/org/repo")[0])
        self.assertFalse(validate_github_url("https://evil.example.com/org/repo")[0])

    def test_ssh_cidr_blocks_open_access(self):
        self.assertFalse(validate_ssh_cidr("0.0.0.0/0")[0])
        self.assertFalse(validate_ssh_cidr("::/0")[0])
        self.assertFalse(validate_ssh_cidr("not-a-cidr")[0])
        self.assertTrue(validate_ssh_cidr("203.0.113.10/32")[0])

    def test_branch_env_and_password_validators(self):
        self.assertTrue(validate_branch_name("feature/aws-deploy")[0])
        self.assertFalse(validate_branch_name("bad..branch")[0])
        self.assertTrue(validate_env_var_name("APP_SECRET_KEY")[0])
        self.assertFalse(validate_env_var_name("bad-name")[0])
        self.assertTrue(validate_password_strength("SecurePass9")[0])
        self.assertFalse(validate_password_strength("weak")[0])
        self.assertTrue(is_safe_redirect_target("/dashboard"))
        self.assertFalse(is_safe_redirect_target("https://phishing.test"))

    def test_mock_aws_adapter_rejects_open_ssh(self):
        adapter = MockAWSAdapter()
        with self.assertRaises(ValueError):
            adapter.create_security_group("sg-test", "desc", "us-east-1", 80, "0.0.0.0/0", [])


if __name__ == "__main__":
    unittest.main()
