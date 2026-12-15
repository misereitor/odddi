"""Famílias de erro e ladder de reparo (todo 6).

Motor de feedback dirigido: classifica a FAMÍLIA do erro do aluno e
deriva o DEGRAU do ladder de reparo. SEM LLM, SEM REDE: a detecção é
determinística e a evidência tem PRODUTOR DEFINIDO.

Contratos que este módulo fixa:

1. `ERROR_FAMILIES`: as 5 famílias alinhadas às categorias do rubric
   existente (`tempo_verbal`, `preposicao`, `ordem_pergunta`,
   `cognato_falso`, `vocabulario`) + o fallback `outro`.
2. `detect_family(text_en, text_pt, context=None)` devolve
   `{family, confidence, evidence}` e ABSTÉM (`family=None`) quando o
   texto é ambíguo. A família só é ativada com evidência EXPLÍCITA e de
   PRODUTOR DEFINIDO:
   (a) o item `verificada` CANÔNICO do currículo cujo conteúdo declara
       a família-alvo — anotação produzida pelo LOADER
       (`app/curriculum.py`), nunca pelo LLM; ou
   (b) um match determinístico contra uma regra curada deste módulo.
   Duas famílias que casam no mesmo texto = ambiguidade = abstention
   (o caso "erro multi-erro sem pista").
   A anotação NUNCA vem de um `error_family` solto no contexto: a ÚNICA
   fonte da família-alvo é o item CANÔNICO resolvido pelo loader. O item
   ENTREGUE pelo chamador só pode CONFIRMAR essa família — nunca a
   criar: um `context["error_family"]` solto, um item que não existe no
   currículo, um item entregue com família DIVERGENTE do canônico, ou
   qualquer anotação que o loader não produz NENHUMA ativam nada — a
   detecção ABSTÉM (nunca `confidence == 1.0`).
3. `LADDER_RUNGS` = 4 degraus: `recast` -> `clarification_request` ->
   `metalinguistic_clue` -> `explicit`. `next_rung` reseta em 0 no
   reparo VÁLIDO, avança 1 no reparo FALHO, não move no reparo
   DESCONHECIDO e nunca pula degrau.
4. `LADDER_TRIGGERS`: o gatilho de retry de cada degrau é EXPLÍCITO e
   testável (`ladder_trigger`/`should_interrupt`).
   `MAX_INTERRUPTIONS_PER_TURN = 1`: no máximo UMA intervenção de
   reparo por turno do aluno (o segundo erro do mesmo turno não gera
   segunda intervenção).
5. `ERROR_FAMILY_PER_SESSION = 1`: só a PRIMEIRA família detectada na
   sessão é ativada (`activate_family`; e `detect_family` NÃO troca a
   família já ativa da sessão quando o contexto traz `user_id` +
   `session_id`).
6. O estado do ladder é PERSISTIDO na tabela `ladder_state` (regra 18),
   com chave POR OCORRÊNCIA `(user_id, session_id, occurrence_id)` —
   o mesmo `item_id` em duas ocorrências são duas linhas independentes.
   NUNCA em `messages.details_json` (a coluna não existe no schema).

Isolamento de domínio: o módulo NÃO importa `app.db`, `app.tutor`,
`app.scoring` nem FastAPI. O acesso ao SQLite é direto (stdlib) sobre
a MESMA env var de `app/db.py` (`DB_PATH`), e o relógio entra
INJETADO (`now=`), no mesmo padrão de `app/db.py:_now_arg`.
"""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app import curriculum

# ---------------------------------------------------------------------------
# (a) Taxonomia
# ---------------------------------------------------------------------------

# As 5 categorias do RUBRIC existente (`tests/fixtures/tutor_cases.json`).
# O fixture tem 20 casos POSITIVOS: ele é exemplo de erro típico, não
# corpus rotulado nem evidência de precisão — as categorias NÃO são um
# classificador validado.
RUBRIC_FAMILIES: tuple[str, ...] = (
    "tempo_verbal",
    "preposicao",
    "ordem_pergunta",
    "cognato_falso",
    "vocabulario",
)

# Fallback: quando a evidência aponta para um erro que não cabe em
# nenhuma das 5 (nunca como resultado de uma regra curada).
FALLBACK_FAMILY: str = "outro"

# Taxonomia completa: 5 famílias do rubric + o fallback `outro`.
ERROR_FAMILIES: tuple[str, ...] = RUBRIC_FAMILIES + (FALLBACK_FAMILY,)

# ---------------------------------------------------------------------------
# (c) Ladder de reparo
# ---------------------------------------------------------------------------

