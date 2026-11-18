"""Rotas PÚBLICAS do QZ Tray (Fase 2 — impressão silenciosa, ADR-0042). Montadas SEM JWT em main.py.

Só LEITURA da identidade de assinatura (nunca a criam — a geração é admin-gated em
`separation.py`). São públicas de propósito: tanto a tela interna (autenticada) quanto a página
PÚBLICA do link externo da gaiola precisam assinar as requisições do QZ, e o modelo oficial do QZ
Tray é um endpoint de assinatura anônimo — a confiança mora no PC de despacho (o cert instalado +
o QZ escutando só em localhost wss), não no servidor. O certificado é PÚBLICO por natureza; a
assinatura só autoriza impressão numa máquina que já confia no cert.

Defesa do oráculo de assinatura (quality-guardian): chave single-purpose + teto de tamanho +
rate-limit LEVE em memória por IP (contém DoS/flood sem nova dependência; imperfeito com múltiplos
workers, mas suficiente como 1ª barreira). NÃO loga o corpo (LGPD — o toSign pode carregar PII).
"""
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from services import qz_signing_service as qz

router = APIRouter()

# Rate-limit em memória (janela deslizante por IP). Generoso: a bipagem dispara vários prints em
# sequência. Limites altos barram só flood/abuso, não o uso normal.
_RL_WINDOW = 60.0
_RL_SIGN = 300  # assinaturas/min por IP
_RL_CERT = 120  # leituras de cert/min por IP
_hits: dict[str, deque] = defaultdict(deque)


def _rate_ok(key: str, limit: int) -> bool:
    now = time.monotonic()
    dq = _hits[key]
    while dq and dq[0] <= now - _RL_WINDOW:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    if len(_hits) > 10000:  # poda defensiva anti-crescimento ilimitado do dict
        for k in [k for k, v in list(_hits.items()) if not v]:
            _hits.pop(k, None)
    return True


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "?") or "?"


@router.get("/certificate")
async def qz_certificate(request: Request, db: AsyncSession = Depends(get_db)):
    """Certificado público (PEM) p/ `qz.security.setCertificatePromise`. `certificate: null` se a
    impressão silenciosa não estiver ativada → o front cai no modo não-assinado (Fase 1)."""
    if not _rate_ok(f"cert:{_client_ip(request)}", _RL_CERT):
        raise HTTPException(status_code=429, detail="Muitas requisições")
    return {"certificate": await qz.get_certificate(db)}


@router.get("/certificate.crt")
async def qz_certificate_crt(request: Request, db: AsyncSession = Depends(get_db)):
    """Certificado em PEM PURO (p/ colar no QZ Tray → Advanced → Site Manager). 404 se não ativado."""
    if not _rate_ok(f"cert:{_client_ip(request)}", _RL_CERT):
        raise HTTPException(status_code=429, detail="Muitas requisições")
    pem = await qz.get_certificate(db)
    if not pem:
        raise HTTPException(status_code=404, detail="Impressão silenciosa não configurada")
    return Response(
        content=pem,
        media_type="application/x-pem-file",
        headers={"Content-Disposition": 'attachment; filename="qz-sistema-drop.crt"'},
    )


@router.post("/sign")
async def qz_sign(body: dict, request: Request, db: AsyncSession = Depends(get_db)):
    """Assina o `request` (toSign do QZ) → `{signature}` base64. 400 se não configurado / inválido;
    429 se exceder o rate-limit. NUNCA loga o `request`."""
    if not _rate_ok(f"sign:{_client_ip(request)}", _RL_SIGN):
        raise HTTPException(status_code=429, detail="Muitas requisições")
    data = (body or {}).get("request")
    if not isinstance(data, str) or not data:
        raise HTTPException(status_code=400, detail="request ausente")
    try:
        return {"signature": await qz.sign_request(db, data)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
