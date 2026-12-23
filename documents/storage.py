import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import filetype
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from django.conf import settings
from django.utils import timezone

ALLOWED_BINARY_MIMES: dict[str, str] = {
    'application/pdf': '.pdf',
    'image/png': '.png',
    'image/jpeg': '.jpg',
}

ALLOWED_TEXT_MIMES: dict[str, str] = {
    'application/json': '.json',
    'application/xml': '.xml',
    'text/xml': '.xml',
    'text/csv': '.csv',
    'text/plain': '.txt',
}

SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._-]+')


class DocumentValidationError(ValueError):
    pass


class DocumentIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True)
class StoredDocumentResult:
    storage_key: str
    original_filename: str
    media_type: str
    size_bytes: int
    sha256: str


def get_private_storage_root() -> Path:
    root = Path(
        getattr(settings, 'PRIVATE_STORAGE_ROOT', Path(settings.BASE_DIR) / 'private_storage')
    ).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def sanitize_filename(filename: str) -> str:
    base = os.path.basename(filename or 'documento')
    cleaned = SAFE_FILENAME_RE.sub('_', base).strip('._')
    return (cleaned or 'documento')[:200]


def detect_and_validate_bytes(
    data: bytes,
    *,
    filename: str,
    declared_content_type: str | None = None,
) -> tuple[str, str]:
    max_bytes = getattr(settings, 'MAX_DOCUMENT_UPLOAD_BYTES', 10 * 1024 * 1024)
    if not data:
        raise DocumentValidationError('El archivo está vacío.')
    if len(data) > max_bytes:
        raise DocumentValidationError(
            f'El archivo excede el tamaño máximo permitido ({max_bytes} bytes).'
        )

    guessed = filetype.guess(data)
    if guessed is not None:
        if guessed.mime in ALLOWED_BINARY_MIMES:
            return guessed.mime, ALLOWED_BINARY_MIMES[guessed.mime]
        raise DocumentValidationError(
            f'Tipo de archivo binario no permitido: {guessed.mime}.'
        )

    # Rechazar bytes nulos o binarios desconocidos disfrazados de texto
    if b'\x00' in data:
        raise DocumentValidationError('Contenido binario no permitido.')

    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise DocumentValidationError('Archivo no reconocido o codificación no soportada.') from exc

    ext = Path(filename or '').suffix.lower()
    declared = (declared_content_type or '').split(';')[0].strip().lower()
    stripped = text.lstrip()

    if ext == '.xml' or declared in ('application/xml', 'text/xml') or stripped.startswith('<'):
        if stripped.lower().startswith(('<!doctype html', '<html', '<script', '<svg')):
            raise DocumentValidationError('No se permiten archivos HTML, SVG ni scripts.')
        try:
            DefusedET.fromstring(data)
        except (DefusedXmlException, DefusedET.ParseError) as exc:
            raise DocumentValidationError(
                'XML malformado o inseguro (bloqueado contra XXE/entidades externas).'
            ) from exc
        return 'application/xml', '.xml'

    if ext == '.json' or declared == 'application/json':
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            raise DocumentValidationError('Archivo JSON inválido.') from exc
        return 'application/json', '.json'

    if ext == '.csv' or declared == 'text/csv':
        return 'text/csv', '.csv'

    if ext == '.txt' or declared == 'text/plain':
        return 'text/plain', '.txt'

    raise DocumentValidationError('Tipo de archivo no permitido.')


def store_private_document(
    *,
    tenant_id,
    data: bytes,
    filename: str,
    declared_content_type: str | None = None,
) -> StoredDocumentResult:
    media_type, ext = detect_and_validate_bytes(
        data,
        filename=filename,
        declared_content_type=declared_content_type,
    )
    safe_name = sanitize_filename(filename)
    sha256_hex = hashlib.sha256(data).hexdigest()

    now = timezone.now()
    storage_key = f'{tenant_id}/{now:%Y}/{now:%m}/{uuid.uuid4()}{ext}'

    root = get_private_storage_root()
    target_path = (root / storage_key).resolve()
    if not target_path.is_relative_to(root):
        raise DocumentValidationError('Ruta de almacenamiento inválida.')

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(data)

    return StoredDocumentResult(
        storage_key=storage_key,
        original_filename=safe_name,
        media_type=media_type,
        size_bytes=len(data),
        sha256=sha256_hex,
    )


def read_and_verify_private_document(*, storage_key: str, expected_sha256: str) -> bytes:
    root = get_private_storage_root()
    target_path = (root / storage_key).resolve()
    if not target_path.is_relative_to(root) or not target_path.is_file():
        raise FileNotFoundError('El objeto privado no existe en almacenamiento.')

    data = target_path.read_bytes()
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if actual_sha256 != expected_sha256:
        raise DocumentIntegrityError('El hash SHA-256 del documento no coincide con el registro.')

    return data