# QUANTIDADE de degraus do ladder (regra 18 do contrato de evidência).
LADDER_RUNGS: int = 4

# Nomes dos degraus, na ordem (índice = degrau).
LADDER_RUNG_NAMES: tuple[str, ...] = (
    "recast",
    "clarification_request",
    "metalinguistic_clue",
    "explicit",
)

# Maior degrau possível (índice): `LADDER_RUNGS - 1`.
LADDER_MAX_RUNG: int = LADDER_RUNGS - 1

# Máximo de INTERVENÇÕES de reparo por turno do aluno (a pesquisa
# recomenda <=2; 1 é o valor conservador e testável).
MAX_INTERRUPTIONS_PER_TURN: int = 1

# Máximo de FAMÍLIAS de erro ativas por sessão (uma por vez).
ERROR_FAMILY_PER_SESSION: int = 1

# ---------------------------------------------------------------------------
# (e) Gatilhos do ladder — explícitos e testáveis
# ---------------------------------------------------------------------------

# Eventos observáveis que podem disparar um degrau.
EVENT_ERRO_REPETIDO: str = "erro_repetido"
EVENT_PEDIDO_ESCLARECIMENTO: str = "pedido_esclarecimento"
EVENT_RESUBMETIDO_ERRADO: str = "resubmissao_errada"
EVENT_SOLUCAO_ENTREGUE: str = "solucao_entregue"

LADDER_EVENTS: tuple[str, ...] = (
    EVENT_ERRO_REPETIDO,
    EVENT_PEDIDO_ESCLARECIMENTO,
    EVENT_RESUBMETIDO_ERRADO,
    EVENT_SOLUCAO_ENTREGUE,
)

# Gatilho de retry por degrau: QUANDO cada degrau dispara. Chaveado pelo
# NOME do degrau (estável), com a lista de eventos que o disparam e a
# descrição em pt-BR (a UI do todo 16 rotula a partir daqui).
LADDER_TRIGGERS: dict[str, dict[str, Any]] = {
    "recast": {
        "eventos": (EVENT_ERRO_REPETIDO,),
        "descricao_pt": "o aluno erra de novo o mesmo item no turno seguinte",
    },
    "clarification_request": {
        "eventos": (EVENT_PEDIDO_ESCLARECIMENTO, EVENT_RESUBMETIDO_ERRADO),
        "descricao_pt": (
            "o aluno pede esclarecimento ou o item e re-submetido errado"
        ),
    },
    "metalinguistic_clue": {
        "eventos": (EVENT_PEDIDO_ESCLARECIMENTO, EVENT_RESUBMETIDO_ERRADO),
        "descricao_pt": (
            "o aluno pede esclarecimento ou o item e re-submetido errado"
        ),
    },
    "explicit": {
        "eventos": (EVENT_SOLUCAO_ENTREGUE,),
        "descricao_pt": (
            "a solucao e entregue (fim da cadeia, sem nova interrupcao)"
        ),
    },
}

# ---------------------------------------------------------------------------
# (d) Resultado do reparo (a ENTRADA do degrau)
# ---------------------------------------------------------------------------

# O reparo é VÁLIDO quando a evidência é `verificada` E o score é 1.0.
REPAIR_VALID: str = "valid"
# O reparo FALHOU quando a evidência é `verificada` e o score é < 1.0.
REPAIR_FAILED: str = "failed"
# Evidência `desconhecida` (texto editado, sem prova, confidence baixa):
# o reparo NÃO demonstra nada — o degrau NÃO se move.
REPAIR_UNKNOWN: str = "unknown"

# ---------------------------------------------------------------------------
# (b) Regras curadas por família
# ---------------------------------------------------------------------------
#
# Cada regra é um PADRÃO DETERMINÍSTICO sobre a produção do aluno em
# inglês (texto normalizado: minúsculas, sem pontuação exceto `?`).
# São de ALTA PRECISÃO por construção: o padrão casa com um erro
# específico, não com um tema. O que casa com o texto errado E o certo
# ao mesmo tempo (o "actually ... in a bank" do fixture, que é uma
# discordância perfeitamente válida) NÃO entra aqui — a abstention é o
# comportamento correto.
#
# `_REGRAS` é ORDENADO (dict): a ordem de percorrimento é a ordem de
# declaração, logo o resultado é determinístico.

