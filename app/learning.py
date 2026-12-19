"""Persistencia de aprendizado (Todo 5, plano-exato l.139-147).

Endpoints SOMENTE de leitura/review (o plano nao define POST de
sessao/mensagem neste todo — quem cria conversa/mensagem e o chat do
Todo 4, via helpers de app/db.py + upsert_vocab quando new_vocab vier):

  GET  /api/sessions                  minhas learning_sessions (desc)
  GET  /api/sessions/{id}/messages    mensagens, correction_json parseado
  GET  /api/vocab/due                 vencidas do user (limit 20)
  POST /api/vocab/{id}/review         SM-2 simplificado, grade 0..5
  GET  /api/progress                  nivel/unidades/streak/correcoes/dominio
  GET  /api/learning/level/insights   insights da FAIXA DE TRABALHO (todo 9)

Mais o CICLO DO PLANO (todo 7 — fontes publicas do plano e dos passos):

  GET  /api/learning/placement/tasks       as 8 tarefas do placement (sem gabarito)
  GET  /api/learning/units                 as 34 unidades + status DERIVADO
  GET  /api/learning/units/{unit_id}/steps a escada de 4 passos (sem gabarito)
  GET  /api/learning/plan/today            o plano de hoje (?unit_id=)
  GET  /api/learning/plan/current          a sessao/assignment ativa (reload)
  POST /api/learning/plan/start            abre a sessao do dia (idempotente)
  POST /api/learning/plan/finish           encerra a sessao (ATOMICO)
  POST /api/learning/plan/skip             pula o item ATIVO (1 posicao)

Regras: todo endpoint exige sessao (get_current_user); user_id vem da
sessao, nunca do payload; recurso de outro usuario -> 404 (nunca 403,
anti-enumeracao). Paths usam `sessions` mesmo com a tabela chamando-se
`learning_sessions` (a tabela `sessions` e a de auth do Todo 3).
"""

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import curriculum, db, errors, level, plan, scoring, tts
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["learning"])

LEVELS = ("A1", "A2", "B1", "B2", "C1")
GOALS = ("viagem", "trabalho", "estudos", "morar-fora", "hobby", "outro")
FAMILIARITIES = ("nunca_estudei", "um_pouco", "consigo_conversar")
# R3: estilo da tutora — acolhedora ou direta (objetiva, com respeito).
# Nunca uma opcao agressiva.
TUTOR_STYLES = ("acolhedora", "direta", "dinamica", "professora")
# R6: modo de conversa persistido por aluno (default aprender).
CONVERSATION_MODES = ("aprender", "praticar", "imersao")
DEFAULT_CONVERSATION_MODE = "aprender"


class ReviewRequest(BaseModel):
    """Revisao de uma palavra — DOIS canais (todo 11 (e)).

    (e2) AUTO-RELATO (canal `autoavaliado`): o request carrega SO
    `{grade: 0..5}` — o aluno julga a propria lembranca. A rota grava
    `review_source='auto'`, NAO grava evidencia `verificada`, NAO
    resolve nenhuma oportunidade e NAO conta para `vocab_dominio`.

    (e1) AUTOTESTE (canal `revisado`): o request carrega a RESPOSTA do
    aluno (`{response}`) e o `opportunity_id` da oportunidade que esta
    sendo respondida — o `vocab_id` sozinho NAO identifica a
    oportunidade (a mesma palavra pode ter varias, regra 13).

    `grade` e opcional (o `0..5` continua valido quando vem): sem
    `grade` E sem (`response` + `opportunity_id`) o request e 422 e
    NADA e gravado (o corte e feito antes do handler — com
    `grade=None` o `db.review_vocab` levantaria TypeError em vez de
    recusar de dominio).
    """

    grade: int | None = Field(default=None, ge=0, le=5)
    response: str | None = None
    opportunity_id: int | None = None
    session_id: int | None = None


class OnboardingRequest(BaseModel):
    """Tudo opcional (R2): pular a etapa inteira e valido — so grava
    onboarding_done=1. Valores fora dos conjuntos saneados = 422."""

    display_name: str | None = None
    goal: str | None = None
    familiarity: str | None = None
    pt_support: bool | None = None
    tutor_style: str | None = None
    provisional_level: str | None = None
    # R3 (aditivo): vozes escolhidas; validadas contra a allowlist do TTS.
    voice_en: str | None = None
    voice_pt: str | None = None
    # R6 (aditivo): modo de conversa; fora do conjunto = 422.
    conversation_mode: str | None = None

    @field_validator("display_name", "tutor_style", "voice_en", "voice_pt", mode="before")
    @classmethod
    def _trim_texto(cls, v):
        if v is None:
            return None
        texto = str(v).strip()
        return texto[:160] if texto else None

    @field_validator("tutor_style")
    @classmethod
    def _check_tutor_style(cls, v):
        if v is None:
            return None
        if v not in TUTOR_STYLES:
            raise ValueError(
                "tutor_style deve ser 'acolhedora' ou 'direta' "
                "(não há opção agressiva)"
            )
        return v

    @field_validator("voice_en")
    @classmethod
    def _check_voice_en(cls, v):
        if v is None:
            return None
        if v not in tts.valid_voice_ids("en"):
            raise ValueError("voice_en fora da lista de vozes de inglês disponíveis")
        return v

    @field_validator("conversation_mode", mode="before")
    @classmethod
    def _check_conversation_mode(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        texto = str(v).strip()
        if texto not in CONVERSATION_MODES:
            raise ValueError(
                f"conversation_mode deve ser um valor válido: {CONVERSATION_MODES}"
            )
        return texto

    @field_validator("voice_pt")
    @classmethod
    def _check_voice_pt(cls, v):
        if v is None:
            return None
        if v not in tts.valid_voice_ids("pt"):
            raise ValueError("voice_pt fora da lista de vozes de português disponíveis")
        return v

    @field_validator("goal", mode="before")
    @classmethod
    def _check_goal(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in GOALS:
            raise ValueError(f"goal deve ser um valor válido: {GOALS}")
        return v

    @field_validator("familiarity", mode="before")
    @classmethod
    def _check_familiarity(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in FAMILIARITIES:
            raise ValueError(f"familiarity deve ser um valor válido: {FAMILIARITIES}")
        return v

    @field_validator("provisional_level", mode="before")
    @classmethod
    def _check_provisional(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in LEVELS:
            raise ValueError(f"provisional_level deve ser um valor válido: {LEVELS}")
        return v


def _prefs_dict(row) -> dict:
    if row is None:
        return {
            "display_name": None,
            "goal": None,
            "familiarity": None,
            "pt_support": True,
            "tutor_style": "acolhedora",
            "onboarding_done": False,
            "voice_en": None,
            "voice_pt": None,
            "conversation_mode": DEFAULT_CONVERSATION_MODE,
        }
    d = dict(row)
    modo = d.get("conversation_mode")
    return {
        "display_name": d.get("display_name"),
        "goal": d.get("goal"),
        "familiarity": d.get("familiarity"),
        "pt_support": bool(d["pt_support"]) if d.get("pt_support") is not None else True,
        "tutor_style": d.get("tutor_style") or "acolhedora",
        "onboarding_done": bool(d.get("onboarding_done")),
        "voice_en": d.get("voice_en"),
        "voice_pt": d.get("voice_pt"),
        "conversation_mode": modo if modo in CONVERSATION_MODES else DEFAULT_CONVERSATION_MODE,
    }


def _profile_dict(user_id: int) -> dict:
    """Perfil R2: nivel NULL de verdade (sem mascara A1) + origem."""
    learning_row = db.get_user_learning(user_id)
    nivel = None
    level_source = None
    placement_taken = False
    if learning_row is not None:
        d = dict(learning_row)
        nivel = d.get("nivel")
        level_source = d.get("level_source")
        placement_taken = bool(d.get("placement_taken_at")) or (
            level_source == "placement"
        )
    return {
        "nivel": nivel,
        "level_source": level_source,
        "placement_taken": placement_taken,
        "prefs": _prefs_dict(db.get_user_prefs(user_id)),
    }


def _message_dict(row) -> dict:
    msg = dict(row)
    raw = msg.get("correction_json")
    if raw is None:
        msg["correction_json"] = None
    else:
        try:
            msg["correction_json"] = json.loads(raw)
        except (TypeError, ValueError):
            msg["correction_json"] = raw
    return msg


def _not_found():
    raise HTTPException(status_code=404, detail="Não encontrado")


# Recusas de dominio que sao CONFLITO (409), nao payload invalido
# (422): a oportunidade ja respondida e uma CORRIDA, nao um erro de
# forma do request.
_RECONFLITO_409 = ("oportunidade_ja_respondida",)


def _status_da_recusa(reason: str) -> int:
    """Status HTTP da recusa de dominio (409 no conflito, 422 no resto)."""
    return 409 if reason in _RECONFLITO_409 else 422


@router.get("/sessions")
def list_sessions(current_user: dict = Depends(get_current_user)):
    return [dict(r) for r in db.list_sessions(current_user["id"])]


@router.get("/sessions/{session_id}/messages")
def list_messages(
    session_id: int,
    current_user: dict = Depends(get_current_user),
):
    try:
        rows = db.list_messages(current_user["id"], session_id)
    except LookupError:
        _not_found()
    return [_message_dict(r) for r in rows]


@router.get("/vocab/due")
def vocab_due(current_user: dict = Depends(get_current_user)):
    return [dict(r) for r in db.get_due_vocab(current_user["id"], now=db._now_arg(None))]


class QuickSaveVocabRequest(BaseModel):
    en: str
    pt: str | None = None
    example_en: str | None = None


@router.post("/vocab/quick-save")
def vocab_quick_save(
    payload: QuickSaveVocabRequest,
    current_user: dict = Depends(get_current_user),
):
    """Salva uma palavra tocada na conversa diretamente no deck SRS do aluno."""
    en = (payload.en or "").strip()
    if not en or len(en) > 120:
        raise HTTPException(
            status_code=400,
            detail="Informe uma palavra ou expressão válida (1 a 120 caracteres).",
        )
    pt = (payload.pt or "").strip() or None
    example_en = (payload.example_en or "").strip() or None
    row = db.upsert_vocab(current_user["id"], en, pt, example_en)
    return {"saved": True, "vocab": dict(row)}


@router.post("/vocab/{vocab_id}/review")
def vocab_review(
    vocab_id: int,
    payload: ReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    """Revisao de uma palavra: DOIS canais, NUNCA somados (todo 11 (e)).

    (e1) AUTOTESTE (`revisado`): o request traz a RESPOSTA do aluno e o
    `opportunity_id`. O servidor valida que a oportunidade pertence ao
    usuario, e de `source='curated'`, e esta pendente, e que o
    `vocab_id` do request bate com o dela; compara a resposta com a
    traducao CURADA (via `app.scoring.score_closed_item` — a chave e
    SEMPRE a curada, nunca a do LLM), grava a evidencia `verificada`
    (via `app.scoring.record_autotest_result`) e SO ENTAO aplica o
    SM-2.

    (e2) AUTO-RELATO (`autoavaliado`): o request traz SO a nota. A rota
    grava `review_source='auto'`, NAO grava evidencia `verificada`, NAO
    resolve nenhuma oportunidade e NAO conta para `vocab_dominio` — mas
    CHAMA o `review_vocab` legado (o SM-2 na PALAVRA, comportamento
    atual preservado: `tests/test_learning.py:167-203` e
    `tests/test_frontend.py:579` continuam verdes sem alteracao).

    O `review_source` e gravado AQUI (a ROTA), NUNCA dentro do
    `db.review_vocab`: as chamadas legadas DIRETAS a esse helper deixam
    a coluna NULL e a palavra continua contando no `vocab_dominio`.

    Os DOIS canais sao cortados ANTES do handler: um request sem
    `grade` e sem (`response` + `opportunity_id`) e 422 e NADA e
    gravado.
    """
    user_id = current_user["id"]
    tem_autoteste = payload.response is not None and payload.opportunity_id is not None
    if payload.grade is None and not tem_autoteste:
        raise HTTPException(
            status_code=422,
            detail=(
                "informe a nota (auto-relatório) ou a resposta + o "
                "opportunity_id (autoteste)"
            ),
        )
    if tem_autoteste:
        return _revisao_autoteste(user_id, vocab_id, payload)
    return _revisao_auto_relato(user_id, vocab_id, payload)


def _revisao_auto_relato(user_id: int, vocab_id: int, payload: ReviewRequest):
    """Canal (e2) — AUTO-RELATO: a nota do aluno.

    Nao grava evidencia `verificada`, nao resolve oportunidade e nao
    conta para `vocab_dominio`; o `review_vocab` legado aplica o SM-2
    na PALAVRA (efeito colateral preservado).
    """
    resultado = scoring.record_self_report(user_id, vocab_id, int(payload.grade))
    if resultado is None:
        _not_found()
    saida = dict(resultado)
    # O `review_source` e gravado pela ROTA (nunca dentro do
    # `db.review_vocab`): o auto-relato deixa a palavra com
    # `review_source='auto'`.
    saida["review_source"] = "auto"
    return saida


def _revisao_autoteste(user_id: int, vocab_id: int, payload: ReviewRequest):
    """Canal (e1) — AUTOTESTE: resposta do aluno -> chave curada.

    O gabarito NUNCA sai do servidor antes da resposta (regra 19): o
    aluno digita a traducao e o servidor compara com a CURADA.
    """
    oportunidade = db.get_review_opportunity(user_id, int(payload.opportunity_id))
    if oportunidade is None:
        raise HTTPException(
            status_code=422,
            detail="oportunidade inexistente para este usuário",
        )
    if str(oportunidade["source"]) != "curated":
        raise HTTPException(
            status_code=422,
            detail=(
                "a chave do autoteste é sempre curada: esta palavra não "
                "tem tradução curada (use o auto-relatório)"
            ),
        )
    if str(oportunidade["status"]) != "pendente":
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "oportunidade_ja_respondida",
                "message": "esta oportunidade já foi respondida",
            },
        )
    if int(oportunidade["vocab_id"]) != int(vocab_id):
        raise HTTPException(
            status_code=422,
            detail="o opportunity_id não pertence a esta palavra",
        )
    # A oportunidade precisa estar VENCIDA (`review_due_at <= now`): o
    # envio antecipado e recusado e NADA e gravado (nenhuma
    # evidencia, nenhum SM-2, nenhuma sucessora — a oportunidade
    # continua `pendente`).
    agora = db._now_arg(None)
    if db._parse_iso(oportunidade["review_due_at"]) > agora:
        raise HTTPException(
            status_code=422,
            detail="esta oportunidade ainda não venceu",
        )
    if payload.session_id is not None:
        _guardar_canal_do_plano(user_id, int(payload.session_id), int(payload.opportunity_id))
    else:
        _guardar_canal_extra(user_id, int(payload.opportunity_id))

    # A chave e a traducao CURADA (nunca a do LLM).
    palavra = db.get_connection().execute(
        "SELECT pt FROM vocab WHERE id = ? AND user_id = ?",
        (int(vocab_id), int(user_id)),
    ).fetchone()
    if palavra is None or not str(palavra["pt"] or "").strip():
        raise HTTPException(
            status_code=422,
            detail="esta palavra não tem tradução curada para comparar",
        )
    item = {
        "item_type": "translation",
        "language": "pt-BR",
        "answer_key": str(palavra["pt"]),
    }
    score, _detail = scoring.score_closed_item(item, payload.response)
    acertou = score >= scoring.STEP_COMPLETE_MIN_SCORE
    try:
        if payload.session_id is None:
            # O CANAL EXTRA: a evidencia e gravada na transacao propria do
            # produtor — o cursor do plano NAO e tocado (regra 13 (3b)).
            resultado = scoring.record_autotest_result(
                user_id,
                int(payload.opportunity_id),
                bool(acertou),
                session_id=payload.session_id,
            )
        else:
            # O CANAL DO PLANO: a evidencia E o AVANCO DO CURSOR sao
            # gravados na MESMA transacao (todo 7 (9e1)) — um erro em
            # qualquer passo deixa a oportunidade `pendente` e o cursor
            # INTACTO.
            resultado = _autoteste_do_plano(
                user_id,
                int(payload.opportunity_id),
                bool(acertou),
                int(payload.session_id),
                agora,
            )
    except scoring.ScoringDomainError as exc:
        # O guard do autoteste e reavaliado DENTRO da transacao do
        # produtor: numa corrida, a 2a submissao encontra a oportunidade
        # ja respondida -> 409 (nada gravado).
        raise HTTPException(
            status_code=_status_da_recusa(exc.reason),
            detail={
                "reason": exc.reason,
                "message": str(exc),
            },
        )
    except sqlite3.IntegrityError:
        # Corrida: a sucessora colidiu no indice unico -> nada gravado.
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "oportunidade_ja_respondida",
                "message": "esta oportunidade já foi respondida",
            },
        )
    return {
        "correct": bool(acertou),
        "score": float(score),
        "attempt_id": resultado["attempt_id"],
        "opportunity_id": resultado["opportunity_id"],
        "successor_id": resultado["successor_id"],
        "successor_due_at": resultado["successor_due_at"],
        "review_source": "revisado",
        "attempt": resultado["attempt"],
    }


def _autoteste_do_plano(
    user_id: int,
    opportunity_id: int,
    acertou: bool,
    session_id: int,
    agora,
):
    """O AUTOTESTE DO PLANO: evidencia + avanco do cursor (todo 7 (9e1)).

    Tudo na MESMA transacao (regra 17): a evidencia `verificada` e
    gravada com o `session_id` da sessao ativa, a oportunidade e marcada
    `respondida`, a sucessora e reagendada e o CURSOR do plano avanca
    EXATAMENTE 1 posicao. Um erro em qualquer passo deixa a oportunidade
    `pendente` e o cursor INTACTO.

    No canal SRS a resposta ERRADA tambem consome a oportunidade e
    avanca o cursor (a oportunidade foi respondida; o SM-2 define o
    proximo vencimento) — a retencao do cursor na resposta errada vale
    SO para o canal de CURRICULO (todo 8 (g0d)).
    """
    with _escrita() as conn:
        sessao = conn.execute(
            "SELECT id, user_id, status, assignment_json, plan_date, plan_id"
            " FROM learning_sessions WHERE id = ? AND user_id = ? AND plan_id IS NOT NULL",
            (int(session_id), int(user_id)),
        ).fetchone()
        if sessao is None:
            raise HTTPException(
                status_code=404,
                detail="sessão de plano inexistente para este usuário",
            )
        if str(sessao["status"] or "") != "em_andamento":
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "sessao_encerrada",
                    "message": "a sessão do plano já foi encerrada",
                },
            )
        assignment = db.assignment_do_plano(sessao)
        ativo = db.item_ativo_do_assignment(assignment)
        if ativo is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "item_nao_ativo",
                    "message": "o plano não tem item ativo",
                },
            )
        ativo_opportunity = ativo.get("opportunity_id")
        try:
            ativo_opportunity = int(ativo_opportunity)
        except (TypeError, ValueError):
            ativo_opportunity = None
        if ativo_opportunity is None or ativo_opportunity != int(opportunity_id):
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "item_nao_ativo",
                    "message": "esta oportunidade não é o item ativo do plano",
                },
            )
        resultado = scoring.record_autotest_result(
            user_id,
            int(opportunity_id),
            bool(acertou),
            session_id=session_id,
            now=agora,
            conn=conn,
        )
        # O cursor avanca EXATAMENTE 1 posicao (a lista ACHATADA de
        # itens atribuidos — nunca um `step_id`).
        novo_cursor = db.avancar_cursor_do_plano(conn, int(session_id), assignment)
        if novo_cursor is not None:
            corpo = json.dumps(assignment, ensure_ascii=False, sort_keys=True)
            conn.execute(
                "UPDATE learning_sessions SET assignment_json = ?, atualizado_em = ?"
                " WHERE id = ? AND user_id = ?",
                (corpo, agora.isoformat(), int(session_id), int(user_id)),
            )
    return resultado


