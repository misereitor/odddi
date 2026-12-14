"""Faixa curricular adaptativa (todo 5).

O motor ajusta a **faixa de trabalho** (`user_learning.nivel`), NUNCA o
nível CEFR comprovado: um bom desempenho dentro da faixa atual não prova
prontidão para a faixa seguinte (isso exigiria o placement, que é uma
ação manual do aluno).

Contratos que este módulo fixa:

1. `estimate_band(user_id, now=None)` é a **LEITURA PURA**: devolve
   `{nivel, nivel_anterior, confidence, evidence, reason, support_adjustment}`
   e **NUNCA** escreve nada (é a mesma que o `GET
   /api/learning/level/insights` do todo 9 chama).
2. `evaluate_session(user_id, session_id, now=None)` é o **ÚNICO
   escritor** da faixa e do `support_level`. É chamada no evento
   "sessão encerrada" (`POST /api/learning/plan/finish`, todo 7) —
   NUNCA no fim de um turno.
3. `apply_band_change(user_id, new_band, reason, now=None)` grava a
   faixa e **ACRESCENTA** (nunca sobrescreve) a entrada
   `{from, to, at, reason, evidence}` em `level_history_json`.
4. **Limiares DISTINTOS**: avançar exige `LEVEL_MIN_SESSIONS` (2)
   sessões elegíveis ENCERRADAS com accuracy `>= LEVEL_MIN_ACCURACY_UP`
   (0.80) **E** retenção a 7 dias `>= LEVEL_RETENTION_MIN` (0.80)
   **E** bateria fechada (`>= BAND_MIN_VERIFIED_ITEMS` itens `verificada`
   DISTINTOS) **E** a sondagem da faixa seguinte ACERTADA E VERIFICADA;
   retroceder exige `LEVEL_MIN_SESSIONS` sessões com accuracy
   `<= LEVEL_MIN_ACCURACY_DOWN` (0.40) — retroceder exige MAIS certeza
   que avançar.
5. **Janelas SEPARADAS**: a JANELA DE OFERTA (as 2 elegíveis encerradas
   mais ANTIGAS que satisfazem accuracy + retenção) é lida na montagem
   do plano (todo 4); a JANELA DE PROMOÇÃO (as 2 elegíveis COM BATERIA
   FECHADA encerradas mais RECENTES, selecionadas PRIMEIRO sem filtrar
   por accuracy) é lida no `finish`. Filtrar por accuracy antes de
   escolher as 2 mais recentes faria `3/3, 3/3, 0/3` promover — o que
   a regra 9 proíbe.
6. **Precedência de fonte**: `level_source='manual'` PAUSA o motor
   (só ajusta `support_level`); `'onboarding'` e o `NULL` legado NÃO
   pausam.
7. **Plateau**: `PLATEAU_SESSIONS` (3) sessões elegíveis encerradas
   consecutivas sem ganho no `accuracy` da bateria fechada → ajuste de
   APOIO com DUAS ações nomeadas e de destino distinto (`s3` = apoio,
   `s2` = exigência reduzida). O `s4` NUNCA recebe nenhuma das duas e
   NENHUMA altera a contagem da bateria (`BAND_MIN_VERIFIED_ITEMS`
   permanece 3).

Relógio: nenhum motor temporal usa `datetime.now()` direto — o relógio
é injetável (`now=`) e o padrão vem de `db._now_arg`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from app import db, scoring

# ---------------------------------------------------------------------------
# Constantes (thresholds do plano — um lugar só para ajuste)
# ---------------------------------------------------------------------------

# Sessões elegíveis ENCERRADAS necessárias para mexer na faixa.
LEVEL_MIN_SESSIONS = 2

# Accuracy (da bateria fechada) mínima para AVANÇAR de faixa.
LEVEL_MIN_ACCURACY_UP = 0.80

# Accuracy (da bateria fechada) máxima para RECUAR de faixa — recuar
# exige MAIS certeza que avançar.
LEVEL_MIN_ACCURACY_DOWN = 0.40

# Retenção a 7 dias (coorte curada) mínima para avançar de faixa.
LEVEL_RETENTION_MIN = 0.80

# Bateria fechada: itens `verificada` DISTINTOS da faixa atual.
# Regra 15 — o MESMO valor de `app/scoring.py` (fonte única).
BAND_MIN_VERIFIED_ITEMS = scoring.BAND_MIN_VERIFIED_ITEMS

# Sessões elegíveis encerradas consecutivas sem ganho = plateau.
PLATEAU_SESSIONS = 3

# Faixas do currículo (a ordem é a ordem de trabalho: A1 → C1).
LEVELS: tuple[str, ...] = ("A1", "A2", "B1", "B2", "C1")

# Feature-alvo FIXA e nomeada de cada faixa (regra 8 + tabela de
# thresholds do plano). É o que o plateau mede: o `accuracy` da
# BATERIA FECHADA da sessão — a mesma métrica da regra 15, sem métrica
# nova e SEM contagem de palavras.
BAND_FEATURES: dict[str, str] = {
    "A1": "reconhecer e produzir frases pessoais simples",
    "A2": "reproduzir frases do dia a dia e pedir informação",
    "B1": "narrar fatos, planos e experiências com clareza",
    "B2": "opinar, argumentar e explicar causas e consequências",
    "C1": "sustentar teses abstratas com nuances e registro formal",
}

# Níveis de apoio (gravados em `user_learning.support_level`).
SUPPORT_LEVELS: tuple[str, ...] = ("scaffold_alto", "scaffold_medio", "sem_scaffold")

# O APOIO é a frase-modelo da UNIDADE (`frases_modelo`), que ENSINA —
# NUNCA é a resposta do item avaliado (o gabarito é a chave do item
# `verificada` e nunca é exposto antes da submissão).
_ACAO_AUMENTAR_APOIO: dict[str, str] = {
    "acao": "aumentar_apoio",
    "rotulo": "aumentar apoio",
    "destino": "s3",
    "efeito": (
        "o item s3 traz a frase-modelo da UNIDADE (o apoio que ensina) "
        "antes do enunciado"
    ),
}

# REDUZIR EXIGÊNCIA muda a dificuldade da RESPOSTA ESPERADA do item s2
# (resposta mais curta: uma palavra em vez de uma frase) — NUNCA a
# contagem de itens da bateria (`BAND_MIN_VERIFIED_ITEMS` permanece 3).
_ACAO_REDUZIR_EXIGENCIA: dict[str, str] = {
    "acao": "reduzir_exigencia",
    "rotulo": "reduzir exigência",
    "destino": "s2",
    "efeito": (
        "o item s2 vira a variante curta (resposta mais curta: uma "
        "palavra em vez de uma frase); a contagem da bateria não muda"
    ),
}

# MAPEAMENTO FIXO do nível de apoio para as ações aplicadas no plano
# do dia seguinte (todo 4): `sem_scaffold` = 0 ações; `scaffold_medio`
# = só o apoio no `s3`; `scaffold_alto` = apoio no `s3` + `s2` curto.
# As DUAS ações têm destino DISTINTO e o `s4` NUNCA recebe nenhuma.
SUPPORT_ACTIONS: dict[str, tuple[dict[str, str], ...]] = {
    "sem_scaffold": (),
    "scaffold_medio": (_ACAO_AUMENTAR_APOIO,),
    "scaffold_alto": (_ACAO_AUMENTAR_APOIO, _ACAO_REDUZIR_EXIGENCIA),
}

# Razão gravada quando o motor está pausado por ajuste manual do aluno.
MOTIVO_PAUSA_MANUAL = "ajuste manual do aluno — estimativa automática pausada"

# Tipos de passo rotulados no `step_id` gravado (`A1-U1-s4` → `s4`).
_ROTULO_STEP_RE = re.compile(r"^(?:.*-)?(?P<rotulo>s[1-4]|srs)$")


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def estimate_band(user_id: int, now=None) -> dict:
    """ESTIMA a faixa de trabalho. **LEITURA PURA — NUNCA escreve.**

    Devolve `{nivel, nivel_anterior, confidence, evidence, reason,
    support_adjustment}`:

    - `nivel`: a faixa estimada pelo motor (a atual quando nada muda);
    - `nivel_anterior`: a faixa de onde o motor partiu;
    - `confidence`: a fração das sessões elegíveis que sustentam a faixa
      (com `n < LEVEL_MIN_SESSIONS` a confiança é `< 1`);
    - `evidence`: os números lidos (janelas, bateria, retenção, sondagem);
    - `reason`: o motivo, nomeando a condição que faltou;
    - `support_adjustment`: as ações de apoio que o plano do dia
      seguinte deve aplicar (mapeamento FIXO do `support_level`).

    Esta função é a mesma que calcula o plateau; quem PERSISTE o
    ajuste é `evaluate_session` (o único escritor).
    """
    if _como_int(user_id) is None:
        # Entrada malformada: devolve a estimativa vazia, NUNCA exceção.
        return _resultado(
            decisao="ignorar",
            nivel_atual=None,
            nivel_estimado=None,
            reason="identificador de usuário inválido",
            confidence=0.0,
            evidence={},
            support_adjustment=None,
            mudou=False,
            gravado=False,
        )
    return _avaliar(user_id, None, now=now)


def evaluate_session(user_id: int, session_id: int, now=None, *, conn=None) -> dict:
    """Reavalia a faixa no ENCERRAMENTO de uma sessão.

    **ÚNICO escritor** da faixa e do `support_level`. Chamada no evento
    "sessão encerrada" (`plan/finish`, todo 7) — nunca no fim de um
    turno.

    Gatilho único: a sessão já avaliada (`band_evaluated_at` gravado)
    NUNCA é reavaliada (a segunda chamada é no-op) e a sessão que não
    está `encerrada` também é no-op.

    Com `conn=` o chamador (todo 7) mantém a TRANSAÇÃO: o
    `band_evaluated_at` é gravado na mesma transação que fecha a
    última evidência (regra 17).
    """
    now_dt = db._now_arg(now)
    now_iso = now_dt.isoformat()
    alvo_usuario = _como_int(user_id)
    alvo_sessao = _como_int(session_id)
    if alvo_usuario is None or alvo_sessao is None:
        # Entrada malformada: no-op, NUNCA exceção (a rota decide o 4xx).
        return _resultado(
            decisao="ignorar",
            nivel_atual=None,
            nivel_estimado=None,
            reason="identificador de usuário ou sessão inválido",
            confidence=0.0,
            evidence={},
            support_adjustment=None,
            mudou=False,
            gravado=False,
        )
    with _escrita(conn) as c:
        sessao = _ler_sessao(alvo_usuario, alvo_sessao, conn=c)
        if sessao is None:
            return _resultado(
                decisao="ignorar",
                nivel_atual=None,
                nivel_estimado=None,
                reason="sessão inexistente para este usuário",
                confidence=0.0,
                evidence={},
                support_adjustment=None,
                mudou=False,
                gravado=False,
            )
        if sessao.get("band_evaluated_at"):
            return _resultado(
                decisao="ignorar",
                nivel_atual=_nivel_atual_do_perfil(_ler_perfil(user_id, conn=c)),
                nivel_estimado=None,
                reason="sessão já avaliada (band_evaluated_at gravado)",
                confidence=0.0,
                evidence={},
                support_adjustment=None,
                mudou=False,
                gravado=False,
            )
        if str(sessao.get("status")) != "encerrada":
            return _resultado(
                decisao="ignorar",
                nivel_atual=_nivel_atual_do_perfil(_ler_perfil(user_id, conn=c)),
                nivel_estimado=None,
                reason=(
                    f"sessão não encerrada (status='{sessao.get('status')}'): "
                    "a faixa só é reavaliada no encerramento da sessão"
                ),
                confidence=0.0,
                evidence={},
                support_adjustment=None,
                mudou=False,
                gravado=False,
            )

        avaliacao = _avaliar(user_id, session_id, now=now_dt, conn=c)
        decisao = avaliacao["decisao"]
        # Gatilho único: a sessão é marcada como avaliada (o no-op da
        # 2ª chamada). A janela é consumida ENTRE sessões distintas.
        cur = c.execute(
            "UPDATE learning_sessions SET band_evaluated_at = ?"
            " WHERE id = ? AND user_id = ? AND band_evaluated_at IS NULL",
            (now_iso, int(session_id), int(user_id)),
        )
        if cur.rowcount == 0:
            # Corrida: outra avaliação consumiu a janela desta sessão.
            avaliacao["decisao"] = "ignorar"
            avaliacao["reason"] = "sessão já avaliada (band_evaluated_at gravado)"
            avaliacao["mudou"] = False
            avaliacao["gravado"] = False
            return avaliacao
        if decisao in ("promover", "retroceder"):
            _gravar_mudanca_de_faixa(
                c,
                user_id=user_id,
                nivel_atual=avaliacao["nivel_anterior"],
                nova_faixa=avaliacao["nivel"],
                reason=avaliacao["reason"],
                evidence=avaliacao["evidence"],
                confidence=avaliacao["confidence"],
                now_iso=now_iso,
            )
            mudou = True
        else:
            _gravar_avaliacao(
                c,
                user_id=user_id,
                reason=avaliacao["reason"],
                confidence=avaliacao["confidence"],
                now_iso=now_iso,
                support_level=avaliacao.get("support_level_gravado"),
            )
            mudou = False
    resultado = dict(avaliacao)
    resultado["mudou"] = mudou
    resultado["gravado"] = True
    return resultado


def apply_band_change(
    user_id: int,
    new_band: str,
    reason: str,
    now=None,
    *,
    evidence: dict | None = None,
    confidence: float | None = None,
    conn=None,
) -> dict:
    """Grava a faixa e ACRESCENTA (nunca sobrescreve) o histórico.

    Grava `user_learning.nivel`, `level_source='adaptive'`,
    `level_confidence`, `level_updated_at`, `level_reason` e a entrada
    `{from, to, at, reason, evidence}` em `level_history_json`.

    `placement_taken_at` NÃO é tocado (o placement continua significando
    "completou o teste" — imutável) e `level_source` passa a significar
    "de onde veio a faixa ATUAL".
    """
    now_dt = db._now_arg(now)
    now_iso = now_dt.isoformat()
    with _escrita(conn) as c:
        linha = _gravar_mudanca_de_faixa(
            c,
            user_id=user_id,
            nivel_atual=_nivel_atual_do_perfil(_ler_perfil(user_id, conn=c)),
            nova_faixa=new_band,
            reason=reason,
            evidence=evidence or {},
            confidence=confidence,
            now_iso=now_iso,
        )
    return linha


def offer_window(user_id: int, now=None) -> list[dict]:
    """JANELA DE OFERTA (regra 9 (A)).

    As 2 sessões elegíveis ENCERRADAS **mais ANTIGAS** que satisfazem
    accuracy `>= LEVEL_MIN_ACCURACY_UP` **E** retenção
    `>= LEVEL_RETENTION_MIN`, lidas no instante da leitura.

    É a janela que autoriza a oferta da sondagem da faixa seguinte
    (todo 4 monta o plano com ela). É uma JANELA DIFERENTE da janela
    de promoção (que é lida no `finish`): são dois conjuntos lidos em
    dois instantes diferentes — por isso `3/3, 3/3, 0/3` bloqueia a
    promoção e ao mesmo tempo o dia seguinte volta a autorizar a
    sondagem.
    """
    now_dt = db._now_arg(now)
    elegiveis = _sessoes_elegiveis(user_id)
    retencao = scoring.retention_7d(user_id, now_dt)
    taxa = retencao.get("rate")
    janela = [
        s
        for s in elegiveis
        if str(s.get("status")) == "encerrada"
        and s["bateria"]["accuracy"] >= LEVEL_MIN_ACCURACY_UP
        and taxa is not None
        and taxa >= LEVEL_RETENTION_MIN
    ]
    return janela[:LEVEL_MIN_SESSIONS]


# ---------------------------------------------------------------------------
# Cálculo (leitura) da decisão
# ---------------------------------------------------------------------------


def _avaliar(user_id: int, session_id: int | None, now=None, conn=None) -> dict:
    """Calcula a decisão do motor. **NUNCA escreve** (só lê)."""
    now_dt = db._now_arg(now)
    perfil = _ler_perfil(user_id, conn=conn)
    nivel_atual = _nivel_atual_do_perfil(perfil)
    fonte = _fonte_do_perfil(perfil)
    support_atual = _support_do_perfil(perfil)
    proxima = _proxima_faixa(nivel_atual)
    anterior = _faixa_anterior(nivel_atual)

    elegiveis = _sessoes_elegiveis(user_id, conn=conn, banda=nivel_atual)
    # Janela de promoção: as 2 elegíveis COM BATERIA FECHADA encerradas
    # mais RECENTES — selecionadas PRIMEIRO, SEM filtrar por accuracy.
    com_bateria = [
        s
        for s in elegiveis
        if str(s.get("status")) == "encerrada"
        and s["bateria"]["itens"] >= BAND_MIN_VERIFIED_ITEMS
    ]
    janela_promocao = com_bateria[-LEVEL_MIN_SESSIONS:]
    janela_plateau = com_bateria[-PLATEAU_SESSIONS:]
    # A confiança é a fração das sessões ELEGÍVEIS (regra 7) que
    # sustentam a faixa. A accuracy de uma sessão só existe onde há
    # bateria (regra 15) — uma sessão só com `praticada` não mede a
    # faixa, então não entra na fração.
    accuracies_confianca = [
        s["bateria"]["accuracy"] for s in com_bateria if s["bateria"]["itens"] > 0
    ]

    # A sessão AVALIADA (a que acabou de ser encerrada). Sem sessão
    # explícita (leitura pura), é a mais recente elegível encerrada.
    if session_id is None:
        encerradas = [s for s in elegiveis if str(s.get("status")) == "encerrada"]
        sessao_avaliada = encerradas[-1] if encerradas else None
    else:
        sessao_avaliada = next(
            (s for s in elegiveis if int(s["id"]) == int(session_id)), None
        )

    retencao = scoring.retention_7d(user_id, now_dt)
    taxa_retencao = retencao.get("rate")

    accuracies = [s["bateria"]["accuracy"] for s in janela_promocao]
    cond_sessoes = (
        len(janela_promocao) >= LEVEL_MIN_SESSIONS
        and all(a >= LEVEL_MIN_ACCURACY_UP for a in accuracies)
    )
    cond_retencao = taxa_retencao is not None and taxa_retencao >= LEVEL_RETENTION_MIN
    bateria_avaliada = (
        sessao_avaliada["bateria"]
        if sessao_avaliada
        else {"itens": 0, "acertos": 0, "accuracy": 0.0, "item_ids": []}
    )
    cond_bateria = bateria_avaliada["itens"] >= BAND_MIN_VERIFIED_ITEMS
    sondagem = (
        sessao_avaliada["sondagem"]
        if sessao_avaliada
        else _sondagem_vazia()
    )
    cond_sondagem = bool(
        sondagem.get("presente")
        and sondagem.get("verificada")
        and sondagem.get("acertada")
    )
    # Recuo: MESMA janela de promoção, accuracy <= LEVEL_MIN_ACCURACY_DOWN
    # em AMBAS as sessões (recuar exige mais certeza que avançar).
    cond_recuo = (
        len(janela_promocao) >= LEVEL_MIN_SESSIONS
        and all(a <= LEVEL_MIN_ACCURACY_DOWN for a in accuracies)
    )

    faltando: list[str] = []
    if len(janela_promocao) < LEVEL_MIN_SESSIONS:
        faltando.append(
            f"evidência insuficiente para ajustar a faixa: {len(janela_promocao)} "
            f"sessão(ões) elegível(is) encerrada(s) com bateria fechada "
            f"(mínimo {LEVEL_MIN_SESSIONS})"
        )
    else:
        abaixo = [a for a in accuracies if a < LEVEL_MIN_ACCURACY_UP]
        if abaixo:
            faltando.append(
                "accuracy insuficiente na janela de promoção "
                f"({', '.join(f'{a:.2f}' for a in accuracies)} < "
                f"{LEVEL_MIN_ACCURACY_UP:.2f})"
            )
    if not cond_retencao:
        if taxa_retencao is None:
            faltando.append(
                "retenção insuficiente (coorte de oportunidades curadas com "
                f"{retencao.get('n')} itens; mínimo "
                f"{scoring.RETENTION_COHORT_MIN_ITEMS})"
            )
        else:
            faltando.append(
                f"retenção insuficiente ({taxa_retencao:.2f} < "
                f"{LEVEL_RETENTION_MIN:.2f})"
            )
    if not cond_bateria:
        faltando.append(
            f"evidência insuficiente: {bateria_avaliada['itens']} de "
            f"{BAND_MIN_VERIFIED_ITEMS} itens verificados (bateria fechada)"
        )
    if not cond_sondagem:
        faltando.append(_motivo_da_sondagem(sondagem))
    if proxima is None and nivel_atual is not None:
        faltando.append("faixa seguinte inexistente (faixa máxima do currículo)")

    plateau = _detectou_plateau(janela_plateau)
    ajuste = _ajuste_de_apoio(support_atual, plateau, nivel_atual)

    if nivel_atual is None:
        decisao = "sem_faixa"
        reason = (
            "sem faixa de trabalho definida: faça o placement para o motor "
            "ter uma faixa de trabalho a ajustar"
        )
        nivel_estimado = None
        confidence = 0.0
    elif fonte == "manual":
        decisao = "pausado_manual"
        detalhes = "; ".join(faltando)
        reason = MOTIVO_PAUSA_MANUAL
        if detalhes:
            reason = f"{reason} ({detalhes})"
        nivel_estimado = nivel_atual
        confidence = _confidence(accuracies_confianca, decisao="manter")
    elif cond_sessoes and cond_retencao and cond_bateria and cond_sondagem and proxima:
        decisao = "promover"
        nivel_estimado = proxima
        confidence = _confidence(accuracies_confianca, decisao="promover")
        reason = (
            f"faixa de trabalho promovida de {nivel_atual} para {proxima}: "
            f"{len(janela_promocao)} sessões elegíveis encerradas com accuracy "
            f">= {LEVEL_MIN_ACCURACY_UP:.2f}, retenção a 7 dias "
            f"{taxa_retencao:.2f}, bateria fechada com "
            f"{bateria_avaliada['itens']} itens verificados e sondagem da faixa "
            "seguinte verificada e acertada"
        )
    elif cond_recuo and anterior:
        # RECUO tem precedência sobre o plateau: performance baixa e
        # sustentada é um sinal de faixa grande demais — o aluno precisa
        # de MENOS nível (com mais apoio dentro dele), não de mais
        # apoio na faixa atual.
        decisao = "retroceder"
        nivel_estimado = anterior
        confidence = _confidence(accuracies_confianca, decisao="retroceder")
        reason = (
            f"faixa de trabalho recuada de {nivel_atual} para {anterior}: "
            f"{len(janela_promocao)} sessões elegíveis encerradas com accuracy "
            f"<= {LEVEL_MIN_ACCURACY_DOWN:.2f}"
        )
    elif plateau:
        # Plateau: a faixa NÃO sobe nem desce — o motor ajusta o
        # NÍVEL DE APOIO dentro da faixa (regra 8).
        decisao = "manter"
        nivel_estimado = nivel_atual
        confidence = _confidence(accuracies_confianca, decisao="manter")
        # A mensagem do plateau LEAD (é a ação que o motor tomou).
        mensagem_plateau = (
            "sem ganho na feature-alvo "
            f"«{BAND_FEATURES.get(nivel_atual, 'feature da faixa')}» nas "
            f"últimas {PLATEAU_SESSIONS} sessões: ajuste de apoio gravado"
        )
        partes = [mensagem_plateau]
        partes.extend(faltando)
        reason = f"faixa mantida em {nivel_atual}: " + "; ".join(partes)
    else:
        decisao = "manter"
        nivel_estimado = nivel_atual
        confidence = _confidence(accuracies_confianca, decisao="manter")
        reason = (
            f"faixa mantida em {nivel_atual}: "
            + ("; ".join(faltando) if faltando else "sem condição de mudança")
        )

    evidence = {
        "sessoes_elegiveis": len(elegiveis),
        "janela_promocao": [
            {
                "session_id": s["id"],
                "accuracy": s["bateria"]["accuracy"],
                "itens": s["bateria"]["itens"],
                "acertos": s["bateria"]["acertos"],
            }
            for s in janela_promocao
        ],
        "janela_plateau": [
            {
                "session_id": s["id"],
                "accuracy": s["bateria"]["accuracy"],
            }
            for s in janela_plateau
        ],
        "bateria_sessao_avaliada": bateria_avaliada,
        "retencao_7d": {
            "n": retencao.get("n"),
            "answered": retencao.get("answered"),
            "rate": taxa_retencao,
        },
        "sondagem": sondagem,
        "condicoes": {
            "sessoes": cond_sessoes,
            "retencao": cond_retencao,
            "bateria_fechada": cond_bateria,
            "sondagem": cond_sondagem,
            "recuo": cond_recuo,
        },
        "faltando": faltando,
        "plateau": plateau,
        "feature_alvo": BAND_FEATURES.get(nivel_atual),
        "source_anterior": fonte,
        "support_level_atual": support_atual,
    }

    support_gravado = None
    if decisao in ("promover", "retroceder", "pausado_manual", "manter"):
        support_gravado = _support_a_gravar(support_atual, plateau)

    return _resultado(
        decisao=decisao,
        nivel_atual=nivel_atual,
        nivel_estimado=nivel_estimado,
        reason=reason,
        confidence=confidence,
        evidence=evidence,
        support_adjustment=ajuste,
        mudou=False,
        gravado=False,
        support_level_gravado=support_gravado,
    )


def _resultado(
    *,
    decisao: str,
    nivel_atual: str | None,
    nivel_estimado: str | None,
    reason: str,
    confidence: float,
    evidence: dict,
    support_adjustment: dict | None,
    mudou: bool,
    gravado: bool,
    support_level_gravado: str | None = None,
) -> dict:
    """Payload único do motor (estimativa e avaliação compartilham)."""
    return {
        "nivel": nivel_estimado,
        "nivel_anterior": nivel_atual,
        "nivel_atual": nivel_atual,
        "confidence": confidence,
        "evidence": evidence,
        "reason": reason,
        "support_adjustment": support_adjustment,
        "decisao": decisao,
        "mudou": mudou,
        "gravado": gravado,
        "support_level_gravado": support_level_gravado,
    }


def _confidence(accuracies: list[float], decisao: str) -> float:
    """Confiança = fração das sessões elegíveis que sustentam a faixa.

    Com menos de `LEVEL_MIN_SESSIONS` sessões a confiança é `< 1`
    (evidência insuficiente) — nunca 1 com uma sessão só.
    """
    n = len(accuracies)
    if n == 0:
        return 0.0
    if decisao == "retroceder":
        sustentam = sum(1 for a in accuracies if a <= LEVEL_MIN_ACCURACY_DOWN)
    else:
        sustentam = sum(1 for a in accuracies if a >= LEVEL_MIN_ACCURACY_UP)
    return round(min(1.0, sustentam / max(n, LEVEL_MIN_SESSIONS)), 4)


def _detectou_plateau(janela: list[dict]) -> bool:
    """Plateau = `PLATEAU_SESSIONS` sessões sem ganho no accuracy.

    "Ganho" = o accuracy da bateria fechada da sessão mais recente é
    estritamente maior que o da sessão anterior. Sem ganho em NENHUMA
    das transições da janela → plateau.
    """
    if len(janela) < PLATEAU_SESSIONS:
        return False
    accuracies = [s["bateria"]["accuracy"] for s in janela]
    return all(accuracies[i + 1] <= accuracies[i] for i in range(len(accuracies) - 1))


def _ajuste_de_apoio(
    support_atual: str, plateau: bool, nivel_atual: str | None
) -> dict:
    """Ajuste de apoio: as ações que o plano do dia seguinte aplica.

    Mapeamento FIXO: `sem_scaffold` = 0 ações; `scaffold_medio` = só o
    apoio no `s3`; `scaffold_alto` = apoio no `s3` + `s2` curto. No
    plateau, o motor sobe para `scaffold_alto` (as DUAS ações).
    """
    alvo = "scaffold_alto" if plateau else (support_atual or "scaffold_medio")
    acoes = [dict(a) for a in SUPPORT_ACTIONS.get(alvo, ())]
    return {
        "support_level": alvo,
        "acoes": acoes,
        "plateau": bool(plateau),
        "feature_alvo": BAND_FEATURES.get(nivel_atual),
        "motivo": (
            "sem ganho na feature-alvo "
            f"«{BAND_FEATURES.get(nivel_atual, 'feature da faixa')}» nas "
            f"últimas {PLATEAU_SESSIONS} sessões"
            if plateau
            else None
        ),
    }


def _support_a_gravar(support_atual: str, plateau: bool) -> str | None:
    """`support_level` a gravar (None = não muda)."""
    if plateau:
        return "scaffold_alto"
    return None


def _motivo_da_sondagem(sondagem: dict) -> str:
    """Nome da condição da sondagem que faltou (regra 9/14)."""
    if not sondagem.get("presente"):
        return (
            "faltou evidência de itens da faixa seguinte: sondagem não realizada "
            "(a sessão não contém item de sondagem da faixa seguinte)"
        )
    if not sondagem.get("verificada"):
        return (
            "faltou evidência de itens da faixa seguinte: sondagem não verificada "
            f"(evidence_state='{sondagem.get('evidence_state')}')"
        )
    return (
        "faltou evidência de itens da faixa seguinte: sondagem não acertada "
        f"(score {sondagem.get('score')} < {LEVEL_MIN_ACCURACY_UP:.2f})"
    )


# ---------------------------------------------------------------------------
# Leitura do estado
# ---------------------------------------------------------------------------


def _sessoes_elegiveis(
    user_id: int, conn=None, banda: str | None = None
) -> list[dict]:
    """Sessões elegíveis (regra 7) com a bateria fechada de cada uma.

    A ELEGIBILIDADE é a de `app/scoring.py` (reusada, não reimplementada);
    aqui só se acrescenta a bateria fechada (itens `verificada` DISTINTOS
    por `item_id`, com o score da OCORRÊNCIA MAIS RECENTE) e a sondagem.
    A lista vem da mais ANTIGA para a mais RECENTE.
    """
    sessoes = _ler_sessoes(user_id, conn=conn)
    tentativas = _ler_tentativas(user_id, conn=conn)
    por_sessao = _tentativas_por_sessao(tentativas)
    elegiveis = scoring.eligible_sessions(sessoes, tentativas)
    por_id = {int(s["id"]): s for s in elegiveis}
    saida = []
    for sessao in sessoes:
        resumo = por_id.get(int(sessao["id"]))
        if resumo is None:
            continue
        linhas = por_sessao.get(int(sessao["id"]), [])
        saida.append(
            {
                "id": int(sessao["id"]),
                "status": resumo.get("status"),
                "unit_id": resumo.get("unit_id"),
                "criado_em": sessao.get("criado_em"),
                "bateria": _bateria(linhas, banda),
                "sondagem": _sondagem(linhas),
                "eligible": True,
            }
        )
    saida.sort(key=lambda s: (_momento(s.get("criado_em")), s["id"]))
    return saida


def _bateria(linhas: Iterable[Any], banda: str | None = None) -> dict:
    """Bateria fechada da sessão (regra 15).

    Itens `verificada` DISTINTOS por `item_id`, FORA do canal SRS e
    FORA da sondagem (a sondagem é avaliada À PARTE e nunca entra na
    bateria). O score de cada item vem da OCORRÊNCIA MAIS RECENTE: o
    mesmo `item_id` numa tarefa `repeat` e depois na `new` conta UMA
    vez (a repetição não soma ao numerador nem cria uma segunda
    entrada no denominador — regra 15 + aceite 3d (vi)).

    Quando a faixa de trabalho é conhecida, só contam os itens DA
    FAIXA ATUAL (regra 15: "todos da faixa atual").
    """
    por_item: dict[str, Any] = {}
    for linha in _ordenadas_por_id(linhas):
        if not _entra_na_bateria(linha):
            continue
        if banda and not _item_da_banda(linha, banda):
            continue
        item_id = _valor(linha, "item_id")
        if not item_id:
            continue
        por_item[str(item_id)] = linha
    itens = len(por_item)
    acertos = sum(
        1
        for linha in por_item.values()
        if _score_da_linha(linha) >= scoring.STEP_COMPLETE_MIN_SCORE
    )
    return {
        "itens": itens,
        "acertos": acertos,
        "accuracy": (acertos / itens) if itens else 0.0,
        "item_ids": sorted(por_item),
    }


def _item_da_banda(linha: Any, banda: str) -> bool:
    """O item pertence à faixa de trabalho atual?"""
    unit_id = str(_valor(linha, "unit_id") or "")
    if unit_id.startswith(f"{banda}-"):
        return True
    item_id = str(_valor(linha, "item_id") or "")
    return item_id.startswith(f"{banda}-")


def _entra_na_bateria(linha: Any) -> bool:
    """A linha entra na bateria da faixa atual?"""
    if _valor(linha, "evidence_state") != "verificada":
        return False
    if _valor(linha, "kind") in ("srs_closed_item", "sondagem"):
        return False
    if _rotulo_do_step(_valor(linha, "step_id")) == scoring.SRS_STEP_ID:
        return False
    try:
        return int(_valor(linha, "total") or 0) > 0
    except (TypeError, ValueError):
        return False


def _sondagem(linhas: Iterable[Any]) -> dict:
    """A sondagem da faixa seguinte na sessão (regra 14).

    A sondagem promoting precisa ter, NA MESMA TENTATIVA,
    `evidence_state='verificada'` E `score >= LEVEL_MIN_ACCURACY_UP`:
    respondida errada, respondida com evidência `desconhecida` ou
    PULADA não promovem (o `reason` nomeia cada caso).
    """
    por_item: dict[str, Any] = {}
    for linha in _ordenadas_por_id(linhas):
        if _valor(linha, "kind") != "sondagem":
            continue
        item_id = _valor(linha, "item_id")
        chave = str(item_id) if item_id else f"__sem_item_{_valor(linha, 'id')}"
        por_item[chave] = linha
    if not por_item:
        return _sondagem_vazia()
    linhas = list(por_item.values())
    # A ocorrência mais recente de cada item de sondagem vence.
    verificadas = [
        linha
        for linha in linhas
        if _valor(linha, "evidence_state") == "verificada"
        and _score_da_linha(linha) >= LEVEL_MIN_ACCURACY_UP
    ]
    if verificadas:
        linha = verificadas[-1]
        return _sondagem_de(linha, verificada=True, acertada=True)
    # Sem promoção: nomeia a condição que faltou. Uma sondagem
    # `verificada` mas errada vem antes de uma `desconhecida` (o
    # motivo "não acertada" é mais específico).
    verificadas_erro = [
        linha for linha in linhas if _valor(linha, "evidence_state") == "verificada"
    ]
    if verificadas_erro:
        return _sondagem_de(verificadas_erro[-1], verificada=True, acertada=False)
    linha = linhas[-1]
    return _sondagem_de(linha, verificada=False, acertada=False)


def _sondagem_de(linha: Any, *, verificada: bool, acertada: bool) -> dict:
    """Payload da sondagem (a partir de uma linha)."""
    return {
        "presente": True,
        "verificada": verificada,
        "acertada": acertada,
        "score": _score_da_linha(linha),
        "evidence_state": _valor(linha, "evidence_state"),
        "unit_id": _valor(linha, "unit_id"),
        "item_id": _valor(linha, "item_id"),
    }


def _sondagem_vazia() -> dict:
    return {
        "presente": False,
        "verificada": False,
        "acertada": False,
        "score": None,
        "evidence_state": None,
        "unit_id": None,
        "item_id": None,
    }


def _ler_perfil(user_id: int, conn=None) -> dict | None:
    """Linha de `user_learning` (nível, origem, apoio, histórico)."""
    with _conexao(conn) as c:
        try:
            row = c.execute(
                "SELECT user_id, nivel, level_source, placement_taken_at, support_level,"
                " level_confidence, level_updated_at, level_reason, level_history_json"
                " FROM user_learning WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
        except sqlite3.OperationalError:
            # Banco pré-v10: as colunas novas ainda não existem.
            row = c.execute(
                "SELECT user_id, nivel, level_source, placement_taken_at"
                " FROM user_learning WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
    return dict(row) if row is not None else None


def _como_int(valor: Any) -> int | None:
    """Converte para int ou devolve None (entrada malformada)."""
    if valor is None or isinstance(valor, bool):
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _ler_sessao(user_id: int, session_id: int, conn=None) -> dict | None:
    """Sessão do usuário (ou None).

    Um `session_id` malformado (não inteiro) é tratado como "inexistente"
    — o motor NUNCA levanta por entrada inválida do chamador: devolve
    no-op e o chamador (a rota) decide o status HTTP.
    """
    alvo = _como_int(session_id)
    alvo_usuario = _como_int(user_id)
    if alvo is None or alvo_usuario is None:
        return None
    with _conexao(conn) as c:
        row = c.execute(
            "SELECT id, user_id, status, unit_id, step_id, assignment_json,"
            " plan_date, band_evaluated_at, criado_em, atualizado_em"
            " FROM learning_sessions WHERE id = ? AND user_id = ?",
            (alvo, alvo_usuario),
        ).fetchone()
    return dict(row) if row is not None else None


def _ler_sessoes(user_id: int, conn=None) -> list[dict]:
    """Sessões do usuário."""
    with _conexao(conn) as c:
        rows = c.execute(
            "SELECT id, user_id, status, unit_id, step_id, assignment_json,"
            " plan_date, band_evaluated_at, criado_em, atualizado_em"
            " FROM learning_sessions WHERE user_id = ?",
            (int(user_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def _ler_tentativas(user_id: int, conn=None) -> list[dict]:
    """Tentativas (evidências) do usuário."""
    with _conexao(conn) as c:
        rows = c.execute(
            "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC",
            (int(user_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def _tentativas_por_sessao(tentativas: Iterable[dict]) -> dict[int, list[dict]]:
    """Tentativas agrupadas por `session_id` (as sem sessão ficam fora)."""
    por_sessao: dict[int, list[dict]] = {}
    for linha in tentativas:
        session_id = linha.get("session_id")
        if session_id is None:
            continue
        por_sessao.setdefault(int(session_id), []).append(linha)
    return por_sessao


# ---------------------------------------------------------------------------
# Escrita
# ---------------------------------------------------------------------------


def _gravar_mudanca_de_faixa(
    c,
    *,
    user_id: int,
    nivel_atual: str | None,
    nova_faixa: str,
    reason: str,
    evidence: dict,
    confidence: float | None,
    now_iso: str,
) -> dict:
    """Grava a faixa nova e ACRESCENTA a entrada do histórico."""
    perfil = _ler_perfil(user_id, conn=c)
    if perfil is None:
        historico: list = []
        nivel_de_partida = nivel_atual
    else:
        historico = _historico(perfil.get("level_history_json"))
        nivel_de_partida = perfil.get("nivel") or nivel_atual
    entrada = {
        "from": nivel_de_partida,
        "to": nova_faixa,
        "at": now_iso,
        "reason": reason,
        "evidence": _evidence_serializavel(evidence),
    }
    historico.append(entrada)
    historico_json = json.dumps(historico, ensure_ascii=False, sort_keys=True)
    c.execute(
        "INSERT INTO user_learning (user_id, nivel, criado_em, atualizado_em,"
        " level_source, level_confidence, level_updated_at, level_reason,"
        " level_history_json)"
        " VALUES (?, ?, ?, ?, 'adaptive', ?, ?, ?, ?)"
        " ON CONFLICT (user_id) DO UPDATE SET"
        " nivel = excluded.nivel,"
        " atualizado_em = excluded.atualizado_em,"
        " level_source = 'adaptive',"
        " level_confidence = excluded.level_confidence,"
        " level_updated_at = excluded.level_updated_at,"
        " level_reason = excluded.level_reason,"
        " level_history_json = excluded.level_history_json",
        (
            int(user_id),
            str(nova_faixa),
            now_iso,
            now_iso,
            confidence,
            now_iso,
            reason,
            historico_json,
        ),
    )
    return {
        "user_id": int(user_id),
        "nivel": str(nova_faixa),
        "level_source": "adaptive",
        "level_confidence": confidence,
        "level_updated_at": now_iso,
        "level_reason": reason,
        "level_history_json": historico_json,
        "entrada": entrada,
    }


def _gravar_avaliacao(
    c,
    *,
    user_id: int,
    reason: str,
    confidence: float,
    now_iso: str,
    support_level: str | None,
) -> None:
    """Grava o resultado da avaliação SEM mexer na faixa.

    `support_level` só é gravado quando MUDA (o ajuste de apoio do
    plateau); a faixa e o `level_source` NÃO são tocados (a faixa só
    muda por `_gravar_mudanca_de_faixa`).
    """
    if support_level:
        c.execute(
            "UPDATE user_learning SET support_level = ?, level_reason = ?,"
            " level_updated_at = ?, level_confidence = ? WHERE user_id = ?",
            (support_level, reason, now_iso, confidence, int(user_id)),
        )
        return
    c.execute(
        "UPDATE user_learning SET level_reason = ?, level_confidence = ?"
        " WHERE user_id = ?",
        (reason, confidence, int(user_id)),
    )


# ---------------------------------------------------------------------------
# Auxiliares
# ---------------------------------------------------------------------------


def _proxima_faixa(nivel: str | None) -> str | None:
    """Faixa seguinte na ordem de trabalho (None na última)."""
    if not nivel or nivel not in LEVELS:
        return None
    indice = LEVELS.index(nivel)
    if indice + 1 >= len(LEVELS):
        return None
    return LEVELS[indice + 1]


def _faixa_anterior(nivel: str | None) -> str | None:
    """Faixa anterior na ordem de trabalho (None na primeira)."""
    if not nivel or nivel not in LEVELS:
        return None
    indice = LEVELS.index(nivel)
    if indice == 0:
        return None
    return LEVELS[indice - 1]


def _nivel_atual_do_perfil(perfil: dict | None) -> str | None:
    """Faixa de trabalho atual (None se o aluno nunca fez placement)."""
    if not perfil:
        return None
    nivel = perfil.get("nivel")
    return str(nivel) if nivel else None


def _fonte_do_perfil(perfil: dict | None) -> str | None:
    """`level_source` atual (NULL legado = 'placement' presumido)."""
    if not perfil:
        return None
    fonte = perfil.get("level_source")
    return str(fonte) if fonte else None


def _support_do_perfil(perfil: dict | None) -> str:
    """`support_level` atual (default do schema: 'scaffold_medio')."""
    if not perfil:
        return "scaffold_medio"
    valor = perfil.get("support_level")
    if valor in SUPPORT_LEVELS:
        return str(valor)
    return "scaffold_medio"


def _historico(bruto: Any) -> list:
    """Histórico de mudanças já gravado (lista tolerante)."""
    if not bruto:
        return []
    if isinstance(bruto, list):
        return list(bruto)
    try:
        dados = json.loads(bruto)
    except (TypeError, ValueError):
        return []
    return list(dados) if isinstance(dados, list) else []


def _evidence_serializavel(evidence: dict) -> dict:
    """Evidência JSON-safe (sem `datetime` cru)."""
    saida: dict = {}
    for chave, valor in (evidence or {}).items():
        if isinstance(valor, datetime):
            saida[chave] = valor.isoformat()
        elif isinstance(valor, dict):
            saida[chave] = _evidence_serializavel(valor)
        elif isinstance(valor, (list, tuple)):
            saida[chave] = [
                item.isoformat() if isinstance(item, datetime) else item for item in valor
            ]
        else:
            saida[chave] = valor
    return saida


def _valor(linha: Any, chave: str, padrao: Any = None) -> Any:
    """Leitura tolerante de um campo (dict OU `sqlite3.Row`)."""
    if linha is None:
        return padrao
    if isinstance(linha, dict):
        return linha.get(chave, padrao)
    try:
        return linha[chave]
    except (KeyError, IndexError, TypeError):
        return padrao


def _detalhes(linha: Any) -> dict:
    """`details_json` da tentativa (parseado)."""
    bruto = _valor(linha, "details_json")
    if isinstance(bruto, dict):
        return bruto
    if isinstance(bruto, str) and bruto:
        try:
            dados = json.loads(bruto)
        except (TypeError, ValueError):
            return {}
        return dados if isinstance(dados, dict) else {}
    return {}


def _score_da_linha(linha: Any) -> float:
    """Score persistido da evidência (0..1)."""
    detalhes = _detalhes(linha)
    score = detalhes.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        return float(score)
    try:
        total = int(_valor(linha, "total") or 0)
        acertos = int(_valor(linha, "acertos") or 0)
    except (TypeError, ValueError):
        return 0.0
    if total <= 0:
        return 0.0
    return max(0.0, min(1.0, acertos / total))


def _rotulo_do_step(step_id: Any) -> str:
    """Rótulo do TIPO de passo (`A1-U1-s4` → `s4`, `srs` → `srs`)."""
    if not step_id:
        return ""
    texto = re.sub(r"-i\d+$", "", str(step_id))
    casamento = _ROTULO_STEP_RE.match(texto)
    if casamento:
        return casamento.group("rotulo")
    if "-" in texto:
        return texto.rsplit("-", 1)[-1]
    return texto


def _ordenadas_por_id(linhas: Iterable[Any]) -> list[Any]:
    """Tentativas em ordem de gravação (a mais recente por último)."""
    return sorted(linhas or [], key=lambda linha: int(_valor(linha, "id") or 0))


def _momento(valor: Any):
    """Instante ISO (ou None)."""
    if not valor:
        return None
    try:
        return db._parse_iso(valor)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Transações
# ---------------------------------------------------------------------------


@contextmanager
def _conexao(conn=None):
    """Conexão de LEITURA (a do chamador quando ela existe)."""
    if conn is not None:
        yield conn
        return
    c = db.get_connection()
    try:
        yield c
    finally:
        c.close()


@contextmanager
def _escrita(conn=None):
    """Transação de escrita ÚNICA.

    Com `conn` do chamador: usa a conexão/transação dele e NÃO faz
    commit (a transação é do chamador — regra 17). Sem `conn`: abre a
    sua com `BEGIN IMMEDIATE` (o lock de escrita vem ANTES de qualquer
    leitura de guarda) e faz COMMIT no fim (ROLLBACK em erro).
    """
    if conn is not None:
        yield conn
        return
    c = db.get_connection()
    c.isolation_level = None
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except Exception:
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        c.close()