_REGRAS: dict[str, tuple[tuple[str, str], ...]] = {
    "tempo_verbal": (
        (r"\b(they|we|you)\s+(is|was)\b", "sujeito com verbo no singular"),
        (r"\b(i|we|they|you)\s+has\b", "singular com 'has' no lugar de 'have'"),
        (r"\b(he|she|it)\s+(go|do)\b", "3a pessoa do singular com base irregular"),
        (
            r"\b(don't|doesn't|didn't|can't|won't)\s+(likes|goes|does|makes|takes|"
            r"says|knows|works|wants|needs|comes|gets|seems|looks|feels|helps|"
            r"uses|reads|writes|plays|drinks|eats|lives|studies|teaches)\b",
            "negacao com verbo na 3a pessoa do singular",
        ),
    ),
    "preposicao": (
        (r"\b(good|bad)\s+in\b", "'good/bad in' no lugar de 'at'"),
        (r"\bmarried\s+with\b", "'married with' no lugar de 'married to'"),
        (r"\bdepend\s+of\b", "'depend of' no lugar de 'depend on'"),
        (r"\bdiscuss\s+about\b", "'discuss about' no lugar de 'discuss'"),
        (r"\baccording\s+of\b", "'according of' no lugar de 'according to'"),
    ),
    "ordem_pergunta": (
        (
            r"\b(where|what|when|why|who|how)\s+(you|i|we|they|he|she)\b",
            "interrogativa sem auxiliar",
        ),
        (
            r"^(you|we|they|he|she|it)\s+[a-z]+[a-z']*\b.*\?$",
            "declaracao com ponto de interrogacao",
        ),
    ),
    "cognato_falso": (
        (r"\b(i|we|he|she)\s+have\s+\d{1,3}\s+years\b", "'have' no lugar de 'be'"),
        (r"\b(i|we|he|she)\s+pretended\b", "'pretend' no lugar de 'intend'"),
    ),
    "vocabulario": (
        (
            r"\b(furnitures|informations|advices|equipments|softwares|feedbacks)\b",
            "plural que nao existe em ingles",
        ),
        (
            r"\b(i|you|he|she|we|they)\s+(am|are|is|was|were)\s+(boring|exciting|"
            r"interesting|surprising|annoying|confusing|embarrassing)\b",
            "adjetivo de estado no lugar de participio",
        ),
        (r"\bborrow\s+me\b", "'borrow me' no lugar de 'lend me'"),
        (
            r"\bmade\s+a\s+(photo|picture)\b",
            "'made a photo' no lugar de 'took a photo'",
        ),
    ),
}

# Pontuação removida na normalização. O `?` e a apostrophe FICAM (o
# `?` distingue a interrogativa; a apostrophe distingue "don't").
_TRIM: re.Pattern[str] = re.compile(r"[^0-9A-Za-zÀ-ÿ_'?\s]")

# Minimo de tokens alfabeticos para o texto ser considerado uma frase
# (um STT corrompido produz sequencias sem verbo e nao casa com nada).
_MIN_TOKENS_ANALISAVEIS: int = 3

# Confianca da deteccao por ANOTACAO do loader (evidencia explicita).
CONFIDENCE_ANOTACAO: float = 1.0
# Confianca da deteccao por REGRA curada (padrao deterministico, mas
# heuristico — nao e evidencia de precisao).
CONFIDENCE_REGRA: float = 0.6
# Confianca da abstention (nenhuma familia ativada).
CONFIDENCE_ABSTENCAO: float = 0.0

# ---------------------------------------------------------------------------
# (b) Estados da anotacao `error_family` (o PRODUTOR decide)
# ---------------------------------------------------------------------------

# A anotacao foi CONFIRMADA pelo item CANONICO do loader: a via (a)
# aplica (confianca 1.0).
ANOTACAO_CONFIRMADA: str = "confirmada"
# NINGUEM declara familia (o item nao tem `error_family`): resta a via
# (b) (regra curada) ou a abstention.
ANOTACAO_AUSENTE: str = "ausente"
# ALGUEM declara uma familia, mas o loader canonico NAO a confirma
# (item inexistente no curriculo, familia que o loader nao produz, ou
# familia divergente da do canonico): a deteccao ABSTEVE — nunca
# `confidence == 1.0` por uma anotacao sem produtor.
ANOTACAO_REJEITADA: str = "rejeitada"


class LadderDomainError(ValueError):
    """Recusa de domínio do ladder (entrada malformada).

    `reason` é o identificador estável do motivo (o chamador traduz em
    422; aqui não há FastAPI).
    """

    def __init__(self, mensagem: str, reason: str = "dominio"):
        super().__init__(mensagem)
        self.reason = reason


# ---------------------------------------------------------------------------
# (b) Detecção de família
# ---------------------------------------------------------------------------