def _guardar_canal_do_plano(user_id: int, session_id: int, opportunity_id: int):
    """Revisao DO PLANO (o request traz `session_id`).

    A sessao precisa ser do usuario e estar ABERTA (`em_andamento`),
    e a oportunidade precisa ser o ITEM ATIVO do plano (o cursor) —
    senao `409 reason='item_nao_ativo'`. Nada e gravado.
    """
    sessao = db.get_plan_session(user_id, session_id)
    if sessao is None:
        raise HTTPException(
            status_code=404,
            detail="sessão de plano inexistente para este usuário",
        )
    if str(sessao["status"]) != "em_andamento":
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "sessao_encerrada",
                "message": "a sessão do plano já foi encerrada",
            },
        )
    assignment = db.assignment_do_plano(sessao)
    atribuidos = db.opportunity_ids_do_assignment(assignment)
    if int(opportunity_id) not in atribuidos:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "item_nao_ativo",
                "message": "esta oportunidade não está atribuída a este plano",
            },
        )
    # O cursor: SO o item ATIVO avanca. Uma oportunidade atribuida mas
    # AINDA NAO ativa e recusada (`item_nao_ativo`).
    ativo = db.item_ativo_do_assignment(assignment)
    if ativo is None:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "item_nao_ativo",
                "message": "esta oportunidade não é o item ativo do plano",
            },
        )
    ativo_id = ativo.get("opportunity_id")
    try:
        ativo_id = int(ativo_id)
    except (TypeError, ValueError):
        ativo_id = None
    if ativo_id is not None and ativo_id != int(opportunity_id):
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "item_nao_ativo",
                "message": "esta oportunidade não é o item ativo do plano",
            },
        )


def _guardar_canal_extra(user_id: int, opportunity_id: int):
    """Revisao EXTRA (o request NAO traz `session_id`).

    Uma oportunidade RESERVADA por um plano ABERTO nao pode ser
    consumida pelo canal extra: `409 reason='oportunidade_reservada'`
    (regra 13 (3b)). Nada e gravado.
    """
    sessao = db.get_active_plan_session(user_id)
    if sessao is None:
        return
    atribuidos = db.opportunity_ids_do_assignment(db.assignment_do_plano(sessao))
    if int(opportunity_id) in atribuidos:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "oportunidade_reservada",
                "message": "esta oportunidade já está atribuída a um plano aberto",
            },
        )


@router.get("/learning/review/opportunities")
def review_opportunities(current_user: dict = Depends(get_current_user)):
    """Oportunidades curadas VENCIDAS fora do plano — SEM a traducao.

    O painel extra (`/plano#revisao`, todo 14) usa este endpoint: cada
    item traz `{opportunity_id, vocab_id, en, unit_id, review_due_at}` e
    NUNCA a traducao (regra 19 — o gabarito nao sai do servidor antes
    da resposta).

    As oportunidades ATRIBUIDAS a um plano ABERTO nao aparecem (sao do
    plano: o runner do SRS envia `session_id`).
    """
    user_id = current_user["id"]
    agora = db._now_arg(None)
    reservadas = set()
    sessao = db.get_active_plan_session(user_id)
    if sessao is not None:
        reservadas = db.opportunity_ids_do_assignment(db.assignment_do_plano(sessao))
    linhas = db.list_review_opportunities(
        user_id, status="pendente", source="curated", now=agora, limit=50
    )
    itens = []
    for linha in linhas:
        opportunity_id = int(linha["id"])
        if opportunity_id in reservadas:
            continue
        palavra = db.get_connection().execute(
            "SELECT en FROM vocab WHERE id = ? AND user_id = ?",
            (int(linha["vocab_id"]), int(user_id)),
        ).fetchone()
        if palavra is None:
            continue
        itens.append(
            {
                "opportunity_id": opportunity_id,
                "vocab_id": int(linha["vocab_id"]),
                "en": str(palavra["en"] or ""),
                "unit_id": str(linha["unit_id"] or ""),
                "review_due_at": str(linha["review_due_at"] or ""),
            }
        )
    return itens


@router.get("/sessions/{session_id}/summary")
def session_summary(
    session_id: int,
    current_user: dict = Depends(get_current_user),
):
    """R3: resumo derivado SOMENTE das mensagens da sessao.

    turnos = respostas da tutora (assistant); numa conversa normal e
    igual ao numero de mensagens do aluno, e a abertura guiada conta
    como 1 turno. correcoes vem de correction_json (original cai para
    o texto do aluno anterior quando o LLM nao devolveu). vocab =
    palavras do vocabulario do aluno que aparecem nos textos da
    sessao (as mensagens sao a evidencia; a tabela so e o dicionario).
    nivel = nivel salvo (None sem teste/escolha — nunca inventado).
    unit_id: a sessao nao guarda unidade, entao e sempre None aqui."""
    user_id = current_user["id"]
    session = db.get_session(user_id, session_id)
    if session is None:
        _not_found()
    rows = db.list_messages(user_id, session_id)
    correcoes = []
    textos = []
    ultimo_texto_aluno = None
    n_aluno = 0
    n_tutora = 0
    for row in rows:
        msg = dict(row)
        texto = msg.get("text_en") or ""
        if texto:
            textos.append(texto.lower())
        if msg.get("role") == "user":
            n_aluno += 1
            ultimo_texto_aluno = texto
        elif msg.get("role") == "assistant":
            n_tutora += 1
            bruto = msg.get("correction_json")
            if bruto:
                try:
                    correcao = json.loads(bruto) if isinstance(bruto, str) else bruto
                except (TypeError, ValueError):
                    correcao = None
                if isinstance(correcao, dict) and correcao.get("corrected"):
                    correcoes.append(
                        {
                            "original": correcao.get("original") or ultimo_texto_aluno,
                            "corrected": correcao.get("corrected"),
                            "explanation_pt": correcao.get("explanation_pt") or "",
                        }
                    )
                    # A frase corrigida tambem e evidencia de vocabulario
                    # (faz parte da mensagem, via correction_json).
                    textos.append(str(correcao["corrected"]).lower())
    vocab = []
    for item in db.list_vocab(user_id):
        en = str(dict(item).get("en") or "").strip()
        if en and any(en.lower() in t for t in textos):
            vocab.append(en)
    learning_row = db.get_user_learning(user_id)
    nivel = dict(learning_row).get("nivel") if learning_row is not None else None
    return {
        "turnos": n_tutora if n_tutora else n_aluno,
        "correcoes": correcoes,
        "vocab": vocab,
        "nivel": nivel,
        "unit_id": None,
    }


@router.get("/progress")
def progress(current_user: dict = Depends(get_current_user)):
    """O progresso do aluno com MÉTRICAS HONESTAS (todo 17).

   Além dos agregados de `db.get_progress`, acrescenta:

    - `acerto`: a taxa de acerto com o DENOMINADOR explícito
      (`acerto_n`/`acerto_acertos`). Com `n < EVIDENCE_MIN_ITEMS_FOR_RATE`
      a taxa é `None` (a tela mostra "—"), NUNCA 0 (regra 6);
    - `retencao_7d`: a retenção SRS a 7 dias com o `n` da coorte
      (`retencao_7d_n`/`retencao_7d_respondidas`) — `None` quando a
      coorte é pequena demais (regra 10);
    - `nivel_source`/`nivel_reason`/`nivel_support_adjustment`/
      `placement_taken_at`: a origem da estimativa atual (todo 9) —
      `placement_taken_at` continua significando "completou o teste".
    """
    user_id = int(current_user["id"])
    dados = db.get_progress(user_id)

    # Reuso do motor (nada reimplementado): a taxa de acerto e a
    # retenção são as MESMAS leituras do `/learning/level/insights`.
    tentativas = _tentativas_do_aluno(user_id)
    taxa = scoring.evidence_rate(tentativas)
    itens_avaliados = [t for t in tentativas if scoring._item_avaliado(t)]
    retencao = scoring.retention_7d(user_id)

    # O nível: a faixa persistida + a ORIGEM da estimativa atual. O
    # `placement_taken_at` é outra coisa — é "completou o teste".
    perfil = _perfil_de_faixa(user_id)
    estimativa = level.estimate_band(user_id)
    fonte = perfil.get("level_source")
    reason = perfil.get("level_reason") or estimativa.get("reason") or ""
    if fonte == "manual":
        motivo = level.MOTIVO_PAUSA_MANUAL
        if motivo not in reason:
            reason = f"{motivo} ({reason})" if reason else motivo

    dados.update(
        {
            # (b) Métricas honestas: denominador explícito, e
            # "evidência insuficiente" é um estado VISÍVEL (None), não
            # um zero.
            "acerto": taxa,
            "acerto_n": len(itens_avaliados),
            "acerto_acertos": sum(
                1 for t in itens_avaliados if scoring._acerto_estrito(t)
            ),
            "retencao_7d": retencao.get("rate"),
            "retencao_7d_n": retencao.get("n"),
            "retencao_7d_respondidas": retencao.get("answered"),
            # (c) A origem da estimativa atual (todo 9).
            "nivel_source": fonte,
            "nivel_reason": reason,
            "nivel_support_adjustment": estimativa.get("support_adjustment"),
            "placement_taken_at": perfil.get("placement_taken_at"),
            "nivel_confidence": estimativa.get("confidence"),
        }
    )
    return dados


@router.get("/learning/profile")
def learning_profile(current_user: dict = Depends(get_current_user)):
    return _profile_dict(current_user["id"])


@router.post("/learning/onboarding")
def learning_onboarding(
    payload: OnboardingRequest,
    current_user: dict = Depends(get_current_user),
):
    # R3: voz SO e tocada quando vem no payload (settings pode limpar
    # com null explicito; onboarding antigo que omite preserva a salva).
    voz_kwargs = {}
    definidos = payload.model_fields_set
    if "voice_en" in definidos:
        voz_kwargs["voice_en"] = payload.voice_en
    if "voice_pt" in definidos:
        voz_kwargs["voice_pt"] = payload.voice_pt
    db.upsert_user_prefs(
        current_user["id"],
        display_name=payload.display_name,
        goal=payload.goal,
        familiarity=payload.familiarity,
        pt_support=payload.pt_support,
        tutor_style=payload.tutor_style,
        onboarding_done=1,
        conversation_mode=payload.conversation_mode,
        **voz_kwargs,
    )
    if payload.provisional_level:
        db.set_user_learning(
            current_user["id"],
            payload.provisional_level,
            level_source="onboarding",
        )
    return _profile_dict(current_user["id"])


