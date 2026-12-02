"""The Anthropic API key lives in Windows Credential Manager, never in the workspace or any JSON file."""
import urllib.error
import urllib.request
from typing import Optional

from app.core.errors import AppError

SERVICE = "WildlifeAIEditor"
ACCOUNT = "anthropic_api_key"
MODELS_URL = "https://api.anthropic.com/v1/models?limit=1"


def get_key() -> Optional[str]:
    try:
        import keyring

        return keyring.get_password(SERVICE, ACCOUNT) or None
    except Exception:
        return None


def set_key(key: str) -> None:
    key = key.strip()
    if not key.startswith("sk-ant-") or len(key) < 20:
        raise AppError("invalid_api_key", "This does not look like an Anthropic API key (it should start with sk-ant-).")
    try:
        import keyring

        keyring.set_password(SERVICE, ACCOUNT, key)
    except Exception as e:
        raise AppError("keyring_unavailable", f"Could not save the key to Windows Credential Manager: {e}", 500) from e


def delete_key() -> None:
    try:
        import keyring

        keyring.delete_password(SERVICE, ACCOUNT)
    except Exception:
        pass  # nothing stored is fine


def check_key(key: str) -> tuple[bool, str]:
    """Validates the key by listing models: this endpoint costs no tokens. Returns (ok, code)."""
    req = urllib.request.Request(MODELS_URL, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return (r.status == 200, "ok" if r.status == 200 else "api_error")
    except urllib.error.HTTPError as e:
        return (False, "api_key_invalid" if e.code in (401, 403) else "api_error")
    except (urllib.error.URLError, TimeoutError, OSError):
        return (False, "network")