def _normaliza(texto: Any) -> str:
    """Texto normalizado para o casamento das regras (minúsculas, sem
    pontuação exceto `?`, espaços colapsados)."""
    if not isinstance(texto, str):
        return ""
    limpo = _TRIM.sub(" ", texto.casefold())
    return " ".join(limpo.split())


def _tokens_analisaveis(texto_norm: str) -> list[str]:
    """Tokens com letra (um STT corrompido não produz uma frase)."""
    return [t for t in texto_norm.split() if any(ch.isalpha() for ch in t)]


def _familia_declarada(item: Any) -> str | None:
    """A família que um objeto `item` DECLARA, ou `None`.

    Devolve a string declarada (mesmo que fora da taxonomia): o que
    importa aqui é SE HÁ DECLARAÇÃO, não se ela é válida. A validade
    (família da taxonomia) é conferida à parte — uma família fora da
    taxonomia é uma contradição, não uma ausência.
    """
    if not isinstance(item, dict):
        return None
    familia = item.get("error_family")
    if isinstance(familia, str) and familia.strip():
        return familia.strip()
    return None


def _familia_valida(familia: str | None) -> str | None:
    """A família declarada se for REAL da taxonomia (5 do rubric + `outro`).

    Uma família fora da taxonomia (`'familia_inexistente'`) NÃO é uma
    família: ela não ativa nada.
    """
    if familia is not None and familia in ERROR_FAMILIES:
        return familia
    return None


def _anotacao_do_produtor(contexto: dict[str, Any]) -> tuple[str, str, str]:
    """`(estado, familia, item_id)` da ANOTAÇÃO e do seu PRODUTOR.

    O PRODUTOR da anotação `error_family` é o LOADER
    (`app/curriculum.py`): a ÚNICA fonte da família-alvo é o item
    CANÔNICO resolvido por `curriculum.get_item`.

    O item ENTREGUE pelo chamador (`contexto["item"]`) NUNCA cria uma
    família: ele pode apenas CONFIRMAR a família do canônico. Três
    estados:

    - `ANOTACAO_CONFIRMADA`: o canônico declara uma família da
      taxonomia e o item entregue não a contradiz → a via (a) aplica
      (`confidence == 1.0`);
    - `ANOTACAO_AUSENTE`: ninguém declara família → resta a via (b)
      (regra curada) ou a abstention;
    - `ANOTACAO_REJEITADA`: alguém declara uma família, mas o loader
      canônico NÃO a confirma (item inexistente no currículo, família
      que o loader não produz, ou família divergente da do canônico) →
      a detecção ABSTÉM. Nunca `confidence == 1.0` por uma anotação
      que o loader não produz.

    Um `error_family` solto no contexto (sem item) não tem produtor e
    não ativa nada.
    """
    item = contexto.get("item")
    item_id = None
    if isinstance(item, dict):
        bruto = item.get("item_id")
        if isinstance(bruto, str) and bruto:
            item_id = bruto
    if item_id is None:
        bruto = contexto.get("item_id")
        if isinstance(bruto, str) and bruto:
            item_id = bruto
    if item_id is None:
        # Nenhum item: um `error_family` solto no contexto nao tem
        # produtor e nao ativa nada.
        return ANOTACAO_AUSENTE, None, ""

    declarada = _familia_declarada(item)

    # (1) o item CANONICO do loader — a UNICA fonte da anotacao curada.
    canonico = curriculum.get_item(item_id)
    if canonico is None:
        # O item nao existe no curriculo: a anotacao do chamador nao tem
        # produtor (o loader nunca produziu esse item).
        if declarada is not None:
            return ANOTACAO_REJEITADA, None, item_id
        return ANOTACAO_AUSENTE, None, item_id

    canonica = _familia_valida(_familia_declarada(canonico))
    if canonica is None:
        # O canonico nao declara familia (ou declara uma fora da
        # taxonomia): a via (a) nao se aplica.
        if declarada is not None:
            return ANOTACAO_REJEITADA, None, item_id
        return ANOTACAO_AUSENTE, None, item_id

    # A via (a) e do item `verificada` (brief do todo 6): um item
    # `praticada` do canonico nao ativa familia por anotacao. O `kind` do
    # canonico e derivado pelo servidor (regra 11) — o do item entregue
    # pelo chamador NAO e consultado.
    kind = canonico.get("kind")
    if isinstance(kind, str) and kind and kind != "verificada":
        return ANOTACAO_REJEITADA, None, item_id

    # (2) o item ENTREGUE pelo chamador (produto do loader) so CONFIRMA:
    #     se ele contradiz o canonico, a divergencia nao ativa nada.
    if declarada is not None and declarada != canonica:
        return ANOTACAO_REJEITADA, None, item_id

    return ANOTACAO_CONFIRMADA, canonica, str(canonico.get("item_id"))