# ---------------------------------------------------------------------------
# (todo 9) Insights da FAIXA DE TRABALHO — ESPELHO DO ESTADO, nunca gatilho
# ---------------------------------------------------------------------------
#
# O rótulo é "faixa de trabalho" (regra 9): o motor ajusta a FAIXA de
# unidades oferecidas, NUNCA o nível CEFR comprovado. Um bom desempenho
# dentro da faixa atual NÃO prova prontidão para a faixa seguinte.
#
# Esta rota é **LEITURA PURA**: ela chama `app.level.estimate_band`
# (que NUNCA escreve) e lê `user_learning`/`level_history_json`. A
# REAVALIAÇÃO acontece **apenas** em `app.level.evaluate_session`, que é
# disparado pelo `plan/finish` (todo 7) — este GET só REFLETE o que já
# foi decidido. Por isso o `reason` avisa quando a faixa ainda não foi
# reavaliada desde a última sessão encerrada.
#
# `source` devolve a PRECEDENCIA escolhida: com `level_source='manual'`
# o motor adaptativo está PAUSADO (o `reason` explica a pausa).
#
# NADA de faixa/retensão é reimplementado aqui: a lógica vem de
# `app/level.py` (faixa) e `app/scoring.py` (elegibilidade, retenção,
# taxa de acerto e derive de unidade).


