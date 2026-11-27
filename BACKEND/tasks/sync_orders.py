"""
Background task: Poll Mercado Livre and Shopee for new orders.
Runs every 15 minutes via APScheduler.
"""

import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select

from database import task_db
from models.integration import MarketplaceAccount
from models.order import Order
from services import ml_service, shopee_service, webhook_service
from tasks._job_wrapper import tracked_job


async def sync_all_orders():
    async with tracked_job("sync_orders") as result:
        stats = {
            "ml_accounts_processed": 0,
            "shopee_accounts_processed": 0,
            "orders_imported_ml": 0,
            "orders_imported_shopee": 0,
            "errors": 0,
        }

        async with task_db() as db:
            result_q = await db.execute(
                select(MarketplaceAccount).where(
                    MarketplaceAccount.platform == "mercadolivre",
                    MarketplaceAccount.is_active == True,
                )
            )
            ml_accounts = list(result_q.scalars().all())
            date_from = (datetime.now(UTC) - timedelta(minutes=60)).isoformat()
            for integration in ml_accounts:
                try:
                    imported = await sync_ml_integration(db, integration, date_from)
                    stats["orders_imported_ml"] += imported or 0
                    stats["ml_accounts_processed"] += 1
                except Exception as e:
                    stats["errors"] += 1
                    print(f"[SYNC] ML account {integration.id} error: {e}")

            result_q = await db.execute(
                select(MarketplaceAccount).where(
                    MarketplaceAccount.platform == "shopee",
                    MarketplaceAccount.is_active == True,
                )
            )
            now_ts = int(time.time())
            for integration in result_q.scalars().all():
                try:
                    imported = await sync_shopee_integration(db, integration, now_ts - 3600, now_ts)
                    stats["orders_imported_shopee"] += imported or 0
                    stats["shopee_accounts_processed"] += 1
                except Exception as e:
                    stats["errors"] += 1
                    print(f"[SYNC] Shopee account {integration.id} error: {e}")

            # Refresh shipment status/dates (cross-account). Item 4: o REFRESH (reconciliação
            # read-mostly) inclui contas RECÉM-DESATIVADAS (is_deleted=False, com token) — não só as
            # is_active — para drenar pedidos despachados por ERP externo cuja conta o dono já desligou.
            # (A IMPORTAÇÃO de novos pedidos acima segue só is_active.) Token morto degrada em silêncio.
            refresh_ml_accounts = list(
                (
                    await db.execute(
                        select(MarketplaceAccount).where(
                            MarketplaceAccount.platform == "mercadolivre",
                            MarketplaceAccount.is_deleted == False,  # noqa: E712
                            MarketplaceAccount.access_token != None,  # noqa: E711
                        )
                    )
                ).scalars().all()
            )
            if refresh_ml_accounts:
                try:
                    from routers.orders import _refresh_shipments

                    # cycle=True: VARRE TODOS os pedidos que precisam refresh em lotes de 500 até
                    # esgotar. Teto max_total=2000 (anti-runaway). Keyset por id → termina sempre.
                    # Com o fix de starvation (needs_refresh não guarda mais terminais antigos), o
                    # conjunto cabe no teto e os ATIVOS são sempre alcançados.
                    await _refresh_shipments(
                        db, refresh_ml_accounts, dropshipper_id=None, limit=500, cycle=True
                    )
                except Exception as e:
                    stats["errors"] += 1
                    print(f"[SYNC] Error refreshing shipments: {e}")

            # Item 3: RECONCILIAÇÃO Shopee de pedidos presos (status local velho). A 2ª passada do
            # import só vê `update_time` da última ~1h; pedido finalizado há mais tempo (ex.: despacho
            # por ERP externo) nunca era reconciliado → ficava em 'Separar Pedidos'. Varre os Shopee
            # ATIVOS no nosso banco e, SÓ quando a Shopee já deu como terminal, transiciona (reusa o
            # ponto único _update_shopee_order_stock; NÃO re-arma NF-e — arm só em handling/ready).
            try:
                shopee_refresh_accounts = list(
                    (
                        await db.execute(
                            select(MarketplaceAccount).where(
                                MarketplaceAccount.platform == "shopee",
                                MarketplaceAccount.is_deleted == False,  # noqa: E712
                                MarketplaceAccount.access_token != None,  # noqa: E711
                            )
                        )
                    ).scalars().all()
                )
                reconciled = 0
                for integration in shopee_refresh_accounts:
                    # created_at < agora-2h: pedido JOVEM já é coberto pela 2ª passada normal (janela
                    # de ~1h por update_time) — aqui só drenamos os que ESCAPARAM dela (despacho por
                    # ERP externo mais antigo), evitando re-consultar ativos recentes a cada ciclo.
                    stuck = list(
                        (
                            await db.execute(
                                select(Order).where(
                                    Order.platform == "shopee",
                                    Order.account_id == integration.id,
                                    Order.is_hidden == False,  # noqa: E712
                                    Order.picking_cart_id == None,  # noqa: E711
                                    Order.created_at < datetime.now(UTC) - timedelta(hours=2),
                                    Order.status.notin_(["separated", "shipped", "cancelled"]),
                                    or_(
                                        Order.shipment_status == None,  # noqa: E711
                                        Order.shipment_status.notin_(
                                            ["shipped", "delivered", "not_delivered", "cancelled"]
                                        ),
                                    ),
                                ).limit(500)
                            )
                        ).scalars().all()
                    )
                    if stuck:
                        reconciled += await webhook_service.reconcile_stuck_shopee_orders(
                            db, integration, stuck
                        )
                stats["shopee_reconciled"] = reconciled
            except Exception as e:
                stats["errors"] += 1
                print(f"[SYNC] Error reconciling Shopee shipments: {e}")

            # Baixa do FULL para pedidos shipped/delivered que não baixaram (rede de
            # segurança: shipment_status pode ter virado delivered fora do webhook).
            try:
                from services.full_stock_service import reconcile_full_dispatched

                rec = await reconcile_full_dispatched(db)
                stats["full_dispatched_applied"] = rec.get("applied", 0)
            except Exception as e:
                stats["errors"] += 1
                print(f"[SYNC] Error reconciling FULL dispatched: {e}")

        result.set(stats)


