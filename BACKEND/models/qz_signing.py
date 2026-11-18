"""Identidade de assinatura do QZ Tray (Fase 2 — impressão silenciosa, ADR-0042).

Singleton SYSTEM-WIDE (id=1): o certificado público + a chave privada RSA que o PC de despacho usa
para o conector QZ Tray local confiar no site e imprimir SEM diálogo. Identidade do SITE (não dado
de negócio) — por isso não escopada por galpão. `private_key_enc` é CIFRADA (Fernet, services/crypto).
"""
from sqlalchemy import TIMESTAMP, Column, Integer, String, Text, text

from database import Base


class QzSigningIdentity(Base):
    """Par certificado/chave privada (cifrada) do QZ Tray. Linha única (id=1, CHECK na migration 189)."""

    __tablename__ = "qz_signing_identity"

    id = Column(Integer, primary_key=True, default=1)
    cert_pem = Column(Text, nullable=False)  # CLOB no Oracle
    private_key_enc = Column(Text, nullable=False)  # chave privada RSA cifrada (Fernet) — CLOB
    algorithm = Column(String(20), nullable=False, default="SHA512")
    fingerprint = Column(String(128))  # SHA-256 do cert DER (hex) — exibido na UI, nunca o segredo
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("SYSTIMESTAMP"))
    created_by = Column(Integer)