def _perfil_de_faixa(user_id: int) -> dict:
    """Linha de `user_learning` com as colunas de faixa (leitura pura).

    Tolerante: banco pré-v10 (sem as colunas novas) devolve só o que
    existe; `level_history_json` corrompido vira lista vazia.
    """
    with db.get_connection() as conn:
        try:
            row = conn.execute(
                "SELECT user_id, nivel, level_source, placement_taken_at,"
                " support_level, level_confidence, level_updated_at, level_reason,"
                " level_history_json FROM user_learning WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
        except sqlite3.OperationalError:
            row = conn.execute(
                "SELECT user_id, nivel, level_source, placement_taken_at"
                " FROM user_learning WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
    return dict(row) if row is not None else {}


def _historico_de_faixa(bruto) -> list:
    """`level_history_json` parseado (append-only; lista tolerante)."""
    if not bruto:
        return []
    if isinstance(bruto, list):
        return list(bruto)
    try:
        dados = json.loads(bruto)
    except (TypeError, ValueError):
        return []
    return list(dados) if isinstance(dados, list) else []


def _sessoes_do_aluno(user_id: int) -> list[dict]:
    """Sessões de trabalho do aluno (com `status` e o marcador de
    avaliação da faixa)."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, user_id, status, unit_id, band_evaluated_at, criado_em"
            " FROM learning_sessions WHERE user_id = ? ORDER BY id ASC",
            (int(user_id),),
        ).fetchall()
    return [dict(row) for row in rows]


def _tentativas_do_aluno(user_id: int) -> list[dict]:
    """Evidências do aluno (a fonte de `app/scoring.py`)."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC",
            (int(user_id),),
        ).fetchall()
    return [dict(row) for row in rows]


def _unidades_da_faixa(faixa: str | None) -> list[str]:
    """Unidades da faixa de trabalho (o currículo é a fonte única)."""
    if not faixa:
        return []
    return [
        str(unidade["id"])
        for unidade in curriculum.all_units()
        if str(unidade.get("nivel")) == str(faixa)
    ]


def _derive_de_unidades(faixa: str | None, tentativas: list[dict]) -> list[dict]:
    """Derive de domínio das unidades da faixa (`scoring.unit_mastery`)."""
    saida = []
    for unit_id in _unidades_da_faixa(faixa):
        derive = scoring.unit_mastery(unit_id, tentativas)
        saida.append(
            {
                "unit_id": derive.get("unit_id", unit_id),
                "status": derive.get("status"),
                "motivo": derive.get("motivo"),
                "faltam": list(derive.get("faltam") or []),
            }
        )
    return saida


def _faixa_pendente_de_reavaliacao(sessoes: list[dict], elegiveis: list[dict]) -> bool:
    """A última sessão ELEGÍVEL encerrada ainda não foi reavaliada?

    O gatilho da reavaliação é o ENCERRAMENTO da sessão (regra 17): uma
    sessão elegível encerrada sem `band_evaluated_at` significa que a
    faixa ainda NÃO foi reavaliada desde aquela sessão — e este GET é
    um espelho, não o gatilho.
    """
    elegiveis_ids = {int(item["id"]) for item in elegiveis if item.get("id") is not None}
    # `sessoes` vem em ordem CRESCENTE de id: a mais RECENTE elegível
    # encerrada é a última da lista — é dela que a faixa deveria ter
    # sido reavaliada.
    for sessao in reversed(sessoes):
        if int(sessao.get("id")) not in elegiveis_ids:
            continue
        if str(sessao.get("status")) != "encerrada":
            continue
        return not sessao.get("band_evaluated_at")
    return False


@router.get("/learning/level/insights")
def learning_level_insights(current_user: dict = Depends(get_current_user)):
    """Insights da FAIXA DE TRABALHO (leitura pura — nunca promove).

    Devolve:
    - `nivel`: a faixa de trabalho PERSISTIDA (`user_learning.nivel`);
    - `nivel_anterior`: a faixa de onde a última mudança veio
      (`level_history_json`), ou a própria faixa quando não há histórico;
    - `confidence`: fração das sessões elegíveis que sustentam a faixa
      (estimativa atual do motor);
    - `level_confidence`: a confiança GRAVADA na última mudança da faixa
      (`user_learning.level_confidence`);
    - `reason`: a razão legível (pt-BR) — a da última decisão gravada
      (`user_learning.level_reason`) quando existe, senão a estimativa
      do motor (que nomeia a condição que faltou);
    - `source`: a origem da faixa atual (`placement`/`onboarding`/
      `manual`/`adaptive`) — `manual` significa motor adaptativo PAUSADO;
    - `support_level` + `support_adjustment`: o nível de apoio vigente e
      as ações que o plano do dia seguinte aplica (plateau);
    - `history`: as entradas de `level_history_json` (append-only);
    - `evidence`: a evidência lida (sessões elegíveis, accuracy da
      bateria fechada com o denominador visível, retenção 7d e o `n` da
      coorte, a sondagem e o derive das unidades da faixa).

    NÃO reavalia, NÃO promove, NÃO rebaixa: a faixa mostrada é a que
    já foi decidida (pelo `plan/finish` → `app.level.evaluate_session`).
    """
    user_id = int(current_user["id"])
    perfil = _perfil_de_faixa(user_id)
    estimativa = level.estimate_band(user_id)
    evidencia_motor = estimativa.get("evidence") or {}

    sessoes = _sessoes_do_aluno(user_id)
    tentativas = _tentativas_do_aluno(user_id)

    # Reuso da lógica de `app/scoring.py` (nada reimplementado aqui):
    # elegibilidade (regra 7), retenção a 7 dias (regra 10), taxa de
    # acerto com denominador (regra 6) e derive de unidade (regra 12).
    elegiveis = scoring.eligible_sessions(sessoes, tentativas)
    retencao = scoring.retention_7d(user_id)
    taxa_acerto = scoring.evidence_rate(tentativas)

    bateria = evidencia_motor.get("bateria_sessao_avaliada") or {}
    # Regra 6: a taxa de acerto só é EXIBIDA com denominador
    # (`n >= EVIDENCE_MIN_ITEMS_FOR_RATE`); abaixo disso é `null`
    # ("ainda não há evidência suficiente"), NUNCA 0. O denominador
    # (`bateria_itens`/`bateria_acertos`) continua visível.
    itens_bateria = int(bateria.get("itens") or 0)
    accuracy = (
        bateria.get("accuracy")
        if itens_bateria >= scoring.EVIDENCE_MIN_ITEMS_FOR_RATE
        else None
    )
    fonte = perfil.get("level_source")
    nivel_persistido = perfil.get("nivel")
    historico = _historico_de_faixa(perfil.get("level_history_json"))

    # Faixa anterior = a faixa de onde a ÚLTIMA mudança veio (o
    # histórico é append-only e nunca reescreve a entrada anterior).
    nivel_anterior = estimativa.get("nivel_anterior") or nivel_persistido
    if historico:
        anterior = historico[-1].get("from")
        if anterior:
            nivel_anterior = anterior

    # O `reason` mostrado é o da ÚLTIMA decisão gravada (o que o aluno
    # leu da última vez) — com a PAUSA manual nomeada quando o motor
    # adaptativo está desligado. Sem `level_reason` gravado, é a
    # estimativa do motor (que nomeia a condição que faltou).
    reason = perfil.get("level_reason") or estimativa.get("reason") or ""
    if fonte == "manual":
        motivo = level.MOTIVO_PAUSA_MANUAL
        if motivo not in reason:
            reason = f"{motivo} ({reason})" if reason else motivo
    elif _faixa_pendente_de_reavaliacao(sessoes, elegiveis):
        # Faixa ainda não reavaliada desde a última sessão ELEGÍVEL
        # encerrada: o GET é um espelho, ele não dispara a reavaliação
        # (que é do `plan/finish` → `app.level.evaluate_session`).
        nota = (
            "faixa ainda não reavaliada desde a última sessão encerrada: "
            "a reavaliação acontece no encerramento da sessão"
        )
        reason = f"{reason} ({nota})" if reason else nota

    return {
        "nivel": nivel_persistido,
        "nivel_anterior": nivel_anterior,
        "confidence": estimativa.get("confidence"),
        "level_confidence": perfil.get("level_confidence"),
        "reason": reason,
        "source": fonte,
        "support_level": perfil.get("support_level"),
        "support_adjustment": estimativa.get("support_adjustment"),
        "history": historico,
        "placement_taken_at": perfil.get("placement_taken_at"),
        "level_updated_at": perfil.get("level_updated_at"),
        "evidence": {
            "sessions_elegiveis": len(elegiveis),
            "accuracy": accuracy,
            "bateria_itens": itens_bateria,
            "bateria_acertos": bateria.get("acertos"),
            "retention_7d": retencao.get("rate"),
            "retention_n": retencao.get("n"),
            "retention_answered": retencao.get("answered"),
            "taxa_acerto": taxa_acerto,
            "sondagem": evidencia_motor.get("sondagem"),
            "condicoes": evidencia_motor.get("condicoes"),
            "faltando": evidencia_motor.get("faltando"),
            "plateau": evidencia_motor.get("plateau"),
            "feature_alvo": evidencia_motor.get("feature_alvo"),
            "decisao": estimativa.get("decisao"),
            "janela_promocao": evidencia_motor.get("janela_promocao"),
            "unidades": _derive_de_unidades(nivel_persistido, tentativas),
        },
    }


# ---------------------------------------------------------------------------
# (todo 7) O CICLO DO PLANO — as rotas publicas do plano e dos passos
# ---------------------------------------------------------------------------
#
# Este bloco fixa o contrato do todo 7:
#
# - `GET /api/learning/placement/tasks` → as 8 tarefas de
#   `app.curriculum.placement_tasks()`, SEM `answer` e SEM `keywords`,
#   cada uma com `gloss_pt` (regra 19: o gabarito nao sai do servidor);
# - `GET /api/learning/units` → as 34 unidades com `id`, `nivel`,
#   `titulo`, `can_do` e `status` DERIVADO (`nao_iniciada`|
#   `em_andamento`|`dominada`) via `app.scoring.unit_mastery`;
# - `GET /api/learning/units/{unit_id}/steps` → a escada de 4 passos
#   SEM `answer_key`/`keywords`/`expected_word`;
# - `GET /api/learning/plan/today` → o plano do dia (`app.plan`),
#   aceitando `?unit_id=` (a unidade ESCOLHIDA pelo aluno); o `?date=`
#   NAO EXISTE (o plano e so de hoje);
# - `GET /api/learning/plan/current` → a sessao/assignment ATIVA (o
#   payload do item ativo e da lista atribuida). **GET DE LEITURA**:
#   nenhum INSERT em `attempts`, cursor e degrau intactos;
# - `POST /api/learning/plan/start` → abre (ou recupera, idempotente)
#   a sessao do dia. E o DONO da `occurrence_id` (uma por item
#   atribuido);
# - `POST /api/learning/plan/finish` → encerra a sessao. O ESTADO E DO
#   SERVIDOR (`encerrada` com entrega / `abandonada` sem) e o
#   encerramento + a reavaliacao da faixa sao ATOMICOS (regra 17);
# - `POST /api/learning/plan/skip` → pula o item ATIVO (exatamente 1
#   posicao), sem gravar evidencia, sem tocar `status` e sem reavaliar.
#
# Regras que NUNCA sao violadas aqui:
#
# - toda rota exige `Depends(get_current_user)`;
# - o `user_id` vem da SESSAO, nunca do payload;
# - o `plan_id` e um hash opaco: um `plan_id` alheio ou desatualizado
#   recebe **409 `reason='plano_desatualizado'`** (o 404 fica reservado
#   a `session_id`/`opportunity_id` ALHEIAS);
# - o `unit_id` divergente da tarefa `new` CONGELADA recebe **409
#   `reason='unidade_conflitante'`** (motivo DISTINTO do
#   `plano_desatualizado` — o retry automatico do CTA so vale para o
#   segundo);
# - o gabarito (`answer_key`/`keywords`/`expected_word`) NUNCA sai;
# - nenhum `datetime.now()` direto: o relogio e injetavel (`now=`,
#   padrao `db._now_arg`).
#
# Relogio: `now=None` → `db._now_arg(None)` (UTC do servidor).

# Motivos de recusa (409) do ciclo do plano. São ESTÁVEIS: o cliente
# decide o retry por eles (o retry automatico vale SO para
# `plano_desatualizado`).
RAZAO_PLANO_DESATUALIZADO = "plano_desatualizado"
RAZAO_UNIDADE_CONFLITANTE = "unidade_conflitante"
RAZAO_ITEM_NAO_ATIVO = "item_nao_ativo"
RAZAO_SESSAO_ENCERRADA = "sessao_encerrada"

# Marcadores gravados no `assignment_json` pelo `skip`.
MARCADOR_PULADO = "pulado"
MARCADOR_PULADO_COM_EVIDENCIA = "pulado_com_evidencia"
MARCADOR_CONCLUIDO = "concluido"

# Estados de reparo derivados pelo `plan/current` (por OCORRENCIA).
REPARO_NENHUM = "nenhum"
REPARO_PENDENTE = "pendente"
REPARO_RESOLVIDO = "resolvido"


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


class PlanStartRequest(BaseModel):
    """`POST /api/learning/plan/start` — `{plan_id, unit_id?}`.

    O `unit_id` é OPCIONAL: quando vem, o servidor RECALCULA o plano do
    dia com aquela unidade como a tarefa `new` e valida o `plan_id`
    contra ESSE plano (o `plan_id` devolvido por
    `GET /api/learning/plan/today?unit_id=<id>` é o dele).
    """

    plan_id: str
    unit_id: str | None = None


class PlanFinishRequest(BaseModel):
    """`POST /api/learning/plan/finish` — SÓ `{session_id}`.

    O `status`/`outcome` é do SERVIDOR: um campo enviado pelo cliente
    é IGNORADO (e a divergência fica registrada no log da recusa).
    """

    session_id: int


class PlanSkipRequest(BaseModel):
    """`POST /api/learning/plan/skip` — `{session_id, occurrence_id}`.

    A `occurrence_id` é do item ATIVO: um `occurrence_id` de outro item
    é recusado com 409 `reason='item_nao_ativo'` e nada é gravado.
    """

    session_id: int
    occurrence_id: str


# ---------------------------------------------------------------------------
# Helpers de leitura (TOLERANTES — nunca levantam por dado sujo)
# ---------------------------------------------------------------------------


def _relogio_do_servidor() -> datetime:
    """O relógio INJETÁVEL do servidor (default: `db._now_arg(None)`).

    Nenhuma rota temporal chama `datetime.now()` direto: o instante
    entra por aqui (o mesmo padrão de `app/db.py:_now_arg`). Os testes
    congelam o relógio sobrescrevendo esta função (ou o parametro
    `now=` das funções internas).
    """
    return db._now_arg(None)


def _agora(now=None) -> datetime:
    """Instante com fuso (injetável; default `db._now_arg`)."""
    return db._now_arg(now)


def _dia_local(momento: datetime) -> str:
    """Dia local do app (`America/Sao_Paulo`) — o mesmo do motor."""
    return plan._dia_local(momento)


def _conflito(reason: str, mensagem: str):
    """Recusa 409 com `reason` ESTÁVEL no corpo."""
    raise HTTPException(
        status_code=409,
        detail={"reason": reason, "message": mensagem},
    )


def _nao_encontrado(mensagem: str = "Não encontrado"):
    raise HTTPException(status_code=404, detail=mensagem)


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


def _detalhes(linha: Any) -> dict:
    """`details_json` da tentativa (parseado, tolerante)."""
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


# ---------------------------------------------------------------------------
# (a) Placement — as 8 tarefas, SEM gabarito
# ---------------------------------------------------------------------------


@router.get("/learning/placement/tasks")
def learning_placement_tasks(current_user: dict = Depends(get_current_user)):
    """As 8 tarefas do placement (`p1`..`p8`), SEM `answer`/`keywords`.

    Fonte ÚNICA: `app.curriculum.placement_tasks()` (o currículo é a
    fonte — o array duplicado no JS sai no todo 18). Cada item traz o
    `gloss_pt` (o enunciado em português para o aluno).
    """
    return curriculum.placement_tasks()


# ---------------------------------------------------------------------------
# (b)/(c) Unidades e passos
# ---------------------------------------------------------------------------


@router.get("/learning/units")
def learning_units(current_user: dict = Depends(get_current_user)):
    """As 34 unidades com o status DERIVADO (`unit_mastery`).

    O status NUNCA vem de `learning_sessions.status` (regra 12: fim de
    sessão ≠ unidade dominada) — é o derive de `app.scoring`.
    """
    user_id = int(current_user["id"])
    tentativas = _tentativas_do_aluno(user_id)
    unidades = []
    for unidade in curriculum.all_units():
        derive = scoring.unit_mastery(unidade["id"], tentativas)
        unidades.append(
            {
                "id": unidade["id"],
                "nivel": unidade["nivel"],
                "titulo": unidade["titulo"],
                "can_do": unidade["can_do"],
                "status": derive.get("status"),
                "motivo": derive.get("motivo"),
                "faltam": list(derive.get("faltam") or []),
            }
        )
    return {"units": unidades}


@router.get("/learning/units/{unit_id}/steps")
def learning_unit_steps(
    unit_id: str, current_user: dict = Depends(get_current_user)
):
    """A escada de 4 passos da unidade, SEM gabarito (regra 19).

    O gabarito (`answer_key`/`keywords`/`expected_word`) vive só no
    currículo (o servidor) — o endpoint público devolve os itens SEM
    ele (`app.curriculum.public_steps`).
    """
    try:
        passos = curriculum.unit_steps(unit_id)
    except (curriculum.UnknownUnitError, KeyError, ValueError):
        _nao_encontrado("unidade inexistente no currículo")
    return {
        "unit_id": unit_id,
        "steps": curriculum.public_steps(passos),
    }


# ---------------------------------------------------------------------------
# (d) O plano de hoje
# ---------------------------------------------------------------------------


def _plano_do_dia(user_id: int, unit_id: str | None, now=None) -> dict:
    """Monta o plano do dia (o motor) — SEM GRAVAR NADA."""
    try:
        return plan.build_today_plan(user_id, now=now, unit_id=unit_id)
    except plan.PlanDomainError as exc:
        raise HTTPException(
            status_code=422,
            detail={"reason": exc.reason, "message": str(exc)},
        )


@router.get("/learning/plan/today")
def learning_plan_today(
    unit_id: str | None = None,
    current_user: dict = Depends(get_current_user),
):
    """O plano de hoje (`app.plan.build_today_plan`).

    Aceita `?unit_id=<id>`: o plano montado PARA AQUELA unidade (a
    escolha do aluno dentro da faixa atual — todo 4 (i4)). O `?date=`
    NÃO EXISTE: o plano é só de hoje.

    É um GET **SOMENTE LEITURA**: o seeding do SRS NÃO acontece aqui
    (regra do todo 11 (f0)) — o produtor do seeding é o `plan/start`.
    """
    user_id = int(current_user["id"])
    plano = _plano_do_dia(user_id, unit_id, now=_relogio_do_servidor())
    return plan.public_plan(plano)


# ---------------------------------------------------------------------------
# (f4) A `occurrence_id` — o dono é o `plan/start`
# ---------------------------------------------------------------------------


def _novo_occurrence_id() -> str:
    """`occurrence_id` opaca e única (o mesmo `item_id` pode aparecer em
    `repeat` e em `new` — e são DUAS ocorrências distintas)."""
    return f"occ-{uuid.uuid4().hex}"


def _com_occurrences(itens: list[dict]) -> list[dict]:
    """Devolve os itens com a sua `occurrence_id` (uma por item)."""
    saida = []
    for item in itens or []:
        if not isinstance(item, dict):
            continue
        copia = dict(item)
        copia["occurrence_id"] = _novo_occurrence_id()
        saida.append(copia)
    return saida


# ---------------------------------------------------------------------------
# (f)/(i2) O `plan/start`
# ---------------------------------------------------------------------------


def _unidade_congelada(assignment: dict) -> str:
    """A unidade da TAREFA `new` CONGELADA no assignment.

    NUNCA a unidade do cursor (`learning_sessions.unit_id` muda a cada
    item executado — o todo 8 (g) grava o item em execução).
    """
    if not isinstance(assignment, dict):
        return ""
    congelada = assignment.get("unidade_alvo")
    if congelada:
        return str(congelada)
    itens = assignment.get("itens")
    if not isinstance(itens, list):
        return ""
    for item in itens:
        if not isinstance(item, dict):
            continue
        if str(item.get("kind") or "") == "new":
            return str(item.get("unit_id") or "")
    return ""


def _sessao_de_plano_do_dia(user_id: int, plan_date: str):
    """A sessão de plano do dia (a mais recente), ou None."""
    with db.get_connection() as conn:
        return conn.execute(
            "SELECT id, user_id, status, unit_id, step_id, assignment_json,"
            " plan_date, plan_id FROM learning_sessions"
            " WHERE user_id = ? AND plan_date = ? AND plan_id IS NOT NULL"
            " ORDER BY id DESC LIMIT 1",
            (int(user_id), str(plan_date)),
        ).fetchone()


def _sessao_de_plano_aberta(user_id: int):
    """A sessão de plano ABERTA (`em_andamento`) mais recente, ou None."""
    return db.get_active_plan_session(user_id)


def _assignment_da_sessao(sessao) -> dict:
    """`assignment_json` da sessão (dict tolerante)."""
    return db.assignment_do_plano(sessao)


def _gravar_assignment(
    conn, user_id: int, plan_id: str, plan_date: str, assignment: dict, agora_iso: str
) -> int:
    """Grava a sessão do dia com o assignment CONGELADO.

    O `plan_id` preenchido é o que DISTINGUE a sessão de plano da
    sessão de chat (regra 12/17).

    REAPROVEITAÇÃO (reparo do D1/D2): a sessão existente só é
    **reaproveitada** quando ela está ABERTA (`status='em_andamento'`) —
    é o caso da idempotência (o re-POST com o MESMO `plan_id` devolve a
    MESMA `session_id`). Uma sessão **encerrada**/`abandonada` NUNCA é
    sobrescrita: o `plan/start` cria uma sessão NOVA (INSERT).

    Por que: o `assignment_json` da sessão encerrada é o REGISTRO do
    dia — as `occurrence_id` que as evidências gravadas referenciam. Se
    ele fosse sobrescrito, a evidência ficaria ÓRFA (a `occurrence_id`
    não existiria mais em nenhuma sessão) e o `repair_state`/`rung`,
    derivados por `(user_id, session_id, occurrence_id)`, deixariam de
    ser reconstruíveis depois de um reload (todo 7 (g)).
    """
    corpo = json.dumps(assignment, ensure_ascii=False, sort_keys=True)
    linha = conn.execute(
        "SELECT id, status FROM learning_sessions"
        " WHERE user_id = ? AND plan_date = ? AND plan_id IS NOT NULL"
        " AND status = 'em_andamento'"
        " ORDER BY id DESC LIMIT 1",
        (int(user_id), str(plan_date)),
    ).fetchone()
    if linha is None:
        # INSERT de uma sessão NOVA (nunca UPDATE de uma encerrada).
        cur = conn.execute(
            "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
            " atualizado_em, status, unit_id, step_id, assignment_json,"
            " plan_date, plan_id) VALUES (?, ?, ?, ?, 'em_andamento', ?, ?, ?, ?, ?)",
            (
                int(user_id),
                f"plano {plan_date}",
                agora_iso,
                agora_iso,
                assignment.get("unit_id"),
                assignment.get("step_id"),
                corpo,
                str(plan_date),
                str(plan_id),
            ),
        )
        return int(cur.lastrowid)
    session_id = int(linha["id"])
    conn.execute(
        "UPDATE learning_sessions SET assignment_json = ?, plan_date = ?,"
        " plan_id = ?, unit_id = ?, step_id = ?, atualizado_em = ?"
        " WHERE id = ? AND user_id = ?",
        (
            corpo,
            str(plan_date),
            str(plan_id),
            assignment.get("unit_id"),
            assignment.get("step_id"),
            agora_iso,
            session_id,
            int(user_id),
        ),
    )
    return session_id


@router.post("/learning/plan/start")
def learning_plan_start(
    payload: PlanStartRequest,
    current_user: dict = Depends(get_current_user),
):
    """Abre (ou recupera) a sessão do dia — a DONA da `occurrence_id`.

    ORDEM FIXA (todo 7 (i2)):

    1. o ROLLOVER fecha a sessão velha (a de ontem, ainda
       `em_andamento`) e **COMMITA** o encerramento;
    2. só então o `plan_id` recebido é validado contra o plano
       RECALCULADO (depois da reavaliacao da faixa — o fechamento pode
       mudar a faixa e, com ela, o plano);
    3. se o `plan_id` NÃO bater → **409 `reason='plano_desatualizado'`**
       e **NENHUMA** sessao nova e criada — o encerramento anterior e
       PRESERVADO (a janela consumida e irreversivel por design);
    4. se bater → a sessao e gravada (com a `occurrence_id` de cada
       item) e devolvida.

    IDEMPOTENCIA: um re-POST com o MESMO `plan_id` E a MESMA `unit_id`
    devolve a MESMA `session_id` e nao cria outra linha. Se o
    `unit_id` divergir da tarefa `new` CONGELADA → **409
    `reason='unidade_conflitante'`** (motivo DISTINTO do
    `plano_desatualizado` — o cliente nao retenta sozinho).

    SESSAO FECHADA (reparo do D4/D5/D6/D7): o `plan/start` NUNCA
    devolve uma sessao `encerrada`/`abandonada` como se fosse
    utilizavel — o `200` significa sempre "a sessao esta ABERTA" (a
    distincao do `plan_id` preenchido e da sessao de CHAT). Uma sessao
    do dia que ja foi encerrada/abandonada nao e reaproveitada: o
    `plan_id` do dia nao bate mais com o plano recalculado → **409
    `plano_desatualizado`** → o cliente recarrega o plano → chama de
    novo com o `plan_id` NOVO → ai sim uma sessao NOVA `em_andamento` e
    criada (a encerrada continua intacta — regra 17).
    """
    user_id = int(current_user["id"])
    agora = _relogio_do_servidor()
    agora_iso = agora.isoformat()
    plan_date = _dia_local(agora)

    # (1) ROLLOVER — confirmado e COMMITADO ANTES de validar o plan_id.
    _encerra_sessoes_stale(user_id, agora, agora_iso)

    # (2) O plano RECALCULADO (a unidade escolhida entra no motor).
    plano = _plano_do_dia(user_id, payload.unit_id, now=agora)
    plan_id_do_dia = str(plano.get("plan_id") or "")
    plan_date_do_dia = str(plano.get("plan_date") or plan_date)

    # (3) Uma sessao ABERTA (concorrente ou de hoje) — a comparacao usa
    # a tarefa `new` CONGELADA, nunca a unidade do cursor.
    sessao = _sessao_de_plano_do_dia(user_id, plan_date_do_dia)
    sessao_aberta = sessao is not None and str(sessao["status"]) == "em_andamento"
    if sessao_aberta:
        assignment = _assignment_da_sessao(sessao)
        unidade_congelada = _unidade_congelada(assignment)
        if (
            payload.unit_id
            and unidade_congelada
            and payload.unit_id != unidade_congelada
        ):
            # (i) A UNIDADE divergiu → 409 `unidade_conflitante` (o
            # cliente NAO retenta sozinho: oferece "Encerrar a atual e
            # comecar outra"). A sessao existente NAO e trocada.
            _conflito(
                RAZAO_UNIDADE_CONFLITANTE,
                "há uma sessão de plano aberta para outra unidade: "
                "encerre a atual antes de começar outra",
            )
        if str(sessao["plan_id"] or "") == str(payload.plan_id or ""):
            # IDEMPOTENTE: o MESMO `plan_id` (e a MESMA `unit_id`) →
            # a MESMA `session_id`, sem criar outra linha.
            return _payload_da_sessao(sessao, assignment, agora)

    # (4) O plan_id NAO bate com o plano recalculado → 409.
    #
    # A validação do `plan_id` acontece SEMPRE aqui — DEPOIS do
    # rollover (que já foi COMMITADO) e ANTES de qualquer devolução de
    # 200 (todo 7 (i2)/(9h1)). Uma sessão do dia que já foi ENCERRADA
    # ou ABANDONADA nao é reaproveitada: o `plan_id` do dia não bate
    # mais com o plano recalculado (o plano do dia já foi executado) e
    # o cliente recebe **409 `plano_desatualizado`** → recarrega
    # `GET /api/learning/plan/today` → chama de novo com o `plan_id`
    # NOVO → aí sim uma sessão NOVA `em_andamento` é criada (a
    # encerrada continua intacta — a janela consumida é irreversível,
    # regra 17).
    if str(payload.plan_id or "") != plan_id_do_dia:
        _conflito(
            RAZAO_PLANO_DESATUALIZADO,
            "o plano mudou: recarregue GET /api/learning/plan/today e refaça a operação",
        )

    # (5) Grava a sessao com a `occurrence_id` de cada item + o seeding
    # curado da unidade alvo (todo 11 (f0) — o produtor do seeding).
    assignment = _assignment_com_occurrences(plano)
    unidade_alvo = _unidade_congelada(assignment) or str(plano.get("unidade_alvo") or "")
    with _escrita() as conn:
        session_id = _gravar_assignment(
            conn, user_id, plan_id_do_dia, plan_date_do_dia, assignment, agora_iso
        )
        if unidade_alvo:
            db.seed_unit_vocab(user_id, unidade_alvo, now=agora, conn=conn)
    sessao = db.get_plan_session(user_id, session_id)
    return _payload_da_sessao(sessao, assignment, agora)


def _assignment_com_occurrences(plano: dict) -> dict:
    """O assignment do plano COM a `occurrence_id` de cada item.

    A lista de itens atribuídos é a ACHATADA (itens de topo + sub
    itens): cada item atribuído tem a sua própria ocorrência.
    """
    itens = plano.get("itens") or []
    atribuidos: list[dict] = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        sub_itens = item.get("sub_itens")
        if isinstance(sub_itens, list) and sub_itens:
            atribuidos.extend(dict(sub) for sub in sub_itens if isinstance(sub, dict))
        else:
            atribuidos.append(dict(item))
    atribuidos = _com_occurrences(atribuidos)
    assignment = {
        "plan_id": str(plano.get("plan_id") or ""),
        "plan_date": str(plano.get("plan_date") or ""),
        "unidade_alvo": plano.get("unidade_alvo"),
        "itens": atribuidos,
    }
    primeiro = atribuidos[0] if atribuidos else {}
    assignment["unit_id"] = primeiro.get("unit_id")
    assignment["step_id"] = primeiro.get("step_id")
    assignment["cursor"] = 0
    return assignment


# ---------------------------------------------------------------------------
# (g) O `plan/current` — GET de LEITURA
# ---------------------------------------------------------------------------


def _itens_publicos(itens: list[dict]) -> list[dict]:
    """Os itens atribuídos SEM o gabarito (regra 19)."""
    saida = []
    for item in itens or []:
        if not isinstance(item, dict):
            continue
        saida.append(curriculum.public_item(item))
    return saida


def _indice_do_ativo(assignment: dict) -> int:
    """A POSIÇÃO do item ativo (o cursor é um índice, nunca um step_id).

    O `item_ativo_do_assignment` do `app/db.py` resolve o item ativo
    (com o cursor persistido ou, na ausência dele, o primeiro item não
    pulado); aqui devolve o ÍNDICE desse item na lista.
    """
    itens = assignment.get("itens") if isinstance(assignment, dict) else None
    if not isinstance(itens, list) or not itens:
        return -1
    ativo = db.item_ativo_do_assignment(assignment)
    if ativo is None:
        return -1
    occurrence = ativo.get("occurrence_id")
    for indice, item in enumerate(itens):
        if isinstance(item, dict) and occurrence and item.get("occurrence_id") == occurrence:
            return indice
    return 0


def _repair_state(user_id: int, session_id: int, occurrence_id: str | None) -> str:
    """O estado de reparo da OCORRÊNCIA (derivado do estado gravado).

    - `pendente`: a ocorrência já tem uma evidência `verificada` ERRADA
      e nenhum reparo valido depois;
    - `resolvido`: existe, para a MESMA ocorrência, uma evidência de
      reparo com `evidence_state='verificada'` E `score >= 1.0` (as DUAS
      condicoes sao obrigatorias — uma evidencia `desconhecida` nunca
      resolve o reparo);
    - `nenhum`: nos demais casos.
    """
    if not occurrence_id:
        return REPARO_NENHUM
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, evidence_state, acertos, total, details_json,"
            " repair_of FROM attempts"
            " WHERE user_id = ? AND session_id = ? AND occurrence_id = ?"
            " ORDER BY id ASC",
            (int(user_id), int(session_id), str(occurrence_id)),
        ).fetchall()
    errada = False
    for linha in linhas:
        estado = str(_valor(linha, "evidence_state") or "")
        if estado != "verificada":
            continue
        score = _score_da_linha(linha)
        eh_reparo = _valor(linha, "repair_of") is not None
        if eh_reparo:
            if score >= 1.0:
                return REPARO_RESOLVIDO
        elif score < 1.0:
            errada = True
    return REPARO_PENDENTE if errada else REPARO_NENHUM


