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

Regras: todo endpoint exige sessao (get_current_user); user_id vem da
sessao, nunca do payload; recurso de outro usuario -> 404 (nunca 403,
anti-enumeracao). Paths usam `sessions` mesmo com a tabela chamando-se
`learning_sessions` (a tabela `sessions` e a de auth do Todo 3).
"""

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import curriculum, db, level, scoring, tts
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["learning"])

LEVELS = ("A1", "A2", "B1", "B2", "C1")
GOALS = ("viagem", "trabalho", "estudos", "morar-fora", "hobby", "outro")
FAMILIARITIES = ("nunca_estudei", "um_pouco", "consigo_conversar")
# R3: estilo da tutora — acolhedora ou direta (objetiva, com respeito).
# Nunca uma opcao agressiva.
TUTOR_STYLES = ("acolhedora", "direta")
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
        if v not in tts.VOICE_IDS_EN:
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
                f"conversation_mode deve ser um de {CONVERSATION_MODES}"
            )
        return texto

    @field_validator("voice_pt")
    @classmethod
    def _check_voice_pt(cls, v):
        if v is None:
            return None
        if v not in tts.VOICE_IDS_PT:
            raise ValueError("voice_pt fora da lista de vozes de português disponíveis")
        return v

    @field_validator("goal", mode="before")
    @classmethod
    def _check_goal(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in GOALS:
            raise ValueError(f"goal deve ser um de {GOALS}")
        return v

    @field_validator("familiarity", mode="before")
    @classmethod
    def _check_familiarity(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in FAMILIARITIES:
            raise ValueError(f"familiarity deve ser um de {FAMILIARITIES}")
        return v

    @field_validator("provisional_level", mode="before")
    @classmethod
    def _check_provisional(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in LEVELS:
            raise ValueError(f"provisional_level deve ser um de {LEVELS}")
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
    raise HTTPException(status_code=404, detail="Nao encontrado")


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
                "informe a nota (auto-relato) ou a resposta + o "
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
            detail="oportunidade inexistente para este usuario",
        )
    if str(oportunidade["source"]) != "curated":
        raise HTTPException(
            status_code=422,
            detail=(
                "a chave do autoteste e sempre curada: esta palavra nao "
                "tem traducao curada (use o auto-relato)"
            ),
        )
    if str(oportunidade["status"]) != "pendente":
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "oportunidade_ja_respondida",
                "message": "esta oportunidade ja foi respondida",
            },
        )
    if int(oportunidade["vocab_id"]) != int(vocab_id):
        raise HTTPException(
            status_code=422,
            detail="o opportunity_id nao pertence a esta palavra",
        )
    # A oportunidade precisa estar VENCIDA (`review_due_at <= now`): o
    # envio antecipado e recusado e NADA e gravado (nenhuma
    # evidencia, nenhum SM-2, nenhuma sucessora — a oportunidade
    # continua `pendente`).
    agora = db._now_arg(None)
    if db._parse_iso(oportunidade["review_due_at"]) > agora:
        raise HTTPException(
            status_code=422,
            detail="esta oportunidade ainda nao venceu",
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
            detail="esta palavra nao tem traducao curada para comparar",
        )
    item = {
        "item_type": "translation",
        "language": "pt-BR",
        "answer_key": str(palavra["pt"]),
    }
    score, _detail = scoring.score_closed_item(item, payload.response)
    acertou = score >= scoring.STEP_COMPLETE_MIN_SCORE
    try:
        resultado = scoring.record_autotest_result(
            user_id,
            int(payload.opportunity_id),
            bool(acertou),
            session_id=payload.session_id,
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
                "message": "esta oportunidade ja foi respondida",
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
            detail="sessao de plano inexistente para este usuario",
        )
    if str(sessao["status"]) != "em_andamento":
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "sessao_encerrada",
                "message": "a sessao do plano ja foi encerrada",
            },
        )
    assignment = db.assignment_do_plano(sessao)
    atribuidos = db.opportunity_ids_do_assignment(assignment)
    if int(opportunity_id) not in atribuidos:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "item_nao_ativo",
                "message": "esta oportunidade nao esta atribuida a este plano",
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
                "message": "esta oportunidade nao e o item ativo do plano",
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
                "message": "esta oportunidade nao e o item ativo do plano",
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
                "message": "esta oportunidade ja esta atribuida a um plano aberto",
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
    return db.get_progress(current_user["id"])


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