def _familias_das_regras(texto_norm: str) -> list[tuple[str, str]]:
    """Famílias que casaram com o texto (uma entrada por família)."""
    achados: list[tuple[str, str]] = []
    for familia, regras in _REGRAS.items():
        for padrao, rotulo in regras:
            if re.search(padrao, texto_norm):
                achados.append((familia, rotulo))
                break
    return achados


def detect_family(text_en, text_pt=None, context=None) -> dict:
    """Família de erro do aluno: `{family, confidence, evidence}`.

    `family` é `None` quando o texto é ambíguo (abstention). A família
    só é ativada com evidência EXPLÍCITA e de PRODUTOR DEFINIDO:

    (a) o item `verificada` CANÔNICO do currículo cujo conteúdo declara
        a família-alvo — anotação produzida pelo loader
        (`app/curriculum.py`); ou
    (b) um match determinístico contra uma regra curada deste módulo.

    O item ENTREGUE pelo chamador (`context["item"]`) só CONFIRMA a
    família do canônico: se o item não existe no currículo, ou se a
    família declarada divergir da do canônico, a via (a) NÃO se aplica e
    a detecção ABSTÉM (nunca `confidence == 1.0`).

    NUNCA depende do LLM, NUNCA de uma anotação que o loader não
    produz, e NUNCA classifica texto ambíguo.

    `text_pt` é aceito por simetria de interface (o contexto em
    português do turno); as regras casam sobre a produção em INGLÊS.
    Quando o contexto traz `user_id` + `session_id`, a família JÁ ATIVA
    na sessão prevalece (`ERROR_FAMILY_PER_SESSION = 1`): a detecção
    nova não a substitui.
    """
    ctx = context if isinstance(context, dict) else {}

    estado, familia, item_id = _anotacao_do_produtor(ctx)
    if estado == ANOTACAO_CONFIRMADA:
        deteccao = {
            "family": familia,
            "confidence": CONFIDENCE_ANOTACAO,
            "evidence": (
                f"item {item_id} do curriculo declara error_family={familia} "
                "(produtor: loader app.curriculum)"
            ),
        }
    elif estado == ANOTACAO_REJEITADA:
        # Havia uma anotacao, mas o loader canonico NAO a confirma: a
        # deteccao ABSTEVE (nunca `confidence == 1.0` por uma anotacao
        # que o loader nao produz).
        deteccao = {
            "family": None,
            "confidence": CONFIDENCE_ABSTENCAO,
            "evidence": (
                "anotacao de familia rejeitada: o loader canonico nao "
                "confirma a familia declarada pelo item "
                f"{item_id}; sem familia ativada"
            ),
        }
    else:
        deteccao = _detecta_pelas_regras(text_en)

    ativa = _familia_ativa_da_sessao(ctx)
    if ativa and deteccao["family"] and deteccao["family"] != ativa:
        return {
            "family": ativa,
            "confidence": CONFIDENCE_ANOTACAO,
            "evidence": (
                f"a sessao ja tem a familia {ativa} ativa (uma familia por "
                f"sessao); a deteccao ({deteccao['evidence']}) nao a substitui"
            ),
        }
    return deteccao


def _detecta_pelas_regras(text_en: Any) -> dict:
    """Detecção por REGRA CURADA (a via (b)) — determinística."""
    texto = _normaliza(text_en)
    if len(_tokens_analisaveis(texto)) < _MIN_TOKENS_ANALISAVEIS:
        return {
            "family": None,
            "confidence": CONFIDENCE_ABSTENCAO,
            "evidence": "texto sem frase analisavel (vazio ou transcricao corrompida)",
        }

    achados = _familias_das_regras(texto)
    if len(achados) == 1:
        familia, rotulo = achados[0]
        return {
            "family": familia,
            "confidence": CONFIDENCE_REGRA,
            "evidence": f"regra curada da familia {familia} casou ({rotulo})",
        }
    if len(achados) > 1:
        familias = ", ".join(sorted({f for f, _ in achados}))
        return {
            "family": None,
            "confidence": CONFIDENCE_ABSTENCAO,
            "evidence": (
                f"texto ambiguo: mais de uma familia casou ({familias}); "
                "sem familia ativada"
            ),
        }
    return {
        "family": None,
        "confidence": CONFIDENCE_ABSTENCAO,
        "evidence": "nenhuma evidencia contextual explicita; sem familia ativada",
    }