def _rung_do_ladder(user_id: int, session_id: int, occurrence_id: str | None) -> int:
    """O degrau do ladder da ocorrência (0 quando ainda nao ha degrau)."""
    if not occurrence_id:
        return 0
    try:
        estado = errors.get_ladder_state(int(user_id), int(session_id), str(occurrence_id))
    except errors.LadderDomainError:
        return 0
    if not estado:
        return 0
    try:
        return int(estado.get("rung") or 0)
    except (TypeError, ValueError):
        return 0


def _payload_da_sessao(sessao, assignment: dict, agora: datetime) -> dict:
    """O payload publico da sessao de plano (o `plan/current`).

    O `session_id` e o `step_id` de partida ficam no NIVEL DE TOPO (o
    `plan/start` os devolve assim) e a sessao completa vem em
    `sessao` (o `plan/current` expoe o estado do reload).
    """
    if sessao is None:
        return {
            "sessao": None,
            "itens": [],
            "item_ativo": None,
            "cursor": None,
            "session_id": None,
            "step_id": None,
        }
    session_id = int(sessao["id"])
    user_id = int(sessao["user_id"])
    itens = assignment.get("itens") if isinstance(assignment, dict) else []
    if not isinstance(itens, list):
        itens = []
    indice = _indice_do_ativo(assignment)
    ativo = itens[indice] if 0 <= indice < len(itens) else None
    plan_date = str(_valor(sessao, "plan_date") or "")
    stale = bool(plan_date) and plan_date < _dia_local(agora)
    step_id = _valor(sessao, "step_id")
    if not step_id and isinstance(ativo, dict):
        step_id = ativo.get("step_id")
    return {
        "session_id": session_id,
        "step_id": step_id,
        "plan_id": _valor(sessao, "plan_id"),
        "plan_date": plan_date,
        "sessao": {
            "session_id": session_id,
            "plan_id": _valor(sessao, "plan_id"),
            "plan_date": plan_date,
            "status": str(_valor(sessao, "status") or ""),
            "unit_id": _valor(sessao, "unit_id"),
            "step_id": _valor(sessao, "step_id"),
            "stale": stale,
        },
        "itens": _itens_publicos(itens),
        "cursor": indice if indice >= 0 else None,
        "item_ativo": _payload_do_item_ativo(ativo, user_id, session_id),
    }


def _payload_do_item_ativo(
    ativo: dict | None, user_id: int, session_id: int
) -> dict | None:
    """O item ATIVO (payload publico) + o estado de reparo + o degrau."""
    if not isinstance(ativo, dict):
        return None
    publico = curriculum.public_item(ativo)
    occurrence = ativo.get("occurrence_id")
    publico["occurrence_id"] = occurrence
    publico["repair_state"] = _repair_state(user_id, session_id, occurrence)
    publico["rung"] = _rung_do_ladder(user_id, session_id, occurrence)
    return publico


@router.get("/learning/plan/current")
def learning_plan_current(current_user: dict = Depends(get_current_user)):
    """A sessao/assignment ATIVA (para retomar depois do reload).

    **GET DE LEITURA**: nenhum INSERT em `attempts`, nenhuma alteracao
    do cursor, nenhum degrau gravado — o estado de reparo e o degrau
    sao EXPOSTOS, nunca escritos.
    """
    user_id = int(current_user["id"])
    agora = _relogio_do_servidor()
    sessao = _sessao_de_plano_aberta(user_id)
    if sessao is None:
        return {
            "sessao": None,
            "itens": [],
            "item_ativo": None,
            "cursor": None,
            "session_id": None,
            "step_id": None,
        }
    assignment = _assignment_da_sessao(sessao)
    return _payload_da_sessao(sessao, assignment, agora)


# ---------------------------------------------------------------------------
# (h) O `plan/finish` — ATOMICO (regra 17)
# ---------------------------------------------------------------------------


def _tem_entrega(user_id: int, session_id: int) -> bool:
    """Houve ENTREGA nesta sessao?

    Qualquer evidencia gravada COM o `session_id` da sessao conta —
    inclusive a do canal SRS (a rota de revisao grava a evidencia com
    o `session_id` da sessao do dia).
    """
    with db.get_connection() as conn:
        linha = conn.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ? AND session_id = ?",
            (int(user_id), int(session_id)),
        ).fetchone()
    return int(linha["n"] or 0) > 0


def _gravar_status(conn, session_id: int, user_id: int, status: str, agora_iso: str):
    """Grava o `status` da sessao (o `band_evaluated_at` e do motor)."""
    conn.execute(
        "UPDATE learning_sessions SET status = ?, atualizado_em = ?"
        " WHERE id = ? AND user_id = ?",
        (str(status), agora_iso, int(session_id), int(user_id)),
    )


def finish_session(
    user_id: int,
    session_id: int,
    now=None,
    *,
    conn=None,
) -> dict:
    """O ÚNICO caminho de fechamento de sessao (regra 17).

    O `stale` (rollover) usa ESTA MESMA funcao — nao ha dois caminhos
    de fechamento.

    ORDENACAO FIXA (a que impede o consumo silencioso da janela):

    1. grava `learning_sessions.status='encerrada'` PRIMEIRO (a
       reavaliacao da faixa le o status da sessao — se ela ainda
       nao fosse `'encerrada'`, faria no-op e a janela seria consumida
       sem promocao);
    2. só entao chama `app.level.evaluate_session(user_id, session_id)`;
    3. o `band_evaluated_at` e gravado pelo motor, na MESMA transacao.

    Se a reavaliacao falhar, o ROLLBACK desfaz TUDO (inclusive o
    `status='encerrada'`) e a sessao CONTINUA ABERTA — o `plan/finish`
    pode ser reexecutado.

    `abandonada` (sem nenhum item executado) NAO reavalia a faixa.

    SESSAO DE CHAT (reparo do D3): o `plan/finish` só encerra uma
    sessao DE PLANO — uma sessao com `plan_id IS NULL` (a que o chat
    legado abre) NAO existe para o plano: **404**, nada gravado,
    `evaluate_session` NAO chamado e `band_evaluated_at` intacto. E o
    `plan_id` preenchido que distingue a sessao de plano da sessao de
    chat — nao o valor do `status` (as duas tem `em_andamento`).
    """
    agora = db._now_arg(now)
    agora_iso = agora.isoformat()
    with _escrita(conn) as c:
        sessao = c.execute(
            "SELECT id, user_id, status, plan_id, band_evaluated_at"
            " FROM learning_sessions"
            " WHERE id = ? AND user_id = ? AND plan_id IS NOT NULL",
            (int(session_id), int(user_id)),
        ).fetchone()
        if sessao is None:
            _nao_encontrado("sessão de plano inexistente para este usuário")
        status_atual = str(sessao["status"] or "")
        if status_atual in ("encerrada", "abandonada"):
            # Idempotente: a 2a chamada e no-op (a janela foi consumida).
            return {
                "session_id": int(session_id),
                "status": status_atual,
                "reavaliou": False,
                "avaliacao": None,
            }
        houve_entrega = _tem_entrega(user_id, session_id)
        status_novo = "encerrada" if houve_entrega else "abandonada"
        _gravar_status(c, int(session_id), int(user_id), status_novo, agora_iso)
        avaliacao = None
        reavaliou = False
        if houve_entrega:
            # A faixa e reavaliada NA MESMA transacao (regra 17).
            avaliacao = level.evaluate_session(
                int(user_id), int(session_id), now=agora, conn=c
            )
            reavaliou = True
        return {
            "session_id": int(session_id),
            "status": status_novo,
            "reavaliou": reavaliou,
            "avaliacao": avaliacao,
        }


@router.post("/learning/plan/finish")
def learning_plan_finish(
    payload: PlanFinishRequest,
    current_user: dict = Depends(get_current_user),
):
    """Encerra a sessao do dia e dispara UMA reavaliacao da faixa.

    O ESTADO E DO SERVIDOR: o request leva SO `{session_id}` — o
    servidor decide `encerrada` (houve entrega) ou `abandonada` (nenhum
    item executado). Um `status`/`outcome` enviado pelo cliente e
    IGNORADO.

    ATOMICO (regra 17): se a reavaliacao da faixa falhar, a sessao
    CONTINUA ABERTA (`status` inalterado, `band_evaluated_at`
    inalterado) e o `plan/finish` pode ser reexecutado.
    """
    user_id = int(current_user["id"])
    return finish_session(user_id, int(payload.session_id), now=_relogio_do_servidor())


# ---------------------------------------------------------------------------
# (i) O ROLLOVER — a sessao de ontem
# ---------------------------------------------------------------------------


def _encerra_sessoes_stale(user_id: int, agora: datetime, agora_iso: str) -> list[dict]:
    """Fecha as sessoes de plano ABERTAS de dias anteriores (rollover).

    O fechamento e CONFIRMADO (COMMITADO) ANTES de qualquer validacao
    do `plan_id` (todo 7 (i2)): se o `plan/start` rolar depois, o
    encerramento e PRESERVADO (a janela consumida e irreversivel).

    O status (`encerrada`/`abandonada`) e decidido pelo SERVIDOR
    (houve entrega ou nao) — o mesmo `finish_session` do `plan/finish`.
    """
    dia_hoje = _dia_local(agora)
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, user_id, status, plan_date, plan_id FROM learning_sessions"
            " WHERE user_id = ? AND plan_id IS NOT NULL AND status = 'em_andamento'",
            (int(user_id),),
        ).fetchall()
    encerradas = []
    for linha in linhas:
        plan_date = str(_valor(linha, "plan_date") or "")
        if not plan_date or plan_date >= dia_hoje:
            continue
        encerradas.append(
            finish_session(user_id, int(linha["id"]), now=agora)
        )
    return encerradas


# ---------------------------------------------------------------------------
# (i1b) O `plan/skip` — pula o item ATIVO
# ---------------------------------------------------------------------------


@router.post("/learning/plan/skip")
def learning_plan_skip(
    payload: PlanSkipRequest,
    current_user: dict = Depends(get_current_user),
):
    """Pula o item ATIVO do plano (exatamente 1 posicao).

    - a sessao precisa ser uma sessao de plano do usuario em
      `em_andamento` → senao **409 `reason='sessao_encerrada'`** (nada
      gravado, cursor intacto);
    - a `occurrence_id` precisa ser a do item ATIVO → senao **409
      `reason='item_nao_ativo'`** (nada gravado, o cursor NAO avanca);
    - o item ativo e marcado como `pulado` / `pulado_com_evidencia` /
      `concluido` (conforme a evidencia do item) e o cursor avanca
      EXATAMENTE 1 posicao, em transacao propria.

    O `skip` NAO grava evidencia, NAO toca `learning_sessions.status` e
    NAO dispara reavaliacao de faixa.
    """
    user_id = int(current_user["id"])
    agora = _relogio_do_servidor()
    agora_iso = agora.isoformat()
    with _escrita() as conn:
        sessao = conn.execute(
            "SELECT id, user_id, status, unit_id, step_id, assignment_json,"
            " plan_date, plan_id FROM learning_sessions"
            " WHERE id = ? AND user_id = ? AND plan_id IS NOT NULL",
            (int(payload.session_id), int(user_id)),
        ).fetchone()
        if sessao is None:
            _nao_encontrado("sessão de plano inexistente para este usuário")
        if str(sessao["status"] or "") != "em_andamento":
            _conflito(
                RAZAO_SESSAO_ENCERRADA,
                "a sessão do plano já foi encerrada",
            )
        assignment = db.assignment_do_plano(sessao)
        itens = assignment.get("itens")
        if not isinstance(itens, list) or not itens:
            _conflito(RAZAO_ITEM_NAO_ATIVO, "o plano não tem item ativo")
        indice = _indice_do_ativo(assignment)
        if indice < 0 or indice >= len(itens):
            _conflito(RAZAO_ITEM_NAO_ATIVO, "o plano não tem item ativo")
        ativo = itens[indice]
        if str(ativo.get("occurrence_id") or "") != str(payload.occurrence_id or ""):
            _conflito(
                RAZAO_ITEM_NAO_ATIVO,
                "esta occurrence não é o item ativo do plano",
            )
        marcador = _marcador_do_skip(user_id, int(sessao["id"]), ativo)
        novo = dict(ativo)
        novo["status"] = marcador
        itens[indice] = novo
        assignment["itens"] = itens
        assignment["cursor"] = indice + 1
        corpo = json.dumps(assignment, ensure_ascii=False, sort_keys=True)
        conn.execute(
            "UPDATE learning_sessions SET assignment_json = ?, atualizado_em = ?"
            " WHERE id = ? AND user_id = ?",
            (corpo, agora_iso, int(sessao["id"]), int(user_id)),
        )
    return {
        "session_id": int(payload.session_id),
        "occurrence_id": str(payload.occurrence_id),
        "status": marcador,
        "cursor": indice + 1,
    }


