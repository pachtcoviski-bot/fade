"""Cofre seguro de chaves de API usando o Gerenciador de Credenciais do Windows (DPAPI)."""

from __future__ import annotations

import os
from typing import Optional

import keyring

SERVICE_NAME = "fade_assistant_tk"


def set_secret(key_name: str, value: str) -> None:
    clean = value.strip()
    if not clean:
        delete_secret(key_name)
        return
    keyring.set_password(SERVICE_NAME, key_name, clean)


def get_secret(key_name: str, env_fallback: Optional[str] = None) -> Optional[str]:
    try:
        val = keyring.get_password(SERVICE_NAME, key_name)
        if val:
            return val.strip()
    except Exception:
        pass
    if env_fallback:
        env_val = os.environ.get(env_fallback)
        if env_val:
            return env_val.strip()
    return None


def delete_secret(key_name: str) -> None:
    try:
        keyring.delete_password(SERVICE_NAME, key_name)
    except Exception:
        pass


def has_secret(key_name: str, env_fallback: Optional[str] = None) -> bool:
    return bool(get_secret(key_name, env_fallback=env_fallback))
