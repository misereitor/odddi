"""Painel de uso do sistema (/admin) — restrito ao usuario mestre.

O "mestre" e definido por MASTER_EMAIL (ou ADMIN_EMAILS), lista separada
por virgula; sem nenhuma variavel configurada, o primeiro usuario (id 1)
e o mestre. O painel agrega a tabela api_usage (ja existente): chamadas,
duracao e falhas por tipo (llm/tts/stt), modelo e dia.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from app import auth, db

router = APIRouter(prefix="/api/admin", tags=["admin"])


def master_emails() -> set[str]:
    """E-mails configurados como mestre (vazio = usa o primeiro usuario)."""
    bruto = (os.environ.get("MASTER_EMAIL") or "") + "," + (
        os.environ.get("ADMIN_EMAILS") or ""
    )
    return {parte.strip().lower() for parte in bruto.split(",") if parte.strip()}


def is_master(user: dict) -> bool:
    emails = master_emails()
    if emails:
        return str(user.get("email") or "").strip().lower() in emails
    return int(user.get("id") or 0) == 1


def _kind_provider_model(provider: str):
    """'llm:xkiro:modelo' -> ('llm','xkiro','modelo'); legado 'api' -> stt."""
    partes = str(provider or "").split(":")
    if len(partes) >= 2:
        return partes[0], partes[1], ":".join(partes[2:])
    return "stt", str(provider or "api"), ""


def _agregar_linhas(linhas):
    por_kind: dict[str, dict] = {}
    por_modelo: dict[tuple, dict] = {}
    por_dia: dict[str, dict] = {}

    def _somar(alvo, segundos, falhou):
        alvo["chamadas"] += 1
        alvo["segundos"] += segundos
        if falhou:
            alvo["falhas"] += 1

    for linha in linhas:
        kind, provider, model = _kind_provider_model(linha.get("provider"))
        segundos = float(linha.get("duration_sec") or 0.0)
        falhou = linha.get("outcome") != "ok"
        dia = str(linha.get("date") or "")[:10]

        _somar(por_kind.setdefault(kind, {"kind": kind, "chamadas": 0, "segundos": 0.0, "falhas": 0}), segundos, falhou)
        chave = (kind, provider, model)
        _somar(
            por_modelo.setdefault(
                chave,
                {"kind": kind, "provider": provider, "model": model,
                 "chamadas": 0, "segundos": 0.0, "falhas": 0},
            ),
            segundos,
            falhou,
        )
        _somar(por_dia.setdefault(dia, {"dia": dia, "chamadas": 0, "segundos": 0.0, "falhas": 0}), segundos, falhou)

    def _ordenar(itens, chave):
        return sorted(itens, key=lambda item: (item[chave], item["chamadas"]), reverse=True)

    kinds = _ordenar(list(por_kind.values()), "chamadas")
    modelos = _ordenar(list(por_modelo.values()), "chamadas")
    dias = sorted(por_dia.values(), key=lambda item: item["dia"], reverse=True)
    total = {
        "chamadas": sum(item["chamadas"] for item in kinds),
        "segundos": round(sum(item["segundos"] for item in kinds), 3),
        "falhas": sum(item["falhas"] for item in kinds),
    }
    for grupo in (kinds, modelos):
        for item in grupo:
            item["segundos"] = round(item["segundos"], 3)
    for item in dias:
        item["segundos"] = round(item["segundos"], 3)
    return {"totais": total, "por_tipo": kinds, "por_modelo": modelos, "por_dia": dias}


@router.get("/usage")
def usage(
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(auth.get_current_user),
):
    """Resumo de uso dos ultimos `days` dias (somente o usuario mestre)."""
    if not is_master(current_user):
        raise HTTPException(status_code=403, detail="Acesso restrito ao usuário mestre.")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    linhas = db.recent_api_usage(since)
    resumo = _agregar_linhas(linhas)
    resumo["days"] = days
    resumo["since"] = since
    resumo["mestre"] = current_user.get("email")
    return resumo
