"""Classificação SEMÂNTICA dos movimentos de estoque (relatório — Fase 1).

Camada SÓ-LEITURA sobre os eventos que já existem (`stock_history.StockEvent` + a trilha FULL de
`stock_movements`). Mapeia cada evento numa TAXONOMIA legível pelo dono, separada por ESCOPO:

  GALPÃO (PG, físico):  COMPRA · DEVOLUCAO_FISICA · RETORNO_FISICO · VENDA_LOCAL · REMESSA_FULL · INVENTARIO · AJUSTE
  FULL  (CMIG, por conta): ENVIADO_FULL · VENDA_FULL · RETORNO_SIMBOLICO · MIGRACAO_FULL · RESERVA_FULL

Modelo do dono (confirmado na investigação do SKU 505): a REMESSA ao FULL é uma SAÍDA do galpão; ao
ir pro FULL o produto vira CMIG. O RETORNO SIMBÓLICO é só fiscal (ciclo FULL) — NÃO volta físico ao
galpão, então fica FORA do subtotal do galpão (senão vira "compra fantasma" e o Σ não reconcilia com
`calculate_pg_product_stock`). Fonte de classificação: `Invoice.purpose` (canônica, igual ao
stock_calculator) + `natureza_operacao` (corte simbólico × físico); CFOP só como desempate/exibição.

NÃO muta saldo nem contabilidade — é reporting puro (ADR-0004/0019).
"""
from __future__ import annotations

# ── Taxonomia ────────────────────────────────────────────────────────────────
# category → (rótulo PT, escopo, sinal). sinal: +1 entra, -1 sai, 0 neutro/informativo.
GALPAO = "galpao"
FULL = "full"

CATEGORIES: dict[str, tuple[str, str, int]] = {
    # Galpão (físico)
    "COMPRA":           ("Compra (entrada)",            GALPAO, +1),
    "DEVOLUCAO_FISICA": ("Devolução física de cliente", GALPAO, +1),
    "RETORNO_FISICO":   ("Retorno físico ao galpão",    GALPAO, +1),
    "VENDA_LOCAL":      ("Venda no galpão",             GALPAO, -1),
    "REMESSA_FULL":     ("Remessa ao FULL (saída)",     GALPAO, -1),
    "INVENTARIO":       ("Inventário",                  GALPAO, 0),
    "AJUSTE":           ("Ajuste manual",               GALPAO, 0),
    # FULL (por conta/CMIG)
    "ENVIADO_FULL":     ("Enviado ao FULL (entrada)",   FULL, +1),
    "VENDA_FULL":       ("Venda no FULL",               FULL, -1),
    "RETORNO_SIMBOLICO": ("Retorno simbólico (fiscal)", FULL, 0),
    "MIGRACAO_FULL":    ("Migração de saldo FULL",      FULL, 0),
    "RESERVA_FULL":     ("Reserva FULL",                FULL, 0),
    "OUTRO":            ("Outro",                       GALPAO, 0),
}

# Movimentos FULL (stock_movements.field_affected in full_stock*) → categoria. Reusa os tipos de
# services/stock_movements._FULL_MOVEMENT_LABELS (fonte única dos movement_type FULL).
_FULL_MOVEMENT_CATEGORY = {
    "full_in": "ENVIADO_FULL",
    "full_out": "VENDA_FULL",
    "full_return_out": "RETORNO_SIMBOLICO",
    "full_migrate": "MIGRACAO_FULL",
    "full_reserve": "RESERVA_FULL",
    "full_unreserve": "RESERVA_FULL",
}


def _is_simbolico(natureza: str | None) -> bool:
    """Retorno SIMBÓLICO × físico — mesmo critério do stock_calculator (`natureza like '%simbolic%'`)."""
    return "simbolic" in (natureza or "").lower()


