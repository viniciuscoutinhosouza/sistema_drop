"""Assinatura de requisições do QZ Tray (Fase 2 — impressão silenciosa, ADR-0042).

O QZ Tray (conector local no PC de despacho) só imprime SEM diálogo "permitir" se o site:
  1. apresentar um CERTIFICADO que o QZ confia (instalado uma vez por máquina), e
  2. ASSINAR cada requisição com a chave privada correspondente (RSA-SHA512).

Esta identidade é SYSTEM-WIDE (singleton id=1) — credencial do SITE, não dado de negócio; a chave
privada fica CIFRADA (Fernet, services/crypto). A geração é cara (keygen RSA) e sensível → só via
endpoint ADMIN-gated (`qz_identity_gerenciar`), sob lock (anti-TOCTOU). Os endpoints públicos
(`/qz/certificate`, `/qz/sign`) só LEEM a identidade existente — nunca a criam.

LGPD: o `data` a assinar (toSign do QZ) pode carregar o payload da etiqueta/DANFE com PII do
comprador — `sign_request` NUNCA loga o `data` nem o vaza em exceção.
"""
from __future__ import annotations

import asyncio
import base64
import datetime

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import select

from models.qz_signing import QzSigningIdentity
from services.crypto import decrypt, encrypt

# Serializa a geração/rotação (keygen + upsert) — evita dois pares concorrentes (TOCTOU) no singleton.
_identity_lock = asyncio.Lock()

# Tamanho máximo do `data` a assinar — a etiqueta/DANFE em base64 é grande, mas há um teto são p/
# barrar abuso do endpoint público de assinatura (oráculo). ~32 MB cobre qualquer job real.
MAX_SIGN_BYTES = 32 * 1024 * 1024


def _generate_keypair() -> tuple[str, str, str]:
    """Gera RSA-2048 + certificado X.509 self-signed (CN do site, ~20 anos). Retorna
    (cert_pem, private_key_pem_pkcs8, fingerprint_sha256_hex)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Sistema Drop - QZ Print")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=7300))  # ~20 anos
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    fingerprint = cert.fingerprint(hashes.SHA256()).hex()
    return cert_pem, key_pem, fingerprint


async def _load(db) -> QzSigningIdentity | None:
    return (
        await db.execute(select(QzSigningIdentity).where(QzSigningIdentity.id == 1))
    ).scalar_one_or_none()


async def ensure_identity(db, created_by: int | None = None, force: bool = False) -> QzSigningIdentity:
    """Garante a identidade de assinatura (UPSERT in-place no singleton id=1). Idempotente: se já
    existe e `force=False`, retorna a atual. `force=True` ROTACIONA (gera par novo — o cert antigo
    deixa de ser confiável; reinstalar nas máquinas). SÓ chamado por caminho admin-gated."""
    async with _identity_lock:
        row = await _load(db)
        if row is not None and not force:
            return row
        cert_pem, key_pem, fingerprint = _generate_keypair()
        key_enc = encrypt(key_pem)
        if row is None:
            row = QzSigningIdentity(
                id=1, cert_pem=cert_pem, private_key_enc=key_enc,
                algorithm="SHA512", fingerprint=fingerprint, created_by=created_by,
            )
            db.add(row)  # síncrono (AsyncSyncSession)
        else:
            row.cert_pem = cert_pem
            row.private_key_enc = key_enc
            row.algorithm = "SHA512"
            row.fingerprint = fingerprint
            row.created_by = created_by
            row.created_at = datetime.datetime.now(datetime.UTC)
        await db.commit()
        return row


async def revoke_identity(db) -> bool:
    """Remove a identidade → volta ao modo NÃO-assinado (Fase 1, diálogo 'permitir'). Kill-switch da
    impressão silenciosa. Retorna True se havia algo p/ remover."""
    async with _identity_lock:
        row = await _load(db)
        if row is None:
            return False
        db.delete(row)  # síncrono
        await db.commit()
        return True


async def get_certificate(db) -> str | None:
    """Certificado PÚBLICO (PEM) p/ o `qz.security.setCertificatePromise`. None se não configurado
    (o front cai no modo não-assinado da Fase 1). SOMENTE-LEITURA — nunca cria."""
    row = await _load(db)
    return row.cert_pem if row else None


async def sign_request(db, data: str) -> str:
    """Assina o `data` (toSign do QZ) com a chave privada → base64 (RSASSA-PKCS1v15 + SHA512).
    SOMENTE-LEITURA da identidade. Levanta ValueError se não configurado ou `data` inválido.
    NUNCA loga/vaza o `data` (pode conter PII do comprador no payload da etiqueta/DANFE)."""
    if not data:
        raise ValueError("Nada para assinar")
    if len(data.encode("utf-8", "ignore")) > MAX_SIGN_BYTES:
        raise ValueError("Payload de impressão acima do limite")
    row = await _load(db)
    if row is None:
        raise ValueError("Impressão silenciosa não configurada")
    try:
        key = serialization.load_pem_private_key(
            decrypt(row.private_key_enc).encode("ascii"), password=None
        )
        signature = key.sign(data.encode("utf-8"), padding.PKCS1v15(), hashes.SHA512())
    except ValueError:
        raise
    except Exception as exc:  # nunca deixa o `data` vazar no traceback
        raise ValueError("Falha ao assinar a requisição de impressão") from exc
    return base64.b64encode(signature).decode("ascii")


def status_dict(row: QzSigningIdentity | None) -> dict:
    """Status SEM segredo — p/ a UI admin."""
    if row is None:
        return {"configured": False, "fingerprint": None, "algorithm": None, "created_at": None}
    return {
        "configured": True,
        "fingerprint": row.fingerprint,
        "algorithm": row.algorithm,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def get_status(db) -> dict:
    return status_dict(await _load(db))
