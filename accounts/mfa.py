import base64
import hashlib

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

MFA_ISSUER_NAME = 'NOVO Health'
MFA_REPLAY_TTL_SECONDS = 90


def _get_fernet() -> Fernet:
    configured_key = getattr(settings, 'MFA_ENCRYPTION_KEY', '')
    if configured_key:
        return Fernet(configured_key.encode('utf-8'))

    if not settings.DEBUG:
        raise ImproperlyConfigured(
            'MFA_ENCRYPTION_KEY es obligatoria cuando DEBUG=False.'
        )

    digest = hashlib.sha256(settings.SECRET_KEY.encode('utf-8')).digest()
    dev_key = base64.urlsafe_b64encode(digest)
    return Fernet(dev_key)


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def encrypt_secret(secret: str) -> str:
    return _get_fernet().encrypt(secret.encode('utf-8')).decode('utf-8')


def decrypt_secret(encrypted_secret: str) -> str:
    if not encrypted_secret:
        raise ValueError('El secreto MFA está vacío.')
    try:
        return _get_fernet().decrypt(encrypted_secret.encode('utf-8')).decode('utf-8')
    except InvalidToken as exc:
        raise ValueError('No fue posible descifrar el secreto MFA.') from exc


def build_provisioning_uri(secret: str, email: str) -> str:
    totp = pyotp.TOTP(secret)
    return totp.provisioning_uri(name=email, issuer_name=MFA_ISSUER_NAME)


def verify_totp_code(
    *,
    user_id: str,
    secret: str,
    code: str,
    prevent_replay: bool = True,
) -> bool:
    cleaned = (code or '').strip().replace(' ', '')
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False

    totp = pyotp.TOTP(secret)
    if not totp.verify(cleaned, valid_window=1):
        return False

    if prevent_replay:
        replay_key = f'mfa:used:{user_id}:{cleaned}'
        if not cache.add(replay_key, '1', timeout=MFA_REPLAY_TTL_SECONDS):
            return False

    return True