async def _validate_ml_identity(integration: MarketplaceAccount) -> bool:
    """
    Verify the stored access token belongs to the expected ML account.
    Returns False and logs if there is a mismatch — orders must NOT be imported in that case.
    """
    try:
        user_info = await ml_service.get_user_info(integration.access_token)
        api_id = str(user_info.get("id", ""))
        api_email = (user_info.get("email") or "").lower().strip()

        if integration.platform_user_id and api_id != str(integration.platform_user_id):
            print(
                f"[SYNC] IDENTITY MISMATCH for account {integration.id}: "
                f"stored user_id={integration.platform_user_id}, API returned id={api_id}. "
                f"Skipping sync to prevent cross-account data pollution."
            )
            return False

        if integration.email and api_email and api_email != integration.email.lower().strip():
            print(
                f"[SYNC] EMAIL MISMATCH for account {integration.id}: "
                f"stored email={integration.email}, API returned email={api_email}. "
                f"Skipping sync to prevent cross-account data pollution."
            )
            return False

        return True
    except Exception as e:
        print(f"[SYNC] Could not validate identity for account {integration.id}: {e}")
        return False


async def sync_ml_integration(
    db,
    integration: MarketplaceAccount,
    date_from: str,
    date_to: str | None = None,
) -> int:
    """Sync ML orders for one account in [date_from, date_to]. Returns count of new orders imported."""
    imported = 0
    try:
        if not await _validate_ml_identity(integration):
            return 0

        orders = await ml_service.get_recent_orders(
            integration.access_token,
            integration.platform_user_id,
            date_from,
            date_to,
        )
        print(
            f"[SYNC] ML account {integration.id}: {len(orders)} orders found "
            f"from {date_from}" + (f" to {date_to}" if date_to else "")
        )

        for order_data in orders:
            order_id = str(order_data.get("id", ""))
            if not order_id:
                continue

            ml_status = order_data.get("status", "")
            # event_id CONSCIENTE DE STATUS: sem isto, um pedido processado cedo (ex.: antes de
            # `paid`) nunca re-processava → sale_fee/taxa e shipment_status ficavam presos no estado
            # antigo. Com o status na chave, cada transição re-processa UMA vez (o get_order fresco
            # abaixo traz sale_fee e _apply_fees_to_order grava platform_fee). process_ml_order é
            # idempotente (upsert por order_id). Chave antiga (sem status) tratada como "novo".
            event_id = f"poll:{integration.platform_user_id}:{order_id}:{ml_status}"
            already_processed = await webhook_service.is_already_processed(
                db, "mercadolivre", event_id
            )
            if already_processed:
                continue

            try:
                full_order = await ml_service.get_order(integration.access_token, order_id)
                if not already_processed:
                    event = await webhook_service.record_webhook(
                        db, "mercadolivre", event_id, "order_poll", order_data
                    )
                    if event:
                        event.processed = True
                        event.processed_at = datetime.now(UTC)
                await webhook_service.process_ml_order(db, full_order, integration)
                await db.commit()
                if not already_processed:
                    imported += 1
            except Exception as e:
                await db.rollback()
                print(
                    f"[SYNC] Error processing ML order {order_id} (account {integration.id}): {e}"
                )

        integration.last_sync_at = datetime.now(UTC)
        await db.commit()
    except Exception as e:
        print(f"[SYNC] Error syncing ML integration {integration.id}: {e}")
    return imported


