"""Wykrywanie backendu AES używanego przez Telethona."""

from telethon.crypto import aes, libssl


def crypto_backend_name() -> str:
    if aes.cryptg is not None:
        return "cryptg (natywny)"
    if libssl.decrypt_ige is not None and libssl.encrypt_ige is not None:
        return "libssl (natywny)"
    return "pyaes (wolny)"