# ---------------------------------------------------------------------------
# (d) Derivação do degrau
# ---------------------------------------------------------------------------


def _rung_limitado(current_rung: Any) -> int:
    """Degrau normalizado (entrada malformada não estoura a faixa)."""
    if isinstance(current_rung, bool) or not isinstance(current_rung, int):
        return 0
    return max(0, min(current_rung, LADDER_MAX_RUNG))


def next_rung(current_rung, repair_result) -> int:
    """Próximo degrau do ladder a partir do resultado OBSERVÁVEL do
    reparo (a autoridade é o servidor — o LLM só sugere).

    - reparo VÁLIDO (`evidence_state='verificada'` E `score >= 1.0`)
      → reseta para 0;
    - reparo FALHO (`verificada` e `score < 1.0`) → avança 1 degrau;
    - reparo DESCONHECIDO (evidência `desconhecida`) → não move o degrau.

    Nunca pula degrau e nunca estoura `LADDER_RUNGS - 1`.
    """
    atual = _rung_limitado(current_rung)
    if repair_result == REPAIR_VALID:
        return 0
    if repair_result == REPAIR_FAILED:
        return min(atual + 1, LADDER_MAX_RUNG)
    if repair_result == REPAIR_UNKNOWN or repair_result is None:
        return atual
    raise LadderDomainError(
        f"repair_result invalido: {repair_result!r} "
        f"(esperado: {REPAIR_VALID!r}, {REPAIR_FAILED!r} ou {REPAIR_UNKNOWN!r})",
        "repair_result_invalido",
    )


def ladder_trigger(rung: int) -> dict:
    """Gatilho do degrau: `{rung, nome, eventos, descricao_pt}`."""
    nome = LADDER_RUNG_NAMES[_rung_limitado(rung)]
    trigger = LADDER_TRIGGERS[nome]
    return {
        "rung": _rung_limitado(rung),
        "nome": nome,
        "eventos": tuple(trigger["eventos"]),
        "descricao_pt": trigger["descricao_pt"],
    }


def should_interrupt(rung: int, event: str, interruptions: int = 0) -> bool:
    """True quando este degrau DEVE gerar uma interrupção de reparo.

    O gatilho é explícito (`LADDER_TRIGGERS`) e nunca automático. O
    degrau `explicit` encerra a cadeia (a solução é entregue) e portanto
    NÃO gera nova interrupção. `MAX_INTERRUPTIONS_PER_TURN = 1`: o
    segundo erro do mesmo turno não gera segunda intervenção.
    """
    if not isinstance(event, str) or event not in LADDER_EVENTS:
        return False
    if isinstance(interruptions, bool) or not isinstance(interruptions, int):
        interruptions = 0
    if interruptions >= MAX_INTERRUPTIONS_PER_TURN:
        return False
    atual = _rung_limitado(rung)
    if atual >= LADDER_MAX_RUNG:
        return False
    return event in LADDER_TRIGGERS[LADDER_RUNG_NAMES[atual]]["eventos"]


# ---------------------------------------------------------------------------
# (g) Persistência do estado do ladder (regra 18)
# ---------------------------------------------------------------------------

COLUNAS_LADDER_STATE: tuple[str, ...] = (
    "user_id",
    "session_id",
    "occurrence_id",
    "item_id",
    "family",
    "rung",
    "updated_at",
)


def _db_path() -> str:
    """Caminho do banco — MESMA env var de `app/db.py:db_path`.

    O módulo não importa `app.db` (isolamento de domínio), mas precisa
    do MESMO arquivo: `DB_PATH` (default `/data/db/app.db`).
    """
    return os.environ.get("DB_PATH", "/data/db/app.db")


def _conexao() -> sqlite3.Connection:
    """Conexão SQLite (stdlib) no mesmo arquivo do servidor."""
    path = _db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now_arg(now=None) -> datetime:
    """Relógio normalizado — mesmo contrato de `app/db.py:_now_arg`.

    O relógio entra INJETADO (`now=`); o padrão é o UTC do servidor
    (nenhum motor temporal chama `datetime.now()` no caminho principal).
    """
    if isinstance(now, datetime):
        return now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if isinstance(now, str):
        momento = datetime.fromisoformat(now)
        return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _valida_user_id(user_id: Any) -> int:
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        raise LadderDomainError(f"user_id invalido: {user_id!r}", "user_id_invalido")
    return user_id