def _g(ev, key):
    """Acessa um campo de um StockEvent (objeto) OU do seu to_dict() (dict) — o ledger passa dicts."""
    return ev.get(key) if isinstance(ev, dict) else getattr(ev, key, None)


def classify_local_event(ev) -> str:
    """Categoria de um `StockEvent` (objeto ou dict). Fonte: source + Invoice.purpose + natureza; o
    shipping_mode do pedido separa venda local × FULL. Retorna uma chave de CATEGORIES."""
    source = _g(ev, "source")
    if source == "inventory":
        return "INVENTARIO"
    if source == "adjustment":
        return "AJUSTE"
    if source == "order":
        return "VENDA_FULL" if (_g(ev, "order_shipping_mode") == "full") else "VENDA_LOCAL"

    purpose = (_g(ev, "invoice_purpose") or "").lower()
    natureza = _g(ev, "invoice_natureza")
    if source == "nfe_in":
        if purpose == "devolucao":
            return "DEVOLUCAO_FISICA"
        if purpose == "retorno":
            return "RETORNO_SIMBOLICO" if _is_simbolico(natureza) else "RETORNO_FISICO"
        # Entrada que não é retorno/devolução = compra/entrada no galpão (purpose 'compra' ou 'venda'
        # "Compra para revenda" — visto no SKU 505).
        return "COMPRA"
    if source == "nfe_out":
        if purpose == "remessa":
            return "REMESSA_FULL"
        if purpose == "devolucao":
            return "RETORNO_FISICO"  # devolução que SAI (ex.: ao fornecedor) — raríssimo; neutro-ish
        # Venda direta por NF-e de saída autônoma (não vinculada a pedido). Pedido vinculado NÃO gera
        # evento próprio (invoice_linked_to_order o exclui), então aqui é venda local avulsa.
        return "VENDA_LOCAL"
    return "OUTRO"


def classify_full_movement(movement_type: str | None) -> str:
    """Categoria de um movimento FULL (`stock_movements` field_affected full_stock*)."""
    return _FULL_MOVEMENT_CATEGORY.get(movement_type or "", "OUTRO")


def category_meta(category: str) -> dict:
    label, scope, sign = CATEGORIES.get(category, CATEGORIES["OUTRO"])
    return {"category": category, "label": label, "scope": scope, "sign": sign}


# ── Fase 3 — RESUMO consolidado por produto ──────────────────────────────────
def _event_qty(mv: dict, pg: bool) -> int:
    """Quantidade que EFETIVAMENTE afeta ESTE bloco. Para pedido de família PG↔CMIG com split, o que
    debita o PG é `qty_to_pg` (overflow) e o CMIG é `qty_to_cmig` — somar o `qty` bruto superestimaria
    a venda local nos dois blocos. Fallback ao `qty` quando não há split (NF-e/inventário/ajuste)."""
    if mv.get("source") == "order":
        split = int((mv.get("qty_to_pg") if pg else mv.get("qty_to_cmig")) or 0)
        if split:
            return split
    return int(mv.get("qty") or 0)


def _summarize_local(block: dict, pg: bool) -> list[dict]:
    """Soma por categoria os movimentos LOCAIS (razao.movements) de um bloco galpão (PG ou CMIG)."""
    cats: dict[str, dict] = {}
    for mv in (block.get("razao") or {}).get("movements", []) or []:
        cat = classify_local_event(mv)
        c = cats.setdefault(cat, {**category_meta(cat), "qty": 0, "count": 0})
        c["qty"] += _event_qty(mv, pg)
        c["count"] += 1
    # ordem estável: entradas, saídas, informativos
    return sorted(cats.values(), key=lambda c: (-c["sign"], c["category"]))


def _inventories(block: dict) -> list[dict]:
    """Inventários (resets) do bloco — destacados porque ZERAM/ajustam o saldo (causa comum de erro)."""
    return [
        {"date": mv.get("date"), "mode": mv.get("inventory_mode"),
         "counted": mv.get("inventory_counted"), "delta": mv.get("inventory_delta"),
         "inventory_id": mv.get("inventory_id")}
        for mv in (block.get("razao") or {}).get("movements", []) or []
        if mv.get("source") == "inventory"
    ]