async def sync_shopee_integration(
    db,
    integration: MarketplaceAccount,
    time_from: int,
    time_to: int,
) -> int:
    """Sync Shopee orders for one account in Unix timestamp range. Returns count of new orders imported."""
    imported = 0
    try:
        from services.shopee_auth import get_valid_shopee_token
        token = await get_valid_shopee_token(integration, db)
        orders = await shopee_service.get_order_list(
            token,
            integration.shop_id,
            time_from,
            time_to,
        )
        for order_sn in orders:
            event_id = f"poll:{integration.shop_id}:{order_sn.get('order_sn', '')}"
            if await webhook_service.is_already_processed(db, "shopee", event_id):
                continue

            try:
                event = await webhook_service.record_webhook(
                    db, "shopee", event_id, "order_poll", order_sn
                )
                if event:
                    await webhook_service.process_shopee_order(db, order_sn, integration)
                    event.processed = True
                    event.processed_at = datetime.now(UTC)
                    await db.commit()
                    imported += 1
            except Exception as e:
                await db.rollback()
                print(
                    f"[SYNC] Error processing Shopee order {order_sn.get('order_sn')} "
                    f"(account {integration.id}): {e}"
                )

        # 2ª passada — PROGRESSÃO de status (embarque/cancelamento) por update_time. A 1ª passada só
        # vê READY_TO_SHIP novos (create_time); sem esta, a transição p/ SHIPPED (baixa física) e o
        # cancelamento (libera reserva) nunca chegam ao nosso lado. event_id inclui o status → cada
        # transição re-processa UMA vez (process_shopee_order acha o pedido e dirige o estoque).
        for st in ("PROCESSED", "SHIPPED", "COMPLETED", "CANCELLED"):
            try:
                moved = await shopee_service.get_order_list(
                    token, integration.shop_id, time_from, time_to,
                    order_status=st, time_range_field="update_time",
                )
            except Exception as e:
                print(f"[SYNC] Shopee progress poll {st} (account {integration.id}) erro: {e}")
                continue
            for order_sn in moved:
                sn = order_sn.get("order_sn", "")
                event_id = f"poll:{integration.shop_id}:{sn}:{st}"
                if await webhook_service.is_already_processed(db, "shopee", event_id):
                    continue
                try:
                    event = await webhook_service.record_webhook(
                        db, "shopee", event_id, "order_update", order_sn
                    )
                    if event:
                        await webhook_service.process_shopee_order(db, order_sn, integration)
                        event.processed = True
                        event.processed_at = datetime.now(UTC)
                        await db.commit()
                except Exception as e:
                    await db.rollback()
                    print(f"[SYNC] Error updating Shopee order {sn} ({st}, account {integration.id}): {e}")

        integration.last_sync_at = datetime.now(UTC)
        await db.commit()
    except Exception as e:
        print(f"[SYNC] Error syncing Shopee integration {integration.id}: {e}")
    return imported
