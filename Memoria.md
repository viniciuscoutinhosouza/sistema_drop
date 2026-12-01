# Memória de Trabalho — Sistema Drop

> Registro de continuidade entre os locais de trabalho do dono (**CASA**, **ESCOL**, **NOTEBOOK**).
> Mantém apenas os **últimos 5 dias** de trabalho. Cada tarefa concluída vira uma entrada com local, data/hora e o resumo entregue.
> **Entrada mais recente no topo** — ao baixar o projeto do GitHub, a Claude apresenta a primeira entrada abaixo.

---

## 2026-12-01 — ESCOL — Auto-emissão NF-e: pedido preso na lane abandonado pela janela de 15 dias — ✅ EM PRODUÇÃO (commit 6c4b759)

**Dono:** venda **2000019385460248 (#14477, 06/11)** não emitiu NF-e automática — "será por ser de 06/11?".

**Diagnóstico (produção):** #14477 ficou preso em `auto_fiscal_status='emitting'` com `attempts=0`. Dois
motivos em cadeia: (1) `process_order` (auto_fiscal_dispatch.py:350) **retorna cedo se `not account.
nfe_auto_emit`** — o dono só ligou o auto ~11/11, então pedidos já armados ficavam parados sem emitir nem
errar; (2) o job `run_auto_fiscal` filtrava **`created_at >= hoje-15d`** → após 15 dias parava de olhar o
pedido = sem NF-e pra sempre. **A intuição do dono (a data) estava certa.** Lane inteira (qualquer idade) =
só **2 pedidos**: #14477 e #10140.

**Fix (commit 6c4b759, EM PRODUÇÃO):** removida a janela de 15 dias de `tasks/auto_fiscal.py` — `emitting`/
`emitted` é LANE ATIVA (não histórico); sai só ao terminalizar (`done`/`error`, teto `_MAX_ATTEMPTS`).
Adicionado `ORDER BY created_at ASC` + `LIMIT 200` (FIFO + teto por tick — única salvaguarda de volume sem
a janela). Trio: 0 CRITICAL/HIGH (sem emissão em massa — lane=2; sem duplicação — claim atômico + guard de
unicidade + dedupe ML 10040). Deploy verificado (startup, /docs 200).

**Emissão dos 2 (autorizada pelo dono, controlada, SEFAZ produção):**
- **#10140 → AUTORIZADA** ✓ (invoice 11180, série 1 nº 203, cStat 100).
- **#14477 → REJEITADA** ⚠️ **cStat 225 "Falha no Schema XML do lote"** (invoice 11179, série 1 nº 202
  QUEIMADO). **Causa provável: é comprador CNPJ** (Frank Ribeiro) — #10140 (CPF) passou, #14477 (CNPJ) não →
  o bloco do destinatário CNPJ (razão social/IE/indIEDest) provavelmente viola o schema 4.00 na emissão
  própria ML. O `_do_finalize` detecta 'rejected' → vira `error` no próximo tick (NÃO re-emite/queima
  número em loop — linhas 271/315). **Também apareceram avisos de FEFO/estoque NEGATIVO** (pg/239 pedido
  14477; pg/171 −32, pg/165 −49 pedido 10140) — ligados ao problema de estoque já em aberto (inventário 17/11).

**cStat 225 do #14477 — ✅ RESOLVIDO (commit 027d10d, EM PRODUÇÃO):** causa = destinatário **CNPJ isento**
emitia `<indIEDest>2</indIEDest><IE>ISENTO</IE>`. Na **NF-e 4.00 o IE do destinatário é TIe=[0-9]{0,14}
(só dígitos)** — "ISENTO" (literal da 3.10) NÃO passa no schema → cStat 225. Fix em `xml_builder._montar_dest`:
a tag `<IE>` só vai para `indIEDest=1` (contribuinte, IE numérico); isento(2)/não-contribuinte(9) **omitem**
a tag. Byte-idêntico p/ CPF/contribuinte que já autorizavam (ADR-0028); quality-guardian 0 crít/alto.
**Re-emitido em produção: #14477 AUTORIZADO (cStat 100, série 1 nº 204)** — provado ponta-a-ponta. (Aviso
não-fiscal: o ML recusou o `invoice_data` — "shipment status wrong" — por o pedido ser antigo; a NF-e é
válida, só não religa a etiqueta no ML.) Flag `auto_fiscal` limpo p/ 'done'. **Esse fix beneficia TODO
comprador CNPJ isento** (antes todos dariam 225).

**FOLLOW-UP (próxima sessão):** (1) terminalizar o no-op de `nfe_auto_emit` desligado (hoje fica invisível
na lane); (2) emenda curta ao ADR-0041 (remoção da janela) + ADR-0015/0028 (IE isento 4.00).

---

## 2026-12-01 — ESCOL — Extrato de estoque Fase 1+3 + auditoria do inventário 17/11 — ✅ EM PRODUÇÃO (parcial; falta modo "histórico completo")

**Fase 1+3 implementadas e deployadas (commit 4f67f45):**
- **Fase 1** `services/stock_statement.py`: taxonomia (COMPRA|DEVOLUCAO_FISICA|RETORNO_FISICO|VENDA_LOCAL|
  REMESSA_FULL|VENDA_FULL|RETORNO_SIMBOLICO|INVENTARIO|AJUSTE) + `classify_local_event` (por
  `Invoice.purpose`/`natureza`, CFOP desempate) + `classify_full_movement`. `StockEvent` ganhou
  `invoice_purpose`/`invoice_natureza` (carimbados nos fetchers de `stock_history`).
- **Fase 3** `build_stock_summary` (no mesmo arquivo): consome `stock_ledger.build_product_ledger`
  (família PG↔CMIG, FULL por conta canônico, RBAC) e só classifica/soma. RETORNO_SIMBOLICO sinal 0 (não
  infla galpão). Endpoint `GET /api/v1/stock/summary/{product_type}/{product_id}` (espelha /ledger).
- consistency-auditor (no PLANO) pegou o CRÍTICO certo: **reusar `build_product_ledger`** em vez de
  reinventar + classificar por `purpose`. Incorporado.
- **Verificado no SKU 505 ao vivo:** resumo legível — Galpão (venda local + inventário 17/11 destacado) +
  FULL (enviado 92, vendido 40, retorno simbólico 91, saldo 1). TOTAL galpão −3 / full 1.

**🔑 DIAGNÓSTICO-CHAVE (a raiz do "não acho a primeira compra"):** o replay canônico aplica o **floor do
inventário baseline** — tudo ANTES do baseline de 17/11 é DESCARTADO. Confirmado: `build_product_ledger`
pg/248 com `anchor=inicio` devolve só 5 movimentos (todos pós-17/11); a **compra de 01/07, remessas e
vendas antigas somem**. O resumo (reusa o replay) herda isso. **É o baseline 17/11 que apaga o histórico.**

**Auditoria do inventário 121 (17/11, baseline, galpão 1):** 754 itens; **22 ZERADOS** (contou 0 tendo
estoque, incl. 505); **48 com perda** (−8436 un total). Top: EQUIPO 25370 (−3525), SERINGA (−2145). Os 22
zerados são os suspeitos de contagem errada/incompleta. **Esse inventário é a causa-raiz geral do erro de
estoque.** Pendente do dono: decidir se refaz a contagem (novo inventário de ajuste com os números reais).

**MODO "HISTÓRICO COMPLETO" — ✅ FEITO (commits 3497754 + 018b182, EM PRODUÇÃO):** `full_history=true` nos
endpoints `/stock/summary` e `/stock/ledger` ANULA o piso do baseline → mostra TODA a história (o baseline
vira linha de RESET no walk, então o saldo FINAL continua canônico; só a LEITURA mostra tudo). Provado no
505: com full_history aparece **Compra 100 + Remessa ao FULL 92 + Venda local 34 + Retorno simbólico 91**;
saldo −3 idêntico nos dois modos (zero regressão). Trio na implementação: **0 CRITICAL/HIGH**; ADR conforme
(só leitura, saldo canônico intacto, RBAC herdado do ledger); MEDIUM corrigido (resumo soma qty_to_pg/
qty_to_cmig do pedido, não o bruto — evita superestimar venda local em split PG↔CMIG).

**FASE 2/4 — ✅ FEITA (commit 3158fa6, EM PRODUÇÃO):** a tela **Extrato de Movimentação** (`ProductLedgerView.vue`,
rota `estoque/movimentacao`, já existia consumindo `/stock/ledger`) ganhou: (a) card **"Resumo consolidado"**
no topo (galpão + CMIG + FULL por conta + TOTAL, por categoria classificada, inventários destacados)
consumindo `/stock/resumo/{type}/{id}`; (b) toggle **"Histórico completo"** (full_history) passado a /ledger
e /resumo. Endpoint renomeado `/stock/summary/{type}/{id}` → **`/stock/resumo/{type}/{id}`** (evita clash com
o `/stock/summary?search=` da busca de produto). Deploy: git pull + pm2 restart + `npm run build` no servidor
(dist servido por nginx); docs 200, rota no OpenAPI, domínio 200. `npm run build` local OK.

**FOLLOW-UP (próxima sessão):** (1) **ajustar o inventário 17/11** com o dono (os 22 zerados + 48 com perda =
−8436 un — refazer a contagem via novo inventário de ajuste); (2) opcional: classificar também cada LINHA do
extrato (hoje o resumo dá os totais; as tabelas de razão/trilha mostram os movimentos sem o rótulo de
categoria); (3) exercitar a tela no navegador do dono (não testável no DEV sem browser/sessão).

---

## 2026-11-27 — ESCOL — Extrato de estoque por ESCOPO (PG × CMIG/FULL) + resumo por produto — 🔜 (superado pela entrada 2026-12-01 acima)