def _marcador_do_skip(user_id: int, session_id: int, item: dict) -> str:
    """O marcador do item pulado (conforme a evidencia ja gravada).

    - `pulado`: o item NAO tem evidencia valida;
    - `pulado_com_evidencia`: tem uma evidencia `verificada` ERRADA (o
      aluno reparou ou nao — o `skip` nao apaga a evidencia);
    - `concluido`: tem uma evidencia `verificada` VALIDA (o reparo
      valido, `score >= 1.0`) — o passo nao pode aparecer como "nao
      entregue".
    """
    occurrence = item.get("occurrence_id")
    if not occurrence:
        return MARCADOR_PULADO
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT evidence_state, acertos, total, details_json"
            " FROM attempts"
            " WHERE user_id = ? AND session_id = ? AND occurrence_id = ?"
            " ORDER BY id ASC",
            (int(user_id), int(session_id), str(occurrence)),
        ).fetchall()
    tem_erro = False
    for linha in linhas:
        if str(_valor(linha, "evidence_state") or "") != "verificada":
            continue
        if _score_da_linha(linha) >= 1.0:
            return MARCADOR_CONCLUIDO
        tem_erro = True
    return MARCADOR_PULADO_COM_EVIDENCIA if tem_erro else MARCADOR_PULADO


# ---------------------------------------------------------------------------
# (todo 8) A API DE ATTEMPTS v2 — a evidencia amarrada a sessao e a prova
# ---------------------------------------------------------------------------
#
# Este bloco fixa o contrato do todo 8:
#
# - `POST /api/learning/attempts/v2` → grava a evidencia do item do
#   plano (canal de CURRICULO) e avanca o cursor na MESMA transacao;
# - `GET /api/learning/units/{unit_id}` → o DETALHE da unidade (status +
#   escada com o estado de cada passo).
#
# As REGRAS que fecham o contrato:
#
# - `kind`, `unit_id`, `step_id` e `evidence_state` NUNCA vem do cliente:
#   o servidor os DERIVA do `item_id` (via `app.curriculum`) e do TIPO
#   do item. A EXCECAO e a SONDAGEM: quando a OCORRENCIA ATIVA esta
#   marcada `kind='sondagem'`, o `kind` derivado e `'sondagem'` (pela
#   OCORRENCIA, nao pelo `item_id`) — o item da sondagem e um item
#   fechado da FAIXA SEGUINTE e derivar `verificada` faria a tentativa
#   entrar na bateria da faixa atual (regra 14 (d)/15);
# - divergencia do cliente -> o servidor IGNORA e registra em
#   `details_json` (nao e 422 — e o servidor exercendo autoridade);
# - `action` e OBRIGATORIO (`'texto'`|`'transcricao'`);
# - `action='texto'` COM `stt_proof_id` -> **422 `proof_not_allowed`**;
# - `action='transcricao'` SEM prova -> `desconhecida` (P5, nao recusa);
# - prova STT: valida -> aceita (classifica pelo TIPO do item,
#   `origin='fala'`); `text_hash` divergente -> `desconhecida` +
#   `edited=true`; ausente -> `desconhecida`; INFORMADA e INVALIDA ->
#   **422**; `confidence < 0.75` -> `desconhecida` (NUNCA 422);
# - `submission_id` OBRIGATORIO (<=64): reenvio da MESMA com o MESMO
#   payload -> 200 idempotente (1 linha); payload diferente ->
#   **409 `submission_id_conflitante`**;
# - o REPLAY vem ANTES das guardas de posicao e de sessao encerrada;
# - `session_id` alheio -> 404; `item_id` inexistente -> 422;
# - `item_id` do cliente != `item_id` da OCORRENCIA ATIVA ->
#   **409 `item_nao_ativo`**;
# - RESPOSTA ERRADA NAO AVANCA O CURSOR (g0d): grava `verificada`
#   com `score=0.0`, cursor intacto, e o ERRO CONTA no denominador da
#   bateria;
# - sessao `encerrada`/`abandonada` -> **409**, nada gravado;
# - `repair: true` sobre a ocorrencia ativa que JA tem evidencia
#   `verificada` errada -> grava com `repair_of` (COLUNA), nao avanca
#   cursor, nao recontabiliza a bateria, nao altera a retencao SRS e
#   move o degrau do ladder (so com resultado observavel).

# Motivos de recusa (estaveis — o cliente decide o retry por eles).
RAZAO_PROOF_NOT_ALLOWED = "proof_not_allowed"
RAZAO_PROVA_INVALIDA = "prova_invalida"
RAZAO_SUBMISSION_CONFLITANTE = "submission_id_conflitante"
RAZAO_REPARO_PENDENTE = "reparo_pendente"
RAZAO_REPARO_SEM_EVIDENCIA = "repair_sem_evidencia_anterior"

# As duas acoes de submissao (regra 16): o `action` NAO e prova de voz.
ACAO_TEXTO = "texto"
ACAO_TRANSCRICAO = "transcricao"
ACOES_SUBMISSAO = (ACAO_TEXTO, ACAO_TRANSCRICAO)

# Limite do `submission_id` (espelha o do `client_turn_id`).
SUBMISSION_ID_MAX = 64


class AttemptV2Request(BaseModel):
    """`POST /api/learning/attempts/v2` — a submissao do item do plano.

    O `occurrence_id` e OBRIGATORIO: e a chave do cursor no canal de
    itens de CURRICULO (o canal SRS usa o `opportunity_id` — dois
    canais, dois identificadores). O `item_id` e conferido contra o da
    ocorrencia ATIVA (nunca usado como gabarito).

    `kind`, `unit_id`, `step_id`, `evidence_state`, `acertos` e `total`
    NAO existem no contrato: se o cliente os mandar, sao lidos (para
    registrar a divergencia) e IGNORADOS.
    """

    session_id: int
    occurrence_id: str
    item_id: str
    response: str | None = None
    submission_id: str
    action: str
    stt_proof_id: str | None = None
    repair: bool = False
    # Campos que o cliente NAO pode declarar: se vierem, sao lidos
    # (para registrar a divergencia) e IGNORADOS.
    kind: str | None = None
    unit_id: str | None = None
    step_id: str | None = None
    evidence_state: str | None = None
    acertos: int | None = None
    total: int | None = None

    @field_validator("action")
    @classmethod
    def _check_action(cls, v):
        if str(v) not in ACOES_SUBMISSAO:
            raise ValueError(
                "action deve ser 'texto' ou 'transcricao' "
                "(a ação de submissão é declarada pelo cliente)"
            )
        return str(v)

    @field_validator("submission_id")
    @classmethod
    def _check_submission_id(cls, v):
        texto = str(v or "").strip()
        if not texto:
            raise ValueError("submission_id é obrigatório")
        if len(texto) > SUBMISSION_ID_MAX:
            raise ValueError(
                f"submission_id deve ter no máximo {SUBMISSION_ID_MAX} caracteres"
            )
        return texto

    @field_validator("occurrence_id", "item_id")
    @classmethod
    def _check_identificadores(cls, v):
        texto = str(v or "").strip()
        if not texto:
            raise ValueError("identificador obrigatório")
        return texto


def _recusa_422(reason: str, mensagem: str):
    """Recusa 422 com `reason` ESTAVEL no corpo."""
    raise HTTPException(
        status_code=422,
        detail={"reason": reason, "message": mensagem},
    )


