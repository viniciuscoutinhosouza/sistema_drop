# ADR-0042 — QZ Tray Fase 2: impressão silenciosa por assinatura de certificado

**Status:** Aceito · **Data:** 2026-11-18 · **Emenda:** ADR-0005 (Separação)

## Contexto

A Fase 1 do QZ Tray (impressão direta de etiqueta/DANFE/ZPL no PC de despacho, migration 188 +
`useQz.js`) conecta ao conector local **sem assinatura**: o QZ mostra o diálogo "permitir" uma vez
por sessão (o operador marca "lembrar" → silencioso dali em diante). O dono pediu **silêncio total
desde o 1º print**. O modelo de segurança do QZ Tray exige, para dispensar o diálogo, que o site:

1. apresente um **certificado** que o QZ Tray confia (instalado/confiado uma vez por máquina), e
2. **assine cada requisição** com a chave privada correspondente (RSASSA-PKCS1v15 + SHA512 no QZ 2.1+).

## Decisão

### Identidade de assinatura SYSTEM-WIDE (singleton), não escopada por galpão
`qz_signing_identity` é um **singleton** (id=1, forçado por `PRIMARY KEY (id)` + `CHECK (id=1)` na
migration 189): um par certificado/chave-privada único para toda a frota de impressão. O certificado
é a **identidade do SITE** (credencial técnica que o navegador do PC de despacho usa para o conector
QZ local confiar no site), **não dado de negócio/PII** — análogo às credenciais de app no `.env`
(ADR-0038), que também são globais/admin-only. Por isso **não** cai sob o princípio escopo-por-galpão
das ADR-0026/0038 (que protegem PII: fotos, estoque, cobranças). Trade-off aceito: uma única chave
serve todos os conectores (operacionalmente simples — um cert para confiar em cada PC); o blast-radius
é a frota inteira (comprometer a chave compromete a assinatura de impressão de todos). Se no futuro
cada galpão precisar de cert próprio, aí vira escopado — fora do escopo desta fase.

A **chave privada** fica **cifrada em repouso** (Fernet, `services/crypto`, master `NFE_CERT_MASTER_KEY`),
como os demais segredos (cert fiscal A1, tokens Drive/Bling, API key ASAAS).

### Rotas públicas anônimas e NÃO-escopadas (padrão novo, deliberado)
`GET /api/v1/qz/certificate` e `POST /api/v1/qz/sign` (`routers/qz.py`, montadas **sem JWT** em
main.py) são **somente-leitura** da identidade e **anônimas/globais** — divergem do padrão público
existente no sistema (checkout ADR-0033 e link externo da gaiola são **escopados por token**). A
divergência é deliberada e segura: o **certificado é público por natureza** (feito para ser
distribuído) e a **assinatura só autoriza impressão numa máquina que já instalou/confia no cert**, com
o QZ escutando **só em `localhost` wss** — a confiança mora no PC de despacho, não no servidor. É o
**modelo oficial do QZ Tray** (servlet de assinatura anônimo). Ambas as rotas precisam ser alcançáveis
tanto pela tela interna (autenticada) quanto pela **página pública do link externo da gaiola** (que
não tem JWT), então um endpoint público único serve os dois.

**Mitigações do "oráculo de assinatura":** o `/sign` só assina com uma chave **single-purpose**
(confiança QZ, não reusada em nenhum outro domínio), aplica **teto de tamanho** (`MAX_SIGN_BYTES`,
32 MB) e **nunca loga o payload** (LGPD — o toSign do QZ pode carregar o base64 da etiqueta/DANFE com
PII do comprador; exceções também não vazam o `data`). **Rate-limit = follow-up** (alinhado ao
follow-up já pendente da ADR-0033 para endpoints públicos).

### Geração/rotação admin-gated; leitura nunca cria
A **geração** da chave (keygen RSA-2048 + cert self-signed) é **cara e sensível** → exclusivamente
**admin-gated**, nunca disparada por caminho público (evita que um visitante anônimo materialize a
identidade do sistema / provoque DoS por keygen). Fica sob a permissão de ação dedicada
**`qz_identity_gerenciar`** (ADR-0036/0025, default **admin-only**, menu `separacao`, seed migration
190) — **não** o menu operacional `separacao` (que todo operador de galpão tem). Keygen sob **lock**
(`asyncio.Lock` no service) → UPSERT idempotente no singleton (anti-TOCTOU). CRUD completo:
`POST /separation/qz/identity` (ativa; `force=true` rotaciona), `GET` (status sem segredo:
fingerprint/criado em), `DELETE` (revoga → volta à Fase 1).

### Fallback zero-regressão
Se a identidade não existe, `GET /certificate` devolve `{certificate: null}` → o `useQz.js` rejeita a
`setCertificatePromise` → o QZ cai no **modo não-assinado da Fase 1** (diálogo "permitir"). Ativar é
opt-in; desativar (`DELETE`) é o kill-switch que restaura a Fase 1.

## Consequências

- **Positivas:** impressão 100% silenciosa opt-in; segredo cifrado como os demais; capacidade
  decomposta em permissão editável (ADR-0036); fallback preserva a Fase 1 (zero-regressão); serve
  tela interna e link externo com um endpoint só.
- **Negativas / trade-offs:** blast-radius da chave única (frota inteira); novo padrão de rota pública
  anônima não-escopada (documentado aqui); `/sign` é um oráculo de assinatura aberto (mitigado por
  single-purpose + teto + no-log; rate-limit pendente); o cert precisa ser confiado manualmente em
  cada PC de despacho (QZ Tray → Site Manager) — passo operacional do dono.
- **Follow-ups:** rate-limit/throttle no `/sign` e `/certificate`; persistência durável de PDF+ZPL
  gerados (reimpressão sem regenerar); eventual cert por-galpão se a frota exigir isolamento.

## Arquivos

- Migrations: `Scripts SQL/189_qz_signing_identity.sql`, `190_seed_qz_identity_permission.sql`.
- Backend: `models/qz_signing.py`, `services/qz_signing_service.py`, `routers/qz.py`,
  `routers/separation.py` (admin `/qz/identity`), `services/action_permissions.py`
  (`qz_identity_gerenciar`), `main.py` (registro público `/api/v1/qz`).
- Frontend: `composables/useQz.js` (security promises), `views/separation/SeparationView.vue`
  (bloco admin "Impressão silenciosa").
