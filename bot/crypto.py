from cryptography.fernet import Fernet

from bot.config import config

_fernet = Fernet(config.fernet_key.encode("utf-8"))

def encrypt_secret(plaintext: str) -> str:
    return _fernet.encrypt(plaintext.strip().encode("utf-8")).decode("utf-8")

def decrypt_secret(encrypted: str) -> str:
    return _fernet.decrypt(encrypted.encode("utf-8")).decode("utf-8")