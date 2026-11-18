-- Migration 191: expiração do token do LINK EXTERNO da gaiola (endurecimento — 24h).
--
-- O link externo (migration 187, `picking_carts.public_token`) dava acesso sem login a UMA gaiola sem
-- prazo. Agora o token expira: `generate_cart_public_link` carimba `public_token_expires_at = agora+24h`
-- e `_cart_by_token` recusa token expirado (ou SEM carimbo — tokens legados pré-migração contam como
-- expirados → o operador regenera, 1 clique). Idempotente.

DECLARE
  e_exists EXCEPTION;
  PRAGMA EXCEPTION_INIT(e_exists, -1430);  -- ORA-01430: column being added already exists in table
BEGIN
  -- WITH TIME ZONE (como todas as tabelas + precedente ADR-0033/migration 154): o driver devolve
  -- aware, comparável a datetime.now(UTC) sem TypeError.
  EXECUTE IMMEDIATE 'ALTER TABLE picking_carts ADD public_token_expires_at TIMESTAMP WITH TIME ZONE';
EXCEPTION
  WHEN e_exists THEN NULL;
END;
/
