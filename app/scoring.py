"""Score determinístico e contrato de evidência de 3 estados (todo 3).

Motor de avaliação do plano de estudo. SEM LLM, SEM REDE: o score de um
item fechado vem de uma chave determinística (o currículo curado) e o
estado da evidência vem de regras em Python.

Contratos que este módulo fixa:

1. `score_closed_item(item, response)` avalia um item FECHADO e devolve
   `(score, detail)`. Três tipos: `multiple_choice` (1.0/0.0),
   `translation` (tradução PARA o português — o aluno digita em PT) e
   `keyword_set` (todas as palavras-chave presentes → 1.0). A
   similaridade usa o MESMO detector de `scripts/bench_models.py`
   (IMPORTADO, não copiado): `token_similarity` sobre tokens
   normalizados. Item `praticada` NÃO recebe score: não existe
   `score_open_item`.
2. `classify_evidence(...)` decide o estado (`verificada`/`praticada`/
   `desconhecida`) pelo TIPO do item e pela confiabilidade (STT com
   confidence < 0.75, texto editado, prova ausente → `desconhecida`).
3. `record_evidence(...)` grava a evidência em `attempts` de forma
   idempotente por `(user_id, submission_id)` e ATÔMICA: a conexão /
   transação pode ser injetada pelo chamador (o helper NUNCA abre a
   própria quando o chamador já tem uma).
4. `unit_mastery(unit_id, attempts)` é o derive AUTORITATIVO do status da
   unidade (`nao_iniciada`/`em_andamento`/`dominada`): lê `attempts`,
   nunca `learning_sessions.status`.
5. `retention_7d(user_id, now)` mede a retenção pela COORTE de
   `review_opportunities` (denominador = TODAS as oportunidades curadas
   da janela, respondidas ou não).
6. `record_autotest_result(...)` é o produtor persistido do autoteste
   (canal `revisado`): grava a evidência `verificada`, marca a
   oportunidade e reagenda a sucessora a partir do estado da PRÓPRIA
   associação. `record_self_report(...)` é o canal separado
   (`autoavaliado`): grava a nota do aluno, NÃO grava evidência e NÃO
   mexe na retenção.

Relógio: nenhum motor temporal usa `datetime.now()` direto — o relógio
é injetável (`now=`) e o padrão vem de `db._now_arg`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence

from app import curriculum, db

# ---------------------------------------------------------------------------
# Constantes (thresholds do plano — um lugar só para ajuste)
# ---------------------------------------------------------------------------

# Abaixo disso a transcrição vira `desconhecida` (heurística de produto:
# o STT não calibra confidence, `app/stt.py:180-203`). NUNCA é 422.
STT_MIN_CONFIDENCE = 0.75

# Score mínimo de um item para o PASSO contar como completo e para o
# acerto do item fechado (score = 1.0 quando a similaridade é >= 0.8).
STEP_COMPLETE_MIN_SCORE = 0.8

# Similaridade parcial (>= 0.5 e < 0.8): o item NÃO acerta, mas o
# detalhe registra `partial` (diagnóstico, não nota).
PARTIAL_MIN_SCORE = 0.5

# Espaçamento mínimo (horas) entre as duas práticas que provam domínio.
UNIT_SPACING_HOURS = 24

# Número mínimo de práticas que provam domínio (as duas do `s4`).
UNIT_MIN_ATTEMPTS = 2

# Evidência verificada mínima para exibir taxa de acerto (nunca 0).
EVIDENCE_MIN_ITEMS_FOR_RATE = 3

# Oportunidades mínimas na coorte para exibir retenção (nunca 0).
RETENTION_COHORT_MIN_ITEMS = 3

# Bateria fechada mínima da faixa (3 itens `verificada` DISTINTOS).
BAND_MIN_VERIFIED_ITEMS = 3

# Janela da retenção (dias).
RETENTION_WINDOW_DAYS = 7

# Tipos de passo (rótulo do TIPO — o `step_id` gravado é o completo,
# `<unit_id>-s<n>`). O passo `s4` (produção livre) é o único que prova
# domínio; o `s3` (produção guiada) é ensaio e NUNCA conta.
VERIFIED_STEPS: tuple[str, ...] = ("s1", "s2")
FREE_PRODUCTION_STEP = "s4"
GUIDED_PRODUCTION_STEP = "s3"

# Canais de evidência (valores gravados em `attempts.kind`).
CLOSED_KINDS: tuple[str, ...] = ("closed_item", "srs_closed_item", "sondagem")
PRODUCTION_KINDS: tuple[str, ...] = ("free_production", "guided_production")

# Canal SRS: `step_id` é o LITERAL de canal (não é um passo de currículo).
SRS_STEP_ID = "srs"
SRS_CHANNEL = "revisado"
SELF_REPORT_CHANNEL = "auto"

# Tipos de item fechado suportados pelo score determinístico.
CLOSED_ITEM_TYPES: tuple[str, ...] = (
    "multiple_choice",
    "translation",
    "keyword_set",
)

# Artigos tolerados no INÍCIO da resposta (o gabarito pode vir com
# artigo e o aluno sem — a comparação é feita sobre o resto).
_LEADING_ARTICLES = frozenset({"o", "a", "os", "as", "um", "uma", "the", "an"})

# Marcadores normativos que o `details_json` guarda (regra 16).
NORMATIVE_MARKERS: tuple[str, ...] = (
    "origin",
    "edited",
    "confidence_low",
    "sondagem",
)

# Rótulo do TIPO de passo no fim de um `step_id` (`A1-U1-s4` → `s4`).
_ROTULO_STEP_RE = re.compile(r"^(?:.*-)?(?P<rotulo>s[1-4]|srs)$")


class ScoringDomainError(ValueError):
    """Recusa de domínio (o chamador traduz em 422).

    `reason` é o identificador estável do motivo (a rota decide o
    status HTTP e o texto; aqui não há FastAPI).
    """

    def __init__(self, mensagem: str, reason: str = "dominio"):
        super().__init__(mensagem)
        self.reason = reason


# ---------------------------------------------------------------------------
# Detector de similaridade — IMPORTADO de scripts/bench_models.py
# ---------------------------------------------------------------------------
# O rubric do tutor mede a correção por `token_similarity` (tokens
# normalizados, threshold 0.8). Este módulo usa O MESMO detector: ele é
# importado do arquivo, nunca reimplementado — assim os dois lados não
# podem divergir. `scripts/bench_models.py` só executa rede/LLM dentro
# de `main()` (guardado por `if __name__ == "__main__"`), logo importá-lo
# é seguro.

_BENCH_PATH = Path(__file__).resolve().parent.parent / "scripts" / "bench_models.py"

# Nome do módulo carregado no `sys.modules` (cache): qualquer outro
# import do MESMO detector devolve o MESMO objeto — prova de que os
# dois lados (rubric e scoring) não podem divergir.
_BENCH_MODULE_NAME = "mia_bench_models"


def _carregar_bench_models():
    existente = sys.modules.get(_BENCH_MODULE_NAME)
    if existente is not None:
        return existente
    if not _BENCH_PATH.exists():
        raise ImportError(
            f"detector de similaridade ausente: {_BENCH_PATH} "
            "(o módulo de scoring exige o mesmo detector do rubric)"
        )
    spec = importlib.util.spec_from_file_location(_BENCH_MODULE_NAME, _BENCH_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensivo
        raise ImportError(f"nao foi possivel carregar {_BENCH_PATH}")
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[_BENCH_MODULE_NAME] = modulo
    spec.loader.exec_module(modulo)
    return modulo


_BENCH = _carregar_bench_models()

# O MESMO detector do rubric (mesmos objetos, mesmas regras).
normalize_text = _BENCH.normalize_text
tokens = _BENCH.tokens
token_similarity = _BENCH.token_similarity


# ---------------------------------------------------------------------------
# Normalização de texto
# ---------------------------------------------------------------------------


def normalize_answer(text: Any) -> str:
    """Texto normalizado para COMPARAÇÃO de item fechado.

    Minúsculas, sem acento (NFKD), sem pontuação, espaços colapsados e
    artigo inicial tolerado ("a mesa" == "mesa"). O recorte de tokens é
    o do próprio detector (`bench_models.tokens`), então a comparação
    usa exatamente a mesma tokenização.
    """
    toks = tokens("" if text is None else str(text))
    if len(toks) > 1 and toks[0] in _LEADING_ARTICLES:
        toks = toks[1:]
    return " ".join(toks)


def normalize_for_hash(text: Any) -> str:
    """Texto normalizado para o `text_hash` do comprovante de STT.

    Contrato da regra 16: minúsculas, espaços colapsados, pontuação
    final removida e ACENTOS PRESERVADOS (o hash amarra a transcrição,
    não a comparação de gabarito).
    """
    bruto = "" if text is None else str(text)
    bruto = bruto.replace("’", "'").replace("‘", "'").lower().strip()
    bruto = " ".join(bruto.split())
    while bruto and bruto[-1] in ".!?;:,…":
        bruto = bruto[:-1].strip()
    return bruto


def text_hash(text: Any) -> str:
    """sha256 do texto normalizado (`normalize_for_hash`).

    A emissão do comprovante (`/api/stt`, todo 8) e a validação (a
    tentativa) usam ESTA função — senão um texto legítimo seria
    classificado como editado.
    """
    return hashlib.sha256(normalize_for_hash(text).encode("utf-8")).hexdigest()


def similarity(a: Any, b: Any) -> float:
    """Similaridade entre duas respostas (0..1) pelo detector do rubric."""
    return float(token_similarity(normalize_answer(a), normalize_answer(b)))


# ---------------------------------------------------------------------------
# (a) Score dos itens fechados
# ---------------------------------------------------------------------------


def score_closed_item(item: dict, response: Any) -> tuple[float, dict]:
    """Avalia um item FECHADO e devolve `(score, detail)`.

    `item` é o item do currículo (`app.curriculum.get_item`): traz
    `item_type`, `language`, `answer_key` e (no `keyword_set`) as
    `keywords`. `response` é o que o aluno entregou.

    - `multiple_choice`: a opção escolhida (texto ou índice) é
      comparada com a opção correta → 1.0 / 0.0.
    - `translation`: tradução PARA o português — o aluno DIGITA em
      português e a chave é o `pt` curado. Similaridade >= 0.8 → 1.0;
      >= 0.5 → 0.0 com `partial`; abaixo → 0.0.
    - `keyword_set`: todas as palavras-chave presentes → 1.0; senão 0.0.

    Item `praticada` (produção aberta) NUNCA recebe score: a função
    levanta `ScoringDomainError`.
    """
    if not isinstance(item, dict):
        raise ScoringDomainError("item invalido: esperado dicionario", "item_invalido")
    if item.get("kind") == "praticada" or item.get("scoring") == "open":
        raise ScoringDomainError(
            "item praticada nao recebe score: producao aberta nao tem nota",
            "item_praticada_sem_score",
        )
    item_type = str(item.get("item_type") or "")
    if item_type not in CLOSED_ITEM_TYPES:
        raise ScoringDomainError(
            f"item_type desconhecido: {item_type!r}", "item_type_desconhecido"
        )
    if item_type == "multiple_choice":
        return _score_multiple_choice(item, response)
    if item_type == "translation":
        return _score_translation(item, response)
    return _score_keyword_set(item, response)


def _score_multiple_choice(item: dict, response: Any) -> tuple[float, dict]:
    """Opção correta → 1.0; qualquer outra → 0.0."""
    answer_key = str(item.get("answer_key") or "").strip()
    options = [str(o) for o in (item.get("options") or [])]
    escolhida, indice = _resolve_option(response, options)
    chave_normalizada = normalize_answer(answer_key)
    acertou = bool(
        escolhida
        and chave_normalizada
        and normalize_answer(escolhida) == chave_normalizada
    )
    detail = {
        "item_type": "multiple_choice",
        "matched": acertou,
        "partial": False,
        "option_index": indice,
        "reason": "opcao_correta" if acertou else "opcao_errada",
    }
    return (1.0 if acertou else 0.0), detail


def _resolve_option(response: Any, options: Sequence[str]) -> tuple[str | None, int | None]:
    """Resolve a resposta do aluno na lista de opções.

    Aceita o TEXTO da opção (comparado sem acento/caixa/pontuação) ou o
    ÍNDICE (inteiro, ou texto numérico). Devolve `(texto, índice)`.
    """
    if response is None:
        return None, None
    if isinstance(response, bool):
        return None, None
    if isinstance(response, int):
        if 0 <= response < len(options):
            return options[response], response
        return str(response), None
    bruto = str(response).strip()
    if not bruto:
        return None, None
    normalizado = normalize_answer(bruto)
    for idx, opcao in enumerate(options):
        if normalize_answer(opcao) == normalizado:
            return opcao, idx
    if bruto.isdigit():
        idx = int(bruto)
        if 0 <= idx < len(options):
            return options[idx], idx
    return bruto, None


def _score_translation(item: dict, response: Any) -> tuple[float, dict]:
    """Tradução PARA o português: similaridade com o `pt` curado."""
    answer_key = str(item.get("answer_key") or "")
    sim = similarity(response, answer_key)
    acertou = sim >= STEP_COMPLETE_MIN_SCORE
    parcial = (not acertou) and sim >= PARTIAL_MIN_SCORE
    detail = {
        "item_type": "translation",
        "similarity": round(sim, 4),
        "matched": acertou,
        "partial": parcial,
        "language": str(item.get("language") or ""),
        "reason": (
            "traducao_correta" if acertou else ("parcial" if parcial else "traducao_errada")
        ),
    }
    return (1.0 if acertou else 0.0), detail


def _score_keyword_set(item: dict, response: Any) -> tuple[float, dict]:
    """Conjunto de palavras-chave: TODAS presentes → 1.0; senão 0.0."""
    keywords = [str(k) for k in (item.get("keywords") or [])]
    if not keywords:
        answer_key = str(item.get("answer_key") or "")
        keywords = [p for p in answer_key.split() if p]
    resposta_tokens = tokens("" if response is None else str(response))
    encontradas = [k for k in keywords if _contido(tokens(k), resposta_tokens)]
    faltando = [k for k in keywords if k not in encontradas]
    acertou = not faltando
    detail = {
        "item_type": "keyword_set",
        "matched": acertou,
        "partial": False,
        "keywords_found": encontradas,
        "keywords_missing": faltando,
        "reason": "todas_keywords" if acertou else "keywords_ausentes",
    }
    return (1.0 if acertou else 0.0), detail


def _contido(needle: Sequence[str], haystack: Sequence[str]) -> bool:
    """True se `needle` aparece como TRECHO CONTÍGUO de `haystack`."""
    n = len(needle)
    if n == 0:
        return False
    if n > len(haystack):
        return False
    for i in range(len(haystack) - n + 1):
        if list(haystack[i : i + n]) == list(needle):
            return True
    return False


# ---------------------------------------------------------------------------
# (b) Classificação do estado da evidência
# ---------------------------------------------------------------------------


def classify_evidence(
    kind: str,
    *,
    item_kind: str | None = None,
    action: str | None = None,
    confidence: float | None = None,
    edited: bool = False,
    has_proof: bool = False,
    delivered: bool = True,
    confidence_low: bool | None = None,
) -> str:
    """Estado da evidência: `verificada` | `praticada` | `desconhecida`.

    A decisão é do SERVIDOR (regra 11): tipo do item + confiabilidade.

    - sem entrega (sessão abandonada) → `desconhecida`;
    - texto editado após o STT → `desconhecida` (o aluno corrigiu a
      transcrição: não é fala verificável);
    - `action='transcricao'` SEM comprovante → `desconhecida` (o
      servidor não sabe se o texto veio da fala ou do teclado);
    - `confidence < STT_MIN_CONFIDENCE` → `desconhecida` (nunca 422);
    - item de produção (s3/s4) → `praticada` (sem nota);
    - item fechado com chave determinística → `verificada`.
    """
    if not delivered:
        return "desconhecida"
    if edited:
        return "desconhecida"
    if confidence_low:
        return "desconhecida"
    if action == "transcricao" and not has_proof:
        return "desconhecida"
    if confidence is not None and float(confidence) < STT_MIN_CONFIDENCE:
        return "desconhecida"
    tipo = item_kind or _tipo_do_kind(kind)
    if tipo == "praticada":
        return "praticada"
    if tipo == "verificada":
        return "verificada"
    return "desconhecida"


def _tipo_do_kind(kind: str) -> str:
    """Tipo do item a partir do `kind` gravado."""
    if kind in CLOSED_KINDS:
        return "verificada"
    if kind in PRODUCTION_KINDS:
        return "praticada"
    return "desconhecida"


# ---------------------------------------------------------------------------
# (c) Gravação da evidência
# ---------------------------------------------------------------------------


def record_evidence(
    user_id: int,
    unit_id: str,
    step_id: str | None,
    item_id: str | None,
    response: Any,
    kind: str,
    submission_id: str | None,
    now=None,
    session_id: int | None = None,
    occurrence_id: str | None = None,
    stt_proof_id: str | None = None,
    repair_of: int | None = None,
    details_marcadores: dict | None = None,
    *,
    score: float | None = None,
    detail: dict | None = None,
    evidence_state: str | None = None,
    review_opportunity_id: int | None = None,
    acertos_total: tuple[int, int] | None = None,
    conn=None,
) -> dict:
    """Grava UMA evidência em `attempts` (idempotente).

    Idempotência: `(user_id, submission_id)`. Atomicidade: com `conn=`
    do chamador, o helper NÃO abre a própria transação (regra 17);
    sem `conn`, ele abre a sua (`BEGIN IMMEDIATE`). O score do item
    fechado é calculado aqui quando o item é do currículo (`item_id`);
    a evidência `praticada` NUNCA recebe score.

    `acertos_total` sobrescreve o par gravado — existe para o
    fechamento legado (`kind='manual_close'`), que preserva
    `acertos=1,total=1` por compatibilidade com `/api/learning/path`.
    """
    if kind not in db.ATTEMPT_KINDS:
        raise ScoringDomainError(f"kind invalido: {kind!r}", "kind_invalido")
    if not unit_id:
        raise ScoringDomainError("unit_id obrigatorio", "unit_id_obrigatorio")
    now_iso = db._now_arg(now).isoformat()
    with _escrita(conn) as c:
        existente = _buscar_submission(c, user_id, submission_id)
        if existente is not None:
            return _linha_attempt(existente, criada=False)
        prova = _validar_prova(c, user_id, stt_proof_id, submission_id, session_id)
        estado, score, detalhe, marcadores = _avaliar_evidencia(
            kind=kind, item_id=item_id, response=response, score=score,
            detail=detail, evidence_state=evidence_state, prova=prova,
            marcadores=details_marcadores,
        )
        campos = _campos_da_evidencia(
            user_id=user_id, unit_id=unit_id, step_id=step_id, item_id=item_id,
            response=response, kind=kind, submission_id=submission_id,
            now_iso=now_iso, evidence_state=estado, score=score, detail=detalhe,
            marcadores=marcadores, session_id=session_id,
            occurrence_id=occurrence_id, stt_proof_id=stt_proof_id,
            repair_of=repair_of, review_opportunity_id=review_opportunity_id,
            acertos_total=acertos_total,
        )
        attempt_id = _inserir_attempt(c, campos)
        return _consumir_prova_e_devolver(c, prova, now_iso, attempt_id)


def _campos_da_evidencia(**campos) -> dict:
    """Campos da linha de `attempts` (fonte única do INSERT)."""
    return dict(campos)


def _consumir_prova_e_devolver(c, prova, now_iso: str, attempt_id: int) -> dict:
    """Consome o comprovante (uma prova = uma tentativa) e devolve a
    linha gravada."""
    if prova is not None:
        c.execute(
            "UPDATE stt_proofs SET consumed_at = ? WHERE id = ? AND consumed_at IS NULL",
            (now_iso, prova["id"]),
        )
    row = c.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    return _linha_attempt(row, criada=True)


def _avaliar_evidencia(
    *,
    kind: str,
    item_id: str | None,
    response: Any,
    score: float | None,
    detail: dict | None,
    evidence_state: str | None,
    prova,
    marcadores: dict | None,
):
    """Estado + score + marcadores da evidência (regra 16).

    Devolve `(evidence_state, score, detail, marcadores)`.
    """
    marcadores = dict(marcadores or {})
    editado = bool(marcadores.get("edited")) or _texto_editado(prova, response)
    confianca = _confianca_da_prova(prova)
    if editado:
        marcadores["edited"] = True
    if prova is not None and not editado and marcadores.get("action") == "transcricao":
        # prova íntegra + texto inalterado = fala (a origem fica
        # gravada no `details_json`).
        marcadores.setdefault("origin", "fala")
    if confianca is not None and float(confianca) < STT_MIN_CONFIDENCE:
        marcadores["confidence_low"] = True
    score_final, detalhe_final = _score_da_evidencia(
        kind=kind,
        item_id=item_id,
        response=response,
        score=score,
        detail=detail,
    )
    # O `details_json` NUNCA carrega o gabarito (regra 19).
    detalhe_final = _sem_gabarito(detalhe_final)
    estado = evidence_state or classify_evidence(
        kind,
        item_kind=marcadores.get("item_kind"),
        action=marcadores.get("action"),
        confidence=confianca,
        edited=editado,
        has_proof=prova is not None,
        delivered=bool(marcadores.get("delivered", True)),
        confidence_low=marcadores.get("confidence_low"),
    )
    if estado not in db.EVIDENCE_STATES:
        raise ScoringDomainError(f"evidence_state invalido: {estado!r}", "estado_invalido")
    if kind in CLOSED_KINDS and score_final is None:
        # Item fechado SEM chave determinística avaliada: não é
        # `verificada` (nada foi avaliado por chave).
        estado = "desconhecida"
    return estado, score_final, detalhe_final, marcadores


def _buscar_submission(c, user_id: int, submission_id: str | None):
    if not submission_id:
        return None
    return c.execute(
        "SELECT * FROM attempts WHERE user_id = ? AND submission_id = ?",
        (user_id, submission_id),
    ).fetchone()


def _confianca_da_prova(prova):
    """Confiança do STT: SEMPRE a do comprovante (nunca a do cliente).

    O navegador não declara a origem da produção (regra 16): a
    confiança do `details_json` é apenas informativa — a decisão
    (abaixo de 0.75 → `desconhecida`) usa o valor do COMPROVANTE.
    """
    if prova is not None:
        return float(prova["confidence"]) if prova["confidence"] is not None else None
    return None


def _score_da_evidencia(
    *, kind: str, item_id: str | None, response: Any, score: float | None, detail: dict | None
) -> tuple[float | None, dict]:
    """Score do item fechado (currículo ou injetado)."""
    if kind not in CLOSED_KINDS:
        # Produção aberta: SEM nota numérica.
        return None, dict(detail or {})
    if score is None and item_id:
        item = curriculum.get_item(item_id)
        if item is not None:
            score, detail = score_closed_item(item, response)
    detalhe_final = dict(detail or {})
    if score is not None:
        detalhe_final["score"] = float(score)
    return (float(score) if score is not None else None), detalhe_final


# Campos do `detail` que NUNCA podem ser gravados no `details_json`:
# eles revelam o GABARITO do item fechado (regra 19 — a chave nao sai
# do servidor; e o `details_json` e lido pelo cliente no `plan/current`).
_DETALHES_COM_GABARITO: tuple[str, ...] = (
    "keywords_found",
    "keywords_missing",
    "answer_key",
    "expected_word",
    # O `option_index` e o indice da opcao ESCOLHIDA no item
    # `multiple_choice` — quando a resposta esta CORRETA, ele e o
    # indice da CHAVE: e o gabarito em forma numerica (todo 8 (D4)).
    # O servidor usa o indice internamente (o `score_closed_item`
    # continua devolvendo o diagnostico), mas o PERSISTIDO nao pode
    # carrega-lo.
    "option_index",
)


def _sem_gabarito(detalhe: dict | None) -> dict:
    """O `detail` SEM os campos que revelam o gabarito.

    O `score_closed_item` devolve `keywords_found`/`keywords_missing`
    (o diagnostico do item `keyword_set`) e `option_index` (o indice da
    opcao escolhida no `multiple_choice`): eles NUNCA vao para o
    `details_json` — o gabarito nao sai do servidor (regra 19).
    """
    limpo = dict(detalhe or {})
    for campo in _DETALHES_COM_GABARITO:
        limpo.pop(campo, None)
    return limpo


def _validar_prova(c, user_id: int, stt_proof_id, submission_id, session_id):
    """Valida o comprovante de STT (regra 16, P2): dono, consumo,
    `client_turn_id` e `session_id`. Prova inválida → erro de domínio
    (422 na rota) e NADA é gravado."""
    if not stt_proof_id:
        return None
    prova = c.execute("SELECT * FROM stt_proofs WHERE id = ?", (stt_proof_id,)).fetchone()
    if prova is None:
        raise ScoringDomainError("comprovante de STT inexistente", "prova_invalida")
    if int(prova["user_id"]) != int(user_id):
        raise ScoringDomainError("comprovante de STT de outro usuario", "prova_invalida")
    if prova["consumed_at"]:
        raise ScoringDomainError("comprovante de STT ja consumido", "prova_consumida")
    if (
        prova["client_turn_id"]
        and submission_id
        and str(prova["client_turn_id"]) != str(submission_id)
    ):
        raise ScoringDomainError(
            "comprovante de STT com client_turn_id divergente", "prova_invalida"
        )
    if (
        prova["session_id"] is not None
        and session_id is not None
        and int(prova["session_id"]) != int(session_id)
    ):
        raise ScoringDomainError(
            "comprovante de STT com session_id divergente", "prova_invalida"
        )
    return prova


def _texto_editado(prova, response: Any) -> bool:
    """True quando o texto enviado NÃO é o texto reconhecido (P4)."""
    if prova is None:
        return False
    hash_reconhecido = prova["text_hash"]
    if not hash_reconhecido or response is None:
        return False
    return str(hash_reconhecido) != text_hash(response)


def _acertos_total(
    evidence_state: str, score: float | None, *, repair: bool = False
) -> tuple[int, int]:
    """`acertos`/`total` coerentes com o estado da evidência.

    - `verificada`: total = 1 (o item AVALIADO — acerto OU erro conta
      no denominador); acertos = 1 quando o score >= 0.8.
    - `praticada`/`desconhecida`: total = 0 (NÃO entram em nenhum
      denominador — não são acerto nem erro).
    - o REPARO (`repair=True`): total = 0 — o reparo NAO soma um
      segundo item na bateria (a evidencia que conta e a do ERRO
      original, todo 8 (r)); o `score` continua gravado (e o que
      decide se o reparo e valido).
    """
    if evidence_state == "verificada" and not repair:
        acertos = 1 if (score is not None and score >= STEP_COMPLETE_MIN_SCORE) else 0
        return acertos, 1
    return 0, 0


def _inserir_attempt(c, campos: dict) -> int:
    """INSERT de UMA linha em `attempts` (devolve o `id`).

    `campos` traz: `user_id`, `unit_id`, `step_id`, `item_id`,
    `response`, `kind`, `submission_id`, `now_iso`, `evidence_state`,
    `score`, `detail`, `marcadores`, `session_id`, `occurrence_id`,
    `stt_proof_id`, `repair_of`, `review_opportunity_id`.
    """
    acertos, total = _acertos_total(
        campos["evidence_state"],
        campos["score"],
        repair=campos.get("repair_of") is not None,
    )
    if campos.get("acertos_total") is not None:
        acertos, total = (int(campos["acertos_total"][0]), int(campos["acertos_total"][1]))
    detalhes = _montar_details(
        marcadores=campos.get("marcadores"),
        detail=campos.get("detail"),
        score=campos["score"],
        kind=campos["kind"],
        evidence_state=campos["evidence_state"],
        session_id=campos.get("session_id"),
        item_id=campos.get("item_id"),
        occurrence_id=campos.get("occurrence_id"),
        response=campos.get("response"),
        stt_proof_id=campos.get("stt_proof_id"),
        repair=campos.get("repair_of") is not None,
    )
    cur = c.execute(
        "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
        " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
        " submission_id, session_id, review_opportunity_id, stt_proof_id,"
        " occurrence_id, repair_of)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(campos["user_id"]),
            str(campos["unit_id"]),
            int(acertos),
            int(total),
            campos["now_iso"],
            campos["evidence_state"],
            campos.get("step_id"),
            campos["kind"],
            campos.get("item_id"),
            json.dumps(detalhes, ensure_ascii=False, sort_keys=True),
            campos["now_iso"],
            campos.get("submission_id"),
            campos.get("session_id"),
            campos.get("review_opportunity_id"),
            campos.get("stt_proof_id"),
            campos.get("occurrence_id"),
            campos.get("repair_of"),
        ),
    )
    return int(cur.lastrowid)


def _montar_details(
    *,
    marcadores: dict | None,
    detail: dict | None,
    score: float | None,
    kind: str,
    evidence_state: str,
    session_id,
    item_id,
    occurrence_id,
    response,
    stt_proof_id,
    repair: bool,
) -> dict:
    """`details_json`: marcadores normativos + digests do payload.

    NUNCA o gabarito, NUNCA a transcrição, NUNCA o áudio — só os
    marcadores (`origin`/`edited`/`confidence_low`/`sondagem`), o score
    e os DOIS digests (bruto = identidade do replay; canônico =
    normalização do score).
    """
    detalhes = dict(marcadores or {})
    detalhes.update(detail or {})
    if score is not None:
        detalhes["score"] = float(score)
    detalhes["kind"] = kind
    detalhes["evidence_state"] = evidence_state
    detalhes.setdefault(
        "digest_bruto",
        _digest_bruto(
            session_id, item_id, occurrence_id, response, marcadores, stt_proof_id, repair
        ),
    )
    detalhes.setdefault(
        "digest_canonico",
        _digest_canonico(
            session_id, item_id, occurrence_id, response, marcadores, stt_proof_id, repair
        ),
    )
    return detalhes


def _digest_bruto(
    session_id, item_id, occurrence_id, response, marcadores, stt_proof_id, repair: bool
) -> str:
    """sha256 da serialização CRUA do payload (identidade do replay)."""
    bruto = {
        "session_id": session_id,
        "item_id": item_id,
        "occurrence_id": occurrence_id,
        "response": _como_texto(response),
        "action": (marcadores or {}).get("action"),
        "stt_proof_id": stt_proof_id,
        "repair": bool(repair),
    }
    return hashlib.sha256(
        json.dumps(bruto, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _digest_canonico(
    session_id, item_id, occurrence_id, response, marcadores, stt_proof_id, repair: bool
) -> str:
    """sha256 da serialização NORMALIZADA (mesma normalização do score)."""
    canonico = {
        "session_id": session_id,
        "item_id": item_id,
        "occurrence_id": occurrence_id,
        "response": normalize_answer(response),
        "action": (marcadores or {}).get("action"),
        "stt_proof_id": stt_proof_id,
        "repair": bool(repair),
    }
    return hashlib.sha256(
        json.dumps(canonico, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _como_texto(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _linha_attempt(row, criada: bool) -> dict:
    """Linha de `attempts` como dict (o `details_json` vem parseado)."""
    dados = dict(row)
    bruto = dados.get("details_json")
    detalhes: dict = {}
    if isinstance(bruto, str) and bruto:
        try:
            detalhes = json.loads(bruto)
        except (TypeError, ValueError):
            detalhes = {}
    dados["details_json"] = detalhes
    dados["score"] = detalhes.get("score")
    dados["created"] = criada
    return dados


# ---------------------------------------------------------------------------
# (d) Derive do status da unidade
# ---------------------------------------------------------------------------


def unit_mastery(unit_id: str, attempts: Iterable[Any]) -> dict:
    """Status DERIVADO da unidade: `nao_iniciada`/`em_andamento`/`dominada`.

    Lê a evidência acumulada (`attempts`) — NUNCA
    `learning_sessions.status` (regra 12: fim de sessão ≠ unidade
    dominada).

    `dominada` exige as DUAS coisas:

    1. todos os itens dos passos `verificada` obrigatórios (`s1` e `s2`)
       com score >= 0.8 — para cada `item_id` vale a MELHOR evidência
       (a de maior score): um reparo válido recalcula o score do item
       sem alterar o numerador da bateria, e um item re-oferecido
       mantém a melhor evidência anterior;
    2. >= `UNIT_MIN_ATTEMPTS` evidências `praticada` do passo de
       produção livre `s4` em dias distintos (>= `UNIT_SPACING_HOURS`
       entre elas). A `praticada` guiada do `s3` NUNCA conta.

    Attempts legados (`evidence_state` NULL) não contam como mastery.
    """
    linhas = [a for a in (attempts or []) if _valor(a, "unit_id") == unit_id]
    resultado = {
        "unit_id": unit_id,
        "status": "nao_iniciada",
        "passos_verificados": {},
        "praticada_livre": {"ocorrencias": 0, "dias_distintos": 0, "completo": False},
        "faltam": [],
        "motivo": "nenhuma evidencia registrada",
    }
    if not linhas:
        return resultado

    melhores = _melhores_scores(linhas)
    obrigatorios = _itens_verificados_obrigatorios(unit_id)
    if obrigatorios is None:
        obrigatorios = set(melhores)
    faltando = sorted(
        item_id
        for item_id in (obrigatorios | set(melhores))
        if melhores.get(item_id, 0.0) < STEP_COMPLETE_MIN_SCORE
    )
    resultado["passos_verificados"] = _passos_verificados(unit_id, obrigatorios, melhores)
    resultado["praticada_livre"] = _resumo_praticada_livre(linhas)
    resultado["faltam"] = faltando
    passos_completos = (
        all(resultado["passos_verificados"][r]["completo"] for r in VERIFIED_STEPS)
        and not faltando
    )
    if passos_completos and resultado["praticada_livre"]["completo"]:
        resultado["status"] = "dominada"
        resultado["motivo"] = "passos verificados completos e praticas livres espacadas"
    else:
        resultado["status"] = "em_andamento"
        resultado["motivo"] = _motivo_pendencia(resultado, faltando)
    return resultado


def _passos_verificados(unit_id: str, obrigatorios: set, melhores: dict) -> dict:
    """Estado de cada passo `verificada` (`s1`/`s2`): completo = TODOS os
    itens do passo com score >= `STEP_COMPLETE_MIN_SCORE`."""
    passos = {}
    for rotulo in VERIFIED_STEPS:
        itens_do_passo = sorted(
            item_id
            for item_id in obrigatorios
            if _rotulo_do_step(_step_dos_items(unit_id, item_id)) == rotulo
        )
        if not itens_do_passo:
            itens_do_passo = sorted(
                item_id
                for item_id in melhores
                if _rotulo_do_step(_step_dos_items(unit_id, item_id)) == rotulo
            )
        passos[rotulo] = {
            "itens": len(itens_do_passo),
            "completos": sum(
                1 for i in itens_do_passo if melhores.get(i, 0.0) >= STEP_COMPLETE_MIN_SCORE
            ),
            "completo": bool(itens_do_passo)
            and all(melhores.get(i, 0.0) >= STEP_COMPLETE_MIN_SCORE for i in itens_do_passo),
        }
    return passos


def _resumo_praticada_livre(linhas: Iterable[Any]) -> dict:
    """Resumo da produção livre (`s4`): ocorrências, dias distintos e
    se o espaçamento de `UNIT_SPACING_HOURS` foi cumprido."""
    momentos = _momentos_praticada_livre(linhas)
    distintos = _dias_distintos(momentos)
    espacado = _tem_espacamento(momentos)
    return {
        "ocorrencias": len(momentos),
        "dias_distintos": distintos,
        "completo": (
            len(momentos) >= UNIT_MIN_ATTEMPTS
            and distintos >= UNIT_MIN_ATTEMPTS
            and espacado
        ),
    }


def _melhores_scores(linhas: Iterable[Any]) -> dict:
    """Melhor score (evidência `verificada`) por `item_id`.

    A SONDAGEM (`kind='sondagem'`) é avaliada À PARTE (regra 14/15): o
    item é de um passo fechado da FAIXA SEGUINTE e nunca entra na
    bateria nem no domínio de uma unidade.
    """
    melhores: dict[str, float] = {}
    for linha in linhas:
        if _valor(linha, "evidence_state") != "verificada":
            continue
        if _valor(linha, "kind") == "sondagem":
            continue
        rotulo = _rotulo_do_step(_valor(linha, "step_id"))
        if rotulo not in VERIFIED_STEPS:
            continue
        item_id = _valor(linha, "item_id")
        if not item_id:
            continue
        score = _score_da_linha(linha)
        if item_id not in melhores or score > melhores[item_id]:
            melhores[item_id] = score
    return melhores


def _itens_verificados_obrigatorios(unit_id: str) -> set[str] | None:
    """`item_id`s dos passos `verificada` (`s1`/`s2`) da unidade.

    `None` quando a unidade não existe no currículo (o derive cai para
    os itens observados nas tentativas).
    """
    try:
        passos = curriculum.unit_steps(unit_id)
    except (curriculum.UnknownUnitError, KeyError, ValueError):
        return None
    ids: set[str] = set()
    for passo in passos:
        if _rotulo_do_step(passo.get("step_id")) not in VERIFIED_STEPS:
            continue
        for item in passo.get("items") or []:
            item_id = item.get("item_id")
            if item_id:
                ids.add(item_id)
    return ids


def _step_dos_items(unit_id: str, item_id: str) -> str | None:
    """`step_id` de um item do currículo (derivado do `item_id`)."""
    if not item_id:
        return None
    partes = item_id.rsplit("-i", 1)
    if len(partes) != 2:
        return None
    prefixo = partes[0]
    return prefixo if prefixo.startswith(f"{unit_id}-") else None


def _momentos_praticada_livre(linhas: Iterable[Any]) -> list:
    """Instantes das evidências `praticada` do passo `s4` (produção livre)."""
    momentos = []
    for linha in linhas:
        if _valor(linha, "evidence_state") != "praticada":
            continue
        if _valor(linha, "kind") == "guided_production":
            continue
        if _rotulo_do_step(_valor(linha, "step_id")) != FREE_PRODUCTION_STEP:
            continue
        momento = _momento(linha)
        if momento is not None:
            momentos.append(momento)
    return sorted(momentos)


def _tem_espacamento(momentos: list) -> bool:
    """True quando há um intervalo >= `UNIT_SPACING_HOURS` entre duas."""
    limite = timedelta(hours=UNIT_SPACING_HOURS)
    for anterior, atual in zip(momentos, momentos[1:]):
        if atual - anterior >= limite:
            return True
    return False


def _dias_distintos(momentos: list) -> int:
    return len({m.date() for m in momentos})


def _motivo_pendencia(resultado: dict, faltando: list) -> str:
    partes = []
    for rotulo in VERIFIED_STEPS:
        passo = resultado["passos_verificados"].get(rotulo) or {}
        if not passo.get("completo"):
            partes.append(f"passo {rotulo} incompleto")
    if faltando:
        partes.append(f"{len(faltando)} item(ns) abaixo de {STEP_COMPLETE_MIN_SCORE}")
    livre = resultado["praticada_livre"]
    if not livre.get("completo"):
        partes.append(
            f"faltam praticas livres em dias distintos "
            f"({livre.get('ocorrencias', 0)}/{UNIT_MIN_ATTEMPTS})"
        )
    return "; ".join(partes) if partes else "evidencia parcial"


# ---------------------------------------------------------------------------
# (e) Taxa de acerto com denominador explícito
# ---------------------------------------------------------------------------


def evidence_rate(attempts: Iterable[Any], window: Any = None, now=None) -> float | None:
    """Taxa de acerto dos itens AVALIADOS numa janela.

    Devolve `None` (NUNCA 0) quando `n < EVIDENCE_MIN_ITEMS_FOR_RATE`:
    "ainda não há evidência suficiente" (regra 6).

    O denominador (`n`) é explícito: os itens `verificada` (e os
    legados com denominador) dentro da janela. O numerador são os
    ACERTOS (`acertos == total > 0`).

    `window` pode ser:
    - `None` → todo o histórico;
    - `(inicio, fim)` → tupla de `datetime`/ISO (as bordas podem ser
      `None` = aberta);
    - `{"inicio":…, "fim":…}` → mesmo contrato;
    - um `int` → quantos DIAS para trás de `now` (janela móvel).
    """
    inicio, fim = _janela(window, now)
    itens = [
        linha
        for linha in (attempts or [])
        if _item_avaliado(linha) and _dentro_da_janela(linha, inicio, fim)
    ]
    n = len(itens)
    if n < EVIDENCE_MIN_ITEMS_FOR_RATE:
        return None
    acertos = sum(1 for linha in itens if _acerto_estrito(linha))
    return acertos / n


def _item_avaliado(linha: Any) -> bool:
    """A linha representa um item AVALIADO (denominador da taxa).

    O REPARO (`repair_of` preenchido) NAO e um item avaliado novo: a
    evidencia do ERRO original e a que conta (todo 8 (r)) — o reparo
    nao soma um segundo item nem muda a accuracy.
    """
    estado = _valor(linha, "evidence_state")
    if estado == "verificada":
        return not _e_reparo(linha)
    if estado is None:
        # Legacy (sem `evidence_state`): conta só se tem denominador.
        try:
            return int(_valor(linha, "total")) > 0
        except (TypeError, ValueError):
            return False
    return False


def _janela(window: Any, now=None) -> tuple:
    """Normaliza a janela em `(inicio, fim)` (ambos podem ser None)."""
    if window is None:
        return None, None
    if isinstance(window, bool):
        return None, None
    if isinstance(window, (int, float)):
        fim_dt = db._now_arg(now)
        return fim_dt - timedelta(days=float(window)), fim_dt
    if isinstance(window, dict):
        return window.get("inicio"), window.get("fim")
    try:
        inicio, fim = window
    except (TypeError, ValueError):
        return None, None
    return inicio, fim


def _acerto_estrito(linha: Any) -> bool:
    """True quando o item foi ACERTADO (`acertos == total > 0`).

    Estrito de propósito: uma evidência `desconhecida` tem
    `acertos = total = 0` e NÃO é acerto nem erro.
    """
    try:
        total_i = int(_valor(linha, "total"))
        acertos_i = int(_valor(linha, "acertos"))
    except (TypeError, ValueError):
        return False
    return total_i > 0 and acertos_i == total_i


def _dentro_da_janela(linha: Any, inicio, fim) -> bool:
    if inicio is None and fim is None:
        return True
    momento = _momento(linha)
    if momento is None:
        return False
    if inicio is not None:
        limite = inicio if hasattr(inicio, "tzinfo") else db._parse_iso(inicio)
        if momento < limite:
            return False
    if fim is not None:
        limite = fim if hasattr(fim, "tzinfo") else db._parse_iso(fim)
        if momento > limite:
            return False
    return True


# ---------------------------------------------------------------------------
# (f) Elegibilidade da sessão
# ---------------------------------------------------------------------------


def eligible_sessions(
    sessions: Iterable[Any], attempts: Iterable[Any], *, llm_unavailable: bool = False
) -> list[dict]:
    """Sessões ELEGÍVEIS (regra 7) e se cada uma MOVE a faixa.

    Elegível = sessão não abandonada com >= 1 item `verificada`
    AVALIADO ou >= 1 `praticada` de produção. Exclui sessão com LLM
    indisponível (502) e sessão cuja única evidência é de transcrição
    com confidence baixa (essas são `desconhecida` — não pontuam).

    `praticada` conta como elegível PARA A SESSÃO, mas NUNCA move a
    faixa (regra 9): o motor só ajusta a faixa com `verificada` — daí
    `moves_band` exigir `BAND_MIN_VERIFIED_ITEMS` itens `verificada`
    DISTINTOS (e sem o canal SRS, que nunca entra na bateria).

    Cada sessão devolvida traz `id`, `status`, `unit_id`,
    `verified_items`, `practiced_items`, `accuracy` (da bateria),
    `eligible`, `moves_band` e `band_reason`.
    """
    por_sessao: dict[Any, list] = {}
    for linha in (attempts or []):
        por_sessao.setdefault(_valor(linha, "session_id"), []).append(linha)
    elegiveis: list[dict] = []
    for sessao in sessions or []:
        linhas = por_sessao.get(_valor(sessao, "id"), [])
        if llm_unavailable or _tem_llm_fora(linhas):
            continue
        if _valor(sessao, "status") == "abandonada":
            continue
        resumo = _resumo_da_sessao(linhas)
        if not resumo["evaluated_items"] and not resumo["practiced_items"]:
            continue
        elegiveis.append(
            {
                "id": _valor(sessao, "id"),
                "status": _valor(sessao, "status"),
                "unit_id": _valor(sessao, "unit_id"),
                "verified_items": resumo["verified_items"],
                "evaluated_items": resumo["evaluated_items"],
                "practiced_items": resumo["practiced_items"],
                "accuracy": resumo["accuracy"],
                "eligible": True,
                "moves_band": resumo["verified_items"] >= BAND_MIN_VERIFIED_ITEMS,
                "band_reason": (
                    "bateria fechada"
                    if resumo["verified_items"] >= BAND_MIN_VERIFIED_ITEMS
                    else (
                        "evidencia insuficiente: "
                        f"{resumo['verified_items']} de {BAND_MIN_VERIFIED_ITEMS}"
                    )
                ),
            }
        )
    return elegiveis


def _resumo_da_sessao(linhas: list) -> dict:
    """Bateria fechada da sessão + as práticas de produção.

    - `verified_items`: itens `verificada` DISTINTOS da BATERIA (sem o
      canal SRS e sem a sondagem — regra 15). É o que move a faixa.
    - `evaluated_items`: itens `verificada` AVALIADOS de qualquer canal
      (é o que torna a sessão elegível — regra 7).
    - `accuracy`: sempre da BATERIA (nunca do SRS).

    O REPARO (`repair_of` preenchido) NAO entra na bateria: a evidencia
    que conta e a do ERRO original (todo 8 (r)) — o reparo nao soma um
    segundo item, nao troca o denominador e nao promove a faixa por si
    so (quem promove e a PROXIMA sessao, com a janela relida).
    """
    bateria = _bateria_verificada(linhas)
    avaliados = {
        _valor(linha, "item_id")
        for linha in linhas
        if _valor(linha, "evidence_state") == "verificada"
        and _acertou_na_bateria(linha)
        and not _e_reparo(linha)
    } - {None}
    avaliados |= {
        _valor(linha, "review_opportunity_id")
        for linha in linhas
        if _valor(linha, "evidence_state") == "verificada"
        and _valor(linha, "kind") in ("srs_closed_item", "sondagem")
        and _valor(linha, "review_opportunity_id") is not None
    }
    avaliados |= {
        _valor(linha, "item_id")
        for linha in linhas
        if _valor(linha, "evidence_state") == "verificada"
        and _valor(linha, "kind") in ("srs_closed_item", "sondagem")
        and _valor(linha, "item_id") is not None
    }
    praticadas = [
        linha
        for linha in linhas
        if _valor(linha, "evidence_state") == "praticada"
        and _valor(linha, "kind") in PRODUCTION_KINDS
    ]
    acertos = sum(
        1
        for linha in linhas
        if _acerto_estrito(linha)
        and _acertou_na_bateria(linha)
        and not _e_reparo(linha)
    )
    return {
        "verified_items": len(bateria),
        "evaluated_items": len(avaliados),
        "practiced_items": len(praticadas),
        "accuracy": (acertos / len(bateria)) if bateria else 0.0,
    }


def _e_reparo(linha: Any) -> bool:
    """A linha e um REPARO (`attempts.repair_of` preenchido).

    O reparo nao entra na bateria da sessao (todo 8 (r)): a evidencia
    que conta e a do ERRO original.
    """
    return _valor(linha, "repair_of") is not None

def _acertou_na_bateria(linha: Any) -> bool:
    """Item `verificada` AVALIADO (tem denominador) e fora da bateria.

    Fora da bateria: o canal SRS (`step_id='srs'`) e a SONDAGEM
    (`kind='sondagem'`, que é avaliada à parte — regra 14/15).
    """
    if _valor(linha, "kind") in ("srs_closed_item", "sondagem"):
        return False
    if _rotulo_do_step(_valor(linha, "step_id")) == SRS_STEP_ID:
        return False
    try:
        return int(_valor(linha, "total")) > 0
    except (TypeError, ValueError):
        return False


def _bateria_verificada(linhas: Iterable[Any]) -> set:
    """Itens `verificada` DISTINTOS da bateria fechada da sessão.

    O REPARO (`repair_of` preenchido) NAO entra: a evidencia que conta
    na bateria e a do ERRO original (todo 8 (r)) — o reparo nao soma um
    segundo item nem troca o denominador.
    """
    return {
        _valor(linha, "item_id")
        for linha in linhas
        if _valor(linha, "evidence_state") == "verificada"
        and _acertou_na_bateria(linha)
        and not _e_reparo(linha)
    } - {None}


def _bateria_da_unidade(unit_id: str, linhas: Iterable[Any]) -> set:
    """Itens `verificada` DISTINTOS da bateria da UNIDADE (sem o canal
    SRS e sem a sondagem — regra 15).

    O REPARO (`repair_of` preenchido) nao entra: a evidencia que conta
    e a do ERRO original (todo 8 (r)).
    """
    return {
        _valor(linha, "item_id")
        for linha in linhas
        if _valor(linha, "unit_id") == unit_id
        and _valor(linha, "evidence_state") == "verificada"
        and _acertou_na_bateria(linha)
        and not _e_reparo(linha)
    } - {None}


def _tem_llm_fora(linhas: Iterable[Any]) -> bool:
    for linha in linhas:
        detalhes = _detalhes(linha)
        if detalhes.get("llm_unavailable"):
            return True
    return False


# ---------------------------------------------------------------------------
# (g) Retenção a 7 dias (coorte explícita, origem controlada)
# ---------------------------------------------------------------------------


def retention_7d(user_id: int, now=None) -> dict:
    """Retenção a 7 dias com COORTE PROGRAMADA (regra 10).

    Denominador (`n`): TODAS as linhas de `review_opportunities` com
    `source='curated'` cujo `review_due_at` cai na janela fechada
    `[now - 7 dias, now]` — respondidas ou não (a não respondida conta
    como NÃO retida).

    Numerador (`answered`): oportunidades DA MESMA coorte com
    `status='respondida'` e acerto verificado pelo servidor (o
    `attempt_id` aponta para uma evidência com `acertos == total > 0`).

    `rate` é `None` quando `n < RETENTION_COHORT_MIN_ITEMS` (nunca 0).
    A leitura é SEMPRE por `review_opportunities` — nunca por
    `vocab.due_at` (que o SM-2 sobrescreve) e nunca inclui
    `source='llm'`.
    """
    now_dt = db._now_arg(now)
    inicio = now_dt - timedelta(days=RETENTION_WINDOW_DAYS)
    with _leitura() as c:
        linhas = c.execute(
            "SELECT id, review_due_at, status, attempt_id FROM review_opportunities"
            " WHERE user_id = ? AND source = 'curated'",
            (int(user_id),),
        ).fetchall()
        coorte = []
        for linha in linhas:
            momento = db._parse_iso(linha["review_due_at"])
            if inicio <= momento <= now_dt:
                coorte.append(linha)
        n = len(coorte)
        answered = 0
        for linha in coorte:
            if linha["status"] != "respondida" or not linha["attempt_id"]:
                continue
            tentativa = c.execute(
                "SELECT evidence_state, acertos, total FROM attempts WHERE id = ? AND user_id = ?",
                (linha["attempt_id"], int(user_id)),
            ).fetchone()
            if tentativa is None:
                continue
            if _acerto_estrito(tentativa):
                answered += 1
    rate = (answered / n) if n >= RETENTION_COHORT_MIN_ITEMS else None
    return {"rate": rate, "n": n, "answered": answered}


# ---------------------------------------------------------------------------
# (h) Canais do SRS: autoteste (revisado) e auto-relato (autoavaliado)
# ---------------------------------------------------------------------------


def record_autotest_result(
    user_id: int,
    opportunity_id: int,
    correct: bool,
    session_id: int | None = None,
    now=None,
    *,
    conn=None,
) -> dict:
    """Produtor persistido do AUTOTESTE (canal `revisado`).

    Recebe o `opportunity_id` (nunca o `vocab_id` sozinho: a mesma
    palavra pode ter duas oportunidades na janela — `office` em `A1-U4`
    e em `A2-U5`). O `grade` do SM-2 é FIXADO: 5 quando o aluno
    acertou, 2 quando errou (o grade decide o intervalo da sucessora e,
    por consequência, o instante em que a oportunidade entra na coorte
    de retenção).

    NUMA transação só, com o lock de escrita ANTES das guardas (regra
    13): valida a oportunidade (dono, `source='curated'`, ainda
    pendente) → grava a evidência `verificada` (step `srs`, kind
    `srs_closed_item`) → marca a oportunidade `respondida` → reagenda a
    próxima oportunidade a partir do estado da PRÓPRIA associação. O
    SM-2 na PALAVRA (efeito colateral legado) é aplicado DEPOIS.

    O vencimento da sucessora é `max(due_at_da_associacao,
    review_due_at_da_respondida + 1s, now_da_resposta + 1s)` — o
    terceiro termo é obrigatório: é o que garante que a sucessora NÃO
    nasça vencida. Recusa (erro de domínio → 422 na rota) quando a
    oportunidade é de `source='llm'` ou já foi respondida.
    """
    now_dt = db._now_arg(now)
    now_iso = now_dt.isoformat()
    grade = 5 if correct else 2
    score = 1.0 if correct else 0.0
    with _escrita(conn) as c:
        atual = _oportunidade_respondivel(c, user_id, opportunity_id)
        palavra = _palavra_curada(c, user_id, atual)
        attempt_id = _gravar_evidencia_srs(
            c, user_id=int(user_id), oportunidade=atual, score=score,
            correct=bool(correct), now_iso=now_iso, session_id=session_id,
        )
        sucessora = _criar_sucessora(c, atual, grade, now_dt, now_iso)
        linha = c.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        legado = None
        if conn is not None:
            legado = _aplicar_sm2_palavra(
                c, int(user_id), int(palavra["id"]), grade, now_dt, usar_legado=False
            )
    if conn is None:
        legado = _sm2_legado_fora_da_transacao(
            int(user_id), int(palavra["id"]), grade, now_dt
        )
    return _payload_autotest(
        linha=linha, attempt_id=attempt_id, grade=grade, score=score,
        correct=bool(correct), oportunidade=atual, sucessora=sucessora,
        now_dt=now_dt, legado=legado,
    )


def _sm2_legado_fora_da_transacao(user_id: int, vocab_id: int, grade: int, now_dt):
    """Efeito colateral na PALAVRA compartilhada (`review_vocab` legado).

    Roda FORA da transação do autoteste (que já foi commitada): o
    `due_at` daqui é efeito colateral e NÃO decide o agendamento das
    oportunidades (que vem do estado por associação — regra 13).
    """
    return _aplicar_sm2_palavra(None, user_id, vocab_id, grade, now_dt, usar_legado=True)


def _payload_autotest(
    *, linha, attempt_id, grade, score, correct, oportunidade, sucessora, now_dt, legado
) -> dict:
    """Payload de retorno do autoteste (o `successor_due_at` é o
    vencimento calculado — nunca o `vocab.due_at` da palavra)."""
    return {
        "attempt": _linha_attempt(linha, criada=True),
        "attempt_id": attempt_id,
        "grade": grade,
        "score": score,
        "correct": correct,
        "opportunity_id": int(oportunidade["id"]),
        "successor_id": sucessora,
        "successor_due_at": _vencimento_da_sucessora(oportunidade, grade, now_dt).isoformat(),
        "legacy": legado,
    }


def _oportunidade_respondivel(c, user_id: int, opportunity_id: int):
    """Lê a oportunidade e aplica as guardas do autoteste.

    Recusa (erro de domínio → 422 na rota): oportunidade inexistente,
    de `source='llm'` (a tradução do LLM nunca vira chave de autoteste)
    ou já respondida.
    """
    oportunidade = c.execute(
        "SELECT * FROM review_opportunities WHERE id = ? AND user_id = ?",
        (int(opportunity_id), int(user_id)),
    ).fetchone()
    if oportunidade is None:
        raise ScoringDomainError("oportunidade inexistente", "oportunidade_inexistente")
    if str(oportunidade["source"]) != "curated":
        raise ScoringDomainError(
            "oportunidade de source='llm' nao aceita autoteste: a chave e sempre curada",
            "fonte_nao_curada",
        )
    if str(oportunidade["status"]) == "respondida":
        raise ScoringDomainError("oportunidade ja respondida", "oportunidade_ja_respondida")
    return oportunidade


def _gravar_evidencia_srs(
    c,
    *,
    user_id: int,
    oportunidade,
    score: float,
    correct: bool,
    now_iso: str,
    session_id: int | None,
) -> int:
    """Grava a evidência `verificada` do canal SRS e marca a oportunidade
    como `respondida` (com `attempt_id` e `responded_at`).

    O `unit_id` é DERIVADO da oportunidade (`review_opportunities.unit_id`
    é NOT NULL): o autoteste NÃO recebe `unit_id` do cliente — sem esta
    derivação o INSERT falharia. O `step_id` é o LITERAL de canal
    `'srs'` (não é um passo de currículo).
    """
    detalhes = {
        "channel": SRS_CHANNEL,
        "vocab_id": int(oportunidade["vocab_id"]),
        "source": "curated",
        "opportunity_id": int(oportunidade["id"]),
        "item_type": "translation",
        "language": "pt-BR",
        "matched": bool(correct),
        "partial": False,
        "score": score,
    }
    attempt_id = _inserir_attempt(
        c,
        {
            "user_id": user_id,
            "unit_id": str(oportunidade["unit_id"]),
            "step_id": SRS_STEP_ID,
            "item_id": None,
            "response": None,
            "kind": "srs_closed_item",
            "submission_id": None,
            "now_iso": now_iso,
            "evidence_state": "verificada",
            "score": score,
            "detail": detalhes,
            "marcadores": {"channel": SRS_CHANNEL},
            "session_id": session_id,
            "occurrence_id": None,
            "stt_proof_id": None,
            "repair_of": None,
            "review_opportunity_id": int(oportunidade["id"]),
        },
    )
    c.execute(
        "UPDATE review_opportunities SET status = 'respondida', attempt_id = ?,"
        " responded_at = ? WHERE id = ?",
        (attempt_id, now_iso, int(oportunidade["id"])),
    )
    c.execute(
        "UPDATE vocab SET review_source = ? WHERE id = ? AND user_id = ?",
        (SRS_CHANNEL, int(oportunidade["vocab_id"]), int(user_id)),
    )
    return attempt_id


def record_self_report(
    user_id: int, vocab_id: int, grade: int, now=None, *, conn=None
) -> dict | None:
    """Canal do AUTO-RELATO (`autoavaliado`): a nota do aluno.

    Separate do autoteste em TUDO que é medido:

    - grava `vocab.review_source='auto'`;
    - NÃO grava evidência `verificada`;
    - NÃO marca nenhuma oportunidade como `respondida` e NÃO altera a
      retenção;
    - NÃO conta para `vocab_dominio` (o agregador é do todo 17).

    O `review_vocab` legado É chamado (ele aplica o SM-2 na palavra —
    comportamento atual preservado: `vocab.repetitions`/`ease`/
    `interval_days`/`due_at`): quando o chamador injeta a transação
    (`conn=`), o MESMO SM-2 é aplicado dentro dela (o helper legado
    abriria uma segunda conexão e travaria o lock de escrita).
    """
    now_dt = db._now_arg(now)
    if conn is None:
        # O `review_vocab` legado roda primeiro (transação própria) e o
        # `review_source` é gravado em seguida — o efeito colateral do
        # SM-2 na palavra é separado do canal gravado.
        legado = _aplicar_sm2_palavra(
            None, int(user_id), int(vocab_id), int(grade), now_dt, usar_legado=True
        )
        with _escrita(None) as c:
            existe = c.execute(
                "SELECT id FROM vocab WHERE id = ? AND user_id = ?",
                (int(vocab_id), int(user_id)),
            ).fetchone()
            if existe is None:
                return None
            c.execute(
                "UPDATE vocab SET review_source = ? WHERE id = ? AND user_id = ?",
                (SELF_REPORT_CHANNEL, int(vocab_id), int(user_id)),
            )
    else:
        with _escrita(conn) as c:
            existe = c.execute(
                "SELECT id FROM vocab WHERE id = ? AND user_id = ?",
                (int(vocab_id), int(user_id)),
            ).fetchone()
            if existe is None:
                return None
            legado = _aplicar_sm2_palavra(
                c, int(user_id), int(vocab_id), int(grade), now_dt, usar_legado=False
            )
            c.execute(
                "UPDATE vocab SET review_source = ? WHERE id = ? AND user_id = ?",
                (SELF_REPORT_CHANNEL, int(vocab_id), int(user_id)),
            )
    resultado = dict(legado) if legado else {}
    resultado["review_source"] = SELF_REPORT_CHANNEL
    return resultado


def _palavra_curada(c, user_id: int, oportunidade) -> dict:
    """Linha de `vocab` da oportunidade (tem que ser CURADA)."""
    palavra = c.execute(
        "SELECT * FROM vocab WHERE id = ? AND user_id = ?",
        (int(oportunidade["vocab_id"]), int(user_id)),
    ).fetchone()
    if palavra is None:
        raise ScoringDomainError("palavra inexistente", "palavra_inexistente")
    if str(palavra["source"]) != "curated":
        raise ScoringDomainError(
            "palavra de source='llm' nao aceita autoteste: a chave e sempre curada",
            "fonte_nao_curada",
        )
    return palavra


def _aplicar_sm2_palavra(c, user_id: int, vocab_id: int, grade: int, now_dt, usar_legado: bool):
    """SM-2 na PALAVRA compartilhada (efeito colateral legado).

    `usar_legado=True` chama `db.review_vocab` (o helper que já existe
    e é o que os testes atuais esperam). `usar_legado=False` (quando o
    chamador já tem uma transação aberta) aplica as MESMAS regras
    dentro da transação do chamador — o helper legado abriria uma
    segunda conexão e travaria o lock de escrita.
    """
    if usar_legado:
        linha = db.review_vocab(int(user_id), int(vocab_id), int(grade), now=now_dt)
        return dict(linha) if linha is not None else None
    atual = c.execute(
        "SELECT id, ease, repetitions, interval_days FROM vocab"
        " WHERE id = ? AND user_id = ?",
        (int(vocab_id), int(user_id)),
    ).fetchone()
    if atual is None:
        return None
    ease, repeticoes, intervalo, due_at = _sm2(
        float(atual["ease"] or 2.5),
        int(atual["repetitions"] or 0),
        int(atual["interval_days"] or 0),
        int(grade),
        now_dt,
    )
    c.execute(
        "UPDATE vocab SET ease = ?, interval_days = ?, repetitions = ?, due_at = ?"
        " WHERE id = ? AND user_id = ?",
        (ease, int(intervalo), int(repeticoes), due_at.isoformat(), int(vocab_id), int(user_id)),
    )
    linha = c.execute(
        "SELECT * FROM vocab WHERE id = ? AND user_id = ?", (int(vocab_id), int(user_id))
    ).fetchone()
    return dict(linha) if linha is not None else None


def _vencimento_da_sucessora(oportunidade, grade: int, now_dt):
    """Vencimento da sucessora (estado da PRÓPRIA associação)."""
    _ease, _rep, _intervalo, due_at = _sm2(
        float(oportunidade["ease"] or 2.5),
        int(oportunidade["repetitions"] or 0),
        int(oportunidade["interval_days"] or 0),
        grade,
        now_dt,
    )
    respondida = db._parse_iso(oportunidade["review_due_at"])
    return max(due_at, respondida + timedelta(seconds=1), now_dt + timedelta(seconds=1))


def _sm2(ease_old: float, repetitions_old: int, interval_old: int, grade: int, now_dt):
    """SM-2 simplificado (as MESMAS regras de `db.review_vocab`) aplicado
    ao estado da PRÓPRIA associação (`review_opportunities`)."""
    ease = float(ease_old)
    repetitions = int(repetitions_old)
    interval = int(interval_old)
    if grade <= 2:
        repetitions = 0
        interval = 0
    elif grade == 3:
        repetitions += 1
        interval = 1
        ease = max(1.3, ease - 0.2)
    else:
        repetitions += 1
        if repetitions == 1:
            interval = 1
        elif repetitions == 2:
            interval = 3
        else:
            interval = round(interval * ease_old)
        ease = max(1.3, ease + (0.1 if grade == 5 else 0.0))
    due_at = now_dt + timedelta(days=interval)
    return ease, repetitions, interval, due_at


def _criar_sucessora(c, oportunidade, grade: int, now_dt, now_iso: str) -> int:
    """Cria a próxima oportunidade da MESMA associação."""
    ease, repeticoes, intervalo, due_at = _sm2(
        float(oportunidade["ease"] or 2.5),
        int(oportunidade["repetitions"] or 0),
        int(oportunidade["interval_days"] or 0),
        grade,
        now_dt,
    )
    respondida = db._parse_iso(oportunidade["review_due_at"])
    vencimento = max(due_at, respondida + timedelta(seconds=1), now_dt + timedelta(seconds=1))
    cur = c.execute(
        "INSERT INTO review_opportunities (user_id, vocab_id, source, unit_id,"
        " review_due_at, status, created_at, ease, repetitions, interval_days)"
        " VALUES (?, ?, ?, ?, ?, 'pendente', ?, ?, ?, ?)",
        (
            int(oportunidade["user_id"]),
            int(oportunidade["vocab_id"]),
            "curated",
            str(oportunidade["unit_id"]),
            vencimento.isoformat(),
            now_iso,
            ease,
            repeticoes,
            intervalo,
        ),
    )
    return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# Auxiliares
# ---------------------------------------------------------------------------


@contextmanager
def _escrita(conn=None):
    """Transação de escrita ÚNICA por operação.

    Com `conn` do chamador: usa a conexão/transação dele e NÃO faz
    commit (a transação é do chamador — regra 17). Sem `conn`: abre uma
    transação própria com `BEGIN IMMEDIATE` (o lock de escrita é
    adquirido ANTES de qualquer leitura de guarda — regra 13) e faz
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


