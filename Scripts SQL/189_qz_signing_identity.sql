-- Migration 189: identidade de assinatura do QZ Tray (Fase 2 — impressão silenciosa, ADR-0042).
--
-- Singleton SYSTEM-WIDE (id=1): o certificado público + a chave privada RSA que o PC de despacho usa
-- para o conector QZ Tray local CONFIAR no site e imprimir SEM diálogo "permitir". É identidade do
-- SITE (credencial técnica), NÃO dado de negócio — análoga à credencial de app no .env (ADR-0038) —
-- por isso NÃO é escopada por galpão (ADR-0026/0038 protegem PII, não a chave de confiança do QZ).
-- A chave privada é CIFRADA em repouso (Fernet, services/crypto, master NFE_CERT_MASTER_KEY), como os
-- demais segredos (cert fiscal A1, tokens Drive/Bling, API key ASAAS).
--
-- CHECK(id=1) + PK(id) FORÇAM a linha única (singleton por constraint, não por convenção). Idempotente.

DECLARE
  e_exists EXCEPTION;
  PRAGMA EXCEPTION_INIT(e_exists, -955);  -- ORA-00955: name already used by an existing object
BEGIN
  EXECUTE IMMEDIATE q'[
    CREATE TABLE qz_signing_identity (
      id              NUMBER        DEFAULT 1 NOT NULL,
      cert_pem        CLOB          NOT NULL,
      private_key_enc CLOB          NOT NULL,
      algorithm       VARCHAR2(20)  DEFAULT 'SHA512' NOT NULL,
      fingerprint     VARCHAR2(128),
      created_at      TIMESTAMP     DEFAULT SYSTIMESTAMP NOT NULL,
      created_by      NUMBER,
      CONSTRAINT pk_qz_signing_identity PRIMARY KEY (id),
      CONSTRAINT ck_qz_identity_singleton CHECK (id = 1)
    )
  ]';
EXCEPTION
  WHEN e_exists THEN NULL;
END;
/