def _digest_da_submissao(
    *,
    session_id: int,
    occurrence_id: str,
    item_id: str,
    response: str | None,
    action: str,
    stt_proof_id: str | None,
    repair: bool,
) -> str:
    """O digest da IDENTIDADE do payload (a chave do replay).

    Mesma semantica do `digest_bruto` do `app/scoring.py` (o `repair`
    ENTRA: mudar so o `repair` nao e replay). O servidor compara o
    digest gravado com o recalculado: igual -> replay idempotente
    (200); diferente -> **409 `submission_id_conflitante`**.
    """
    bruto = {
        "session_id": int(session_id),
        "occurrence_id": str(occurrence_id),
        "item_id": str(item_id),
        "response": response,
        "action": str(action),
        "stt_proof_id": stt_proof_id,
        "repair": bool(repair),
    }
    return hashlib.sha256(
        json.dumps(bruto, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _tentativa_existente(user_id: int, submission_id: str):
    """A tentativa ja gravada com a MESMA `submission_id` (ou None)."""
    with db.get_connection() as conn:
        return conn.execute(
            "SELECT * FROM attempts WHERE user_id = ? AND submission_id = ?",
            (int(user_id), str(submission_id)),
        ).fetchone()


def _evidencias_da_ocorrencia(user_id: int, session_id: int, occurrence_id: str) -> list:
    """As evidencias da ocorrencia (em ordem de id)."""
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT * FROM attempts"
            " WHERE user_id = ? AND session_id = ? AND occurrence_id = ?"
            " ORDER BY id ASC",
            (int(user_id), int(session_id), str(occurrence_id)),
        ).fetchall()
    return [dict(linha) for linha in linhas]


def _evidencia_errada(evidencias: list) -> dict | None:
    """A evidencia `verificada` ERRADA da ocorrencia (a do reparo).

    A evidencia ERRADA e a que NAO e um reparo (`repair_of IS NULL`) e
    tem `score < 1.0`. E ela que:
    - trava a submissao COMUM (409 `reparo_pendente`);
    - habilita o reparo (`repair: true`).
    """
    for linha in reversed(evidencias):
        if str(linha.get("evidence_state") or "") != "verificada":
            continue
        if linha.get("repair_of") is not None:
            continue
        if _score_da_linha(linha) < 1.0:
            return linha
    return None


def _reparo_resolvido(evidencias: list) -> bool:
    """Ha um reparo VALIDO (`verificada` E `score >= 1.0`)?"""
    for linha in evidencias:
        if linha.get("repair_of") is None:
            continue
        if str(linha.get("evidence_state") or "") != "verificada":
            continue
        if _score_da_linha(linha) >= 1.0:
            return True
    return False


def _derivacao_do_item(occurrence: dict) -> tuple[dict, str, str, str]:
    """Deriva `(item, kind, unit_id, step_id)` da OCORRENCIA ATIVA.

    A chave curada e a DA OCORRENCIA (o `item_id` do cliente so e
    conferido, nunca usado): e o que garante que o reparo compare
    contra a chave certa (checagem (iii-bis)).

    O `kind` derivado:
    - `'sondagem'` quando a OCORRENCIA esta marcada como sondagem (a
      sondagem e avaliada A PARTE — regra 14 (d)/15);
    - `'closed_item'` para um item FECHADO (`s1`/`s2`);
    - `'guided_production'` (`s3`) ou `'free_production'` (`s4`) para a
      producao.
    """
    unit_id = str(occurrence.get("unit_id") or "")
    step_id = str(occurrence.get("step_id") or "")
    item_id = str(occurrence.get("item_id") or "")
    item = curriculum.get_item(item_id) if item_id else None
    if item is None:
        _recusa_422(
            "item_invalido",
            f"item_id inexistente no currículo: {item_id!r}",
        )
    unit_id = str(item.get("unit_id") or unit_id)
    step_id = str(item.get("step_id") or step_id)
    tipo_item = str(item.get("kind") or "")
    if str(occurrence.get("kind") or "") == "sondagem":
        kind = "sondagem"
    elif tipo_item == "praticada":
        rotulo = str(step_id).rsplit("-", 1)[-1]
        kind = "guided_production" if rotulo == "s3" else "free_production"
    else:
        kind = "closed_item"
    return item, kind, unit_id, step_id


def _chave_curada_da_ocorrencia(occurrence: dict, item: dict) -> dict:
    """O item COM a chave curada da OCORRENCIA.

    A variante curta (`variante='curta'`, exigencia reduzida do
    plateau) congela a chave curta no `assignment_json`: e essa chave
    que a avaliacao usa (a variante curta e a DA OCORRENCIA, nao a do
    item do curriculo).
    """
    chave = dict(item)
    if str(occurrence.get("variante") or "") == "curta":
        for campo in ("item_type", "language", "answer_key", "keywords"):
            if campo in occurrence:
                chave[campo] = occurrence[campo]
    return chave


def _marcadores_da_ocorrencia(
    *,
    kind: str,
    item: dict,
    action: str,
    occurrence: dict,
    payload: AttemptV2Request,
) -> dict:
    """Os marcadores normativos do `details_json` (regra 16).

    NUNCA o gabarito, NUNCA a transcricao: so os marcadores
    (`origin`/`edited`/`confidence_low`/`sondagem`), o `action`, o
    `item_kind` e o REGISTRO da divergencia do cliente.
    """
    marcadores: dict = {
        "action": str(action),
        "item_kind": str(item.get("kind") or ""),
    }
    if kind == "sondagem":
        marcadores["sondagem"] = {
            "score": None,
            "evidence_state": None,
            "unit_id_sondada": str(occurrence.get("unit_id") or ""),
        }
    divergencias = {}
    for campo in ("kind", "unit_id", "step_id", "evidence_state", "acertos", "total"):
        enviado = getattr(payload, campo, None)
        if enviado is None:
            continue
        divergencias[campo] = enviado
    if divergencias:
        # O servidor exercendo autoridade: a divergencia fica
        # REGISTRADA (nao e erro 422).
        marcadores["divergencia_cliente"] = divergencias
    return marcadores


def _marcadores_da_prova(prova, response: str | None, action: str) -> dict:
    """Os marcadores da PROVA (regra 16): `origin`/`edited`/`confidence_low`.

    - prova valida e INTEGRA (o `text_hash` bate) + `action='transcricao'`
      -> `origin='fala'`;
    - texto EDITADO (`text_hash` divergente) -> `edited=True`;
    - `confidence < STT_MIN_CONFIDENCE` -> `confidence_low=True`.
    """
    marcadores: dict = {}
    if prova is None:
        return marcadores
    hash_gravado = str(prova["text_hash"] or "")
    editado = bool(hash_gravado) and hash_gravado != scoring.text_hash(response)
    if editado:
        marcadores["edited"] = True
    elif action == ACAO_TRANSCRICAO:
        marcadores["origin"] = "fala"
    confianca = prova["confidence"]
    if confianca is not None and float(confianca) < scoring.STT_MIN_CONFIDENCE:
        marcadores["confidence_low"] = True
    return marcadores


def _classificar_v2(*, kind: str, item: dict, action: str, prova, marcadores: dict) -> str:
    """O estado da evidencia (a TABELA DE PRECEDENCIA da regra 16).

    A classificacao segue o TIPO do item:
    - item FECHADO -> `verificada` + o score pela chave curada (a
      prova NAO impõe `praticada`);
    - item de PRODUCAO -> `praticada` (sem nota).
    E os REBAIXAMENTOS (P4/P5/P6) valem quando ha prova (ou quando o
    `action` e `transcricao` sem prova — P5).
    """
    tipo_item = str(item.get("kind") or "")
    confianca = None
    if prova is not None and prova["confidence"] is not None:
        confianca = float(prova["confidence"])
    return scoring.classify_evidence(
        kind,
        item_kind=tipo_item,
        action=action,
        confidence=confianca,
        edited=bool(marcadores.get("edited")),
        has_proof=prova is not None,
        delivered=True,
        confidence_low=bool(marcadores.get("confidence_low")),
    )


def _gravar_degrau_do_ladder(
    user_id: int,
    session_id: int,
    occurrence_id: str,
    item_id: str,
    evidence_state: str,
    score: float | None,
    conn=None,
) -> int:
    """Move o degrau do ladder da ocorrencia (todo 6 (d)).

    - reparo VALIDO (`verificada` E `score >= 1.0`) -> degrau 0;
    - reparo FALHO (`verificada` E `score < 1.0`) -> degrau +1;
    - `desconhecida` -> o degrau NAO se move (a evidencia nao
      demonstra reparo).

    A familia e a ATIVA da sessao (`app.errors.session_family`) — o
    degrau e por OCORRENCIA (regra 18).

    `conn=` (todo 8 (D2)): com a conexao do CHAMADOR, a gravacao entra
    na TRANSACAO dele — a evidencia do reparo, o cursor e o degrau passam
    a ser uma operacao ATOMICA (regra 17): uma falha aqui desfaz TUDO
    (e o cliente pode reenviar). Sem `conn`, o helper abre a propria
    transacao (o `app/errors.py` faz o commit).
    """
    atual = 0
    try:
        estado = errors.get_ladder_state(
            int(user_id), int(session_id), str(occurrence_id), conn=conn
        )
    except errors.LadderDomainError:
        estado = None
    if estado:
        try:
            atual = int(estado.get("rung") or 0)
        except (TypeError, ValueError):
            atual = 0
    if evidence_state == "verificada":
        if score is not None and score >= 1.0:
            resultado = errors.REPAIR_VALID
        else:
            resultado = errors.REPAIR_FAILED
    else:
        resultado = errors.REPAIR_UNKNOWN
    novo = errors.next_rung(atual, resultado)
    try:
        familia = errors.session_family(int(user_id), int(session_id), conn=conn)
    except Exception:
        familia = None
    try:
        errors.persist_ladder_state(
            int(user_id),
            int(session_id),
            str(occurrence_id),
            str(item_id),
            int(novo),
            familia,
            conn=conn,
        )
    except errors.LadderDomainError:
        return atual
    return int(novo)


def _answer_key_do_item(chave: dict, kind: str) -> str | None:
    """A chave curada DEPOIS da avaliacao — so para item FECHADO.

    Em item de producao livre ela e OMITIDA (nao ha gabarito) e a
    regra 19 proibe expor a chave ANTES da resposta.
    """
    if kind not in ("closed_item", "sondagem"):
        return None
    resposta = str(chave.get("answer_key") or "").strip()
    return resposta or None


def _proximo_step_da_unidade(unit_id: str, step_id: str | None) -> str | None:
    """O proximo passo da ESCADA da unidade (o `s4` fecha a escada)."""
    try:
        passos = curriculum.unit_steps(unit_id)
    except (curriculum.UnknownUnitError, KeyError, ValueError):
        return None
    rotulos = [str(p.get("step_id") or "") for p in passos]
    if step_id not in rotulos:
        return None
    indice = rotulos.index(step_id)
    if indice + 1 < len(rotulos):
        return rotulos[indice + 1]
    return None


def _validar_prova_v2(conn, *, user_id: int, stt_proof_id, submission_id, session_id):
    """Valida o comprovante de STT (regra 16, P2).

    A prova AUSENTE (campo omitido) -> None (o `desconhecida` vem da
    classificacao, nao de uma recusa). A prova INFORMADA e INVALIDA
    (inexistente, de outro usuario, `client_turn_id` divergente,
    `session_id` divergente ou ja consumida) -> **422** e NADA gravado.

    `conn=None` le a prova numa conexao propia (a validacao PREVIA, fora
    do lock); com `conn`, le na transacao do chamador.
    """
    if not stt_proof_id:
        return None
    prova = db.get_stt_proof(stt_proof_id, conn=conn)
    if prova is None:
        _recusa_422(RAZAO_PROVA_INVALIDA, "comprovante de STT inexistente para este usuário")
    if int(prova["user_id"]) != int(user_id):
        _recusa_422(RAZAO_PROVA_INVALIDA, "comprovante de STT de outro usuário")
    if prova["consumed_at"]:
        _recusa_422(
            RAZAO_PROVA_INVALIDA,
            "comprovante de STT já consumido por outra submissão",
        )
    if (
        prova["client_turn_id"]
        and submission_id
        and str(prova["client_turn_id"]) != str(submission_id)
    ):
        _recusa_422(
            RAZAO_PROVA_INVALIDA,
            "comprovante de STT com client_turn_id divergente para esta submissão",
        )
    if (
        prova["session_id"] is not None
        and session_id is not None
        and int(prova["session_id"]) != int(session_id)
    ):
        _recusa_422(
            RAZAO_PROVA_INVALIDA,
            "comprovante de STT com session_id divergente para esta sessão",
        )
    return prova


def _payload_do_attempt_v2(
    *,
    evidence_state: str,
    score: float | None,
    unit_id: str,
    step_id: str | None,
    answer_key: str | None,
    attempt: dict | None,
    occurrence_id: str,
    repair: bool,
    unit_status: str | None = None,
    next_step_id: str | None = None,
) -> dict:
    """O corpo da resposta do `attempts/v2`.

    O `answer_key` so vem para item FECHADO e so DEPOIS da avaliacao
    (regra 19): em producao livre ela e OMITIDA.
    """
    corpo = {
        "evidence_state": str(evidence_state),
        "score": (float(score) if score is not None else None),
        "unit_id": str(unit_id),
        "step_id": step_id,
        "unit_status": unit_status,
        "next_step_id": next_step_id,
        "occurrence_id": str(occurrence_id),
        "repair": bool(repair),
    }
    if answer_key is not None:
        corpo["answer_key"] = answer_key
    if attempt is not None:
        corpo["attempt_id"] = attempt.get("id")
        corpo["acertos"] = attempt.get("acertos")
        corpo["total"] = attempt.get("total")
    return corpo


def _resposta_do_replay(linha, user_id: int) -> dict:
    """A resposta do REPLAY (200 idempotente) — a tentativa existente.

    O corpo e o MESMO da primeira resposta (todo 8 (D3)): o
    `answer_key` do item FECHADO (e o que o runner precisa para mostrar
    o feedback — todo 15 (b0)(iii)), o `unit_status` (o derive real) e
    o `next_step_id` (o proximo passo da escada).

    A chave so pode ser RE-CONSTRUIDA do item de CURRICULO (o
    `details_json` nao a carrega — e ele nunca carrega o gabarito,
    regra 19). A `variante='curta'` do plateau e a chave CURTA
    congelada no `assignment_json` da ocorrencia.
    """
    detalhes = _detalhes(linha)
    attempt = dict(linha)
    attempt["details_json"] = detalhes
    score = detalhes.get("score")
    unit_id = str(linha["unit_id"] or "")
    step_id = linha["step_id"]
    kind = str(linha["kind"] or "")
    item_id = str(linha["item_id"] or "")
    item = curriculum.get_item(item_id) if item_id else None
    chave = None
    if item is not None and kind in ("closed_item", "sondagem"):
        chave = _chave_curada_da_ocorrencia(
            _ocorrencia_da_tentativa(linha), item
        )
    tentativas = _tentativas_do_aluno(user_id)
    derive = scoring.unit_mastery(unit_id, tentativas)
    return _payload_do_attempt_v2(
        evidence_state=str(linha["evidence_state"] or "desconhecida"),
        score=(float(score) if isinstance(score, (int, float)) else None),
        unit_id=unit_id,
        step_id=step_id,
        answer_key=_answer_key_do_item(chave or {}, kind),
        attempt=attempt,
        occurrence_id=str(linha["occurrence_id"] or ""),
        repair=linha["repair_of"] is not None,
        unit_status=derive.get("status"),
        next_step_id=_proximo_step_da_unidade(unit_id, step_id),
    )


def _ocorrencia_da_tentativa(linha) -> dict:
    """A OCORRENCIA de uma tentativa gravada (o `assignment_json` da
    sessao).

    Serve para re-construir a chave curada da variacao (`curta`) no
    replay — a chave e a DA OCORRENCIA (todo 8 (iii-bis)).
    """
    session_id = _valor(linha, "session_id")
    occurrence_id = str(_valor(linha, "occurrence_id") or "")
    if session_id is None or not occurrence_id:
        return {}
    try:
        sessao = db.get_plan_session(
            int(_valor(linha, "user_id") or 0), int(session_id)
        )
    except (TypeError, ValueError):
        return {}
    if sessao is None:
        return {}
    assignment = db.assignment_do_plano(sessao)
    itens = assignment.get("itens")
    if not isinstance(itens, list):
        return {}
    for item in itens:
        if isinstance(item, dict) and str(item.get("occurrence_id") or "") == occurrence_id:
            return item
    return {}


def _item_atribuido_ao_plano(itens: list, item_id: str) -> bool:
    """O `item_id` do cliente esta ATRIBUIDO no plano do dia?

    A checagem (iii) do briefing: "o `unit_id`/`step_id` derivado do item
    **deve bater** com o item atribuído no plano do dia (`assignment_json`)
    → **422** se não bater". Um item que NAO esta na lista atribuida
    (de outra unidade, por exemplo) nao bate com o plano -> 422
    `item_nao_atribuido` (todo 8 (D6)).
    """
    for item in itens or []:
        if isinstance(item, dict) and str(item.get("item_id") or "") == str(item_id):
            return True
    return False


def _curar_degrau_faltante(user_id: int, linha) -> None:
    """O REPLAY cura o degrau do ladder faltante (todo 8 (D2)).

    Se a evidencia gravada e um REPARO (`repair_of` preenchido) e a
    ocorrencia NAO tem degrau gravado, o replay regrava o degrau — o
    resultado observavel do reparo (a evidencia) ja existe, so o degrau
    ficou para tras (uma falha de gravacao). Sem esse cura, o
    `repair_state` ficaria `resolvido` com o `rung=0` falso para
    sempre (o replay P0 e idempotente: ele nao re-grava a evidencia).

    A cura e TOLERANTE: uma falha aqui NAO pode derrubar o replay (o
    dado da evidencia ja esta gravado).
    """
    if _valor(linha, "repair_of") is None:
        return
    session_id = _valor(linha, "session_id")
    occurrence_id = str(_valor(linha, "occurrence_id") or "")
    if session_id is None or not occurrence_id:
        return
    try:
        estado = errors.get_ladder_state(int(user_id), int(session_id), occurrence_id)
    except errors.LadderDomainError:
        return
    if estado is not None:
        return  # o degrau ja existe: nada a curar
    detalhes = _detalhes(linha)
    score = detalhes.get("score")
    _gravar_degrau_do_ladder(
        int(user_id),
        int(session_id),
        occurrence_id,
        str(_valor(linha, "item_id") or ""),
        str(_valor(linha, "evidence_state") or "desconhecida"),
        (float(score) if isinstance(score, (int, float)) else None),
    )


@router.post("/learning/attempts/v2")
def learning_attempt_v2(
    payload: AttemptV2Request,
    current_user: dict = Depends(get_current_user),
):
    """A submissao do item do plano (a evidencia de CURRICULO).

    ORDEM FIXA (regra 16):

    1. a sessao pertence ao usuario (404 quando alheia);
    2. o REPLAY (P0) e o CONFLITO DE IDENTIDADE — vem ANTES das
       guardas de posicao e de sessao encerrada (o reenvio e do mesmo
       cliente: a idempotencia vence o 409);
    3. a guarda de sessao encerrada (P1) -> 409, nada gravado;
    4. a validacao do `action` + da prova (P2) -> 422, nada gravado;
    5. a guarda de POSICAO (g0c) -> 409 `item_nao_ativo`;
    6. a classificacao pelo TIPO do item (com a integridade da prova,
       a edicao e a baixa confianca aplicadas quando ha prova);
    7. a gravacao + o avanco do cursor na MESMA transacao (regra 17).
    """
    user_id = int(current_user["id"])
    agora = _relogio_do_servidor()
    agora_iso = agora.isoformat()

    # (1) A sessao pertence ao usuario (404 quando alheia).
    sessao = db.get_session_full(user_id, int(payload.session_id))
    if sessao is None:
        _nao_encontrado("sessão inexistente para este usuário")

    # (2) O REPLAY (P0) e o CONFLITO DE IDENTIDADE.
    existente = _tentativa_existente(user_id, payload.submission_id)
    if existente is not None:
        digest_gravado = _detalhes(existente).get("digest_bruto")
        digest_novo = _digest_da_submissao(
            session_id=int(payload.session_id),
            occurrence_id=payload.occurrence_id,
            item_id=payload.item_id,
            response=payload.response,
            action=payload.action,
            stt_proof_id=payload.stt_proof_id,
            repair=bool(payload.repair),
        )
        if digest_gravado and digest_gravado != digest_novo:
            _conflito(
                RAZAO_SUBMISSION_CONFLITANTE,
                "esta submission_id já foi usada com outro payload",
            )
        # O REPLAY CURA o degrau faltante (todo 8 (D2)): se a evidencia
        # gravada e um REPARO e o degrau do ladder nao existe (uma
        # falha anterior deixou a evidencia commitada sem o degrau),
        # o replay regrava o degrau. Sem isso, o `repair_state` ficaria
        # `resolvido` com o `rung=0` falso para sempre.
        _curar_degrau_faltante(user_id, existente)
        # Replay EXATO -> 200 idempotente (a tentativa existente volta,
        # com o MESMO corpo da primeira resposta — todo 8 (D3)).
        return _resposta_do_replay(existente, user_id)

    # (3) A guarda de sessao encerrada (P1).
    status_sessao = str(sessao["status"] or "")
    if status_sessao in ("encerrada", "abandonada"):
        _conflito(
            RAZAO_SESSAO_ENCERRADA,
            "a sessão já foi encerrada: a janela de avaliação foi consumida",
        )

    # (4) O `action` e a PROVA (P2). A validacao da PROVA vem ANTES da
    # guarda de POSICAO (a ordem normativa da regra 16): uma prova
    # INFORMADA e INVALIDA e um erro de INTEGRACAO (422) — ela nao
    # depende de o item ser o ativo.
    if payload.action == ACAO_TEXTO and payload.stt_proof_id:
        _recusa_422(
            RAZAO_PROOF_NOT_ALLOWED,
            "action='texto' não aceita comprovante de STT: "
            "texto digitado não pode alegar origem vocal",
        )

    # (ii) O `item_id` do cliente tem que EXISTIR no curriculo -> 422
    # (a checagem vem ANTES da guarda de posicao: e o item invalido
    # que o servidor nomeia, nao um conflito de cursor).
    if curriculum.get_item(payload.item_id) is None:
        _recusa_422(
            "item_invalido",
            f"item_id inexistente no currículo: {payload.item_id!r}",
        )

    # A PROVA e validada AQUI (a leitura nao muda nada — o
    # `consumed_at` so e gravado na transacao de baixo). A validacao
    # AUTORITATIVA acontece DENTRO do lock (o `consumed_at` pode ter
    # mudado entre as duas).
    _validar_prova_v2(
        None,
        user_id=user_id,
        stt_proof_id=payload.stt_proof_id,
        submission_id=payload.submission_id,
        session_id=int(payload.session_id),
    )

    # (v) A ENTREGA precisa ser NAO VAZIA em QUALQUER item (todo 8
    # (D5)): "producao vazia nao gera credito". Num item fechado a
    # entrega vazia e uma recusa (422); num item de PRODUCAO ela
    # TAMBMEN e uma recusa — uma string vazia nao e uma producao
    # (regra 2: `praticada` = "o aluno entregou uma producao") e duas
    # entregas vazias nao podem DOMINAR a unidade.
    #
    # A checagem e independente do TIPO do item (nenhum item aceita
    # entrega vazia): ela fica aqui, antes do lock.
    resposta = payload.response
    if not str(resposta or "").strip():
        _recusa_422(
            "resposta_vazia",
            "a entrega precisa ser não vazia (produção vazia não gera "
            "crédito)",
        )

    # (6)/(7) A GRAVACAO + o avanco do cursor + o degrau do ladder na
    # MESMA transacao (regra 17 — a evidencia, o cursor e o degrau sao
    # consistentes entre si ou nao ha nada gravado).
    #
    # O `assignment_json` e RE-LIDO DENTRO do lock (todo 8 (D1)): a
    # leitura de fora do lock seria um LOST UPDATE — um `plan/skip`
    # concorrente grava `cursor=2` entre a leitura e a gravacao e a
    # submissao gravaria `cursor=1` (o cursor REGRESSA) e apagaria o
    # `status='pulado'`. O cursor gravado e calculado a partir do
    # estado lido DENTRO do lock.
    with _escrita() as conn:
        # O assignment RE-LIDO dentro do lock (o estado atual).
        sessao_atual = conn.execute(
            "SELECT id, user_id, status, unit_id, step_id, assignment_json,"
            " plan_date, plan_id FROM learning_sessions"
            " WHERE id = ? AND user_id = ?",
            (int(payload.session_id), user_id),
        ).fetchone()
        if sessao_atual is None:
            _nao_encontrado("sessão inexistente para este usuário")
        assignment = db.assignment_do_plano(sessao_atual)
        itens_atuais = assignment.get("itens")
        if not isinstance(itens_atuais, list) or not itens_atuais:
            _conflito(RAZAO_ITEM_NAO_ATIVO, "a sessão não tem um plano atribuído")
        indice_atual = _indice_do_ativo(assignment)
        if indice_atual < 0 or indice_atual >= len(itens_atuais):
            _conflito(RAZAO_ITEM_NAO_ATIVO, "o plano não tem item ativo")
        ativo_atual = itens_atuais[indice_atual]
        # (iii) O `unit_id`/`step_id` DERIVADO do item do cliente tem de
        # BATER com o item ATRIBUIDO no plano do dia (todo 8 (D6)) — a
        # evidencia e sempre gravada contra a unidade do ITEM, nunca
        # contra a unidade de referencia da sessao. Um item de outra
        # unidade que NAO esta atribuido no plano -> **422**
        # `item_nao_atribuido`.
        if not _item_atribuido_ao_plano(itens_atuais, payload.item_id):
            _recusa_422(
                "item_nao_atribuido",
                "o item não bate com o item atribuído no plano do dia",
            )
        # (iii-bis) A `occurrence_id` do request tem de ser a do item
        # ATIVO e o `item_id` do cliente tem de ser o dela -> **409**
        # `item_nao_ativo`. A comparacao acontece AGORA (dentro do
        # lock): um `plan/skip` concorrente pode ter movido o cursor.
        if str(ativo_atual.get("occurrence_id") or "") != str(payload.occurrence_id or ""):
            _conflito(
                RAZAO_ITEM_NAO_ATIVO,
                "esta occurrence não é o item ativo do plano",
            )
        if str(ativo_atual.get("item_id") or "") != str(payload.item_id or ""):
            _conflito(
                RAZAO_ITEM_NAO_ATIVO,
                "o item_id enviado não é o item da occurrence ativa",
            )
        # A DERIVACAO e recalculada sobre a OCORRENCIA ATUAL (a chave
        # curada e a dela — a variacao `curta` do plateau).
        item, kind, unit_id, step_id = _derivacao_do_item(ativo_atual)
        chave = _chave_curada_da_ocorrencia(ativo_atual, item)
        if (
            str(ativo_atual.get("unit_id") or "") != unit_id
            or str(ativo_atual.get("step_id") or "") != step_id
        ):
            _recusa_422(
                "item_nao_atribuido",
                "o item não bate com o item atribuído no plano do dia",
            )
        # As evidencias da ocorrencia, lidas DENTRO do lock (o reparo
        # pendente e o reparo ja resolvido).
        evidencias = _evidencias_da_ocorrencia(
            user_id, int(payload.session_id), payload.occurrence_id
        )
        errada = _evidencia_errada(evidencias)
        reparo_resolvido = _reparo_resolvido(evidencias)
        if not payload.repair and errada is not None:
            _conflito(
                RAZAO_REPARO_PENDENTE,
                "há um reparo pendente: corrija o item ou pule-o",
            )
        if payload.repair and reparo_resolvido:
            _conflito(
                RAZAO_REPARO_PENDENTE,
                "esta occurrence já tem um reparo válido: siga em frente "
                "(plan/skip) em vez de reparar de novo",
            )
        if payload.repair and errada is None:
            _recusa_422(
                RAZAO_REPARO_SEM_EVIDENCIA,
                "repair: true exige uma evidência verificada errada anterior "
                "na mesma occurrence",
            )
        # A prova e validada DENTRO do lock (o `consumed_at` muda aqui).
        prova = _validar_prova_v2(
            conn,
            user_id=user_id,
            stt_proof_id=payload.stt_proof_id,
            submission_id=payload.submission_id,
            session_id=int(payload.session_id),
        )
        # Os marcadores normativos do `details_json` (regra 16) — a
        # DERIVACAO e do servidor (a divergencia do cliente fica
        # registrada).
        marcadores = _marcadores_da_ocorrencia(
            kind=kind,
            item=item,
            action=payload.action,
            occurrence=ativo_atual,
            payload=payload,
        )
        marcadores.update(_marcadores_da_prova(prova, resposta, payload.action))
        # O score deterministico do item FECHADO (a chave curada da
        # OCORRENCIA) — a producao livre NUNCA recebe score.
        score = None
        detail = None
        if kind in ("closed_item", "sondagem"):
            score, detail = scoring.score_closed_item(chave, resposta)
        estado = _classificar_v2(
            kind=kind,
            item=item,
            action=payload.action,
            prova=prova,
            marcadores=marcadores,
        )
        if kind == "sondagem" and isinstance(marcadores.get("sondagem"), dict):
            marcadores["sondagem"].update({"score": score, "evidence_state": estado})
        repair_of = None
        if payload.repair and errada is not None:
            repair_of = int(errada.get("id"))
        evidencia = scoring.record_evidence(
            user_id,
            unit_id,
            step_id,
            str(item.get("item_id") or payload.item_id),
            resposta,
            kind,
            payload.submission_id,
            now=agora,
            session_id=int(payload.session_id),
            occurrence_id=str(payload.occurrence_id),
            stt_proof_id=payload.stt_proof_id,
            repair_of=repair_of,
            details_marcadores=marcadores,
            score=score,
            detail=detail,
            evidence_state=estado,
            conn=conn,
        )
        # O DEGRAU do ladder: so um RESULTADO OBSERVAVEL o move — e ele
        # entra na MESMA transacao da evidencia (todo 8 (D2)): uma
        # falha aqui desfaz a evidencia, o cursor E o degrau (nada fica
        # commitado) e o cliente pode reenviar.
        if payload.repair:
            _gravar_degrau_do_ladder(
                user_id,
                int(payload.session_id),
                str(payload.occurrence_id),
                str(item.get("item_id") or payload.item_id),
                estado,
                score,
                conn=conn,
            )
        # O cursor so avanca quando a evidencia e VALIDA (g0d): item
        # fechado CERTO (`score >= 1.0`) ou item LIVRE (praticada).
        avancou = False
        if not payload.repair and (
            estado == "praticada"
            or (estado == "verificada" and score is not None and score >= 1.0)
        ):
            novo_cursor = db.avancar_cursor_do_plano(
                conn, int(payload.session_id), assignment
            )
            if novo_cursor is not None:
                assignment["cursor"] = novo_cursor
                corpo_assignment = json.dumps(
                    assignment, ensure_ascii=False, sort_keys=True
                )
                conn.execute(
                    "UPDATE learning_sessions SET assignment_json = ?,"
                    " step_id = ?, unit_id = ?, atualizado_em = ?"
                    " WHERE id = ? AND user_id = ?",
                    (
                        corpo_assignment,
                        step_id,
                        unit_id,
                        agora_iso,
                        int(payload.session_id),
                        user_id,
                    ),
                )
                avancou = True
        if not avancou:
            # O PASSO ATIVO e gravado a cada item (todo 8 (g)): o
            # `unit_id` da sessao acompanha o item em execucao.
            conn.execute(
                "UPDATE learning_sessions SET step_id = ?, unit_id = ?,"
                " atualizado_em = ? WHERE id = ? AND user_id = ?",
                (step_id, unit_id, agora_iso, int(payload.session_id), user_id),
            )

    # O derive do status da unidade (fonte unica: `app.scoring`).
    tentativas = _tentativas_do_aluno(user_id)
    derive = scoring.unit_mastery(unit_id, tentativas)
    return _payload_do_attempt_v2(
        evidence_state=estado,
        score=score,
        unit_id=unit_id,
        step_id=step_id,
        answer_key=_answer_key_do_item(chave, kind),
        attempt=evidencia,
        occurrence_id=str(payload.occurrence_id),
        repair=bool(payload.repair),
        unit_status=derive.get("status"),
        next_step_id=_proximo_step_da_unidade(unit_id, step_id),
    )


# ---------------------------------------------------------------------------
# (f) O DETALHE da unidade
# ---------------------------------------------------------------------------


# Os estados por passo (todo 8 (f)).
PASSO_PENDENTE = "pendente"
PASSO_EM_ANDAMENTO = "em_andamento"
PASSO_CONCLUIDO_VERIFICADO = "concluido_verificado"
PASSO_CONCLUIDO_PRATICADO = "concluido_praticado"
PASSO_NAO_VERIFICAVEL = "nao_verificavel"


def _evidencias_por_step(unit_id: str, tentativas: list) -> dict:
    """As evidencias do aluno agrupadas por `step_id` (da unidade)."""
    agrupado: dict = {}
    for linha in tentativas or []:
        if str(linha.get("unit_id") or "") != str(unit_id):
            continue
        step_id = linha.get("step_id")
        if not step_id:
            continue
        agrupado.setdefault(str(step_id), []).append(linha)
    return agrupado


def _estado_do_passo(passo: dict, evidencias: list) -> str:
    """O estado do passo (o derive, nunca um status gravado)."""
    step_id = str(passo.get("step_id") or "")
    rotulo = step_id.rsplit("-", 1)[-1]
    if rotulo in ("s1", "s2"):
        itens_do_passo = [str(i.get("item_id") or "") for i in (passo.get("items") or [])]
        melhores: dict = {}
        for linha in evidencias:
            if str(linha.get("evidence_state") or "") != "verificada":
                continue
            item_id = str(linha.get("item_id") or "")
            if not item_id:
                continue
            score = _score_da_linha(linha)
            if item_id not in melhores or score > melhores[item_id]:
                melhores[item_id] = score
        if not melhores:
            return PASSO_PENDENTE
        completo = bool(itens_do_passo) and all(
            melhores.get(i, 0.0) >= scoring.STEP_COMPLETE_MIN_SCORE
            for i in itens_do_passo
        )
        return PASSO_CONCLUIDO_VERIFICADO if completo else PASSO_EM_ANDAMENTO
    if rotulo in ("s3", "s4"):
        praticadas = [
            linha
            for linha in evidencias
            if str(linha.get("evidence_state") or "") == "praticada"
        ]
        if not praticadas:
            return PASSO_NAO_VERIFICAVEL
        return PASSO_CONCLUIDO_PRATICADO
    return PASSO_NAO_VERIFICAVEL


@router.get("/learning/units/{unit_id}")
def learning_unit_detail(
    unit_id: str, current_user: dict = Depends(get_current_user)
):
    """O DETALHE da unidade: `status` + a escada com o estado de cada
    passo.

    O `status` e o DERIVE (`app.scoring.unit_mastery` — fonte unica, sem
    `unit_progress`). O estado do passo:
    - `pendente`: o passo ainda nao tem evidencia;
    - `em_andamento`: ha evidencia, mas o passo nao esta completo;
    - `concluido_verificado`: o passo `s1`/`s2` tem TODOS os itens com
      score >= `STEP_COMPLETE_MIN_SCORE`;
    - `concluido_praticado`: o passo `s3`/`s4` tem a entrega
      `praticada`;
    - `nao_verificavel`: o passo ainda nao tem entrega verificavel.
    """
    user_id = int(current_user["id"])
    try:
        passos = curriculum.unit_steps(unit_id)
    except (curriculum.UnknownUnitError, KeyError, ValueError):
        _nao_encontrado("unidade inexistente no currículo")
    tentativas = _tentativas_do_aluno(user_id)
    derive = scoring.unit_mastery(unit_id, tentativas)
    por_step = _evidencias_por_step(unit_id, tentativas)
    passos_publicos = []
    for passo in passos:
        step_id = str(passo.get("step_id") or "")
        estado = _estado_do_passo(passo, por_step.get(step_id) or [])
        publico = curriculum.public_steps([passo])[0]
        passos_publicos.append(
            {
                "step_id": step_id,
                "tipo": passo.get("tipo"),
                "ordem": passo.get("ordem"),
                "prompt_pt": passo.get("prompt_pt"),
                "itens": publico.get("items", []),
                "estado": estado,
            }
        )
    return {
        "unit_id": unit_id,
        "nivel": (passos[0].get("nivel") if passos else None),
        "can_do": (passos[0].get("can_do") if passos else None),
        "status": derive.get("status"),
        "motivo": derive.get("motivo"),
        "faltam": list(derive.get("faltam") or []),
        "steps": passos_publicos,
    }


# ---------------------------------------------------------------------------
# Transacao de escrita (o lock ANTES de qualquer leitura de guarda)
# ---------------------------------------------------------------------------


@contextmanager
def _escrita(conn=None):
    """Transacao de escrita UNICA (o mesmo contrato de `app/scoring.py`).

    Com `conn` do chamador: usa a transacao dele e NAO faz commit.
    Sem `conn`: abre a propria com `BEGIN IMMEDIATE` (o lock de
    escrita e adquirido ANTES de qualquer leitura de guarda) e faz
    COMMIT no fim (ROLLBACK em erro).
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