def _valida_session_id(session_id: Any) -> int:
    if isinstance(session_id, bool) or not isinstance(session_id, int):
        raise LadderDomainError(
            f"session_id invalido: {session_id!r}", "session_id_invalido"
        )
    return session_id


def _valida_occurrence_id(occurrence_id: Any) -> str:
    if not isinstance(occurrence_id, str) or not occurrence_id:
        raise LadderDomainError(
            f"occurrence_id invalido: {occurrence_id!r}", "occurrence_id_invalido"
        )
    return occurrence_id


def _valida_item_id(item_id: Any) -> str:
    if not isinstance(item_id, str) or not item_id:
        raise LadderDomainError(f"item_id invalido: {item_id!r}", "item_id_invalido")
    return item_id


def _valida_rung(rung: Any) -> int:
    if isinstance(rung, bool) or not isinstance(rung, int):
        raise LadderDomainError(f"rung invalido: {rung!r}", "rung_invalido")
    if rung < 0 or rung > LADDER_MAX_RUNG:
        raise LadderDomainError(
            f"rung fora de faixa: {rung!r} (0..{LADDER_MAX_RUNG})", "rung_fora_de_faixa"
        )
    return rung


def _valida_family(family: Any) -> str | None:
    if family is None:
        return None
    if not isinstance(family, str):
        raise LadderDomainError(f"familia invalida: {family!r}", "familia_invalida")
    familia = family.strip()
    if familia not in ERROR_FAMILIES:
        raise LadderDomainError(
            f"familia invalida: {family!r} (esperado: {', '.join(ERROR_FAMILIES)})",
            "familia_invalida",
        )
    return familia


def persist_ladder_state(
    user_id,
    session_id,
    occurrence_id,
    item_id,
    rung,
    family,
    now=None,
    conn=None,
) -> dict:
    """Grava o degrau do ladder na tabela `ladder_state` (regra 18).

    A CHAVE é POR OCORRÊNCIA `(user_id, session_id, occurrence_id)`: o
    mesmo `item_id` em duas ocorrências da mesma sessão são DUAS linhas
    independentes (o degrau de uma não é o degrau da outra).

    A gravação é um UPSERT: gravar de novo a MESMA ocorrência atualiza
    a linha (é assim que o degrau avança). Nada é gravado em
    `messages` (a coluna `details_json` não existe no schema) e nenhum
    áudio/transcrição é duplicado.

    `conn=` (todo 8 (D2)): com a conexão do CHAMADOR, a gravação entra
    na TRANSAÇÃO dele (o mesmo contrato de `app/level.py:evaluate_session`
    e de `app/scoring.py:record_evidence`) — a evidência, o cursor e o
    degrau do ladder de uma submissão passam a ser uma operação
    ATÔMICA (regra 17): uma falha do degrau desfaz TUDO. Sem `conn`, o
    helper abre a própria transação (o comportamento anterior).
    """
    user_id = _valida_user_id(user_id)
    session_id = _valida_session_id(session_id)
    occurrence_id = _valida_occurrence_id(occurrence_id)
    item_id = _valida_item_id(item_id)
    rung = _valida_rung(rung)
    family = _valida_family(family)
    agora = _now_arg(now).isoformat()

    sql_insert = (
        "INSERT INTO ladder_state (user_id, session_id, occurrence_id,"
        " item_id, family, rung, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(user_id, session_id, occurrence_id) DO UPDATE SET"
        " item_id = excluded.item_id, family = excluded.family,"
        " rung = excluded.rung, updated_at = excluded.updated_at"
    )
    sql_leitura = (
        "SELECT user_id, session_id, occurrence_id, item_id, family, rung,"
        " updated_at FROM ladder_state"
        " WHERE user_id = ? AND session_id = ? AND occurrence_id = ?"
    )
    params = (user_id, session_id, occurrence_id, item_id, family, rung, agora)
    if conn is not None:
        # A transacao e do CHAMADOR: grava e le na MESMA conexao (sem
        # commit — quem commit e o chamador).
        conn.execute(sql_insert, params)
        linha = conn.execute(
            sql_leitura, (user_id, session_id, occurrence_id)
        ).fetchone()
        return dict(linha)

    c = _conexao()
    try:
        with c:
            c.execute(sql_insert, params)
        linha = c.execute(
            sql_leitura, (user_id, session_id, occurrence_id)
        ).fetchone()
    finally:
        c.close()
    return dict(linha)