@contextmanager
def _leitura():
    c = db.get_connection()
    try:
        yield c
    finally:
        c.close()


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
    """Score da evidência (0..1): do `details_json` ou de acertos/total."""
    detalhes = _detalhes(linha)
    score = detalhes.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        return float(score)
    try:
        total_i = int(_valor(linha, "total"))
        acertos_i = int(_valor(linha, "acertos"))
    except (TypeError, ValueError):
        return 0.0
    if total_i <= 0:
        return 0.0
    return max(0.0, min(1.0, acertos_i / total_i))


def _momento(linha: Any):
    """Instante da evidência (`submitted_at`, senão `criado_em`)."""
    for chave in ("submitted_at", "criado_em"):
        valor = _valor(linha, chave)
        if valor:
            try:
                return db._parse_iso(valor)
            except (TypeError, ValueError):
                continue
    return None


def _rotulo_do_step(step_id: Any) -> str:
    """Rótulo do TIPO de passo (`s1`..`s4`, `srs`).

    Aceita o `step_id` completo (`A1-U1-s4`), o `step_id` de ITEM
    (`A1-U1-s4-i1`) ou o rótulo curto (`s4`): o sufixo `-i<n>` do item é
    removido antes do casamento.
    """
    if not step_id:
        return ""
    texto = re.sub(r"-i\d+$", "", str(step_id))
    casamento = _ROTULO_STEP_RE.match(texto)
    if casamento:
        return casamento.group("rotulo")
    if "-" in texto:
        return texto.rsplit("-", 1)[-1]
    return texto
