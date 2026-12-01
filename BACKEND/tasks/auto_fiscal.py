"""Background task: emissão AUTOMÁTICA de NF-e dos pedidos armados (ADR-0041).

Varre os pedidos na "lane" automática (`auto_fiscal_status` in emitting|emitted) e avança cada um
(emitir → finalizar) via `services.auto_fiscal_dispatch.process_order`. O ato fiscal e as travas
vivem no serviço (reusa o roteador único como ator de sistema); aqui é só o loop resiliente.

Cadência própria (a cada 5 min) — mais ágil que o `sync_orders`/`sync_pending_nfe` (15 min) porque
a emissão é o gargalo que o dono quer imediato. A convergência de `nfe_status` com o `sync_pending_nfe`
é benigna (ambos escrevem a MESMA verdade do ML); a dupla-EMISSÃO é barrada pelo claim atômico
(`arm_if_eligible`) + guard de unicidade antes do ato fiscal.
"""

import logging

from sqlalchemy import select

from database import task_db
from models.order import Order
from tasks._job_wrapper import tracked_job

logger = logging.getLogger(__name__)


async def run_auto_fiscal():
    async with tracked_job("auto_fiscal") as result:
        from services.auto_fiscal_dispatch import process_order

        stats = {"checked": 0, "advanced": 0, "errors": 0}

        async with task_db() as db:
            # SEM janela de data: `emitting`/`emitted` são a LANE ATIVA (não histórico) — um pedido só
            # sai dela ao TERMINALIZAR (`done`/`error`/NF-e autorizada). Uma janela por `created_at`
            # ABANDONAVA pedidos presos na lane (ex.: armados antes de ligar `nfe_auto_emit`, ou claim
            # órfão por restart): depois de N dias o job parava de olhá-los e ficavam sem NF-e pra
            # sempre. A lane se auto-limita (é pequena e transitória); o teto de tentativas
            # (`_MAX_ATTEMPTS` em `_do_emit`) garante a terminalização, então varrer tudo é barato e seguro.
            # FIFO + teto por tick: sem a janela de data, este é o único limite de cardinalidade.
            # Processa os mais ANTIGOS primeiro (resgata os presos) e, se um incidente empilhar a lane,
            # trata em lotes ao longo de vários ticks em vez de uma rajada contra a SEFAZ/Faturador.
            orders = list(
                (
                    await db.execute(
                        select(Order).where(
                            Order.auto_fiscal_status.in_(("emitting", "emitted")),
                            Order.status != "cancelled",
                        )
                        .order_by(Order.created_at.asc())
                        .limit(200)
                    )
                )
                .scalars()
                .all()
            )
            stats["checked"] = len(orders)

            for order in orders:
                before = order.auto_fiscal_status
                try:
                    await process_order(db, order)
                    if order.auto_fiscal_status != before:
                        stats["advanced"] += 1
                except Exception as e:  # noqa: BLE001 — um pedido não derruba o job
                    stats["errors"] += 1
                    logger.warning("[auto_fiscal] order=%s error: %s", order.id, e)
                    # Falhar alto, nunca em silêncio: superfície o erro no pedido (best-effort, sem PII).
                    try:
                        from services.auto_fiscal_dispatch import sanitize_fiscal_msg

                        order.auto_fiscal_error = sanitize_fiscal_msg(e)
                        await db.commit()
                    except Exception:  # noqa: BLE001 — sessão já ruim: não mascara o erro original
                        await db.rollback()

        result.set(stats)
        return stats