def get_ladder_state(user_id, session_id, occurrence_id, conn=None) -> dict | None:
    """Estado do ladder de UMA ocorrência (lida do banco, sem cache em
    memória) — `None` quando a ocorrência ainda não tem degrau gravado.

    `conn=` (todo 8 (D2)): com a conexão do CHAMADOR, a leitura sai da
    MESMA transação da escrita (o degrau lido e o gravado na mesma
    operação).
    """
    user_id = _valida_user_id(user_id)
    session_id = _valida_session_id(session_id)
    occurrence_id = _valida_occurrence_id(occurrence_id)
    sql = (
        "SELECT user_id, session_id, occurrence_id, item_id, family, rung,"
        " updated_at FROM ladder_state"
        " WHERE user_id = ? AND session_id = ? AND occurrence_id = ?"
    )
    if conn is not None:
        linha = conn.execute(sql, (user_id, session_id, occurrence_id)).fetchone()
        return dict(linha) if linha is not None else None
    c = _conexao()
    try:
        linha = c.execute(sql, (user_id, session_id, occurrence_id)).fetchone()
    finally:
        c.close()
    return dict(linha) if linha is not None else None


def _linha_familia_ativa(user_id: int, session_id: int, conn=None) -> dict | None:
    """Linha da família ativa da sessão: a PRIMEIRA gravada (ordem de
    inserção — `rowid`), entre as que declaram família."""
    sql = (
        "SELECT rowid, user_id, session_id, occurrence_id, item_id, family,"
        " rung, updated_at FROM ladder_state"
        " WHERE user_id = ? AND session_id = ? AND family IS NOT NULL"
        " ORDER BY rowid ASC LIMIT 1"
    )
    if conn is not None:
        try:
            linha = conn.execute(sql, (user_id, session_id)).fetchone()
        except sqlite3.OperationalError:
            return None
        return dict(linha) if linha is not None else None
    c = _conexao()
    try:
        linha = c.execute(sql, (user_id, session_id)).fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        c.close()
    return dict(linha) if linha is not None else None


def _familia_ativa_da_sessao(contexto: dict[str, Any]) -> str | None:
    """Família já ativa na sessão indicada pelo contexto (`user_id` +
    `session_id`), ou `None`."""
    user_id = contexto.get("user_id")
    session_id = contexto.get("session_id")
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return None
    if isinstance(session_id, bool) or not isinstance(session_id, int):
        return None
    linha = _linha_familia_ativa(user_id, session_id)
    return linha["family"] if linha else None


def session_family(user_id, session_id, conn=None) -> str | None:
    """Família de erro ATIVA na sessão (a primeira ativada), ou `None`.

    `conn=` (todo 8 (D2)): com a conexão do CHAMADOR, a leitura sai da
    MESMA transação da escrita.
    """
    linha = _linha_familia_ativa(
        _valida_user_id(user_id),
        _valida_session_id(session_id),
        conn=conn,
    )
    return linha["family"] if linha else None


def activate_family(
    user_id,
    session_id,
    detection,
    occurrence_id,
    item_id,
    now=None,
) -> dict:
    """Ativa a família detectada na sessão — no máximo UMA por sessão
    (`ERROR_FAMILY_PER_SESSION = 1`).

    Devolve `{family, activated, rung, evidence}`:
    - `detection` sem família (abstention) → nada é ativado;
    - sessão que JÁ tem família ativa → a nova família é IGNORADA e a
      ativa é devolvida (`activated=False`);
    - sessão sem família ativa → a família é gravada com degrau 0
      (`activated=True`).
    """
    user_id = _valida_user_id(user_id)
    session_id = _valida_session_id(session_id)
    occurrence_id = _valida_occurrence_id(occurrence_id)
    item_id = _valida_item_id(item_id)
    familia = detection.get("family") if isinstance(detection, dict) else None
    evidence = detection.get("evidence", "") if isinstance(detection, dict) else ""
    if not isinstance(familia, str) or not familia:
        return {
            "family": None,
            "activated": False,
            "rung": None,
            "evidence": evidence or "nenhuma familia detectada; nada ativado",
        }
    familia = _valida_family(familia)

    ativa = _linha_familia_ativa(user_id, session_id)
    if ativa is not None:
        return {
            "family": ativa["family"],
            "activated": False,
            "rung": ativa["rung"],
            "evidence": (
                f"familia {familia} ignorada: a sessao ja tem a familia "
                f"{ativa['family']} ativa (uma familia por sessao)"
            ),
        }

    persist_ladder_state(
        user_id, session_id, occurrence_id, item_id, 0, familia, now=now
    )
    return {
        "family": familia,
        "activated": True,
        "rung": 0,
        "evidence": evidence or f"familia {familia} ativada na sessao",
    }
