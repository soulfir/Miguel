"""Encrypted secrets management for Miguel.

Stores sensitive credentials encrypted on disk using Fernet (AES-128-CBC).
Secrets never appear in conversation context or logs.

Master key is derived from MIGUEL_SECRET_KEY env var (or ANTHROPIC_API_KEY fallback)
via PBKDF2-HMAC-SHA256 with a fixed salt.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Optional

SECRETS_FILE = Path(__file__).parent.parent / "secrets.enc"
MASTER_KEY_ENV = "MIGUEL_SECRET_KEY"

# Fixed salt for key derivation (not secret — prevents rainbow tables)
_SALT = b"miguel-agent-secrets-v1"


def _derive_key(passphrase: str) -> bytes:
    """Derive a 32-byte Fernet-compatible key from a passphrase via PBKDF2."""
    dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), _SALT, iterations=100_000)
    return base64.urlsafe_b64encode(dk[:32])


def _get_key() -> bytes:
    """Get the encryption key from environment."""
    passphrase = os.environ.get(MASTER_KEY_ENV, "")
    if not passphrase:
        passphrase = os.environ.get("ANTHROPIC_API_KEY", "miguel-default-key")
    return _derive_key(passphrase)


def _load_secrets() -> dict:
    """Load and decrypt the secrets store."""
    if not SECRETS_FILE.exists():
        return {}
    try:
        from cryptography.fernet import Fernet
        f = Fernet(_get_key())
        encrypted = SECRETS_FILE.read_bytes()
        decrypted = f.decrypt(encrypted)
        return json.loads(decrypted.decode())
    except ImportError:
        # cryptography not installed — fall back to base64 (non-secure but functional)
        try:
            data = base64.b64decode(SECRETS_FILE.read_text())
            return json.loads(data.decode())
        except Exception:
            return {}
    except Exception:
        return {}


def _save_secrets(secrets: dict):
    """Encrypt and save the secrets store."""
    data = json.dumps(secrets).encode()
    try:
        from cryptography.fernet import Fernet
        f = Fernet(_get_key())
        encrypted = f.encrypt(data)
        SECRETS_FILE.write_bytes(encrypted)
    except ImportError:
        # Fallback: base64 only (non-secure)
        SECRETS_FILE.write_text(base64.b64encode(data).decode())


def store_secret(name: str, value: str):
    """Store a secret."""
    secrets = _load_secrets()
    secrets[name] = value
    _save_secrets(secrets)


def resolve_secret(name: str) -> Optional[str]:
    """Resolve a secret by name. Environment takes precedence over store."""
    env_val = os.environ.get(name)
    if env_val:
        return env_val
    secrets = _load_secrets()
    return secrets.get(name)


def delete_secret(name: str) -> bool:
    """Delete a secret from the encrypted store."""
    secrets = _load_secrets()
    if name in secrets:
        del secrets[name]
        _save_secrets(secrets)
        return True
    return False


def list_secret_names() -> list[str]:
    """List stored secret names (not values)."""
    return sorted(_load_secrets().keys())