**Dono:** erro de estoque que ele não consegue identificar; exemplo **SKU 505** ("Puxador Barra V Larga
Pulley"). Ele acha que tem ~29 peças, mas o extrato de movimentação não deixa entender o que aconteceu —
não acha a 1ª compra, não identifica o que foi pro FULL/vendas. Pediu: **investigar + relatório + PLANO**;
documentar na memória e commitar pra continuar a implementação (Fases 1-4) em outra sessão.

### Investigação (feita, read-only na PRODUÇÃO)
**SKU 505 = dois registros ligados:** **PG `catalog_products` id 248** (estoque do GALPÃO) + **CMIG
`cmig_products` id 364** (`is_full_mirror=1`, vinculado ao PG 248, cmig_id=1) que guarda o estoque **FULL**.
Por arquitetura (ADR-0010) **todo estoque FULL fica no registro CMIG, nunca no PG** → os movimentos FULL
**não aparecem no extrato do PG** (1ª confusão do dono). O extrato `stock_movements` do PG só loga
`reserve/unreserve/await_return` — **compra/venda/remessa NÃO são stock_movements, são eventos FISCAIS**
(NF-e) e de pedido; o saldo local é **replay** (`services/fiscal/stock_calculator.calculate_pg_product_stock`).

**Classificação fiscal REAL dos movimentos do 505 (corrige o que eu tinha dito — os "~30 retornos" estavam errados):**
- ENTRADA `direction='in'`: **Compra 100 un** (NF-e 398, purpose='venda'/"Compra para revenda", 01/07/2026) +
  **91 un de RETORNO SIMBÓLICO** (69 notas, "Outras Entradas - Retorno Simbólico" — mecanismo fiscal do
  ciclo FULL, ADR-0022, NÃO é devolução nem volta físico ao galpão) + **1 devolução física real** de cliente
  (purpose='devolucao', stock_updated=0, ADR-0009).
- SAÍDA `direction='out'`: **Remessa ao FULL 92 un** (33 notas, "Remessa para Depósito") + **Venda local 29 un**
  (26 notas "Venda ao consumidor") + **Venda FULL 39 un** (36 notas "Venda de mercadorias").
- FULL foi todo p/ **cmig 1 / conta 2 "ML MIG"**. Saldo atual: **FULL `full_stock`.qty=1**; **GALPÃO local=0**
  (replay confirma 0).

**CAUSA-RAIZ da divergência (esperado ~29 × sistema ~1):** um **inventário BASELINE finalizado 17/11/2026
01:30** (inventário id 121, galpão 1, `inv_mode='baseline'`, `counted_qty=0`, `system_qty=69`, `delta=-69`)
**ZEROU o local e descartou todo o histórico anterior** (baseline = piso de data; eventos antes são
descartados). Nada entrou depois (só 1 reserva do pedido #17148 em 27/11). Se o físico real é ~29, **essa
contagem de 0 foi errada** (ou o 505 não foi contado num inventário geral e caiu como zero). Antes tinha
outro baseline (inv 61, 25/08 → 61) e um adjustment (inv 1, 16/07).
**2º ponto suspeito:** retorno simbólico (91) >> vendas FULL (39) — pode haver **retorno FÍSICO de remessa
mal rotulado como simbólico** (que deveria voltar ao galpão e sumiu no inventário 17/11) = possível origem das ~29.

### Modelo conceitual do DONO (confirmado — formalizar no extrato)
1. **Galpão (PG)** = tudo que compra/entra FÍSICO. Saídas = venda local **+ remessa ao FULL** (a remessa é
   uma SAÍDA do galpão, um único movimento "→ FULL").
2. Ao ir pro FULL, **o produto deixa de ser PG e vira CMIG** (da conta/CMIG que recebeu). **Não volta** a
   contar pro galpão a menos que haja **retorno/devolução FÍSICA** (não a simbólica). Remessas a outros
   depósitos FULL não voltam ao galpão.
3. FULL é tratado **por CMIG** — pode ir p/ 2-3 CMIGs; cada uma tem seu **próprio extrato**. O usuário
   seleciona: "produto X no extrato do **PG/Galpão**" OU "no extrato da **CMIG Y** (FULL)".

### PLANO (Fases 1-4) — A IMPLEMENTAR
- **Fase 1 — Classificador único (backend, SEM schema novo):** serviço `stock_statement(product, scope)` que
  lê os eventos existentes (NF-e, pedidos, `stock_movements`, inventários) e devolve linhas normalizadas com
  TIPO explícito: `COMPRA | DEVOLUCAO_FISICA | VENDA_LOCAL | REMESSA_FULL | VENDA_FULL | RETORNO_SIMBOLICO |
  RETORNO_FISICO | INVENTARIO` (data, qty, sinal ±, documento de origem).
- **Fase 2 — Dois escopos:** Extrato **PG/galpão** (compra, devolução física, venda local, remessa→FULL saída,
  inventário local → saldo galpão) × Extrato **CMIG por conta FULL** (remessa recebida, venda FULL, retorno
  simbólico, retorno físico, inventário FULL → saldo FULL), com **seletor de CMIG** quando foi p/ várias.
- **Fase 3 — Resumo consolidado por produto** (o "bater o olho"): bloco GALPÃO + bloco FULL·cmig + TOTAL,
  destacando resets de inventário. (Dono inclinado a começar por **Fase 1+3**.)
- **Fase 4 (opcional) — Tela Vue:** seletor `[Galpão] [CMIG ▾]` + tabela de movimentos + card resumo. Reusa
  os calculadores (`calculate_pg_product_stock`, `full_stock_service.recompute_full_stock`), SEM tocar na
  contabilidade event-sourced.
- **Entregas pontuais paralelas:** (1) **auditar o inventário 17/11 (id 121)** — zerou o 505 e provavelmente
  outros SKUs (causa-raiz geral); (2) validar coerência do **retorno simbólico 91 × 39 vendas FULL**.

### Arquivos/pontos-chave p/ a implementação
- `BACKEND/services/fiscal/stock_calculator.py`: `calculate_pg_product_stock` (replay local — tem a lógica de
  baseline/floor + NFe-in/out + overflow CMIG + kit + direct orders), `calculate_cmig_product_stock`.
- `BACKEND/services/full_stock_service.py`: `recompute_full_stock`, `_accumulate_full_balances` (saldo FULL =
  Σremessa −Σretorno −Σvenda), `_apply_full_anchor` (âncora inventário FULL). Movement types FULL: `full_in`,
  `full_out`, `full_return_out`, `full_reserve/unreserve`.
- `BACKEND/models/stock_movement.py` (ledger append-only: product_type pg/cmig/variant, movement_type,
  field_affected, delta — **é LOG de recompute, somar tudo NÃO dá saldo**; saldo real = `full_stock.qty` /
  `catalog_products.stock_quantity`), `models/full_stock.py` (`full_stock` qty por conta), `models/inventory.py`
  (`inventories.inv_mode` baseline|adjustment, `inventory_items` system_qty/counted_qty/delta).
- `BACKEND/services/stock_movements.py` (rótulos PT dos movement_type), `services/stock_history.py`
  (`_fetch_*_events` usados pelo replay — reusar p/ montar o extrato classificado).
- ADRs: 0004 (SSOT event-sourced), 0010 (FULL sempre CMIG), 0019 (FULL replay), 0022 (baixa FULL dirigida pelo
  retorno simbólico — 2 notas por venda FULL), 0023 (kit derivado), 0027 (lote/validade).

**Status: SÓ investigação + plano. NADA de código ainda.** Retomar: implementar Fase 1+3, auditar inventário 121.

**Dono:** "a conta MBS que já está desativada ainda apresenta pedidos a separar." MBS = conta 41 (ML,
is_active=0, is_deleted=0, token presente). Tinha 4 pedidos `ready_to_ship` na lista. Investiguei: o token
não dá 401, mas o **ML devolve status VAZIO** p/ esses envios antigos (conta desativada, sem refresh de
token) → o refresh não consegue reconciliar via API. Incluir a conta no refresh (fix anterior) não resolve.

**Fix:** `_eligibility_conditions` (separation.py) exclui pedidos de conta `is_active=0`:
`or_(account_id IS NULL, account_id NOT IN (SELECT id FROM marketplace_accounts WHERE is_active=0))`. O
`or_` cobre a armadilha Oracle `NULL NOT IN (...)` = UNKNOWN (senão esconderia as vendas MANUAIS, que têm
account_id NULL). Afeta a lista E o add_orders_to_cart. **Verificado na produção (read-only):** lista 63→59,
saem exatamente os 4 da MBS, 1 venda manual preservada, nenhuma outra conta desativada afetada. Deploy abaixo.

## 2026-11-27 — ESCOL — Pedidos despachados por ERP externo presos em "Separar Pedidos" — ✅ EM PRODUÇÃO (commit ca383ba)

**DEPLOYADO E VERIFICADO (27/11):** push dos 4 commits (ca383ba + QZ Fase 2 + link 24h + fiscal doc);
migrations **189/190/191 rodadas** em produção (0 erro); `pm2 restart` → startup completo, `/docs` 200,
domínio `ecommerce.madeingroup.com.br` 200; rota QZ `/api/v1/qz/certificate` no OpenAPI. **Limpeza pontual
dos 273:** rodei o refresh+reconcile 1× → ML refresh atualizou **426**, Shopee reconciliou **9 terminais** →
a lista "Separar Pedidos" caiu de **273 → 60** (saíram 213 já-despachados). **Os 60 restantes verificados
LEGÍTIMOS** (amostra ML: nosso status == ML real `ready_to_ship`/`pending`; amostra Shopee: `PROCESSED` =
`ready_to_ship` real, criados ontem — ainda não despachados, corretamente na lista). O fix recorrente
(deployado) mantém drenado daqui pra frente, e o job ficou ~5× mais rápido (needs_refresh 2536→~423).
As migrations do QZ (189/190) e link-24h (191) também ficaram aplicadas — essas features agora funcionam
(QZ ainda precisa o dono ativar + confiar o cert; link-24h já ativo).

**Diagnóstico (abaixo, mantido):**

**Dono:** "em Logística > Separar Pedidos, alguns pedidos já foram despachados direto por outro ERP, mas no
nosso sistema ainda constam p/ entregar. Investigue e apresente como resolver." Depois: "pode implementar 1+2,
investigar 3, incluir contas recém-desativadas (4)."

**Diagnóstico (provado na produção, SSH):** 273 presos (223 ML + 49 Shopee + 1 manual). Amostra ML: 6/6
`ready_to_ship` no nosso banco = **`delivered` no ML**; Shopee: 8/8 NULL = **`COMPLETED`**. Presos há 2-7 semanas.
- **ML = starvation:** `_refresh_shipments` ciclo varre id-asc até `max_total=2000`, mas `needs_refresh` tinha
  **2113 zumbis** (terminais re-checados eternamente só por falta de data estimada que o ML nunca devolve) →
  teto esgotava nos id baixos antes dos ~423 ativos (id dos presos ≥ 15180; 2076 candidatos abaixo).
- **Shopee = janela:** 2ª passada só olha `update_time` da última ~1h → finalizado há mais tempo nunca reconcilia.

**Implementado (3 arquivos, sem migration):**
1. `routers/orders.py::_refresh_shipments`: cláusula de terminal-sem-data gated por `shipped_at >= agora-2d`
   (mata os zumbis antigos, mantém backfill recente). 2536→~423 candidatos; job ~5× mais rápido.
2. `tasks/sync_orders.py`: refresh ML usa contas `is_deleted=False`+token (inclui recém-desativadas — item 4);
   novo ramo de reconciliação Shopee.
3. `services/webhook_service.py::reconcile_stuck_shopee_orders` (NOVA): reconcilia presos SÓ quando a Shopee já
   deu como TERMINAL (reusa `_update_shopee_order_stock` — ponto único ADR-0020; NÃO re-arma NF-e: arm só em
   handling/ready; estoque event-sourced idempotente). Filtro idade >2h.

**Auditoria:** trio no PLANO pegou 2 CRÍTICOS (mass-arming de NF-e via `_update_shopee_order_stock`; side-effects
retroativos em conta desativada) → **resolvidos** (reconciliação terminal-only pula ativos → arm inalcançável;
ML confirm_dispatch só p/ FULL+idempotente; Shopee usa release_reservation idempotente). Trio na IMPLEMENTAÇÃO:
**0 CRITICAL/HIGH**; 2 MEDIUM tratados (filtro de idade anti-recarga + log de cobertura do lote + logs nos
`except` mudos do ML). Janela de 2d é aware (sem TypeError). Compila (lxml/signxml faltam local, mas isolado OK).

**PENDENTE:** (a) deploy; (b) **limpeza pontual dos 273 presos** (rodar o refresh/reconcile 1× após deploy);
(c) verificar que a lista "Separar Pedidos" esvazia os já-entregues. Follow-up (não-bloqueante): teto global
cross-conta na reconciliação Shopee se o parque de contas crescer.

---

## 2026-11-18 11:30 — ESCOL — Revisão das pendências fiscais na PRODUÇÃO (Fase 3) — ✅ diagnóstico + limpeza de flags velhas

**Dono (fase 3 de 3):** "revisão das pendências fiscais" + depois "identifique se esses erros ainda
persistem, parece que já foram resolvidos" + "reveja os 15 estoque + 2 NCM + 25 outros".

**Checado na produção (SSH, só SELECT; prod em commit 6ba02b8).** Os **83** pedidos com
`auto_fiscal_status='error'` desmembrados:
- **6 "authorized"** = flag VELHA (já têm NF-e; `auto_fiscal_status` é só lane de observabilidade, não a
  verdade fiscal). Inclui o **#15559** (NF-e série 1 nº 134 autorizada, Shopee validated). → **LIMPEI**:
  `UPDATE auto_fiscal_status=NULL` onde `nfe_status='authorized'` (ids 15132/15398/15559/15895/15997/16372);
  `nfe_status` intacto. Seguro (o arm exclui 'authorized' → não re-emite).
- **41 "sem IBGE"** (todos Shopee, 40 None + 1 authorized): **flag VELHA de bug já corrigido.** PROVEI
  rodando ViaCEP em 6/6 pedidos → o CEP resolve o IBGE HOJE (Votuporanga→3557105 etc.). Falharam ANTES do
  fix de aliases Shopee (12/11, já deployado) e nunca foram reprocessados. **Dono: NÃO reprocessar agora**
  (risco de duplicar com Invoice Issuer da Shopee).
- **15 "rollback/estoque":** 5 authorized (limpos acima), 8 None = **falta de estoque real** (venda a
  descoberto, FEFO não aloca — classe do #15559), 2 pending. Decisão do dono (repor/ajustar/reconciliar).
  (Smell: o erro só mostra o wrapper `PendingRollbackError`, mascara "estoque insuficiente" — follow-up.)
- **2 "sem NCM"** (ML, None): produto sem NCM. Dono preenche (Exportar→Excel→Importar) → retriável.
- **25 "outro":** **19 `rejected`** = NF-e do **ML Faturador** recusada pela SEFAZ (lado ML, não emissão
  própria) + **6 None** incl. **Shopee sem CPF** (#15474 "sem CPF/CNPJ") → decisão "consumidor não
  identificado".
- **#10140** (ML, `emitting` órfão, entregue 09/out, sem invoice): **NÃO toquei** — zerar o flag
  **re-emitiria** (nfe_status='pending_authorization' não é excluído do arm) e marcar 'done' esconderia a
  falta de NF-e (contra "falhar alto"). Fica visível p/ decisão 1-a-1 do dono.
- **Shopee sem CPF: 9961** (8490 set-out, 1459 nov, 12 antigos) — backlog, maioria tratada pelo Issuer;
  não é erro, é decisão.

**Veredito:** a intuição do dono estava certa — a grande maioria é **flag velha de bug já corrigido**
(6 limpos + 40 Shopee-IBGE retriáveis). O que de fato persiste é pontual: #10140 (1 claim órfão) +
decisões de DADO (estoque/NCM/CPF-Shopee/ML-rejected). Restante pós-limpeza: 77 `error` + 1 `emitting`.
**Nenhuma mudança de código; só diagnóstico + limpeza cosmética de flag.**

---

## 2026-11-18 10:45 — ESCOL — Link externo da gaiola expira em 24h (Fase 2 do pedido do dono) — ⏳ NÃO deployado

**Dono (fase 2 de 3):** "Endurecer o link externo para 24hs de tempo." O link externo da gaiola
(`public_token`, sem login) não expirava.

**Entregue:** coluna `picking_carts.public_token_expires_at` (migration 191, `TIMESTAMP WITH TIME ZONE`).
`generate_cart_public_link` carimba `agora+24h` a cada geração e rotaciona o token se ausente/expirado;
`revoke` zera token+expiração; `_cart_by_token` (**ponto único** por onde passam TODOS os endpoints
públicos) recusa token sem carimbo (legado) ou vencido → 404 "Link expirado" (`ensure_aware` nas
comparações). Front: "expira em 24h" + tela de link inválido/expirado.

**quality-guardian: 1 CRÍTICO corrigido** — a coluna tinha nascido `TIMESTAMP` (naive) e era comparada a
`datetime.now(UTC)` (aware) → `TypeError` que quebraria o link 100% em produção (passava no pytest local
que não cobre expiry). Virou `WITH TIME ZONE` + `ensure_aware` defensivo. Choke point único confirmado;
rotação sem janela de 2 tokens; legado=expirado. Compila + build front OK. **Migration 191 NÃO rodada em
produção.** Follow-up: teste unitário de expiração (precisa Oracle).

---

## 2026-11-18 10:22 — ESCOL — QZ Tray Fase 2: impressão silenciosa por certificado (ADR-0042) — ⏳ NÃO deployado

**Dono:** "Implemente em fases: 1. QZ Tray 2. Endurecer o link externo (24h) 3. revisão das Pendências Fiscais."
Esta entrada = **Fase 1 (QZ Tray)**. A Fase 1 do QZ (commit 6ba02b8) imprimia sem assinar → o QZ mostra
"permitir" 1×. **Fase 2 = silêncio total desde o 1º print.**

**Entregue (ADR-0042):** o site apresenta um CERTIFICADO que o QZ confia + **assina cada requisição**
(RSA-SHA512). Identidade **singleton system-wide** `qz_signing_identity` (id=1 por PK+CHECK, migration 189;
credencial do SITE, não PII — não escopada por galpão), chave privada **CIFRADA** Fernet (`services/crypto`).
Rotas **públicas SEM JWT** `GET /api/v1/qz/certificate(.crt)` + `POST /api/v1/qz/sign` (`routers/qz.py`, só
leitura — servem tela interna E link externo da gaiola; modelo oficial do QZ). Oráculo mitigado: chave
single-purpose + teto 32MB + **rate-limit em memória por IP** + nunca loga o payload (LGPD). Geração/rotação
**admin-gated** (permissão de ação `qz_identity_gerenciar`, default admin-only, seed migration 190 — ADR-0036;
NÃO o menu operacional) sob lock anti-TOCTOU; CRUD POST(force=rotaciona)/GET-status/DELETE-revoga (volta à
Fase 1). Front `useQz.js` liga as security promises (sem cert → rejeita → modo não-assinado, zero-regressão) +
bloco admin "Impressão silenciosa" no `SeparationView` (ativar/rotacionar/desligar/baixar cert .crt).

**Auditado (trio):** 0 CRÍTICO; consistency + ADR aprovados; HIGH do quality (rate-limit no endpoint público)
**corrigido** (rate-limit por IP + endpoint `/certificate.crt` PEM puro p/ o Site Manager). **Verificado local:**
keypair+sign+verify (SHA512), model/rotas/permissão/menu, rate-limit, `npm run build` OK. **Suite pytest NÃO
roda nesta máquina** (faltam lxml/signxml + wallet Oracle — gap de env conhecido; prova final no servidor).

**Pendente do dono:** rodar **migrations 189/190** em produção + deploy; na tela Separação (Impressão QZ) clicar
"Ativar impressão silenciosa"; baixar o cert e **confiar nele no QZ Tray de cada PC de despacho** (Advanced →
Site Manager); exercitar 1 print silencioso. Follow-ups: rate-limit multi-worker; persistência durável PDF+ZPL.

---

## 2026-11-17 — ESCOL — Impressão direta QZ Tray + config por galpão (Fase 1) — ✅ EM PRODUÇÃO (commit 6ba02b8)

**Dono:** na gaiola (Bipagem automática) quer escolher a impressora da Etiqueta e da DANFE, o formato (ZPL /
PDF 10×15 / A4), e marcar o que sai AUTOMÁTICO ao concluir a bipagem (etiqueta / DANFE / foto), enviando
direto p/ a impressora. **Solução: QZ Tray** (agente local no PC de despacho — único jeito de mandar ZPL
direto/silencioso; o navegador não faz isso sozinho).

**Entregue:** migration 188 (7 colunas em `warehouses`) + `GET/PUT /separation/print-config` (por galpão).
Front: composable `useQz` + modal "Impressão (QZ)" na gaiola (dropdowns de impressora da lista do QZ, formato,
tamanho, 3 switches auto, Testar) + **link de download do QZ no rodapé**. Impressora tem override por-PC
(localStorage); resto é default do galpão. Auto ao concluir: etiqueta ao completar 100% da bipagem; DANFE só
NF-e autorizada; foto hands-free (câmera pronta). **Shopee NUNCA auto-imprime etiqueta** (gerar=despachar).

**Trio: 0 CRITICAL/HIGH.** Fase 1 = QZ não-assinado (prompt "permitir+lembrar" → silencioso). **Pendente do
dono:** (1) instalar o QZ Tray (link no rodapé) no PC de despacho e deixar aberto; (2) abrir a gaiola →
"Impressão (QZ)" → escolher impressoras + formato + auto-ações; (3) no 1º print marcar "lembrar"; (4) testar
o ciclo real. **Fase 2 (follow-up):** assinatura por certificado (silêncio total), permissão dedicada p/ a
config, persistência durável PDF+ZPL.

---

## 2026-11-17 — ESCOL — QR "Tirar foto" na bipagem + folha de QR por SKU (teste) — ✅ EM PRODUÇÃO (commit f5c8272)

**Dois pedidos do dono (Separação / Carrinho Gaiola, modo Bipagem automática):**

**(1) Código de TIRAR foto** — como o `FIM-FOTOS` encerra as fotos, agora existe um QR `TIRAR-FOTO` que, com o
quadro de fotos ligado, **bate uma foto** ao ser bipado. Config global nova `separation.take_photo_code`
(default `TIRAR-FOTO`, SEM migration — resolvido no service). O modal de config (admin) agora edita os **dois**
códigos e **barra os dois iguais** (422). Novo PDF imprimível `take-photo-code-label.pdf`.

**(2) Folha de QR de TESTE** (⚠️ temporária — "depois vou excluir") — botão **"Códigos (teste)"** no cabeçalho
gera um PDF com um QR por **SKU** dos pedidos marcados + QR TIRAR-FOTO + QR FIM-FOTOS, pra testar a bipagem sem
o produto físico. Isolada (`services/test_codes_service.py` + rota própria) → apagar depois = 1 módulo + 1 rota
+ 1 botão, sem tocar a lista de picking real.

**Auditoria trio: 0 CRITICAL/HIGH** (quality-guardian LIBERA; consistency-auditor APROVADO; adr-checker
CONFORME). Verificado: py_compile, `npm run build`, pytest 432 ok (2 pré-existentes falham), +4 testes novos,
folha renderizou PDF 52KB. **Deploy verificado:** servidor em f5c8272, `/docs`=200, rotas
`take-photo-code-label.pdf`/`test-codes.pdf`/`take_photo_code` no OpenAPI, chunk novo do SeparationView no dist.
**Pendente do dono:** testar na bancada (imprimir a folha, bipar TIRAR-FOTO com o quadro ligado, bipar um SKU,
bipar FIM-FOTOS).

**2º ajuste (commit 9a762ad):** (a) o dono imprime a lista pelo **LINK EXTERNO** (público) — o
`public_picking_list` passou a mandar `include_test_codes=True`, então a lista do link externo também traz os
códigos abaixo. (b) Na gaiola os dois códigos de foto estavam em dois "Imprimir" separados → `_render_code_label_pdf`
passou a empilhar vários blocos numa página; novo `GET /separation/photo-codes-label.pdf` traz **TIRAR foto + FIM
das fotos na MESMA página**; painel agora tem um único "Imprimir os dois". Endpoints individuais mantidos (modal).

**1º ajuste (commit f5dc4a9):** os códigos de teste **não** ficam num botão separado — saem
**abaixo da própria Lista de Picking** ("Imprimir Lista" já os inclui). Trocado QR por **CODE128** (código de
barras 1D, compatível com leitor laser de bancada — QR exige imager 2D). **TIRAR-FOTO e FIM-FOTO vêm primeiro,
juntos na mesma página**, depois um CODE128 por SKU. `render_picking_list` ganhou `test_code_items` opcional
(default None → zero efeito; link público intacto, provado: só-lista 2.6KB vs combinado 60KB). Rota separada
`/test-codes.pdf` e botão "Códigos (teste)" removidos.

⚠️ **Incidente no 1º deploy (resolvido):** `git stash pop` cego no servidor aplicou um STASH ANTIGO não relacionado
(`stash@{0}: WIP on 5b69f39`) e espalhou marcadores de conflito em `BACKEND/tasks/sync_stock.py` → backend não
subia (SyntaxError, `/docs`=502). Corrigido com `git checkout HEAD -- BACKEND/tasks/sync_stock.py` (restaura a
versão committada; stash preservado). **Lição:** há 2 stashes ANTIGOS no servidor (`5b69f39` e
`deploy-76e5e1f-...2026-05-28`) — NUNCA fazer `git stash pop` às cegas no servidor; o MEMO.md é rotina do repo
LOCAL, no servidor usar só `git pull` (sem stash de MEMO).

---

## 2026-11-17 — ESCOL — Link externo da gaiola + fix bipagem automática — ✅ EM PRODUÇÃO

**(1) Bug bipagem automática (migration 186):** criar gaiola "Bipagem automática" dava ORA-02290 — a
constraint `ck_cart_mode` (migration 85) só tinha `manual`/`scan`; `scan_auto` foi adicionado no código sem
atualizar o CHECK. Migration 186 recria com os 3 modos. Aplicada + verificado (cria OK).

**(2) Link externo da gaiola (molde do checkout público ADR-0033, commits `9cd9487`→`69ffdda`):** galpão que
despacha SEM acesso ao sistema abre UMA gaiola só pelo token. **migration 187** `picking_carts.public_token`
(unique) + model. **separation.py:** `POST/DELETE /carts/{id}/public-link` (gerar/revogar) + `cart_actor`
(criador da gaiola, escopado) p/ o roteador público REUSAR as funções existentes. **routers/
public_separation.py** (SEM JWT, montado em `/public/separation`): wrappers finos token→ator→função de
separation (get_cart/picking_list/labels/shopee-label/danfe/scan/scan-locate/separate) + **conclude próprio
SEM foto** (mantém gates scan+etiqueta — requisito do dono). **Front:** botão "Link externo" no header da
gaiola (gera+copia) + badge do modo corrigido; **PublicSeparationView.vue** (rota pública `/gaiola/:token`,
fetch sem JWT) espelha a gaiola com os 3 modos — picking list, etiqueta, DANFE, bipagem, fotos (opcional),
concluir. **Segurança:** token escopa a UMA gaiola; `_assert_order_in_cart` em todo endpoint por-pedido
(anti-IDOR, lição do dia); `download_order_nfe` já por escopo. **Verificado:** backend ponta a ponta (gerar
link, abrir por token, picking list PDF), smoke HTTP sem auth 200, build front OK (chunk no dist), rota no
OpenAPI. **Pendente do dono:** testar o link num celular/galpão real (imprimir, bipar, concluir).
**Follow-up (não feito):** rate-limit/expiração do token.

---

## 2026-11-17 — ESCOL — Etiqueta Shopee não gerava (batch_api_all_failed = já criada) — ✅ EM PRODUÇÃO

**Dono:** nota anexada mas etiqueta não gera / não aparece na gaiola — erro `create_shipping_document
[common.batch_api_all_failed]`. **Causa raiz (reproduzida ao vivo no #16273):** a etiqueta **JÁ estava
pronta** (`get_shipping_document_result` = status READY), mas `resolve_label_pdf` chamava
`create_shipping_document` PRIMEIRO e **abortava** no `batch_api_all_failed` — esse erro é a Shopee recusando
criar a etiqueta **2× (já criada)**, não falha real. Nunca chegava no poll que diria READY e baixaria.

**Fix (commit `a72e771`):** (1) o `create` em `resolve_label_pdf` virou **best-effort** — se falhar (já
criada/transiente), segue pro poll (fonte da verdade: READY→baixa, FAILED→erro real, PROCESSING→aguarda).
(2) `_shop_post` passa a **surfacar o `result_list`** (razão real por-item: tracking_number_invalid, etc.)
em vez da mensagem genérica "please check result_list". `resolve_label_pdf` é PONTO ÚNICO (gaiola/despacho
`shopee_dispatch`, endpoint `shopee_logistics`, eShip) → cobre todos. **Verificado:** #16273 →
`resolve_label_pdf` OK, 9934 bytes (ZIP/ZPL). Dono já pode gerar/baixar a etiqueta na gaiola.

**2ª parte (commit `2106d2e`) — pedido já despachado SAI da gaiola** (requisito do dono): o #16372
(Invoice Issuer, shipped FORA do sistema) a Shopee recusava reimprimir ("the parcel has been shipped" /
should_print_first). `dispatch_and_label` agora checa o shipment_status fresco ANTES do nosso ship; se já
despachado (externo) → `AlreadyDispatchedError` (sincroniza status, não tenta etiqueta); `cart_shopee_label`
+ bundle capturam → **removem o pedido da gaiola** (picking_cart_id=None + delete pco + status shipped) +
mensagem clara. Distingue de "nós acabamos de despachar" (etiqueta gerada normal). #16372 removido da gaiola
162. Sweep: 11 ML já-entregues em gaiolas estão em carts `delivered` (fechados, jun/jul) → históricos, sem
ação. pytest 432 ok.

---

## 2026-11-17 — ESCOL — Shopee Invoice Issuer: reconhecer nota + anti-duplicação + download por escopo — ✅ EM PRODUÇÃO

**Dono reportou o #16372 (Shopee):** gaiola não mostra "emitida"; Vendas "emitida MAS não anexada" (Shopee
não libera etiqueta); download DANFE/XML dá "apenas o proprietário". **Causa raiz:** a **Shopee emitiu a
NF-e (Invoice Issuer)** — `order.nfe_key` = chave série 3 válida na Shopee — mas o nosso sistema tinha um
rascunho de emissão própria (invoice 9663 draft) + `shopee_invoice_status=None`. **Decisão do dono:** fluxo
2 (nosso sistema emite), MAS **verifica antes se a Shopee já emitiu** (transição) p/ não duplicar; se já
existe → reconhece a da Shopee.

**Fix (commits `d71cecc`→`a10f3b0`, pré-avaliado + trio):**
1. `recognize_shopee_invoice` (shopee_dispatch): quando a Shopee tem NF-e válida → `shopee_invoice_status=
   validated` + captura `nfe_key` (só se vazio) + `nfe_status=authorized` (só prod) + **apaga** o rascunho
   próprio fresco (ou cancela+zera se tiver log). NO-OP se há emissão própria autorizada.
2. `_emit_own_nfe`: ramo Shopee proba ANTES de transmitir → se reconheceu, não emite (ponto único: botão
   Vendas + cart). `cart_emit_nfe` delega ao recognize.
3. `download_order_nfe`: autorização por **escopo CMIG/galpão** (não dono da conta) → operador baixa.
   **FAIL-CLOSED** se `cmig_id` nulo (fecha IDOR achado pelo quality-guardian).
4. **Shopee recusa servir NF-e de Invoice Issuer por API** ("Don't support Invoice Issuer now") e o DFe por
   chave dá cStat 641 (emitente não baixa a própria) → mensagem clara: baixar no **painel da Shopee**.

**Verificado:** #16372 reconhecido (nfe_status=authorized, validated, draft 9663 apagado) → gaiola mostra
"Emitida", Vendas "validada". pytest 432 ok. Trio: quality-guardian CRITICAL(IDOR)+HIGH(draft órfão)
**corrigidos**. **Follow-up (HIGH do dono):** CORRIDA do Issuer — se a Shopee emite ASSÍNCRONO e o probe não
vê ainda, podemos emitir própria + Shopee emite → 2 notas. Mitigação futura: **gate de modo por conta**
(own × Issuer) em vez do fail-open. Como o dono está saindo do Issuer, o risco é transitório.

---

## 2026-11-17 — ESCOL — Venda de KIT não auto-emitia NF-e (índice uq_sla + savepoint + xProd) — ✅ EM PRODUÇÃO

**Dono viu 2 pedidos de KIT (#16381, #16401) sem NF-e automática na tela Separar** (simples emitiam).
Causa raiz confirmada ao vivo (`ORA-00001 UQ_SLA_ORDER_SERIAL`): na emissão, `allocate_order_lots` expande
kit→componentes e insere **1 `stock_lot_allocations` por componente** (serial_id=NULL). O índice UNIQUE
`uq_sla_order_serial (order_id, serial_id)` (migration 144) **colide 2 linhas (order não-nulo, serial NULL)**
no Oracle. Simples (1 alocação) passa; KIT (2+) estoura na 2ª. E o `except` da alocação só logava sem
rollback → sessão envenenada → emissão caía com PendingRollbackError → auto_fiscal 'error' (tent=5).

**Fix (commits `d830303` + `9dc6d6a`, trio: quality 0 critical, adr CONFORME):**
1. **Migration 185**: `uq_sla_order_serial` vira PARCIAL (`CASE WHEN serial_id IS NOT NULL THEN order_id`) —
   lote (serial NULL) deixa de ser restringido; dedupe de serial preservada. Aplicada em produção.
2. **SAVEPOINT**: `db.begin_nested()` novo no AsyncSyncSession (via `_DB_EXECUTOR`); `allocate_order_lots`
   roda em savepoint no `load_trace_for_invoice` E no `confirm_dispatch` → alocação best-effort nunca mais
   envenena a emissão/despacho. Nota na ADR-0027.
3. **xProd**: `_item` faz `strip()[:120].strip()` na descrição — produto com espaço no fim do título
   ("...MIG Rosa ") dava cStat 225 (schema). Vale p/ ML/Shopee/kit.

**Verificado:** #16381 (nº 132) e #16401 (nº 133) AUTORIZADAS **com os COMPONENTES na nota** (5204 Rolo Bastão
31,60 + 5467 Foam Roller 35,46; explode_kits_for_nota, ADR-0023). Bônus: **#15559 (Shopee pendente) também
autorizou** (nº 134 — era o mesmo envenenamento, não oversell). pytest 432 ok (2 pré-existentes). Órfãos de
diagnóstico 9665/9679 (status None) deixados inertes. **Impacto:** afetava TODO pedido de kit — agora resolvido.

---

## 2026-11-17 — ESCOL — NF-e própria de Shopee ponta a ponta: IBGE + CFOP + schema (7/8 autorizadas) — ✅ EM PRODUÇÃO

**Fecha o bloqueio de IBGE da Shopee** (pendente desde 12/11) e **mais 2 camadas fiscais** que surgiram ao
chegar na SEFAZ. **Resultado: 7/8 pedidos Shopee com NF-e AUTORIZADA (cStat 100)** — primeira emissão própria
de Shopee provada ponta a ponta em produção.

**(1) IBGE (commit `9b6c4c1`):** `services/address_parser.py` (parser único) ignorava os aliases Shopee →
Person nascia sem CEP/UF → sem IBGE → SEFAZ barrava. Fix: aliases Shopee ao FINAL de cada cadeia
(full_address/district/town/zipcode) + `_UF_POR_NOME` (nome por extenso→sigla, "Minas Gerais"→"MG", fallback
'' fail-loud); eShip passou a IMPORTAR o mapa (dedup); `_upsert_customer_from_order` gate campo-a-campo
(Person com street mas sem CEP/UF travava). Trio: quality 0 critical, adr CONFORME. 56 testes (3 novos).
Backfill: 7 Persons ganharam CEP+UF+IBGE.

**(2) CFOP (sem código — rascunho obsoleto):** cStat 732 "CFOP interestadual e idDest<>2". Os rascunhos
nasceram quando `person.state` era nulo → `suggest_cfop` caiu em 6102 (interestadual) p/ comprador do MESMO
estado (SP→SP, deveria 5102). Corrigido por script (recalcula CFOP com a UF agora preenchida) + re-transmit
(`transmit_invoice` reserva número novo; não dá p/ apagar o invoice — FK dos logs SEFAZ).

**(3) Schema xLgr (commits `c7b2f82` + `6b5cfc3`):** cStat 225 "Falha no Schema XML". O `full_address` da
Shopee vem inteiro no logradouro (>60) e o xLgr da NF-e é máx 60 → truncar. E truncar em 60 deixava ESPAÇO
no fim ("...Rio de Janeiro, ") — o pattern de string da NF-e proíbe espaço no início/fim → `.strip()` após
truncar. `_cliente` trunca+strip xLgr/xCpl/xBairro/xMun/nro a 60.

**Autorizadas:** #15168/#15205/#15137/#15154/#15161/#15083/#15568. **Pendente #15559: OVERSELL** (produto 342
YJQ-055 tem estoque=2/SEM-LOTE=2, mas o pedido é de 3 un) → a alocação FEFO da emissão (ADR-0027) não aloca 3
de um saldo de 2 → PendingRollbackError. **Não é bug fiscal — é falta de estoque** (o dono decide: repor
estoque, ajustar o pedido, ou reconciliar). **Follow-up do dono:** validar os DANFEs no painel; resolver o
#15559. Lição em `docs/lessons-learned.md`.

---

## 2026-11-17 — ESCOL — Separação: etiqueta "não identificada" em pedido remanejado + esclarecimento NF-e — ✅ EM PRODUÇÃO

**Pedido do dono:** na gaiola G-20261117-004, vários pedidos ML com a coluna "Etiq." CINZA e o botão Separar
bloqueado, embora a etiqueta já tivesse sido impressa; e a NF-e "não identificada" (só o #16273 realmente sem
NF-e). **Diagnóstico (produção, read-only):** o sistema derivava "etiqueta impressa" **só** de
`pco.label_printed_at` (marca POR-GAIOLA no PickingCartOrder). 6 ML tinham `order.label_cached_at`+
`order.status='label_printed'` mas `pco.label_printed_at=None` — foram etiquetados em outro fluxo (Venda>Pedido
seta `label_cached_at`; ou gaiola anterior seta `status`) e remanejados → o novo `pco` nasce sem a marca.

**Correção (commit `57fdee4`, EM PRODUÇÃO):** helper `_label_done(pco, order)` = `pco.label_printed_at` OU
`order.label_cached_at` OU `order.status in (label_printed,separated,shipped)`. Aplicado em 4 gates que olhavam
só o `pco`: display (2 serializers), gate de SEPARAR (load do `order` movido p/ antes do gate, com guarda 404 +
escopo galpão — reforça segurança) e gate de emitir NF-e na gaiola. `cart_labels`/`cart_label_jobs` (seleção de
lote / evitar re-fetch no ML) mantidos em `pco.label_printed_at` (semântica diferente). +2 testes.

**NF-e: SEM bug.** Azul = "NF-e emitida (não impressa)"; verde = DANFE impressa; cinza = sem NF-e. Só o #16273
(shopee, `nfe_status=None`) fica cinza — exatamente o que o dono relatou. Os demais ML estão emitidos (azul).

**Governança:** fechamento consistency-auditor **CONFORME** + quality-guardian **LIBERAR** (0 crítico; escopo
reforçado, separar não baixa estoque — ADR-0005). Verificado em produção (deploy `57fdee4`, PM2 online, `/docs`
200) + **prova read-only**: 14/14 ML com `label_done=True`, #16273 corretamente False. 58 testes separação ok;
suíte 430 ok (2 pré-existentes). **Dono dá F5 → etiquetas ficam verdes e separa normal.**

---

## 2026-11-17 — ESCOL — Separação: etiqueta ML não imprimia (gate de pagamento bloqueava marketplace) — ✅ EM PRODUÇÃO

**Pedido do dono:** imprimir etiqueta do #15132 "e alguns outros" dá erro em Logística > Separar Pedidos,
mas funciona em Venda > Pedido. **Causa-raiz (confirmada em código + produção):** o endpoint `cart_labels`
(separação) ganhou em 26/10 (commit `37dad69`, venda direta) um **gate de pagamento** `payment_status=="paid"`
aplicado a **TODOS** os pedidos. Mas ML/Shopee são pagos NO MARKETPLACE e chegam `payment_status='pending'`
no nosso banco (ML grava 'pending' fixo no ingest — `webhook_service.py`) → **bloqueava todo ML `ready_to_ship`**
(69 em produção; ML total: 3800 pending / 151 paid). Venda>Pedido (`orders.get_order_shipping_label`) não tem
esse gate → por isso funcionava.

**Correção (commit `9ebdaa3`, EM PRODUÇÃO):** helper `_marketplace_paid_exempt(order)` (`platform in
("mercadolivre","shopee")`) e o gate vira `not _marketplace_paid_exempt(o) and payment_status != "paid"` —
isenta marketplace, vale **só p/ venda MANUAL** (intenção original). Espelha a isenção de
`_eligibility_conditions`. Helper documenta POR QUE não usar `_is_manual`/`_order_bucket` (classificam
ML-sem-shipment como 'manual' → re-gateariam ML). **+teste de regressão** `_marketplace_paid_exempt`.

**Governança:** pré-avaliação (consistency-auditor: SEGUIR — ponto único, sem 2º gate; flag
`manual_sale_requires_payment` já embutida no `payment_status` na criação) + fechamento quality-guardian
**LIBERAR** (0 CRITICAL/HIGH, regressão-zero p/ manual, causa-raiz confirmada em código). Verificado em
produção: deploy (commit no servidor, PM2 online, `/docs` 200) + **prova read-only**: #15132 isento=True →
BLOQUEADO_PELO_GATE=False. 57 testes separação/label ok (16 no arquivo shopee c/ o novo). **Dono dá F5 e
imprime.** Follow-up (pré-existente, avisar): venda manual com custo PG/frete nasce 'pending' mesmo com a
flag OFF → etiqueta bloqueada até pagar; confirmar se é o desejado.

---

## 2026-11-17 — ESCOL — Separação: pedido ML "Pronto p/ Envio" não entrava na gaiola (defasagem) — ✅ EM PRODUÇÃO

**Pedido do dono:** pedidos ML **#14517** e **#15132** (conta MIG) não entravam na gaiola aberta — erro
"não estão Prontos p/ Envio", mas **estavam** no ML. **Diagnóstico (produção, read-only + ML ao vivo):** não
era bug de lógica, era **defasagem de dados**. O ML retornava `ready_to_ship` há DIAS (substatus
`ready_to_print`/`dropped_off`, logística `cross_docking`); nosso `shipment_status` só sincronizou às **03:26**
hoje (job `sync_orders` 15min — pedidos criados 07/11 e 10/11, backlog antigo). O gate do add
(`add_orders_to_cart`) exige `shipment_status=="ready_to_ship"` exato p/ bucket ML → com snapshot velho,
recusava; o front mostrava a mensagem genérica "(não está Pronto p/ Envio?)". A LISTA é permissiva (mostra o
pedido), por isso parecia que "devia dar".

**Correção (commit `2164e8a`, EM PRODUÇÃO):** quando um pedido ML não está `ready_to_ship` no nosso banco, o
add **re-consulta o ML AO VIVO uma vez** (`_live_refresh_ml_shipment`) e reavalia — fonte de verdade = ML.
Best-effort (falha do ML mantém comportamento antigo), **sem commit próprio** (atomicidade da montagem),
pacing 0.1s, **sem efeito de estoque** (não chama `confirm_dispatch`; FULL revelado pós-refresh é barrado).
Passou a devolver **`skipped_reasons` {id: motivo}** e o front mostra o motivo REAL nos 2 callers
(newCart/addToCart) — "falhar alto". Rede de fundo = job de 15 min (continua).

**Governança:** pré-avaliação (consistency-auditor: SEGUIR + 5 ajustes — todos aplicados) + trio de
fechamento **quality LIBERAR / consistency CONFORME / adr-checker APROVADO** (ADR-0005/0019/0022/0020/0026).
Verificado em produção: deploy no servidor (commit `2164e8a`, build ok, PM2 online, `/docs` 200) + **prova
NÃO-DESTRUTIVA**: forçei `handling` em memória nos 2 pedidos → refresh ao vivo → `ready_to_ship` →
ADD_PASSARIA=True, sem persistir (banco intacto). Os 2 pedidos já estão ready no banco agora → **dono dá F5 e
adiciona**. 32 testes separação ok; suíte 427 ok (2 pré-existentes). Emenda operacional da ADR-0005.

---

## 2026-11-16 ~21:30 — ESCOL — Desfazer import equivocado do Bling na CMIG Vergina (141) — ✅ FEITO EM PRODUÇÃO

**Pedido do dono:** importou produtos do Bling **errado** para a CMIG Vergina como **produtos CMIG**
(target=cmig) — pediu p/ excluir. **Feito com cautela (operação destrutiva em produção):** diagnóstico
read-only ANTES confirmou que os produtos eram exatamente o lote Bling (todos com `bling_product_id`,
criados hoje) e livres de dependência — **0** espelho FULL, **0** venda, **0** anúncio, **0** estoque; a
Vergina **não tinha nenhum produto CMIG antes**. Script server-side replicando a lógica do endpoint
`delete_cmig_product` (respeita espelho FULL, limpa FK de anúncio, cascata p/ variantes/imagens/componentes),
numa transação (fail-loud). **Excluídos 958** (948 + 10) → CMIG 141 com **0** produtos CMIG.

**Pegadinha:** o job de import **ainda estava rodando** (contagem subia 1→8→… em segundos). Como roda como
task asyncio **in-process**, **reiniciei o backend** p/ matá-lo (blip 502 de ~6s, depois 200). Pós-restart a
contagem ficou 0 estável (não cria mais). As **7 categorias** criadas pelo import (galpão 1, vazias) foram
**MANTIDAS por decisão do dono** (opção A) — serão reaproveitadas (dedup por `bling_category_id`) num reimport
correto p/ PG. Scripts temporários do servidor removidos. Follow-up menor: possíveis arquivos de imagem órfãos
se "baixar imagens" estava on (linhas no banco já apagadas; impacto nulo).

---

## 2026-11-16 18:27 — ESCOL — Importar categoria do produto do Bling (criar x NULL) — ✅ EM PRODUÇÃO

**Pedido do dono:** ler o cadastro de produtos do Bling, rever o import — a **categoria não estava sendo
importada** (produtos entravam com `category_id` NULL) — e **perguntar antes de importar** se, quando a
categoria não existe no sistema, é p/ criar ou deixar NULL. **Decisão do dono:** o sistema pergunta UMA vez
antes do import (Criar × Deixar NULL) e a resposta vale p/ todos os produtos do lote.

**Causa-raiz (provada ao vivo):** o detalhe do Bling (`GET /produtos/{id}`) traz só `categoria.id`, **sem o
nome** → o código nunca resolvia a categoria. O nome vem de `GET /categorias/produtos` (`list_categories`).
Spot-check em produção: 2381 produtos PG com `category_id` NULL.

**Implementado + deployado (commit `31acb45`):**
- `product_import.resolve_or_create_category_id`: resolução em 3 passos (bling_category_id no galpão → nome
  case-insensitive no galpão → cria), reusa `categories.bling_category_id` (migration 182, sem migration nova);
  match por nome **escopado ao galpão** (anti cross-galpão, ADR-0026).
- `bling_import_service`: helper puro `_category_name_for`; `_upsert_product` resolve pelo mapa id→nome e
  preenche `category_id` só quando nulo; `_run` carrega o mapa em `task_db()` e **falha alto** (`errors[]`) se
  `list_categories` quebrar; `start_import` valida `category_mode in {create,null}`.
- Front `CmigBlingImport.vue`: seletor "Categoria ausente: Criar categoria × Deixar NULL" (padrão criar).
- 5 testes puros novos (11 bling ok; suíte 427 ok, 2 pré-existentes).

**Trio:** adr-checker APROVADO; consistency removeu write morto em `catalog_products.bling_category_id`
(coluna inexistente — só `categories` tem); quality 0 CRITICAL/HIGH (2 MEDIUM corrigidos). Deploy verificado:
commit no servidor, build front exit 0, PM2 online, `/docs` 200, `category_mode` no código em prod.
**Pendente do dono:** rodar um import numa CMIG conectada (ex.: 141 "Vergina Store") e conferir as categorias
preenchidas. Follow-ups (não bloqueiam): hierarquia de categoria (campo `pai`); paridade do seletor no import
por Excel; UNIQUE em `categories.bling_category_id`/`(warehouse_id,name)` p/ dedup sob concorrência.

---

## 2026-11-16 — ESCOL — Sync de entrega: ciclo + cobre backlog (pedidos entregues sem avisar) + limpeza Felipe — ✅ EM PRODUÇÃO

**Pedido do dono:** ver quais pedidos da conta MIG já foram entregues + avaliar a rotina que detecta
entrega "direta sem avisar". **A rotina JÁ existe:** `_refresh_shipments` ([routers/orders.py]) chamada
pelo job `sync_orders` (15 min) re-consulta o ML e atualiza `shipment_status`→delivered mesmo sem webhook.
**Falha medida:** usava `order_by(id desc) + limit 200`, mas o backlog ativo é ~320 → os ~120 MAIS ANTIGOS
nunca eram re-verificados (famintos). MIG tinha **125 presos em 'shipped'** desde julho; spot-check ao vivo:
4/5 já 'delivered' no ML há meses.

**Ajustes (commits `2033dc4` + `34f62b5`, pré-avaliados pelo consistency-auditor):**
1. Ordenação **stale-first** (`coalesce(shipped_at,created_at) asc nulls_first`) — prioriza os travados.
2. Limite **200→500** (cobre o backlog com folga).
3. **CICLO** (ideia do dono): `_refresh_shipments(cycle=True)` varre TODOS os que precisam refresh em
   lotes de 500 até esgotar (keyset por id — termina sempre; teto 2000 anti-runaway; commit por lote).
   `sync_orders` passa `cycle=True`. Endpoints manuais seguem passada única. `_process_one` extraído.
4. **Catch-up** executado: MIG **delivered 2514→2609 (+95)**, **shipped 125→37 (-88)**. Os 37 restantes:
   35 são de NOVEMBRO (legítimos em trânsito) + 2 antigos (#3678/#3680) que estão **'shipped=stale' no
   próprio ML** (não é gap — nosso sistema bate com o ML).
5. Conta desativada **81** (7 'shipped'): deixados HONESTOS (não ocultos — ocultar distorceria o contábil,
   filtro is_hidden em sales_report; decisão do auditor). Como a conta é inativa, o refresh agendado não
   as toca. Follow-up opcional: fechar/ocultar manualmente se o dono quiser.

Idempotente (sem dupla baixa: refresh só muta o Order; FULL guardado por `full_out`). Deploy verificado
(health 200). **Também nesta sessão:** 3 pedidos antigos da CMIG 81 (Felipe Façanha, desativada) marcados
`delivered` para sumir da tela Separar Pedidos (operação de dado, trava `cmig_id==81`, sem impacto de estoque
— itens sem catalog_product_id).

---

## 2026-11-12 — ESCOL — CPF do comprador Shopee p/ emitir NF-e (buyer_cpf_id) — ✅ EM PRODUÇÃO (CPF); ⏸ bloqueio IBGE pendente

**Pedido do dono:** "rode a skill/agente da Shopee e veja como buscar o CPF do comprador" (pedido Shopee vinha
sem CPF → NF-e própria falhava "sem CPF/CNPJ"). **Descoberta + PROVADA ao vivo na loja real:** a Shopee
devolve o CPF no PRÓPRIO `get_order_detail`, campo **`buyer_cpf_id`** (BR-only), quando pedido em
`response_optional_fields`. 8/9 pedidos reais retornaram CPF de 11 dígitos. O `get_buyer_invoice_info` (que o
código assumia como única fonte) responde `region_invalid` pra nós.

**Implementado + deployado (commit `58c5a3f`):** `buyer_cpf_id` no `_ORDER_DETAIL_FIELDS` + helper
`shopee_service.doc_from_order_detail` (ponto único); upsert do pedido Shopee grava buyer_document/type +
backfill no update; `_ensure_buyer_document_shopee` usa buyer_cpf_id primário + invoice_info fallback (razão
social PJ); `shopee_fiscal.populate_buyer` mesma fonte. Trio: quality 0 CRITICAL/HIGH, adr CONFORME,
consistency AJUSTAR atendido (paridade + testes). 47 testes eShip ok (4 novos). Regra de ouro ADR-0020 ok.
LGPD: nenhum log de CPF. Backfill: 8/9 Shopee prontos ganharam CPF (#15310 sem buyer_cpf_id). **Gate do CPF
passou** no canário Shopee (sumiu o "sem CPF").

**⏸ BLOQUEIO NOVO revelado (pendente decisão do dono):** os Shopee agora falham um passo adiante —
**"Destinatário sem código IBGE do município"**. Causa raiz diagnosticada: `services/address_parser.py`
(`parse_buyer_address`, ponto único) só conhece os campos do ML/manual — **ignora os aliases Shopee**
(`zipcode`, `state` por extenso, `district`, `full_address`) → Person Shopee nasce com CEP/UF VAZIOS → ViaCEP
não roda → sem IBGE → SEFAZ barra. **Proposta (aguarda OK):** (1) estender `parse_buyer_address` p/ os aliases
Shopee + UF por extenso→sigla (reusar `_UF_POR_NOME` do eShip); (2) backfillar CEP/UF das Persons Shopee já
criadas + derivar IBGE; (3) os 8 emitem. Parser é COMPARTILHADO com ML → rodar pré-avaliação antes. #15168
foi p/ `error` (esgotou 5 tentativas no erro de CPF ANTES do backfill) — resetar após o fix do IBGE.

---

## 2026-11-12 — ESCOL — NF-e de kit com componentes + armar pedidos prontos (canário) — ✅ EM PRODUÇÃO

**Parte A — NF-e de venda de KIT sai com os COMPONENTES (ADR-0023 emendada, commits `8dd3359`+`f569052`):**
o 14447 falhava "Item sem NCM"; a raiz é que a nota saía com o KIT. **Parte 1:** emissão puxa
ncm/cest/origem do **PG** quando não há espelho CMIG (destrava 107 simples + kits do Bling). **Parte 2:**
`sefaz_service.explode_kits_for_nota` troca o item de kit por itens TRANSIENTES dos componentes só no XML
(estoque order-driven intocado; rateio proporcional ao preço sugerido; soma == total do kit); InvoiceItem
de kit porta `catalog_product_id` como ponteiro fiscal inerte. Trio: 0 CRITICAL; corrigidos cProd→sku,
peso negativo, componente rastreável em kit (bloqueado), resumo pré-transmissão em paridade. Verificado:
14447 → 2 componentes (502R 118,69 + 5433 44,53 = 163,22); pytest 421 ok. **Pendente do dono:** emitir uma
venda de kit REAL e conferir o DANFE.

**Parte B — armar pedidos prontos sem NF-e (canário):** 13 elegíveis (conta com auto-emit, produção, todos
com NCM). O dono escolheu **canário: 4 ML + 1 Shopee**. Resultado: **3 ML autorizadas** (#15113/#15204/#15323)
✓; #10140 (ML antigo) preso num `pending_authorization` pré-existente **sem CPF** (anomalia, investigar à
parte); #15168 (Shopee) bloqueado **sem CPF/CNPJ**. Checado: **os 9 Shopee elegíveis estão TODOS sem CPF**
→ não armados (só gerariam erro). **Shopee não traz o CPF do comprador** (ML busca via billing_info; Shopee
não) → pedido Shopee não emite NF-e como está. **Decisão pendente do dono:** emitir Shopee a "consumidor
não identificado" (sem CPF) × buscar o CPF × preencher manual.

**Dois bugs achados+corrigidos no caminho (commit `32a22a3`):** (1) **ORA-12899** — endereço cru do
comprador (complemento 133 chars) estourava `people.complement` VARCHAR(100) e derrubava a emissão; agora
clampa cada campo ao tamanho da coluna. (2) `_do_emit` gravava o erro na **mesma sessão envenenada** pelo
flush → o registro falhava e o pedido ficava preso em `emitting` tent=0 pra sempre; agora rollback +
recarrega + grava (falhar alto). Deploy verificado (health 200). **Follow-ups:** #10140; rastro em kit
(bloqueado); kit CMIG.

---

## 2026-11-11 — ESCOL — Emissão automática NF-e: fix do claim + PG correção em massa (Excel) — ✅ EM PRODUÇÃO

**Contexto:** o dono ligou a **emissão automática de NF-e** (ADR-0041) na conta MIG (ML, modo own) e
perguntou como aplicar aos pedidos já prontos sem NF-e. Diagnóstico: o job `auto_fiscal` (5/5min) só
processa pedidos **armados** (`auto_fiscal_status`), e o arm só é disparado por **webhook** — pedidos
já prontos antes de ligar NÃO são armados. Pior: achei um **BUG** que fazia a emissão automática nunca
funcionar.

**Fix 1 — bug do claim (EM PRODUÇÃO, commit `5fde462`):** `arm_if_eligible` filtrava
`nfe_status NOT IN (...)`. No Oracle, **`NULL NOT IN (...)` = UNKNOWN → o pedido SEM NF-e (o que precisa
emitir) era EXCLUÍDO** → o claim nunca armava → job sempre ocioso (`checked=0`). Corrigido com
`or_(nfe_status IS NULL, nfe_status NOT IN (...))`, alinhado ao `_light_eligible`. Quality-guardian
liberou (0 crít/alto). **Teste com 2 pedidos:** agora armam e o job processa.

**2 BLOQUEIOS FISCAIS reais revelados pelo teste (não são bugs — são dados):**
1. **Série contaminada:** pedido 13060 emitiu na **série 1 nº 9** e tomou **539 Duplicidade** — a série 1
   (e a 3) estão ocupadas na SEFAZ pelo outro emissor MIG. **Enquanto a MIG não tiver uma série
   REALMENTE livre, NENHUMA emissão própria passa.** (O fix do AAMM de antes funcionou: recusou vincular
   a nota de outro mês → ficou `rejected`.) `manual_nfe_serie` da MIG hoje = 1.
2. **Produto sem NCM:** pedido 14447 (kit PG) → `error "Item 1 sem NCM"`. Emissão não monta nota sem NCM.

**Fix 2 — tela PG: correção em massa via Excel (EM PRODUÇÃO, commit `5b0ed5d`)** — a pedido do dono,
pra preencher NCM (e demais campos fiscais) rápido. `GET /pg/export` (xlsx com valores atuais + coluna
`id` chave estável, escopado por galpão anti-IDOR, filtro `missing_ncm`) + `POST /pg/import?on_conflict=update`
(casa por id→sku SEMPRE filtrando warehouse; aplica só campos não-vazios, vazio=mantém; não cria). Front:
botões "Exportar p/ Excel" + "Importar correções" + filtro "Só sem NCM" em `SupplierProductListView`.
Reusa `product_import` (+csosn, build_export_xlsx, update_fields, parse require_core). Trio: consistency
(pré) 3 CRÍTICOS incorporados (id+warehouse, require_core, csosn); quality liberado; adr CONFORME.
Round-trip verificado; pytest 63 ok; build front OK; `/pg/export` no OpenAPI; domínio 200.

**SÉRIE 1 RESOLVIDA (11/11):** o dono confirmou série 2=ML, 3=Shopee, 1=ERP antigo (poucas notas).
Testei a série 1 pulando de 5 em 5 (pedido real 14621, com NCM): **11,15,20,25,30 → 539** (o ERP usou
até ~30); **número 35 → AUTORIZOU (cStat 100)**. Série 1 **livre a partir do 35**; `manual_nfe_serie=1`,
contador agora **36**. O pedido 14621 emitiu NF-e REAL (série 1 nº 35) e o **fluxo completo funcionou
ponta-a-ponta**: SEFAZ autorizou → ML invoice_data PREENCHIDO (fiscal_key/série/número) → **etiqueta
liberada**. (Obs.: nossas tentativas antigas 5-10 deixaram invoices rejeitadas que bloqueiam esses nºs
por UNIQUE(serie,number) no nosso banco — por isso testei a partir de 11+.)

**Estado: emissão automática DESTRAVADA** (claim corrigido + série 1 livre + fluxo provado). Falta só,
POR PRODUTO, o **NCM** (produto sem NCM → `error "Item sem NCM"`). **Pendente do dono:** (a) **preencher
NCM** dos produtos (Exportar p/ Excel → preencher → Importar correções); (b) eu **armo os pedidos prontos
sem NF-e que já têm NCM** (emitem na série 1 agora); os sem NCM esperam o preenchimento. Novos pedidos já
são armados pelo webhook. Follow-ups (quality, não-bloqueantes): avisar CEST sem NCM; teto de alíquota;
maxlen dos campos fiscais textuais.

**NF-e de KIT — Parte 1 (EM PRODUÇÃO 11/11, commit `8dd3359`):** o dono apontou que `create_invoice_from_order`
puxava NCM/CEST/origem/tributação **só do CMIGProduct** → produto só-PG (kits/simples do Bling) entrava sem
NCM ("Item sem NCM") mesmo tendo NCM no PG. Fix: `base = cmig_product OR pg_product` (resolve_item_fiscal já
aceita CatalogProduct); **NÃO vincula catalog_product_id** no InvoiceItem (estoque continua order-driven —
baixa vem do PEDIDO; vincular dobraria no replay de venda). Verificado: 14447 agora monta com ncm=95069100.
Destrava os 107 simples + faz o kit emitir (1 linha, NCM do kit). **Diagnóstico do estoque confirmado:** na
venda de kit, quem BAIXA são os **COMPONENTES** (kit=estoque derivado 0; `affected_products_from_order`/
`storage_debit` expandem kit→componentes, order-driven), mas a NF-e (hoje) sai com o KIT — inconsistente.
**Parte 2 (EM PRODUÇÃO 11/11, commit `f569052`): NF-e de venda de kit sai com os COMPONENTES no XML.**
`services/fiscal/sefaz_service.explode_kits_for_nota` troca o item de kit por itens TRANSIENTES dos
componentes só no XML (nunca `db.add` — estoque order-driven intocado; persistir dobraria a baixa); rateio
proporcional ao preço sugerido (resíduo no último → soma == total do kit); NCM/CEST/origem/sku/snapshot por
componente; ligada em emitir+prévia+resumo irretratável (paridade). InvoiceItem de kit porta
`catalog_product_id` como ponteiro fiscal INERTE ao estoque (comprovado: guard de composto retorna derivado;
nenhum caminho de venda conta InvoiceItem de kit). Trio: 0 CRITICAL; corrigidos cProd="None"→sku, peso
negativo→fail-loud, componente rastreável em kit→bloqueado (ADR-0027), build_emission_summary fora de
paridade. Verificado em prod: 14447 → 2 componentes (502R 118,69 + 5433 44,53 = 163,22); pytest 421 ok;
emenda na ADR-0023. **Pendente do dono:** emitir uma venda de kit REAL e conferir o DANFE com os componentes.
Follow-ups: rastro em kit (bloqueado); kit CMIG; ratear frete/desconto da linha do kit.

---

## 2026-11-09 — ESCOL — Fix: kit importado do Bling no PG entrava CHAPADO (sem componentes) — ✅ EM PRODUÇÃO (commit `259dbc0`)

**Pedido do dono:** analisar 2 produtos importados (um item simples `03MLAG8X03PCT10` e um kit
`10und-0,3ml-sol8mmm`); rever TODO o cadastro importado e criar script pra corrigir.

**Diagnóstico (Bling CMIG 141 "Vergina Store", galpão 1):** os kits (Bling `formato=E`, com
`estrutura.componentes`) foram importados pro **PG** mas entraram **chapados** (`is_composite=0`, sem
componentes). Causa-raiz: `bling_import_service._link_kit` fazia `if target != "cmig": return` — só
ligava componente no destino CMIG (ADR-0023), **nunca no PG** (apesar de existir `CatalogProductComponent`).
Escopo real: **1550 kits** no Bling, **1520 no PG, TODOS chapados**. A quantidade do componente vem da
**Estrutura do Bling**, não do SKU (o dono corrigiu: "PCT10" é forma de compra; validado com o exemplo
`30-UND-...-BLISTER-A` = 30× `BLISTER-0,3ML-SR8MM`). **Nota pendente do dono:** o kit `10und-0,3ml-sol8mmm`
está com **1×** na Estrutura do Bling (não 10) — o fix espelha o Bling; se for 10, ajustar no Bling e re-rodar.

**Fix raiz (EM PRODUÇÃO — commit `259dbc0`, só backend, sem migration):** ramo `target=="pg"` em
`_link_kit` — resolve kit+componentes por **`(warehouse_id, bling_product_id)`** (PG é global, bling_id
não é único cross-galpão), cria `CatalogProductComponent(composite_id, component_id, quantity)` espelhando
o Bling, `is_composite=True`+`stock_quantity=0` (derivado ADR-0023). **Falha-alto:** componente faltando
→ NÃO marca composto (kit meio-ligado calcularia `composite_stock` errado) + reporta. Guard `child.id!=kit.id`.
Ramo CMIG intocado. Trio: consistency-auditor (pré) 5 correções incorporadas; quality-guardian **LIBEROU**
(0 crít/alto); adr-checker **CONFORME** (ADR-0023/0026/0004). 7 testes do import OK.

**Backfill (one-off, reusou o `_link_kit` corrigido, idempotente, commit por kit):** rodado em produção
(galpão 1). **Resultado: 1420 kits ligados, 100 pendentes, 0 erros.** Os 100 pendentes referenciavam no
Bling um PRODUTO SIMPLES não importado, enquanto o estoque mora num **produto de VARIAÇÃO separado**
(outro bling_id) — por isso o match por bling_id falhou. **Auto-link por nome (fuzzy) foi DESCARTADO**
(provado inseguro: colapsa cor/tamanho — ex.: 75CM-AZUL casava com produto ROSA). Solução segura (opção B
do dono): planilha de-para o dono preencheu o SKU PG correto de cada kit; apliquei **exatamente** o
mapeamento (`sandbox` one-off, grupo por kit, is_composite só se todos resolverem). **94 de 100 ligados**
(spot-check OK: AZUL→AZUL). Os 6 por typo de SKU o dono confirmou (bikes `LK-8004A`, escadas `MJT-400`)
e foram ligados. **100/100 kits de-para ligados; 0 meio-ligados; is_composite=1 no galpão 1 = 1538,
2012 componentes.** A correção dos kits está COMPLETA.
**Atualizar o Bling — descoberta + decisão do dono (caminho 1):** gerei a planilha "SKU atual → SKU
Novo" dos 100 (varredura das Estruturas Bling; `/tmp/bling_update_plan.csv`, enviada ao dono). **Bloqueio
descoberto:** os produtos que o dono mapeou (SKU_Novo: 5190/5192/5169/320/LK-8004A/MJT-400…) estão **SEM
`bling_product_id`** no PG (pré-existentes; a importação pulou por SKU igual), e o item que o kit
referencia no Bling (ex.: `16713377684`) **não está no PG**. Logo NÃO dá pra repontar a Estrutura do
Bling pro produto mapeado (ele não é item do Bling). Em 69/100 o código já bate (Estrutura Bling já
referencia o código certo — nada a corrigir lá); 30 com SKU diferente; 1 múltiplo. **Decisão do dono
(caminho 1):** ELE cuida do Bling ("depois eu atualizo os SKU dos produtos"); eu NÃO escrevo no ERP.
**Consequência aceita pelo dono:** uma re-importação DESLIGA os 100 vínculos manuais (até ele acertar os
produtos/SKUs no Bling → aí a importação casa por ID). Alternativa oferecida e NÃO escolhida (caminho 2):
setar `bling_product_id` nos 41 produtos PG pré-existentes p/ ligá-los ao item Bling → durável sem tocar
no ERP. **Correção dos kits FINALIZADA (1420 backfill + 100 de-para); Bling fica por conta do dono.**

**Follow-ups (quality-guardian, não-bloqueantes):** abortar o job se `warehouse_id` None (defensivo);
após marcar `is_composite`, disparar `schedule_push`/recompute dos componentes se o kit tiver anúncio
publicado (hoje são produtos recém-importados sem listing — reconcilia no job horário).

---

## 2026-11-08 — CASA — Integração Bling (ERP) por CMIG via OAuth2 — Fase 1 (conexão) — ✅ EM PRODUÇÃO (commits `32477b0` + `1270923`)

**Pedido do dono:** criar uma SKILL sobre a API do Bling + planejar e implementar a **conexão da Conta
CMIG com o Bling**. Depois: tornar o **Client ID/Secret configuráveis na integração da conta**.

**Entregue (EM PRODUÇÃO):**
- **Skill `bling-api`** (`.claude/skills/bling-api/`) + `DOCs/integracao-bling-registro-app.md` (passo a
  passo do dono registrar o app). Itens não validados ao vivo marcados `[confirmar]`.
- **Conexão OAuth2 POR CMIG** (ADR-0040, não `MarketplaceAccount` — molde Google Drive ADR-0038):
  tabela `cmig_bling_accounts` (tokens cifrados Fernet, UNIQUE cmig_id, UPSERT na reconexão),
  `services/bling_service.py` (authorize/exchange/get_valid_token com refresh sob lock por-CMIG;
  state CIFRADO anti-IDOR), `routers/bling.py` (`/api/v1/cmigs/{cmig_id}/bling` autenticado + callback
  público). Permissão `bling_gerenciar` (ac/admin) AND `assert_cmig_access`. Card `CmigBlingConfigCard`
  no CmigDetailView. Migrations 179 (tabela) + 180 (permissão).
- **Credenciais do app configuráveis POR CMIG** (migration 181): `client_id` + `client_secret_enc`
  (cifrado) editáveis no card; `PATCH /credentials`; `.env` (`BLING_CLIENT_ID/SECRET`) = app PADRÃO
  fallback. Secret nunca retorna; vazio = manter.
- Trio de auditoria 2x (feature + delta): 0 CRÍTICO; 2 HIGH da 1ª rodada corrigidos (html.escape no
  callback + refresh do 401 sob lock). `pytest` 401 ok (2 pré-existentes) + 12 testes Bling; build OK.
- **Deploy verificado em produção** (`1270923`): migrations 179/180/181 aplicadas, tabela+colunas no
  Oracle, 5 rotas+callback no OpenAPI, `/docs` 200, domínio 200, `.env` com 3 chaves. App padrão do
  dono (client_id `258cbbf…`) já no `.env`.

**Pendente do dono (só ele faz — OAuth real não é testável no DEV):** em **Administração ▸ Integrações**,
na conta **Bling**, botão **"Integração Bling (ERP)"** → (opcional) ajustar Client ID/Secret → **Conectar**
→ autorizar no Bling → ver "Conectado". (A UI foi MOVIDA do card da CMIG para Integrações a pedido do dono
em 08/11 — commit da emenda a confirmar; backend por-CMIG intocado.) Se não habilitar p/ perfil não-admin,
habilitar `bling_gerenciar` no Perfil de Acesso.
**Fase 2 (importar categorias/produtos/kits → CMIG ou PG) ✅ EM PRODUÇÃO 08/11 (commit `f3f4859`)**
(migrations 182/183 aplicadas, `bling_import_service` + job assíncrono + `CmigBlingImport.vue` no card
Bling; upsert pular/atualizar; imagens baixadas anti-SSRF; estoque NÃO importado — zera só no create;
kit→componentes destino CMIG; guard product_mode; dedup escopado por galpão). Trio: quality-guardian
pegou 3 CRÍTICOS (coluna `catalog_products.bling_product_id` que NÃO existia — pré-auditoria errou — +
estoque zerado no update) + 2 ALTOS (escopo PG, SSRF) — todos corrigidos e re-verificados.
**Estoque (09/11):** toggle "Importar estoque" (opt-in) cria um **inventário baseline** finalizado que
reseta o saldo = qtd Bling (SSOT-correto, `services/inventory_service.import_stock_baseline`; kits fora).
**Fix 429 (09/11):** throttle do `bling_service` estava no limite exato (3/s) → import falhava em tudo;
ajustado p/ ~2,2 req/s + backoff. **Pendente do dono:** exercitar a importação REAL pela tela
(Administração ▸ Integrações → conta Bling → Importar catálogo). **Follow-ups:** variações entram flat (agrupar pai+variantes); seletor por produto/
categoria (backend pronto, UI só "importar tudo"); kit no destino PG.

---

## 2026-11-07 — ESCOL — Fix: recuperação do 539 vinculava nota de OUTRO mês (incidente nº 10) — ✅ EM PRODUÇÃO (commit `34b5afe`)

**Pedido do dono:** a nota 8909 (pedido 14302) foi emitida pelo sistema mas aparece com "Rejeição 539
Duplicidade"; e notas próprias precisam ser reportadas ao ML/Shopee. Investigar + plano.

**Diagnóstico (produção):** a 8909 está "autorizada" na tela, MAS os logs mostram que ela foi
**mal-vinculada à chave de uma nota de AGOSTO**. Sequência: a 8909 transmitiu o nº 10 em novembro
(chave AAMM 2611, cNF 44744381) → SEFAZ rejeitou com **539** porque o nº 10 já fora autorizado em
**agosto** (chave AAMM 2608, cNF 16968356, dhRecbto 10/08 — outra venda) → a recuperação do 539
vinculou a 8909 à chave de agosto. **Causa-raiz (bug):** `_mesma_identidade_fiscal` comparava
`c_uf/cnpj/modelo/serie/n_nf` mas **NÃO o AAMM** → nº 10 de agosto passou como "a mesma nota" do nº 10
de novembro. Consequência: o pedido 14302 **não tem nota própria válida** (a dele foi rejeitada); a
#6638 (nº 9, chave de agosto, emissão de out) provavelmente tem o mesmo defeito. Contador da série 3
dessincronizado (agosto consumiu números que o contador reusou). **Confirmei a Distribuição DFe NÃO
recupera XML próprio (cStat 641 "indisponível para o emitente")** — então `recuperar_xml_por_chave`
não serve p/ nota própria.

**Fix item 1 (EM PRODUÇÃO — commit `34b5afe`, só backend, sem migration):** incluído o **AAMM** na
identidade de `_mesma_identidade_fiscal`. 539 de mês diferente agora é **recusado** (nota→`rejected`,
operador reemite) em vez de vincular à nota errada. Teste de regressão novo (suíte fiscal 8 passed no
servidor). Backend restart health 200. **NÃO enviei a chave de agosto ao ML** (seria reportar a venda
errada) — parei a tempo.

**Remediação feita (dados):** 8909 resetada (`authorized`→`rejected`, chave de agosto removida); pedido
14302 com `nfe_status`/`nfe_key` limpos; **baixa fantasma de estoque revertida** (a falsa autorização
tinha `stock_updated=True`; recomputado → PG 342 = 21, correto).

**Descoberta decisiva (07/11):** a **série 3 do CNPJ da MIG (000275) está consumida na SEFAZ até 51+**
por um emissor FORA do sistema (outro sistema MIG — Bling/ERP?). Testado ao vivo: reemissão deu **539
em TODOS** os números 11–51 (10 tentativas). O fix funcionou perfeito (todos viraram `rejected` limpo,
zero mal-vínculo). A única nota série 3 REAL do sistema é a **nº 1** (jul); 8/9/10 eram mal-vínculos.
A CMIG 161 (série 3 até 415840) é **outro cliente** (Pegoraro/Harmony, CNPJ diferente, notas de entrada)
— sem relação. **Conclusão: série 3 é inviável p/ emissão própria da MIG.**

**Decisão do dono (07/11):** NÃO usar a emissão própria do sistema p/ o 14302 — **vai emitir no
ML/Shopee**. Parei antes de testar série dedicada (100/900). Config fiscal deixada em série 3 / next 52
(emissão própria abandonada por ora).

**Follow-ups:** (a) se algum dia quiser o sistema emitindo NF-e própria da MIG, **definir uma série
dedicada** (a 3 está morta — confirmar uma livre com a contabilidade); (b) #6638 (nº 9) é outro
mal-vínculo (sem pedido) — resetar quando for tratar; (c) estrutural: emissão própria **salvar o XML**
(a recuperação por consulta não salvava → Distribuição DFe dá 641 p/ nota própria) e **reportar ML/Shopee**
como passo visível/re-tentável (hoje a tela Fiscal não reporta ao ML).

---

## 2026-11-06 — CASA — Fix: NF-e quebrava ao emitir (bairro do ML vinha como objeto) — ✅ EM PRODUÇÃO (commit `600ae1f`)

**Pedido do dono:** a venda ML `2000019354389432` dava erro ao emitir a NF-e — identificar e corrigir.

**Diagnóstico (produção):** NÃO era mais o CPF (o fix `5ed146a` resolveu — o documento resolve certo
via billing_info). O fluxo passava do gate do CPF e quebrava no INSERT do cliente com
`DPY-3002: Python value of type "dict" is not supported`: o ML devolve `neighborhood`/`city`/`state`
como objeto `{id,name}` e o **bairro** (`neighborhood`) ia cru para a coluna String `people.neighborhood`.
`city`/`state` já eram desembrulhados na mesma função; o `neighborhood` ficou de fora. Afetava todo
pedido ML novo cujo comprador ainda não existia como `Person`. Bug EXPOSTO pelo `5ed146a` (que destravou
o gate), não causado por ele.

**Fix (EM PRODUÇÃO — commit `600ae1f`, só backend, sem migration):** criado `services/address_parser.py`
como **ponto único** (`parse_buyer_address`/`addr_text`) que desembrulha `{id,name}`, trata dict legado
serializado, normaliza UF (`BR-SP`→`SP`; falha alto em UF inválida) e sempre devolve `str`. A emissão de
NF-e (`invoices._upsert_customer_from_order`) e a **etiqueta** (`label_service._format_address` — tinha o
MESMO defeito, imprimia o objeto no papel) passam a usar o helper. eShip/content_declaration já tratavam;
o XML da NF-e lê das colunas da Person → conserta por consequência.

**Auditoria:** consistency-auditor (achou e mandou incluir a etiqueta no fix) + quality-guardian
(0 crítico/alto, LGPD/segurança OK). Suíte 391 ok (2 pré-existentes) + 7 testes novos. **Verificado em
produção:** HEAD do servidor `600ae1f`, backend online sem ImportError, `/docs` 200, domínio 200, e o
pedido 14302 reproduzido no venv de produção → cliente montado (customer id=4825, UF=PR) em vez do
DPY-3002.

**Pendente do dono:** emitir a NF-e desse pedido (14302 / `2000019354389432`) pela tela — agora deve sair.
Se falhar, aí é na transmissão SEFAZ (não testável sem emitir de verdade) — me mandar a mensagem exata.

---

## 2026-11-06 — ESCOL — Fix: NF-e não emitia "sem CPF/CNPJ" (ML não devolve mais o doc no GET /orders) — ✅ EM PRODUÇÃO (commit `5ed146a`)

**Pedido do dono:** 2 vendas ML (14035 Maria Angela SP→MT; 14304 Dhaniel CNPJ) não emitiam NF-e pelo
sistema — investigar e corrigir.

**Diagnóstico (produção):** o 14035 estava com `buyer_document` NULL → `create_invoice_from_order` ⇒
`_upsert_customer_from_order` retorna None ⇒ 400 "Pedido sem CPF/CNPJ do comprador". MAS o comprador
TEM CPF (96***04) — ele vive no `GET /orders/{id}/billing_info` do ML (o `GET /orders` **não devolve
mais** o documento, privacidade). O eShip já busca isso via `ensure_buyer_document`; **a emissão de
NF-e NÃO buscava** — lia `order.buyer_document` direto. Por isso pedido já enviado ao WMS (doc
preenchido pelo eShip) emitia, e pedido ainda não enviado (ex.: 14035, `downloaded`) falhava. O 14304
já tinha o doc (foi enviado ao eShip → `shipped`) e no meu teste o rascunho+prévia montam OK — era só
reemitir.

**Fix (EM PRODUÇÃO — commit `5ed146a`, só backend, sem migration):** reusa o ponto único
`ensure_buyer_document(db, order)` (platform-aware: ML→billing_info, Shopee→fonte própria, manual→no-op)
no início de `create_invoice_from_order`, antes de montar a nota — best-effort com `logger.warning`.
Descartada a ideia inicial de "consumidor não identificado" (o CPF existe; seria mudança fiscal
desnecessária e arriscada — o consistency-auditor apontou 3 CRÍTICOS contra ela).

**Auditoria (trio):** quality-guardian 0 CRÍTICO/ALTO (1 MÉDIO do log incorporado); adr-checker CONFORME
(regra de ouro ADR-0020 intacta — ramo por plataforma dentro do helper); consistency-auditor sem lacuna
de paridade (todos os caminhos de emissão própria convergem em `create_invoice_from_order`; Faturador ML/
DC-e/upload Shopee não montam destinatário → não precisam). **Verificado em produção:** 14035
`buyer_document` NULL→96***04, rascunho+prévia do XML montam OK; backend restart health 200, startup
sem erro, código deployado confere.

**Pendente do dono:** reemitir os 2 pedidos pela tela (agora deve sair). Se o 14304 ainda falhar, é na
TRANSMISSÃO SEFAZ (não testável sem emitir de verdade) — me mandar a mensagem exata. Follow-up BAIXO:
`webhook_service.py:597` ainda grava `buyer_document` da fonte que o ML aposentou (já compensado pelo fix).

---

## 2026-11-05 — CASA — Conta de marketplace DESATIVADA some de todo local operacional — ✅ EM PRODUÇÃO (commit `8bbb18c`)

**Pedido do dono:** conta desativada (`is_active=False`) não deve mais aparecer em NENHUM ponto
operacional (dropdowns, filtros, listas, estoque). "Sempre manter escondido, em todos os pontos."

**Diagnóstico (varredura back+front):** o front NÃO tem store central de contas — ~13 telas chamam
`GET /accounts` cada uma por si. O vazamento principal era UM só: `list_accounts` filtrava `is_deleted`
mas não `is_active`. Jobs de sync e webhooks JÁ filtravam `is_active`.

**Entregue:**
- **Central** `routers/integrations.py::list_accounts`: param `include_inactive_account` (default False);
  `_visible` esconde `is_active=False` por padrão → corrige os ~13 dropdowns de uma vez.
- **Exibição secundária** (`is_active==True`): `atendimento_access.py` (ramo AC), `listings.py`
  `list_listings` (NÃO o guard de mutação), `stock.py`+`stock_view.load_full_per_account_map(active_only=True)`
  (Controle de Estoque — opção B: esconde FULL da conta desativada da LEITURA; saldo fica no banco).
- **Gestão vê tudo** (reativar/config): `IntegrationsView`, `CmigDetailView`, `FullCnpjsView` mandam
  `include_inactive_account:true`.
- **NÃO tocado** (contábil/histórico): DRE (filtrar subestimaria receita), captura de NF-e histórica,
  recompute FULL, lookups por id, guards de mutação, jobs/webhooks.

**Auditoria (quality+consistency):** 1 ALTO corrigido (2ª leitura de FULL na visão principal ainda
mostrava); DRE mantida íntegra. pytest 385 ok (2 pré-existentes); build front OK.

**Deploy 2026-11-05 (commit `8bbb18c`, sem migration):** FF `d1f78b7..8bbb18c`; build OK (`index-17ffd122.js`);
PM2 restart; `/docs` 200; `include_inactive_account` no OpenAPI; startup sem ImportError; domínio 200.
Regra gravada na memória (todo seletor de contas novo nasce filtrando `is_active`). **Consequência a
lembrar:** pausar anúncio / responder claim aberto de conta recém-desativada exige reativá-la.

---

## 2026-11-05 — CASA — Shopee na Separação/Carrinho Gaiola (ADR-0005/0020 emendadas) — ✅ EM PRODUÇÃO (commit `d1f78b7`)

**Pedido do dono:** "Em Separar Pedidos, preciso ver os pedidos da SHOPEE que precisam ser separados" —
e escolheu o **fluxo completo** (não só ver): separar + despachar + etiqueta + NF-e, dentro da tela.

**Contexto:** a Separação era só-ML de propósito (ADR-0005/0020: "picking é só ML; Shopee tem logística
própria"). Mudança estrutural (nível Full) revertendo essa decisão, por pedido do dono.

**Entregue (regra de ouro ADR-0020 intacta — tudo por ramo/rota/função nova):**
- **Novo `services/shopee_dispatch.py`** (ponto único, user-agnóstico, não importa routers): gate NF-e
  validada → `ship_order` (idempotente) → etiqueta. `shopee_logistics.py` passou a **delegar** (fim das
  cópias do miolo).
- **`separation.py`**: classificador único `_order_bucket` (ml/shopee/manual); Shopee entra na
  elegibilidade; rota `GET /carts/{id}/orders/{oid}/shopee-label` (gerar etiqueta = **DESPACHA** na
  Shopee; 202 se gerando); `cart_emit_nfe` ramo Shopee (emite própria SEFAZ + **anexa automático na
  Shopee** — o dono escolheu "upload automático"; probe anti-duplicata p/ loja Invoice Issuer; claim
  atômico anti-duplo-clique); `_bundle_ensure_nfe`+`bundle.zip` ramo Shopee; `deliver_cart` Shopee (ship
  antes de shipped; **NÃO** chama `confirm_dispatch` p/ Shopee — estoque event-sourced; `failed_ship` não
  derruba o lote; gaiola só `delivered` se sem falha); guards anti-remover/cancelar Shopee já despachado.
- **Front**: `printShopeeLabel` (202/PDF/ZPL), ramos Shopee em etiqueta/NF-e/DANFE, botão NF-e liberado
  **antes** da etiqueta (ordem Shopee invertida), `CartsListView` surfacea `failed_ship` (falha-alto),
  HelpModal atualizado.

**Ordem do operador (Shopee):** bipar → **Emitir NF-e** (emite + anexa na Shopee) → **Etiqueta**
(DESPACHA; se validando, "clique de novo") → **Separar (foto)** → **Entregar**.

**Auditoria (trio):** quality-guardian **1 CRÍTICO** (dupla baixa da reserva no deliver → `reserved_quantity`
negativo) + **1 HIGH** (dupla NF-e própria concorrente) — **ambos corrigidos**; consistency-auditor (lacunas
de front corrigidas: deliver silencioso, DANFE Shopee, help modal); adr-consistency-checker **CONFORME**.
pytest **385 ok** (2 pré-existentes) + 15 testes novos; build front OK.

**Deploy 2026-11-05 (commit `d1f78b7`, sem migration):** fast-forward `d53a478..d1f78b7`; `npm run build`
OK; PM2 restart; `/docs` 200; rota `/shopee-label` no OpenAPI; bundle novo no nginx; domínio 200.
**Pendente do dono:** validar com um pedido Shopee REAL (o DEV não fala com a Shopee) — percorrer
emitir NF-e→etiqueta/ship→entregar→SHIPPED e conferir que `reserved_quantity` NÃO fica negativo.
**Follow-ups:** pular Declaração de Conteúdo postal p/ Shopee no bundle; botão DANFE Shopee dentro da gaiola.

---

## 2026-11-04 22:20 — CASA — Fix: telas travando em "carregando" (deadlock no refresh do token) — ✅ EM PRODUÇÃO (commit `d53a478`)

**Relato do dono:** dashboard, dashboard Marketplace e outras telas ficavam só "carregando", não atualizavam.

**Diagnóstico (NÃO era o servidor travado):** backend saudável e respondendo rápido; o `/auth/refresh`
inclusive respondeu 200 de outro IP. O IP do dono (CASA) tomava **401 em tudo**, inclusive no
`POST /auth/refresh`. Causa imediata: o **refresh token da sessão CASA venceu** (7 dias parado — o dono
vinha trabalhando da ESCOL). Causa do "trava" (em vez de ir pro login): **deadlock no interceptor Axios**.

**Bug (causa-raiz):** o refresh era feito pela instância `api` (que tem o interceptor de 401). Quando o
refresh respondia 401, o PRÓPRIO interceptor interceptava esse 401 e, com `refreshing===true`, enfileirava
o refresh em vez de deixar o erro subir → o `await` nunca lançava → o `catch` (removeItem + redirect
`/login`) nunca rodava → tela carregando pra sempre. Cada F5 do dono reiniciava e re-travava (por isso
vários `auth/refresh 401` no log).

**Fix (EM PRODUÇÃO — commit `d53a478`, só frontend):** o refresh passa a usar **axios PURO** (sem
interceptor), URL completa `/api/v1/auth/refresh`, em `composables/useApi.js` E no gêmeo
`stores/auth.js::doRefresh` (estava exportado sem chamador — armadilha pronta). Rede de segurança: guard
no interceptor que desloga direto se um 401 vier do próprio `/auth/refresh`. Pré-audit (consistency-auditor)
aprovou + exigiu o fix do gêmeo (incorporado). Verificado: `npm run build` OK; deploy em produção
(fast-forward `5cbf46b..d53a478`, bundle novo `index-a4b2e161.js` servido pelo nginx, domínio 200,
backend intacto sem restart). **Follow-up (não bloqueante):** unificar refresh/logout numa fonte única;
o interceptor atualizar o estado reativo do Pinia (hoje só o localStorage).

---

## 2026-11-04 20:25 — ESCOL — Fix: Separar Pedidos não mostrava nenhum pedido (ML) + modal de ajuda

**Pedido do dono:** em Logística > Separar Pedidos não aparecia nenhum pedido; e criar um "?" explicando
a Logística.

**Causa:** o filtro de elegibilidade (`_eligibility_conditions`) exigia `Order.payment_status=='paid'`
para TODOS os pedidos (regra "só PAGOS" que o dono pediu). Mas o pedido do **Mercado Livre** já é pago
**no marketplace** e chega com `payment_status='pending'` no nosso banco (o sync ML não carimba 'paid') —
então o filtro escondia **todos os 48 pedidos ML** (40 coletado + 5 flex + 3 correios).

**Fix (EM PRODUÇÃO — commit `5cbf46b`):** a regra "pago" passa a valer só para venda **manual** (não
separar antes de o cliente pagar); pedido ML **dispensa** `payment_status='paid'`. Também criei
`SeparationHelpModal.vue` (botão "?" no cabeçalho) explicando o fluxo (gaiola → separar → NF-e → etiqueta
→ despacho), quais pedidos aparecem (pago/não-FULL/não-Shopee/não-despachado/fora de gaiola/do galpão) e
o "não aparece nenhum?". **Verificado em produção:** código deployado roda `_eligibility_conditions` →
**48 pedidos elegíveis** (antes: 0); backend restart health 200; build front OK (SeparationView novo).

---

## 2026-11-04 20:04 — ESCOL — Ajustes do Endereçamento (etiquetas + alocação zerada)

Três ajustes sobre a feature de etiquetas (todos EM PRODUÇÃO):
1. **Remover confirmação ao gerar etiqueta** (commit `88e893f`): o dono não quer o `confirm()` — removido do
   lote e do botão individual.
2. **Etiqueta de endereço no tamanho selecionado + lote** (commit `a965bb0`): a etiqueta de endereço
   (ícone tag) passa a usar o tamanho (100×50/100×150); novo botão **"Etiquetas de endereço"** na barra
   gera a etiqueta de TODOS os endereços marcados (qualquer nó) numa página só. A barra tem os 2 lotes.
3. **Alocação zerada sai do endereço** (commit `3a7fa90`): ao mover a caixa, a qtd zerou mas o produto
   continuava no endereço (0). `location_contents` e `product_allocations` passam a filtrar `qty_units>0`
   — o registro fica ATIVO em 0 no banco (reuso ao re-endereçar + FK do ledger `ProductAllocationMovement`;
   convenção Fase 3b não envenena o slot da UNIQUE), só não aparece mais. Verificado: location 99 banco
   `qty=0` mas `location_contents` exibe 0 alocações; 29 testes storage ok; health 200.

---

## 2026-11-04 19:41 — ESCOL — Etiquetas de caixa em LOTE + tamanho (100×50/100×150) + Rótulo

**Pedido do dono:** checkbox em cada endereço; emitir as etiquetas das caixas de todos os marcados numa
página só; imprimir o Rótulo na etiqueta; opção de tamanho 100×50mm ou 100×150mm.

**Feito (EM PRODUÇÃO — commit `46937f2`):**
- **Backend:** ponto único `storage_box_service.recreate_box_labels` ("emitir = recriar": desativa as
  ativas → consumed, cria 1 por caixa dos packs, carimba o RÓTULO pelo pack de origem; invariante Fase
  3c). Single refatorado p/ reusar. Novo `POST /storage/box-labels/print-batch` (require_permission
  endereco_movimentar): valida CADA endereço por escopo, expande SUBTREE, dedup por alocação, teto 500
  **pré-checado antes de recriar**, devolve lista plana {token,units_per_box,rotulo,sku,title,location}.
- **Frontend:** checkbox por nó na árvore (gated endereco_movimentar), barra com seletor de tamanho
  (100×50 / 100×150) + botão "Emitir (N)" (com confirmação — é destrutivo, substitui QR antigos).
  `printLabels` ganhou `opts.size` (@page só quando size; retrocompatível) + renderiza Rótulo+endereço.
  Single de caixa também passa rótulo+tamanho.
- **Auditoria (trio):** adr OK (ADR-0039 Fase 3c.1 documentada); quality 0 CRITICAL, **2 HIGH corrigidos**
  (pré-check de volume; confirmação no lote) + skip defensivo upb<=0.
- **Verificado em produção:** 21 testes storage ok; print-batch exercitado (location 99 → 1 etiqueta com
  rótulo "Barra de Porta Cromada", sku 5267, endereço "A / 1 / 01"); build front OK; site 200.

---

## 2026-11-04 19:11 — ESCOL — Fix: "Endereçar produto" não achava por SKU

**Pedido do dono:** no modal "Endereçar produto", digitar um SKU não encontrava o produto.

**Causa:** `GET /storage/scan/{code}` resolvia produto só por **EAN / código interno**
(`catalog_product_id_by_ean` + `CMIGProduct.ean` + `product_eans`) — não buscava por SKU.

**Fix (EM PRODUÇÃO — commit `f31c51c`):** fallback por **SKU** no scan — PG por `CatalogProduct.sku`
(escopado por galpão) e CMIG por `CMIGProduct.sku_cmig` (escopado pelas CMIGs acessíveis),
**case-insensitive**. Rótulo/placeholder do campo e o modal de ajuda passam a dizer "EAN, SKU ou
código interno". Verificado em produção: SKU exato e minúsculo resolvem o produto. Backend restart
health 200, build front OK, site 200. (ruff organizou imports pré-existentes do storage.py.)

---

## 2026-11-04 15:05 — ESCOL — Modal de ajuda "?" no "Endereçar produto" (campos + como vira estoque)

**Pedido do dono:** um "?" no modal "Endereçar produto" explicando a tela, os campos e como o
endereçamento se comporta como estoque dos produtos.

**Feito (frontend, EM PRODUÇÃO — commit `f6025a5`):** botão **?** no cabeçalho do modal → abre
`StorageAllocHelpModal.vue` (novo). Explica: para que serve; cada campo (Localizar produto/EAN/código
interno, Quantidade, Ordem de picking, Lote-rastreável, Composição de caixas = caixas×un/caixa);
e **o ponto-chave** — o endereçamento é camada de LOCALIZAÇÃO: **não altera o saldo** (que vem das
NF-e/pedidos); Σ endereços + "Sem endereço" = saldo (aba Mapa & Reconciliação); transferência é soma
zero; picking FEFO→ordem→caixa; débito do endereço ao despachar e crédito no retorno; inventário por
endereço corrige ONDE está, não o contábil. Ilustrado com diagrama SVG (saldo = endereços + sem-endereço)
+ exemplo de composição de caixas (3×10+1×5=35). Build OK, bundle novo, site 200.

**Follow-up (15:20, commit `c1d688d`):** o dono perguntou pra que serve o campo **"Rótulo"** — adicionei
a explicação no modal: é o nome opcional do tipo de caixa (ex.: Caixa master/Display/Fardo de 10),
aparece na etiqueta e vira embalagem-padrão reutilizável do produto; não altera a quantidade.

---

## 2026-11-04 14:48 — ESCOL — Campo da geração em massa vira "Qtd. dígitos" (Endereçamento)

**Pedido do dono:** o campo numérico de preenchimento (antes "Zeros à esq.") deve se chamar
**"Qtd. dígitos"** e usar largura total: 1 → 1,2,3…; 2 → 01,02,03…

**Feito (EM PRODUÇÃO — commit `a124b91`):** `storage_service.generate_bulk_codes` usa `zfill(pad)`
(largura total) e o rótulo do formulário + o modal de ajuda passam a dizer **"Qtd. dígitos"**
(exemplo 1/8/2 → 01..08). (Revertida a tentativa anterior de interpretar como "zeros à esquerda".)
Testes ajustados (pytest 2 ok), backend restart health 200, build front OK, site 200.

**Pendente do dono:** a "Coluna" criada antes com 1 dígito pode ser corrigida apagando e gerando de
novo com **Qtd. dígitos = 2**, ou editando a Identificação na mão (1→01).

---

## 2026-11-04 13:49 — ESCOL — Modal de ajuda "?" na Árvore de Endereçamento

**Pedido do dono:** em Estoque > Endereçamento > Árvore de Endereço, um botão "?" que abre um modal
explicando como funciona a árvore e para que serve cada campo, com imagens.

**Feito (frontend, EM PRODUÇÃO — commit `0041dfd`):** botão **?** no cabeçalho do card "Árvore de
endereços" → abre `StorageHelpModal.vue` (novo componente). Conteúdo ilustrado (SVG + mockups, sem
arquivos externos): para que serve; hierarquia maior→menor (diagrama Área→Estante→Coluna→Altura→
Pallet/Caixa); código completo (ex. MICKEY-E01-A-3); tabela explicando cada campo (Tipo de nível,
Identificação, Tipo de área, Armazenável, Sequência de picking); Gerar em massa (exemplo faixa
numérica → Estante 01..08); e 2 exemplos de montagem (sala com estantes / porta-pallet). Build OK,
bundle novo, site 200.

---

## 2026-11-04 13:29 — ESCOL — Desligar mensageria do ASAAS (notificações cobradas) nos clientes

**Pedido do dono:** desligar o serviço de mensageria nos clientes do ASAAS (existentes) e em todos os
clientes que forem cadastrados.

**Contexto:** ao criar cobrança, `asaas_service.upsert_customer` criava o cliente no ASAAS SEM
`notificationDisabled` → o ASAAS mandava notificações (e-mail/SMS, que podem ser cobradas).

**Feito:**
- **Código (EM PRODUÇÃO, commit `7721036`):** `upsert_customer` cria o cliente ASAAS com
  `notificationDisabled: true` e, ao reencontrar um cliente existente com notificação ligada, desliga
  (best-effort, nunca derruba a cobrança). Backend reiniciado, health 200.
- **One-off (produção):** desliguei via API as notificações de TODOS os clientes ASAAS das 2 contas
  (warehouses 1 e 22): banco 1 = 14 desligados; banco 21 = 14 já estavam desligados (mesma conta).
  Verificado: **0 clientes com notificação ligada**.

**Default novos clientes:** nascem com `notificationDisabled: true`. Registrado como instrução
permanente (junto com a IA de atendimento desligada em 13:05).

---

## 2026-11-04 13:05 — ESCOL — Desabilitar mensageria/IA (envio de mensagem cobrado) para todos os clientes

**Pedido do dono:** desabilitar a mensageria/envio de mensagem em todos os clientes (serviço cobrado,
não usa) e cadastrar novos clientes sem envio habilitado.

**Diagnóstico (produção):** o envio automático/cobrado é a **IA de atendimento**. Estado: `ai_configs.is_active=1`
(IA global LIGADA — OpenAI gpt-4o-mini) e `cmig_ai_configs` com **0 registros** (nenhum cliente com
auto-resposta; default já é off). O auto-envio só ocorre se `is_active` **E** `auto_respond` (ambos) —
então não havia auto-envio por cliente, mas a IA global ligada cobra quando usada (sugestão/auto-resposta).

**Feito (produção, data-only — sem código):** `UPDATE ai_configs SET is_active=0` (desliga a IA global:
fim do auto-envio e da sugestão IA = fim da cobrança OpenAI) + `UPDATE cmig_ai_configs SET auto_respond=0`
(belt-and-suspenders; já era 0). Verificado: is_active=0, 0 auto_respond ligados.

**Default novos clientes:** já nascem OFF (`CMIGAIConfig.auto_respond` default `False`, criado sob demanda;
nenhum caminho liga). Registrado como instrução permanente: **nunca religar** `is_active`/`auto_respond`
sem o dono pedir.

**Ainda disponível (grátis, não mexido):** resposta MANUAL do operador na Central de Atendimento e o job
de sync (ver mensagens recebidas, 15 min). Se quiser parar o sync também, é só pedir.

---

## 2026-11-03 20:05 — ESCOL — Fix: botão "Área/Raiz" sumia no Endereçamento (admin sem galpão)

**Pedido do dono:** em Estoque > Endereçamento não conseguia criar a árvore — não tinha o botão de adicionar.

**Causa:** para **admin**, ao abrir a tela o galpão não era auto-selecionado (o backend exige escolher),
então `warehouseId` ficava nulo e a aba Estrutura INTEIRA (com os botões **Área/Raiz** e **Gerar em
massa**) ficava escondida atrás de "Selecione um galpão para começar" (`v-if="isAdmin && !warehouseId"`
vs `v-else-if` da aba). Perfis `admin` e `go` já têm `endereco_configurar` (seed migration 174); só o
perfil `gc` (ac) não tem.

**Fix (frontend, EM PRODUÇÃO — commit `6229c1f`):** admin passa a **auto-selecionar o 1º galpão** no
`onMounted` (`StorageAddressingView.vue`) → árvore + botões aparecem na hora; o seletor do topo continua
trocando. Build OK, site 200.

**Se ainda não aparecer:** (1) logado como conta/gestor (perfil `gc`/ac) → esse perfil não tem
`endereco_configurar`; habilitar em Perfil de Acesso ou usar admin/go. (2) Sessão antiga (login antes de
31/10, quando a permissão foi seedada) → logout+login resolve.

---

## 2026-11-03 — CASA — Endereçamento Fase 3c: Rastreio por caixa física (ADR-0039) — ✅ EM PRODUÇÃO (commit `564adac`)

**O que:** a etiqueta/QR (já uma caixa física) ganha CICLO DE VIDA ('closed'|'open'|'consumed') e vira
unidade MOVÍVEL de endereço. Camada ADITIVA: a caixa carrega N unidades JÁ contadas no `qty_units` do
endereço → **nunca grava saldo escalar** (ADR-0004) nem lotes (ADR-0027). Mover caixa é net-zero.

**Entregue:**
- **Migration 178**: `storage_box_labels` += `status` (invariante `is_active==(status=='closed')`; backfill
  `is_active=0→consumed`), `moved_at`/`moved_by`, CHECK, índice. Sem coluna de saldo, sem `location_id`,
  **sem 6º reason** (reusa `transfer_out`/`transfer_in` da 177).
- `services/storage_box_service.py` (ponto único): `move_box` (caixa FECHADA muda de endereço do mesmo
  galpão com o MESMO token; credita destino como CAIXA/pack — não solto → resolve o follow-up da 3b;
  debita origem tratando caixa defasada fail-loud; origem zerada fica ativa; ledger net-zero; 409 em
  corrida) + `open_box` (closed→open, soltas no MESMO endereço, qty inalterado, sem ledger).
- `storage_service.py`: `box_labels_to_close` virou o ESCRITOR do estado (is_active+status juntos);
  novo `log_allocation_move`. Rotas `POST /storage/box-labels/{id}/move|open`, `GET /storage/boxes` (mapa
  fail-closed), `/scan` enriquecido (localizar por QR). Front: aba **Caixas** (registro + Localizar +
  Mover/Abrir).

**Auditoria (trio):** ADR aprovado; consistency 0 bloqueador; quality 0 CRÍTICO, **1 HIGH corrigido**
(`/boxes` vazava cross-galpão p/ não-global sem galpão → trocado por `_resolve_wh` fail-closed). Riscos
conhecidos (perfil das 3b): lost-update em move concorrente; backfill 'open'→'consumed' cosmético.
Verificado: pytest **369 ok** (2 pré-existentes), build front OK. 10 testes novos.

**Deploy feito em 2026-11-03 (CASA):** fast-forward `e08997a..564adac` (11 arquivos); **migration 178**
aplicada antes do restart (`run_migration.py`, 6 blocos/0 erro, idempotente; `STORAGE_BOX_LABELS` ganhou
`STATUS NOT NULL`/`MOVED_AT`/`MOVED_BY` — tabela vazia, backfill sem alvo); `npm run build` OK; PM2
`sistema-drop-backend` online sem traceback/ImportError; `/docs` e domínio público **200**; rotas
`/api/v1/storage/boxes`, `/api/v1/storage/box-labels/{id}/move` e `/open` no OpenAPI. **Fase 3 do
Endereçamento FECHADA por completo** (1, 2, 2.5, 3a, 3b, 3c). Pendente só exercício funcional real das
rotas de caixa quando o dono criar a 1ª etiqueta (`storage_box_labels` vazia hoje).

---
