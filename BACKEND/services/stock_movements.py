"""Builder unificado do response de movimentação de estoque.

Os endpoints `GET /pg/{id}/stock-movements` e
`GET /cmigs/{cmig_id}/products/{id}/stock-movements` chamam esta função para
construir o response. Lógica de agregação, walk cronológico, snapshots de
período e fórmula de saldo disponível ficam aqui.

PG e CMIG têm semânticas levemente diferentes:
- PG: agrega NFes de CMIGs vinculados + NFes diretas em PG + pedidos diretos + kit
- CMIG: NFes via cmig_product_id direto + pedidos com split CMIG↔PG

Para evitar duplicação no frontend, este builder retorna campos com nomes
unificados (`current_balance`, `reserved`, `period_out_orders`, etc.) e também
mantém os campos legados (`current_balance_pg`, `current_balance_nfe`,
`reserved_in_pending_orders_pg`, etc.) para retrocompatibilidade.
"""

from __future__ import annotations

from datetime import date as _date
from datetime import datetime as _datetime
from datetime import time as _time
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.cmig import CMIGProduct
from models.fiscal import Invoice
from models.order import Order
from models.product import CatalogProduct
from models.stock_movement import StockMovement

_FULL_MOVEMENT_LABELS = {
    "full_in": "Enviado ao FULL",
    "full_out": "Venda FULL",
    "full_reserve": "Reserva FULL",
    "full_unreserve": "Reserva FULL liberada",
    "full_return_out": "Retorno do FULL",
    "full_migrate": "Migração de saldo FULL (PG→CMIG)",
}


def _marketplace_url(platform: str | None, platform_order_id: str | None) -> str | None:
    """Link direto para a venda no marketplace (quando há URL pública estável)."""
    if not platform_order_id:
        return None
    if platform == "mercadolivre":
        return f"https://www.mercadolivre.com.br/vendas/{platform_order_id}/detalhe"
    return None  # Shopee não tem URL pública estável de venda → usa link interno


async def _build_full_movements(
    db: AsyncSession,
    product_type: str,
    product_id: int,
    start_dt,
    end_dt,
) -> list[dict]:
    """Trilha informativa de eventos FULL (fulfillment ML) do produto.

    FULL tem ciclo próprio (reconciliado pelo ML) e NÃO entra no saldo local —
    por isso vem como lista separada, com referência ao pedido/NF-e, número da
    venda, marketplace e link externo.
    """
    # Ordena pela DATA DO EVENTO (NF-e: exit/issue; senão a criação do movimento), não pela hora
    # em que o recompute gravou a linha — senão a remessa mais antiga (ex.: NF 3087) "some" no fim
    # fora de ordem cronológica. `created_at` é o desempate.
    _event_dt = func.coalesce(Invoice.exit_date, Invoice.issue_date, StockMovement.created_at)
    rows = (
        await db.execute(
            select(StockMovement, Order, Invoice)
            .outerjoin(Order, Order.id == StockMovement.order_id)
            .outerjoin(Invoice, Invoice.id == StockMovement.invoice_id)
            .where(
                StockMovement.product_type == product_type,
                StockMovement.product_id == product_id,
                StockMovement.field_affected.in_(("full_stock", "full_stock_reserved")),
            )
            .order_by(_event_dt.desc(), StockMovement.created_at.desc())
        )
    ).all()

    out: list[dict] = []
    for m, order, inv in rows:
        if start_dt is not None and m.created_at and m.created_at < start_dt:
            continue
        if end_dt is not None and m.created_at and m.created_at > end_dt:
            continue
        invoice_number = inv.nfe_number if inv else None
        platform = order.platform if order else None
        platform_order_id = order.platform_order_id if order else None
        out.append({
            "date": m.created_at.isoformat() if m.created_at else None,
            "movement_type": m.movement_type,
            "label": _FULL_MOVEMENT_LABELS.get(m.movement_type, m.movement_type),
            "field_affected": m.field_affected,
            # qty real do movimento (não abs(delta)): full_migrate grava delta=0 mas qty>0.
            "qty": int(m.qty or 0),
            "delta": int(m.delta or 0),
            "order_id": m.order_id,
            "order_platform": platform,
            "order_platform_id": platform_order_id,
            "marketplace_url": _marketplace_url(platform, platform_order_id),
            "invoice_id": m.invoice_id,
            "invoice_number": invoice_number,
        })
    return out