async def build_stock_summary(
    db, current_user, product_type: str, product_id: int, *, full_history: bool = False,
) -> dict:
    """RESUMO consolidado por produto (o "bater o olho"): bloco GALPÃO (PG) + blocos FULL por
    CMIG/conta + TOTAL. Reusa `stock_ledger.build_product_ledger` (família PG↔CMIG, FULL por conta
    canônico, âncora de inventário, RBAC) — só CLASSIFICA e SOMA. Saldos vêm dos calculadores
    canônicos (galpão = calculate_pg; FULL = saldo por conta), NUNCA de soma de deltas (ADR-0019).
    RETORNO_SIMBOLICO fica com sinal 0 (ciclo fiscal FULL) — não infla o fluxo físico do galpão."""
    from services.stock_ledger import build_product_ledger

    ledger = await build_product_ledger(
        db, current_user, product_type, product_id, full_history=full_history,
    )
    groups = ledger.get("groups", {})

    galpao = None
    gb = groups.get("galpao_pg")
    if gb:
        razao = gb.get("razao") or {}
        card = gb.get("card") or {}
        galpao = {
            "product_id": gb["product_id"], "sku": gb["sku"], "title": gb["title"],
            "saldo": razao.get("calculated_balance"),
            "reservado": card.get("reserved_quantity"),
            "categorias": _summarize_local(gb, pg=True),
            "inventarios": _inventories(gb),
        }

    # CMIG com estoque PRÓPRIO (não-FULL) — raro, mas incluído p/ não divergir do ledger.
    galpao_cmig = []
    for cb in groups.get("galpao_cmig", []) or []:
        cats = _summarize_local(cb, pg=False)
        if not any(c["qty"] for c in cats) and not _inventories(cb):
            continue  # espelho FULL sem movimento local próprio → omite
        razao = cb.get("razao") or {}
        galpao_cmig.append({
            "cmig_id": cb["cmig_id"], "cmig_name": cb["cmig_name"], "sku": cb["sku"],
            "title": cb["title"], "saldo": razao.get("calculated_balance"),
            "categorias": cats, "inventarios": _inventories(cb),
        })

    full_blocks = []
    for fb in groups.get("full", []) or []:
        saldo = sum(int(c.get("qty") or 0) for c in fb.get("contas", []) or [])
        tcats: dict[str, dict] = {}
        for mv in fb.get("trilha", []) or []:
            cat = classify_full_movement(mv.get("movement_type"))
            c = tcats.setdefault(cat, {**category_meta(cat), "qty": 0, "count": 0})
            c["qty"] += int(mv.get("qty") or 0)
            c["count"] += 1
        full_blocks.append({
            "cmig_id": fb["cmig_id"], "cmig_name": fb["cmig_name"], "sku": fb["sku"],
            "title": fb["title"], "saldo": saldo,
            "contas": fb.get("contas", []),
            "categorias": sorted(tcats.values(), key=lambda c: (-c["sign"], c["category"])),
        })

    galpao_saldo = int(galpao["saldo"] or 0) if galpao and galpao.get("saldo") is not None else 0
    full_total = sum(int(f["saldo"] or 0) for f in full_blocks)
    cmig_total = sum(int(c["saldo"] or 0) for c in galpao_cmig if c.get("saldo") is not None)
    return {
        "selected": ledger.get("selected"),
        "galpao": galpao,
        "galpao_cmig": galpao_cmig,
        "full": full_blocks,
        "total": {
            "galpao": galpao_saldo, "galpao_cmig": cmig_total, "full": full_total,
            "geral": galpao_saldo + cmig_total + full_total,
        },
    }
