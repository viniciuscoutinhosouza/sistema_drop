-- Migration 190: SEED da permissão de ação `qz_identity_gerenciar` (QZ Tray Fase 2, ADR-0042).
--
-- ATIVAR/rotacionar a impressão silenciosa gera a chave privada RSA do SITE (identidade de impressão
-- da frota) — capacidade SENSÍVEL. Pela ADR-0036/0025 isso é permissão de ação editável por Perfil,
-- default ADMIN-only (não o menu operacional `separacao`, que todo operador de galpão tem). Imprimir
-- em si NÃO exige esta chave — só a GESTÃO da identidade.
--
-- Concede a chave só aos perfis-SISTEMA admin (is_system=1) → ZERO-REGRESSÃO (require_permission já dá
-- bypass ao admin; o seed deixa explícito na UI de Perfil). Idempotente (só insere o que falta).
-- Mesmo padrão das migrations 162 / 180.

DECLARE
  TYPE t_keys IS TABLE OF VARCHAR2(100);
  admin_keys t_keys := t_keys('qz_identity_gerenciar');

  PROCEDURE grant_keys(p_base_role VARCHAR2, p_keys t_keys) IS
  BEGIN
    FOR prof IN (
      SELECT id FROM user_profiles
      WHERE is_system = 1 AND base_role = p_base_role
    ) LOOP
      FOR i IN 1 .. p_keys.COUNT LOOP
        INSERT INTO profile_action_permissions (profile_id, permission_key)
        SELECT prof.id, p_keys(i) FROM dual
        WHERE NOT EXISTS (
          SELECT 1 FROM profile_action_permissions
          WHERE profile_id = prof.id AND permission_key = p_keys(i)
        );
      END LOOP;
    END LOOP;
  END;
BEGIN
  grant_keys('admin', admin_keys);
  COMMIT;
END;
/