from services.fiscal.stock_calculator import (
    calculate_cmig_product_stock,
    calculate_pg_product_stock,
)
from services.stock_history import (
    replay_stock_events_for_cmig_product,
    replay_stock_events_for_pg_product,
)


async def build_movements_response(
    *,
    product: CatalogProduct | CMIGProduct,
    product_type: Literal["pg", "cmig"],
    db: AsyncSession,
    start_date: _date | None,
    end_date: _date | None,
    full_history: bool = False,
) -> dict:
    is_pg = product_type == "pg"

    current_balance = int(product.stock_quantity or 0)

    end_dt_full = _datetime.combine(end_date, _time.max) if end_date is not None else None
    start_dt_full = _datetime.combine(start_date, _time.min) if start_date is not None else None
    full_movements = await _build_full_movements(
        db, product_type, product.id, start_dt_full, end_dt_full
    )

    # Recalcula do zero para detectar drift cache vs canonical
    if is_pg:
        calculated_balance = await calculate_pg_product_stock(product, db)
        events, linked_cmigs = await replay_stock_events_for_pg_product(product, db)
        nfe_only_initial = 0  # PG não tem esse conceito (usa NFes diretas + overflow)
        linked_cmig_count = len(linked_cmigs)
        has_pg_link = False
        pg_link_id = None
    else:
        calculated_balance = await calculate_cmig_product_stock(product, db)
        events, nfe_only_initial = await replay_stock_events_for_cmig_product(product, db)
        linked_cmig_count = 0
        has_pg_link = product.pg_product_id is not None
        pg_link_id = product.pg_product_id

    # Sem eventos: response vazio padronizado
    if not events:
        common = {
            "product_id": product.id,
            "product_sku": product.sku if is_pg else product.sku_cmig,
            "product_title": product.title,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "initial_balance": 0,
            "final_balance": 0,
            "current_balance": current_balance,
            "calculated_balance": calculated_balance,
            "reserved": 0,
            "moved_in_orders_no_nfe": 0,
            "current_balance_available": current_balance,
            "period_in_nfe": 0,
            "period_out_nfe": 0,
            "period_out_orders": 0,
            "period_net_nfe": 0,
            "period_initial_available": 0,
            "period_final_available": 0,
            "movements": [],
            "full_movements": full_movements,
        }
        if is_pg:
            common.update({
                "current_balance_pg": current_balance,
                "reserved_in_pending_orders_pg": 0,
                "moved_in_orders_no_nfe_pg": 0,
                "linked_cmig_count": linked_cmig_count,
            })
        else:
            common.update({
                "current_balance_nfe": current_balance,
                "reserved_in_pending_orders": 0,
                "has_pg_link": has_pg_link,
                "pg_product_id": pg_link_id,
            })
        return common

    end_dt = _datetime.combine(end_date, _time.max) if end_date is not None else None
    start_dt = _datetime.combine(start_date, _time.min) if start_date is not None else None

    def in_period(d) -> bool:
        if start_dt is not None and d < start_dt:
            return False
        if end_dt is not None and d > end_dt:
            return False
        return True

    # Saldo NFe-only no início e fim do período (para CMIG é o saldo canônico de NFes;
    # para PG é a soma agregada — ambos usam mesma fórmula)
    initial_balance = nfe_only_initial
    final_balance = nfe_only_initial
    for e in events:
        if start_dt is not None and e.date < start_dt:
            if e.source == "nfe_in":
                initial_balance += e.qty
            elif e.source == "nfe_out":
                initial_balance -= e.qty
        if end_dt is None or e.date <= end_dt:
            if e.source == "nfe_in":
                final_balance += e.qty
            elif e.source == "nfe_out":
                final_balance -= e.qty

    # Agregados de período + estado atual
    nfe_in_period = 0
    nfe_out_period = 0
    period_out_orders_reserved = 0
    period_out_orders_definitive = 0
    reserved = 0
    moved_in_orders_no_nfe = 0

    def order_qty_for(e):
        """qty de pedido relevante para esta visão (CMIG usa qty_to_cmig, PG usa qty_to_pg)."""
        return e.qty_to_pg if is_pg else e.qty_to_cmig

    for e in events:
        oq = order_qty_for(e) if e.source == "order" else 0
        if e.source == "order" and oq > 0:
            if e.is_reserved:
                reserved += oq
            elif e.is_definitive and not e.order_invoice_finalized:
                moved_in_orders_no_nfe += oq
        if not in_period(e.date):
            continue
        if e.source == "nfe_in":
            nfe_in_period += e.qty
        elif e.source == "nfe_out":
            nfe_out_period += e.qty
        elif e.source == "order" and oq > 0:
            if e.is_reserved:
                period_out_orders_reserved += oq
            elif e.is_definitive:
                period_out_orders_definitive += oq

    # Âncora de inventário (paridade com calculate_pg/cmig_product_stock): o baseline finalizado
    # MAIS RECENTE vira um PISO — eventos anteriores ou na MESMA data são descartados e o saldo
    # começa na contagem; ajustes somam o delta congelado. Pré-computado (não "resetar ao
    # encontrar") para reproduzir o descarte estritamente-anterior do calculate_*.
    _baseline_invs = [
        e for e in events if e.source == "inventory" and e.inventory_mode == "baseline"
    ]
    _floor_ev = max(_baseline_invs, key=lambda e: e.date) if _baseline_invs else None
    _floor_date = _floor_ev.date if _floor_ev else None
    # MODO HISTÓRICO COMPLETO: anula o PISO do baseline — mostra TODA a história (compra inicial,
    # remessas e vendas antigas que o baseline esconderia). O saldo começa do zero e o baseline vira
    # uma linha de RESET quando alcançado (o walk aplica `inventory_mode=='baseline'` abaixo), então o
    # saldo FINAL continua batendo com o canônico; só a LEITURA passa a mostrar tudo.
    if full_history:
        _floor_ev = None
        _floor_date = None

    # NF de SAÍDA vinculada ao pedido — exibida NA LINHA do pedido (a NFe-out vinculada a pedido
    # não vira evento próprio: invoice_linked_to_order a exclui do replay → sem duplicação).
    _ord_ids = {e.order_id for e in events if e.source == "order" and e.order_id}
    _ord_nfe: dict[int, tuple] = {}
    if _ord_ids:
        for oid, num, ser in (
            await db.execute(
                select(Invoice.order_id, Invoice.nfe_number, Invoice.serie).where(
                    Invoice.order_id.in_(_ord_ids), Invoice.direction == "out"
                )
            )
        ).all():
            if oid and num and oid not in _ord_nfe:
                _ord_nfe[oid] = (num, ser)

    # Walk cronológico para running_available + snapshots de período (M8).
    # Kit (composto): o saldo é derivado dos componentes / materializado por retorno — o razão de
    # NF-e do próprio kit não é significativo (a remessa é PG-source e casava como nfe_out torto).
    # Os movimentos reais do kit (montagem/envio ao FULL/desmontagem) vão no bloco OPERACIONAL.
    _is_composite = bool(getattr(product, "is_composite", False))
    visible_events: list[dict] = []
    running_nfe = int(_floor_ev.inventory_counted or 0) if _floor_ev else nfe_only_initial
    running_pending = 0
    period_initial_available = None
    period_final_available = None
    last_adjustment_value = None

    for e in events:
        # Descarta o que é anterior/na data do piso do baseline (a contagem já reflete). O próprio
        # baseline-piso é processado (define o saldo inicial e vira linha na razão).
        if _floor_date is not None and e.date <= _floor_date and e is not _floor_ev:
            continue
        # Snapshot inicial antes de aplicar o primeiro evento do período
        if in_period(e.date) and period_initial_available is None:
            period_initial_available = (
                last_adjustment_value
                if last_adjustment_value is not None
                else running_nfe - running_pending
            )
        # Aplica evento
        if e.source == "nfe_in":
            running_nfe += e.qty
        elif e.source == "nfe_out":
            running_nfe -= e.qty
        elif e.source == "order":
            oq = order_qty_for(e)
            if oq > 0 and not e.order_invoice_finalized:
                running_pending += oq
        elif e.source == "inventory":
            # baseline → reseta o físico corrido para a contagem; adjustment → soma o delta
            # congelado (counted − system). Espelha calculate_pg/cmig_product_stock.
            #
            # LIMITAÇÃO CONHECIDA (baseline): ao resetar zeramos running_pending e o piso
            # descarta eventos anteriores — incluindo RESERVAS ainda ativas criadas antes do
            # baseline. As unidades reservadas estão fisicamente na contagem, então o
            # running_available da coluna corrida pode SUPERESTIMAR o disponível pela qty
            # reservada pré-baseline. O card canônico (stock_view: stock_quantity − reserved_quantity)
            # e o banner de reconciliação seguem CORRETOS. Hoje inócuo: não há inventário baseline
            # em produção (só 'adjustment', que não zera pending). Endurecer o pending ao piso
            # (somar reservas ativas que atravessam o baseline) quando baseline entrar em uso.
            if e.inventory_mode == "baseline":
                running_nfe = int(e.inventory_counted or 0)
                running_pending = 0
            else:
                running_nfe += int(e.inventory_delta or 0)
        elif e.source == "adjustment":
            last_adjustment_value = e.adjustment_new
        # Filtra visibilidade
        if not in_period(e.date):
            continue
        if e.source == "order" and order_qty_for(e) <= 0:
            continue
        d = e.to_dict()
        if e.source == "order" and e.order_id in _ord_nfe:
            d["order_invoice_number"], d["order_invoice_serie"] = _ord_nfe[e.order_id]
        if e.source == "adjustment":
            d["running_balance"] = e.adjustment_new
            d["running_available"] = e.adjustment_new
        else:
            d["running_balance"] = running_nfe
            d["running_available"] = running_nfe - running_pending
        if not _is_composite:
            visible_events.append(d)
        period_final_available = d["running_available"]

    if period_initial_available is None:
        period_initial_available = 0
    if period_final_available is None:
        period_final_available = period_initial_available

    # Disponível = cache − reservado (sem dupla contagem com moved_in_orders_no_nfe)
    current_balance_available = current_balance - reserved

    visible_events.reverse()  # UI mostra mais recente primeiro

    # Response unificado + aliases legados para retrocompatibilidade
    result = {
        "product_id": product.id,
        "product_sku": product.sku if is_pg else product.sku_cmig,
        "product_title": product.title,
        "start_date": start_date.isoformat() if start_date else None,
        "end_date": end_date.isoformat() if end_date else None,
        "initial_balance": initial_balance,
        "final_balance": final_balance,
        # Campos unificados (preferir nos novos consumidores)
        "current_balance": current_balance,
        "calculated_balance": calculated_balance,
        "reserved": reserved,
        "moved_in_orders_no_nfe": moved_in_orders_no_nfe,
        "current_balance_available": current_balance_available,
        # Agregados de período
        "period_in_nfe": nfe_in_period,
        "period_out_nfe": nfe_out_period,
        "period_out_orders_reserved": period_out_orders_reserved,
        "period_out_orders_definitive": period_out_orders_definitive,
        "period_out_orders": period_out_orders_reserved + period_out_orders_definitive,
        "period_net_nfe": nfe_in_period - nfe_out_period,
        "period_initial_available": period_initial_available,
        "period_final_available": period_final_available,
        "movements": visible_events,
        "full_movements": full_movements,
    }

    # Aliases legados (consumidos pelo StockMovementsModal.vue e outros)
    if is_pg:
        result.update({
            "current_balance_pg": current_balance,
            "reserved_in_pending_orders_pg": reserved,
            "moved_in_orders_no_nfe_pg": moved_in_orders_no_nfe,
            "linked_cmig_count": linked_cmig_count,
        })
    else:
        result.update({
            "current_balance_nfe": current_balance,
            "reserved_in_pending_orders": reserved,
            "has_pg_link": has_pg_link,
            "pg_product_id": pg_link_id,
        })

    return result
