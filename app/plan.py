"""Motor do plano diário (todo 4): o plano de hoje, determinístico.

Este módulo é a **única** fonte do "plano de hoje": ele monta a
atribuição do dia (itens SRS vencidos, uma repetição, uma tarefa nova e
— quando a regra 14 autoriza — um item de sondagem da faixa seguinte) e
calcula o `plan_id` determinístico que permite congelar o plano quando a
sessão começa (todo 7).

Contratos que este módulo fixa:

1. `build_today_plan(user_id, now=None) -> dict` é **SOMENTE LEITURA**:
   não grava nada em `vocab`, `review_opportunities`, `attempts` nem
   `learning_sessions`. O seeding é do todo 11 (sucessor).
2. O **clock é injetável** (`now=None` → `db._now_arg(now)`) e o dia é o
   dia LOCAL de `America/Sao_Paulo` (fronteira 03:00Z) — `plan_date` é
   derivado desse dia.
3. `meta_dia_min` (de `user_learning`, default 15) é um **ALVO**, não um
   teto: a meta efetiva é `max(meta_dia_min, fixos + sondagem)`.
4. `goal` (de `user_prefs`) escolhe o **tipo** de tarefa DENTRO da
   unidade alvo pelo mapa curado `GOAL_TASK_AFFINITY`. `goal` nulo,
   vazio ou inválido caem na entrada "sem afinidade" — o `plan_id` não
   pode variar por causa de um onboarding pulado.
5. Os itens SRS vêm de `review_opportunities` **curadas pendentes**
   (NUNCA de `vocab.due_at`) e a **ORDEM É FIXA**:
   `ORDER BY review_due_at ASC, id ASC`. A ordem faz parte da fórmula
   do `plan_id` — sem ela o `today` e o `plan/start` poderiam divergir.
6. O `repeat` é um **slot único** de 4 min, escolhido pela ORDEM TOTAL
   DA FILA: (1º) erro pendente, (2º) `s4` de unidade com `s3` e
   intervalo cumprido (a mais antiga por intervalo decorrido, desempate
   alfabético por `unit_id`), (3º) `s4` com intervalo não cumprido
   (espera o dia seguinte), (4º) `s3` NUNCA entra como `repeat`.
7. A tarefa `new` é a primeira unidade **NÃO DOMINADA** da faixa atual e
   oferece os passos fechados **INCOMPLETOS**; a bateria fecha com
   `>= BAND_MIN_VERIFIED_ITEMS` itens `verificada` DISTINTOS, completada
   com itens ainda não avaliados de OUTRA unidade da MESMA faixa (nunca
   do canal SRS, nunca reavaliando um `item_id`).
8. O `s2` com exigência reduzida (2ª ação do plateau) vira a
   **variante curta** — enunciado + chave curta curada, `language` e
   `answer_key` explícitos — **mantendo o MESMO `item_id`** (só muda a
   `variante`: `normal` | `curta`).
9. A sondagem (`kind='sondagem'`) é um item de TOPO próprio (2 min),
   só entra quando a **regra 14** autoriza (>= 2 sessões elegíveis
   ENCERRADAS com accuracy >= 0.80 E `retention_7d` >= 0.80) e NUNCA
   entra nas duas sessões que a autorizam.
10. O ORÇAMENTO é uma fórmula — o texto, o código e o teste usam a
    MESMA: `fixos = (4 se houver `repeat` atribuído, senão 0) + 5`,
    `sondagem = 2` quando autorizada, `meta_efetiva = max(meta_dia_min,
    fixos + sondagem)` e `itens_srs = min(PLAN_MAX_SRS_ITEMS, max(0,
    floor((meta_efetiva - fixos - sondagem) / PLAN_ITEM_MINUTES)))`.
    O código NUNCA escreve os literais 9 nem 11: escreve
    `fixos + sondagem`.
11. O `plan_id` é o hash de (`user_id`, `plan_date`, lista ACHATADA dos
    itens atribuídos com `kind`/`item_id`/`opportunity_id`/`unit_id`/
    `step_id`/`estimated_min`, a **variante** de cada item de resposta
    fechada e o **apoio efetivo** do dia). NUNCA entram no hash os
    gabaritos (`answer_key`, `keywords`, chave curta), os `occurrence_id`,
    a `reason` textual nem o `can_do`.

MUST NOT (e por quê):

- não chamar LLM (o plano é regra em Python);
- não inventar histórico (a fila é lida, nunca fabricada);
- não congelar a contagem de vencidos junto com o plano (`fila_pendente`
  é lida a cada montagem);
- não criar badge/XP;
- não transformar `meta_dia_min` em teto (o mínimo do dia é
  `fixos + sondagem`, e ele é declarado);
- não ultrapassar a meta efetiva;
- não incluir a sondagem sem autorização nem espremê-la atrás do SRS
  (ela é reservada ANTES dos itens SRS);
- não deixar a sondagem contar para a retenção nem promover sozinha
  (a promoção é do `plan/finish`, todo 7);
- não oferecer a sondagem dentro das duas sessões que a autorizam;
- não expor o gabarito no `plan_id`.

Relógio: nenhum motor temporal usa `datetime.now()` direto — o relógio
é injetável (`now=`) e o padrão vem de `db._now_arg`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import curriculum, db, level, scoring

# ---------------------------------------------------------------------------
# Constantes (thresholds do plano — um lugar só para ajuste)
# ---------------------------------------------------------------------------

# Piso-ALVO de palavras revisadas no dia. Cede SEMPRE que o orçamento
# efetivo não couber 3 palavras — a UI declara o número real e o motivo
# do desvio (nunca promete 3 quando entregou menos).
PLAN_MIN_SRS_ITEMS = 3

# Referência do dia NORMAL (com repetição pendente) = 4 + 5. O mínimo
# EFETIVO do dia é uma FUNÇÃO dos blocos realmente atribuídos
# (`fixos + sondagem`): esta constante é documentação, ela NUNCA entra
# no cálculo.
PLAN_MIN_DAILY_MINUTES = 9

# 1 item de sondagem da faixa seguinte ≈ 2 min (regra 14).
PLAN_SONDAGEM_MINUTES = 2

# Teto de ITENS DE TOPO por dia (a tarefa `new` conta 1, mesmo com
# sub-itens; os sub-itens e o complemento de bateria NÃO contam).
PLAN_MAX_ITEMS = 8

# Nunca mais de 5 palavras vencidas por dia.
PLAN_MAX_SRS_ITEMS = 5

# 1 item de revisão de palavra ≈ 2 min.
PLAN_ITEM_MINUTES = 2

# 1 repetição de tarefa ≈ 4 min (o `repeat` de erro ocupa o MESMO slot).
PLAN_REPEAT_MINUTES = 4

# 1 tarefa de produção nova ≈ 5 min.
PLAN_PRODUCTION_MINUTES = 5

# Dia local do app (pt-BR). A fronteira de dia é 03:00Z.
PLAN_TZ_NAME = "America/Sao_Paulo"

# Fallback fixo (UTC-3) quando o tzdata do sistema não está disponível:
# o Brasil não usa horário de verão desde 2019.
PLAN_TZ_FALLBACK = timezone(timedelta(hours=-3))

# Rótulo do TIPO de passo no fim do `step_id` gravado (`A1-U1-s4` → `s4`).
_ROTULO_STEP_RE = re.compile(r"^(?:.*-)?(?P<rotulo>s[1-4]|srs)$")

# Canal SRS: `step_id` é o LITERAL de canal (nunca um passo de currículo).
SRS_STEP_ID = scoring.SRS_STEP_ID

# Bateria fechada mínima da faixa (regra 15) — fonte única: `app/scoring.py`.
BAND_MIN_VERIFIED_ITEMS = scoring.BAND_MIN_VERIFIED_ITEMS

# Score mínimo para um item fechado contar como completo.
STEP_COMPLETE_MIN_SCORE = scoring.STEP_COMPLETE_MIN_SCORE

# Espaçamento das práticas que provam domínio.
UNIT_SPACING_HOURS = scoring.UNIT_SPACING_HOURS

# Número de práticas que provam domínio.
UNIT_MIN_ATTEMPTS = scoring.UNIT_MIN_ATTEMPTS

# Tipos de item (de evidência) que NUNCA entram na bateria da faixa.
CANAIS_FORA_DA_BATERIA = ("srs_closed_item", "sondagem")

# ---------------------------------------------------------------------------
# Mapa curado goal → tipo de tarefa (IS-3)
# ---------------------------------------------------------------------------
# O `goal` escolhe o TIPO de tarefa DENTRO da unidade alvo (a unidade alvo
# é a primeira NÃO DOMINADA da faixa — o `goal` não muda a unidade). Cada
# entrada declara:
#
# - `tipo`: o identificador do tipo de tarefa (curado, sem valor numérico);
# - `foco`: a frase curta em pt-BR usada no `reason` do item `new`;
# - `passos`: a ORDEM de preferência dos passos dentro da unidade — é ela
#   que decide o `item_id`/`step_id` primários da tarefa `new` (e, por
#   isso, o `goal` muda o `id` da tarefa nova sem trocar a unidade).
#
# `goal` NULO, VAZIO ou INVÁLIDO cai na entrada "sem_afinidade" — assim o
# `plan_id` não varia conforme o preenchimento do onboarding.

GOAL_SEM_AFINIDADE = "sem_afinidade"

GOAL_TASK_AFFINITY: dict[str, dict[str, Any]] = {
    GOAL_SEM_AFINIDADE: {
        "tipo": "tarefa_da_unidade",
        "foco": "praticar a tarefa da unidade",
        "passos": ("s1", "s2", "s3"),
    },
    "viagem": {
        "tipo": "pedir_informacao_e_hospedar",
        "foco": "pedir informação e se hospedar",
        "passos": ("s2", "s1", "s3"),
    },
    "trabalho": {
        "tipo": "apresentar_se_e_falar_da_rotina",
        "foco": "apresentar-se e falar da rotina",
        "passos": ("s1", "s3", "s2"),
    },
    "estudos": {
        "tipo": "estudar_e_explicar",
        "foco": "estudar e explicar o que aprendeu",
        "passos": ("s2", "s3", "s1"),
    },
    "morar-fora": {
        "tipo": "resolver_pendencias_do_dia_a_dia",
        "foco": "resolver as pendências do dia a dia",
        "passos": ("s1", "s2", "s3"),
    },
    "hobby": {
        "tipo": "conversar_sobre_interesses",
        "foco": "conversar sobre os seus interesses",
        "passos": ("s3", "s1", "s2"),
    },
    "outro": {
        "tipo": "tarefa_aberta",
        "foco": "praticar a tarefa da unidade",
        "passos": ("s1", "s2", "s3"),
    },
}

# ---------------------------------------------------------------------------
# Erro de domínio
# ---------------------------------------------------------------------------


class PlanDomainError(ValueError):
    """Recusa de domínio do motor (o chamador traduz em 4xx).

    `reason` é o identificador estável do motivo.
    """

    def __init__(self, mensagem: str, reason: str = "dominio"):
        super().__init__(mensagem)
        self.reason = reason


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def build_today_plan(user_id: int, now=None, unit_id: str | None = None) -> dict:
    """Monta o plano de hoje. **SOMENTE LEITURA** — não grava nada.

    `unit_id=` força a unidade da tarefa `new` (a ESCOLHA do aluno
    dentro da faixa atual — todo 7 (f2)/(f4)): o `plan_id` devolvido é
    o do plano montado COM aquela unidade, e é ele que o `plan/start`
    valida. A unidade precisa ser da FAIXA ATUAL (a oferta é a faixa de
    trabalho) — fora dela, `PlanDomainError('unidade_fora_da_faixa')`.

    Devolve o payload do plano:

    ```
    {
      "plan_id": "…",            # hash determinístico do conteúdo
      "user_id": 7,
      "plan_date": "2026-12-12", # dia local (America/Sao_Paulo)
      "meta_dia_min": 15,        # a meta do aluno (ALVO, não teto)
      "meta_efetiva": 15,        # max(meta_dia_min, fixos + sondagem)
      "minimo_do_dia": 9,        # fixos + sondagem
      "fixos": 9,                # (4 se há repeat) + 5 (tarefa new)
      "sondagem_min": 0,         # 2 quando a sondagem é autorizada
      "itens_srs": 3,
      "fila_pendente": 9,        # vencidos que NÃO couberam no dia
      "nivel": "A1",
      "goal": "viagem",
      "unidade_alvo": "A1-U1",
      "apoio": {"support_level": …, "passos": ["s3"], "acoes": [...]},
      "bateria": {"alvo": 3, "itens": 5, "completa": true},
      "itens": [...],            # itens de TOPO
      "fila_repeticao": [...],   # a fila ORDENADA de repetição
      "total_min": 15,
      "reason": "hoje: 3 palavras para revisar; …",
    }
    ```

    O relógio é injetável (`now=`); o padrão vem de `db._now_arg`.
    """
    alvo = _como_int(user_id)
    if alvo is None:
        raise PlanDomainError("identificador de usuário inválido", "usuario_invalido")
    agora = _agora(now)
    plan_date = _plan_date(agora)
    dia_local = _dia_local(agora)

    perfil = _perfil(alvo)
    prefs = _prefs(alvo)
    meta_dia_min = _meta_dia_min(perfil)
    goal = _goal_normalizado(_valor(prefs, "goal"))

    tentativas = _tentativas(alvo)
    analise = _analisar(tentativas)

    faixa = _faixa_atual(alvo, agora)
    unidades_faixa = _unidades_da_faixa(faixa)
    proxima_faixa = _proxima_faixa(faixa)

    ajuste = _ajuste_de_apoio(alvo, agora)
    support_level = str(ajuste.get("support_level") or "scaffold_medio")
    acoes = list(ajuste.get("acoes") or [])
    passos_com_apoio = sorted(
        {
            str(a.get("destino"))
            for a in acoes
            if a.get("acao") == "aumentar_apoio" and a.get("destino")
        }
    )
    exigencia_reduzida = any(
        a.get("acao") == "reduzir_exigencia" and a.get("destino") == "s2" for a in acoes
    )

    # --- (1) A fila de repetição (ORDEM TOTAL) ----------------------------
    fila = _fila_de_repeticao(analise, agora, dia_local)
    item_repeat = _item_de_repeticao(fila)

    # --- (2) A tarefa nova -------------------------------------------------
    unidade_alvo = _unidade_alvo(unidades_faixa, analise)
    if unit_id is not None:
        unidade_alvo = _unidade_forcada(unidade_alvo, unit_id, unidades_faixa)
    tarefa_new = _montar_tarefa_new(
        unidade_alvo=unidade_alvo,
        unidades_faixa=unidades_faixa,
        analise=analise,
        goal=goal,
        exigencia_reduzida=exigencia_reduzida,
        apoio_s3="s3" in passos_com_apoio,
        item_repeat=item_repeat,
    )

    # --- (3) A sondagem da faixa seguinte (regra 14) -----------------------
    item_sondagem = _item_de_sondagem(
        alvo, agora, faixa, proxima_faixa
    )

    # --- (4) O orçamento (a FÓRMULA é a lei) ------------------------------
    fixos = (PLAN_REPEAT_MINUTES if item_repeat is not None else 0) + PLAN_PRODUCTION_MINUTES
    sondagem_min = PLAN_SONDAGEM_MINUTES if item_sondagem is not None else 0
    meta_efetiva = max(meta_dia_min, fixos + sondagem_min)
    itens_srs = min(
        PLAN_MAX_SRS_ITEMS,
        max(0, (meta_efetiva - fixos - sondagem_min) // PLAN_ITEM_MINUTES),
    )

    # --- (5) Os itens SRS (ordem fixa: review_due_at ASC, id ASC) ---------
    vencidas = _oportunidades_vencidas(alvo, agora)
    srs = [_item_srs(op) for op in vencidas[:itens_srs]]

    # --- (6) A montagem da lista (teto de itens de TOPO) -------------------
    itens: list[dict[str, Any]] = []
    if item_repeat is not None:
        itens.append(item_repeat)
    if tarefa_new is not None:
        itens.append(tarefa_new)
    if item_sondagem is not None:
        itens.append(item_sondagem)
    itens.extend(srs)
    itens = itens[:PLAN_MAX_ITEMS]

    fila_pendente = max(0, len(vencidas) - len(srs))

    achatado = _itens_achatados(itens)
    apoio_efetivo = {
        "support_level": support_level,
        "passos": passos_com_apoio,
        "exigencia_reduzida": bool(exigencia_reduzida),
    }
    plan_id = _plan_id(alvo, plan_date, achatado, apoio_efetivo)

    total_min = sum(int(i["estimated_min"]) for i in itens)
    bateria = _resumo_da_bateria(tarefa_new)
    motivo_dia = _motivo_do_dia(
        n_srs=len(srs),
        minimo=fixos + sondagem_min,
        com_repeat=item_repeat is not None,
        com_sondagem=item_sondagem is not None,
    )

    return {
        "plan_id": plan_id,
        "user_id": int(alvo),
        "plan_date": plan_date,
        "meta_dia_min": meta_dia_min,
        "meta_efetiva": meta_efetiva,
        "minimo_do_dia": fixos + sondagem_min,
        "fixos": fixos,
        "sondagem_min": sondagem_min,
        "itens_srs": len(srs),
        "fila_pendente": fila_pendente,
        "nivel": faixa,
        "goal": goal,
        "goal_tipo": str(GOAL_TASK_AFFINITY[goal]["tipo"]),
        "unidade_alvo": unidade_alvo,
        "apoio": {
            "support_level": support_level,
            "passos": passos_com_apoio,
            "exigencia_reduzida": bool(exigencia_reduzida),
            "acoes": acoes,
        },
        "bateria": bateria,
        "itens": itens,
        "fila_repeticao": fila,
        "total_min": total_min,
        "reason": motivo_dia,
    }


def save_assignment(user_id: int, plan_id: str, plan_date: str, payload) -> dict:
    """Grava o plano ATRIBUÍDO em `learning_sessions` (todo 1).

    Persiste `assignment_json` + `plan_date` (+ `plan_id`) na sessão do
    dia do usuário. Cada item carrega o SEU `unit_id`/`step_id` (um
    plano pode conter itens de unidades diferentes).

    Se ainda não existe sessão para `(user_id, plan_date)`, cria uma
    (`status='em_andamento'`) — o dono do ciclo da sessão é o todo 7
    (`plan/start`), que reusa esta gravação.

    Devolve `{session_id, plan_id, plan_date, assignment}`.
    """
    alvo = _como_int(user_id)
    if alvo is None:
        raise PlanDomainError("identificador de usuário inválido", "usuario_invalido")
    if not plan_date:
        raise PlanDomainError("plan_date obrigatório", "plan_date_invalido")
    agora = _agora(None)
    agora_iso = agora.isoformat()
    assignment = _assignment_normalizada(plan_id, plan_date, payload)
    corpo = json.dumps(assignment, ensure_ascii=False, sort_keys=True)
    with db.get_connection() as conn:
        with conn:
            linha = conn.execute(
                "SELECT id FROM learning_sessions"
                " WHERE user_id = ? AND plan_date = ?"
                " ORDER BY id DESC LIMIT 1",
                (int(alvo), str(plan_date)),
            ).fetchone()
            if linha is None:
                cur = conn.execute(
                    "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                    " atualizado_em, status, unit_id, step_id, assignment_json,"
                    " plan_date, plan_id) VALUES (?, ?, ?, ?, 'em_andamento', ?, ?, ?, ?, ?)",
                    (
                        int(alvo),
                        f"plano {plan_date}",
                        agora_iso,
                        agora_iso,
                        assignment.get("unit_id"),
                        assignment.get("step_id"),
                        corpo,
                        str(plan_date),
                        str(plan_id) if plan_id is not None else None,
                    ),
                )
                session_id = int(cur.lastrowid)
            else:
                session_id = int(linha["id"])
                conn.execute(
                    "UPDATE learning_sessions SET assignment_json = ?, plan_date = ?,"
                    " plan_id = ?, unit_id = ?, step_id = ?, atualizado_em = ?"
                    " WHERE id = ? AND user_id = ?",
                    (
                        corpo,
                        str(plan_date),
                        str(plan_id) if plan_id is not None else None,
                        assignment.get("unit_id"),
                        assignment.get("step_id"),
                        agora_iso,
                        session_id,
                        int(alvo),
                    ),
                )
    return {
        "session_id": session_id,
        "plan_id": plan_id,
        "plan_date": str(plan_date),
        "assignment": assignment,
    }


def public_plan(plano: dict) -> dict:
    """Projeção PÚBLICA do plano (regra 19: a chave NUNCA sai daqui).

    Remove os campos privados de cada item (`answer_key`, `keywords`,
    `expected_word` — a lista é a de `app/curriculum.py`) e mantém
    todo o resto (o `plan_id`, os `unit_id`/`step_id`, o `estimated_min`,
    o `reason`, a `variante` e o `apoio`).

    É a MESMA lista privada do currículo — o servidor remove o gabarito
    ao serializar `plan/today` e `plan/current` (todo 7). O motor NUNCA
    serializa o gabarito por conta própria: o `plan_id` nunca o carrega
    e a chave curta da variante só existe dentro do `assignment_json`
    gravado no servidor.
    """
    if not isinstance(plano, dict):
        return {}
    saida = copy.deepcopy(plano)
    itens = saida.get("itens")
    if isinstance(itens, list):
        saida["itens"] = [_public_item(item) for item in itens]
    fila = saida.get("fila_repeticao")
    if isinstance(fila, list):
        saida["fila_repeticao"] = [_public_item(item) for item in fila]
    return saida


def _public_item(item: dict) -> dict:
    """Item do plano sem os campos privados (gabarito)."""
    if not isinstance(item, dict):
        return item
    saida = dict(item)
    for campo in curriculum.PRIVATE_ITEM_FIELDS:
        saida.pop(campo, None)
    sub_itens = saida.get("sub_itens")
    if isinstance(sub_itens, list):
        saida["sub_itens"] = [_public_item(sub) for sub in sub_itens]
    return saida


def get_assignment(user_id: int, plan_date: str) -> dict | None:
    """Lê o plano atribuído do dia (`assignment_json` + `plan_date`).

    Devolve `{session_id, plan_id, plan_date, assignment}` ou `None`
    quando o dia não tem atribuição.
    """
    alvo = _como_int(user_id)
    if alvo is None:
        raise PlanDomainError("identificador de usuário inválido", "usuario_invalido")
    if not plan_date:
        return None
    with db.get_connection() as conn:
        linha = conn.execute(
            "SELECT id, plan_id, plan_date, assignment_json FROM learning_sessions"
            " WHERE user_id = ? AND plan_date = ?"
            " ORDER BY id DESC LIMIT 1",
            (int(alvo), str(plan_date)),
        ).fetchone()
    if linha is None:
        return None
    bruto = linha["assignment_json"]
    assignment = None
    if bruto:
        try:
            assignment = json.loads(bruto)
        except (TypeError, ValueError):
            assignment = None
    return {
        "session_id": int(linha["id"]),
        "plan_id": linha["plan_id"],
        "plan_date": linha["plan_date"],
        "assignment": assignment,
    }


# ---------------------------------------------------------------------------
# Relógio, dia local e entrada tolerante
# ---------------------------------------------------------------------------


def _agora(now=None) -> datetime:
    """Instante com fuso (injetável; default `db._now_arg`)."""
    try:
        return db._now_arg(now)
    except (TypeError, ValueError) as exc:
        raise PlanDomainError(f"relógio inválido: {exc}", "relogio_invalido") from exc


def _tz():
    """Fuso local do app (com fallback fixo UTC-3)."""
    try:
        return ZoneInfo(PLAN_TZ_NAME)
    except Exception:  # pragma: no cover - tzdata ausente no sistema
        return PLAN_TZ_FALLBACK


def _plan_date(agora: datetime) -> str:
    """Dia local (`America/Sao_Paulo`) em ISO — a fronteira é 03:00Z."""
    return agora.astimezone(_tz()).date().isoformat()


def _dia_local(momento: datetime) -> str:
    """Dia local de um instante (mesma fronteira do `plan_date`)."""
    return momento.astimezone(_tz()).date().isoformat()


def _como_int(valor: Any) -> int | None:
    """Converte para int ou devolve None (entrada malformada)."""
    if valor is None or isinstance(valor, bool):
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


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


# ---------------------------------------------------------------------------
# Leitura do estado do aluno
# ---------------------------------------------------------------------------


def _perfil(user_id: int):
    """Linha de `user_learning` (ou None)."""
    try:
        return db.get_user_learning(user_id)
    except Exception:  # pragma: no cover - banco pré-v4
        return None


def _prefs(user_id: int):
    """Linha de `user_prefs` (ou None)."""
    try:
        return db.get_user_prefs(user_id)
    except Exception:  # pragma: no cover - banco pré-v6
        return None


def _meta_dia_min(perfil: Any) -> int:
    """Meta do dia (ALVO, não teto).

    Entrada malformada (NULL, negativa ou de tipo errado) cai no
    default do schema — nunca derruba a montagem do plano.
    """
    bruto = _valor(perfil, "meta_dia_min")
    if bruto is None or isinstance(bruto, bool):
        return db.META_DIA_MIN_DEFAULT
    try:
        valor = int(bruto)
    except (TypeError, ValueError):
        return db.META_DIA_MIN_DEFAULT
    if valor <= 0:
        return db.META_DIA_MIN_DEFAULT
    return valor


def _goal_normalizado(goal: Any) -> str:
    """Chave do mapa `GOAL_TASK_AFFINITY` (nulo/vazio/inválido → sem afinidade)."""
    if goal is None:
        return GOAL_SEM_AFINIDADE
    texto = str(goal).strip().casefold()
    if not texto or texto not in GOAL_TASK_AFFINITY:
        return GOAL_SEM_AFINIDADE
    return texto


def _tentativas(user_id: int) -> list[dict]:
    """Tentativas (evidências) do usuário, em ordem de gravação."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC",
            (int(user_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def _faixa_atual(user_id: int, agora: datetime) -> str:
    """Faixa de trabalho atual (a persistida — a promoção é do `finish`)."""
    nivel = None
    try:
        estimativa = level.estimate_band(user_id, agora)
        nivel = _valor(estimativa, "nivel_atual")
    except Exception:  # pragma: no cover - estado legado sem as colunas v10
        nivel = None
    if not nivel:
        perfil = _perfil(user_id)
        nivel = _valor(perfil, "nivel")
    nivel = str(nivel) if nivel else ""
    if nivel not in level.LEVELS:
        return level.LEVELS[0]
    return nivel


def _proxima_faixa(faixa: str) -> str | None:
    """Faixa seguinte na ordem de trabalho (None na última)."""
    if faixa not in level.LEVELS:
        return None
    indice = level.LEVELS.index(faixa)
    if indice + 1 >= len(level.LEVELS):
        return None
    return level.LEVELS[indice + 1]


def _unidades_da_faixa(faixa: str) -> list[dict]:
    """Unidades da faixa, na ordem do currículo."""
    return [u for u in curriculum.all_units() if str(u.get("nivel")) == faixa]


def _ajuste_de_apoio(user_id: int, agora: datetime) -> dict:
    """Apoio efetivo do dia (`estimate_band` — LEITURA PURA)."""
    try:
        estimativa = level.estimate_band(user_id, agora)
    except Exception:  # pragma: no cover - estado legado sem as colunas v10
        return {"support_level": "scaffold_medio", "acoes": []}
    ajuste = _valor(estimativa, "support_adjustment")
    if not isinstance(ajuste, dict):
        return {"support_level": "scaffold_medio", "acoes": []}
    return {
        "support_level": str(ajuste.get("support_level") or "scaffold_medio"),
        "acoes": list(ajuste.get("acoes") or []),
    }


# ---------------------------------------------------------------------------
# Análise das evidências
# ---------------------------------------------------------------------------


def _analisar(tentativas: list[dict]) -> dict:
    """Deriva o estado do aluno a partir das evidências acumuladas.

    Devolve:
    - `avaliados`: melhor score por `item_id` (itens `verificada` FORA
      do canal SRS e FORA da sondagem);
    - `erros`: itens respondidos ERRADOS e ainda sem acerto (erro
      pendente) — o `repeat` de maior precedência;
    - `s3`/`s4`: instantes das práticas por unidade;
    - `praticadas_s4_dias`: dias distintos com prática livre.
    """
    avaliados: dict[str, float] = {}
    erros: dict[str, dict] = {}
    s3: dict[str, list[datetime]] = {}
    s4: dict[str, list[datetime]] = {}
    dias_s4: dict[str, set] = {}

    for linha in tentativas:
        estado = _valor(linha, "evidence_state")
        if estado is None:
            continue
        unit_id = str(_valor(linha, "unit_id") or "")
        step_id = _valor(linha, "step_id")
        kind = _valor(linha, "kind")
        item_id = _valor(linha, "item_id")
        rotulo = _rotulo_do_step(step_id)
        momento = _momento(_valor(linha, "submitted_at") or _valor(linha, "criado_em"))

        if estado == "verificada":
            if kind in CANAIS_FORA_DA_BATERIA or rotulo == SRS_STEP_ID:
                continue
            if not item_id:
                continue
            score = _score_da_linha(linha)
            if score > avaliados.get(str(item_id), -1.0):
                avaliados[str(item_id)] = score
            if score < STEP_COMPLETE_MIN_SCORE:
                erros[str(item_id)] = {
                    "item_id": str(item_id),
                    "unit_id": unit_id,
                    "step_id": str(step_id or ""),
                    "instante": momento,
                    "score": score,
                }
            else:
                erros.pop(str(item_id), None)
        elif estado == "praticada":
            if momento is None:
                continue
            if rotulo == "s3" and kind != "free_production":
                s3.setdefault(unit_id, []).append(momento)
            elif rotulo == "s4" and kind != "guided_production":
                s4.setdefault(unit_id, []).append(momento)
                dias_s4.setdefault(unit_id, set()).add(_dia_local(momento))

    return {
        "avaliados": avaliados,
        "erros": erros,
        "s3": s3,
        "s4": s4,
        "dias_s4": dias_s4,
        "tentativas": list(tentativas),
    }


def _momento(valor: Any) -> datetime | None:
    """Instante ISO (ou None)."""
    if not valor:
        return None
    try:
        return db._parse_iso(valor)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# (1) A fila de repetição (ORDEM TOTAL)
# ---------------------------------------------------------------------------


def _fila_de_repeticao(analise: dict, agora: datetime, dia_local: str) -> list[dict]:
    """A fila ORDENADA de repetição (independe da meta do dia).

    Ordem total (regra única):
    1. **erro pendente** (item `verificada` errado, ainda sem acerto) —
       precedência ABSOLUTA;
    2. `s4` pendente de unidade que já tem `s3` e o intervalo cumprido —
       a **mais antiga** por intervalo decorrido, desempate alfabético
       por `unit_id`;
    3. `s4` pendente de unidade com `s3` mas intervalo ainda NÃO
       cumprido — espera o dia seguinte;
    4. `s3` NUNCA entra como `repeat`.

    Nenhuma pendência é perdida: a fila lista tudo, o que não cabe no
    slot do dia continua nela.
    """
    fila: list[dict] = []

    erros = sorted(
        analise["erros"].values(),
        key=lambda e: (e["instante"] or datetime.min.replace(tzinfo=timezone.utc), e["item_id"]),
    )
    for erro in erros:
        fila.append(
            {
                "posicao": len(fila) + 1,
                "motivo": "erro_pendente",
                "unit_id": erro["unit_id"],
                "step_id": erro["step_id"],
                "item_id": erro["item_id"],
                "elegivel_hoje": True,
                "intervalo_horas": 0.0,
            }
        )

    candidatos: list[dict] = []
    for unit_id, momentos_s3 in analise["s3"].items():
        if not momentos_s3:
            continue
        momentos_s4 = analise["s4"].get(unit_id) or []
        dias = analise["dias_s4"].get(unit_id) or set()
        if len(dias) >= UNIT_MIN_ATTEMPTS:
            # A unidade já tem as 2 práticas livres em dias distintos: ela
            # SAI da fila de `repeat` (o derive a marca `dominada`).
            continue
        if not momentos_s4:
            # (O2) 1ª produção livre: entra num dia POSTERIOR ao da `s3`.
            ancora = max(momentos_s3)
            elegivel = _dia_local(ancora) < dia_local
            motivo = "s4_primeira_producao"
        else:
            # (O3) 2ª prática espaçada: >= UNIT_SPACING_HOURS depois da 1ª.
            ancora = max(momentos_s4)
            decorrido = (agora - ancora).total_seconds() / 3600.0
            elegivel = decorrido >= UNIT_SPACING_HOURS
            motivo = "s4_repeticao_espacada"
        candidatos.append(
            {
                "posicao": 0,
                "motivo": motivo,
                "unit_id": unit_id,
                "step_id": f"{unit_id}-s4",
                "item_id": f"{unit_id}-s4-i1",
                "elegivel_hoje": bool(elegivel),
                "intervalo_horas": round((agora - ancora).total_seconds() / 3600.0, 2),
                "_ancora": ancora,
            }
        )

    # (2º) a mais antiga por intervalo decorrido; desempate alfabético.
    candidatos.sort(key=lambda c: (c["_ancora"], c["unit_id"]))
    elegiveis = [c for c in candidatos if c["elegivel_hoje"]]
    aguardando = [c for c in candidatos if not c["elegivel_hoje"]]
    for candidato in elegiveis + aguardando:
        fila.append(
            {
                "posicao": len(fila) + 1,
                "motivo": candidato["motivo"],
                "unit_id": candidato["unit_id"],
                "step_id": candidato["step_id"],
                "item_id": candidato["item_id"],
                "elegivel_hoje": candidato["elegivel_hoje"],
                "intervalo_horas": candidato["intervalo_horas"],
            }
        )
    return fila


def _item_de_repeticao(fila: list[dict]) -> dict | None:
    """O item `repeat` do dia — o PRIMEIRO elegível da fila (slot único).

    O slot é ÚNICO (4 min): quando o erro pendente ocupa o slot, a prática
    espaçada espera o dia seguinte — a fila persiste, nada se perde.
    """
    if not fila:
        return None
    primeiro = fila[0]
    if not primeiro.get("elegivel_hoje"):
        return None
    if primeiro["motivo"] == "erro_pendente":
        item = curriculum.get_item(primeiro["item_id"])
        payload = dict(item) if item else {}
        can_do = str(payload.get("can_do") or "")
        if not can_do:
            can_do = _can_do_da_unidade(primeiro["unit_id"])
        return {
            "kind": "repeat",
            "item_id": primeiro["item_id"],
            "opportunity_id": None,
            "unit_id": primeiro["unit_id"],
            "step_id": primeiro["step_id"],
            "estimated_min": PLAN_REPEAT_MINUTES,
            "item_kind": "verificada",
            "motivo": "erro_pendente",
            "reason": f"repetir: corrigir o erro em {can_do}",
            "can_do": can_do,
            "variante": "normal",
            **{k: v for k, v in payload.items() if k not in ("item_id", "kind")},
        }
    item = curriculum.get_item(primeiro["item_id"])
    payload = dict(item) if item else {}
    can_do = str(payload.get("can_do") or "") or _can_do_da_unidade(primeiro["unit_id"])
    return {
        "kind": "repeat",
        "item_id": primeiro["item_id"],
        "opportunity_id": None,
        "unit_id": primeiro["unit_id"],
        "step_id": primeiro["step_id"],
        "estimated_min": PLAN_REPEAT_MINUTES,
        "item_kind": "praticada",
        "motivo": primeiro["motivo"],
        "reason": f"repetir: {can_do}",
        "can_do": can_do,
        "variante": "normal",
        **{k: v for k, v in payload.items() if k not in ("item_id", "kind")},
    }


def _can_do_da_unidade(unit_id: str) -> str:
    """`can_do` curado da unidade (string vazia se a unidade não existe)."""
    try:
        return str(curriculum.get_unit(unit_id).get("can_do") or "")
    except (curriculum.UnknownUnitError, KeyError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# (2) A tarefa nova
# ---------------------------------------------------------------------------


def _unidade_alvo(unidades_faixa: list[dict], analise: dict) -> str:
    """A primeira unidade NÃO DOMINADA da faixa atual.

    Quando a faixa já tem todas as unidades dominadas, a última unidade
    da faixa é usada (a tarefa `new` continua existindo — sem ela o
    orçamento do dia mudaria).
    """
    if not unidades_faixa:
        return ""
    for unidade in unidades_faixa:
        unit_id = str(unidade["id"])
        if not _dominada(unit_id, analise):
            return unit_id
    return str(unidades_faixa[-1]["id"])


def _unidade_forcada(
    unidade_alvo: str, unit_id: str, unidades_faixa: list[dict]
) -> str:
    """Unidade ESCOLHIDA pelo aluno (todo 7 (f4)).

    A escolha é dentro da FAIXA ATUAL (a faixa de trabalho é o que o
    motor oferece): uma unidade de outra faixa é recusada com
    `PlanDomainError('unidade_fora_da_faixa')` — nunca trocada em
    silêncio.
    """
    escolhido = str(unit_id).strip()
    if not escolhido:
        raise PlanDomainError("unit_id invalido", "unidade_invalida")
    if escolhido not in {str(u["id"]) for u in unidades_faixa}:
        raise PlanDomainError(
            f"unidade fora da faixa atual: {escolhido!r}", "unidade_fora_da_faixa"
        )
    return escolhido


def _dominada(unit_id: str, analise: dict) -> bool:
    """A unidade é `dominada`? (derive autoritativo de `app/scoring.py`).

    O derive lê a evidência ACUMULADA — o motor do plano só o CONSUME.
    """
    master = scoring.unit_mastery(unit_id, analise.get("tentativas") or [])
    return master.get("status") == "dominada"


def _montar_tarefa_new(
    *,
    unidade_alvo: str,
    unidades_faixa: list[dict],
    analise: dict,
    goal: str,
    exigencia_reduzida: bool,
    apoio_s3: bool,
    item_repeat: dict | None,
) -> dict | None:
    """Monta a tarefa `new` (item de TOPO + sub-itens).

    Sub-itens = passos fechados **INCOMPLETOS** da unidade alvo (`s1`,
    `s2`) + o `s3` guiado (quando ainda não praticado) + o complemento
    da bateria fechada (itens `verificada` ainda não avaliados de OUTRA
    unidade da MESMA faixa, nunca do canal SRS).
    """
    if not unidade_alvo:
        return None
    passos = curriculum.unit_steps(unidade_alvo)
    por_rotulo = {str(p["step_id"]).rsplit("-", 1)[-1]: p for p in passos}
    avaliados: dict[str, float] = analise["avaliados"]

    sub_itens: list[dict[str, Any]] = []

    # (a) Passos fechados INCOMPLETOS — só os itens ainda não avaliados.
    for rotulo in ("s1", "s2"):
        passo = por_rotulo.get(rotulo)
        if not passo:
            continue
        if _passo_fechado_completo(passo, avaliados):
            continue
        for item in passo.get("items") or []:
            item_id = str(item.get("item_id"))
            if item_id in avaliados:
                continue
            sub_itens.append(
                _item_de_sub_item(
                    item,
                    kind="new",
                    unidade=unidade_alvo,
                    variante="curta" if (exigencia_reduzida and rotulo == "s2") else "normal",
                    apoio=False,
                )
            )

    # (b) O `s3` guiado — a prática guiada da unidade alvo, ENQUANTO não
    # foi praticada (um `s3` já praticado NÃO é reoferecido: o passo
    # está completo e o `s4` é a oferta seguinte).
    passo_s3 = por_rotulo.get("s3")
    s3_praticado = bool(analise["s3"].get(unidade_alvo))
    if passo_s3 and not s3_praticado:
        for item in passo_s3.get("items") or []:
            sub_itens.append(
                _item_de_sub_item(item, kind="new", unidade=unidade_alvo, variante="normal", apoio=apoio_s3)
            )

    # (c) O complemento da bateria fechada (regra 15): >= 3 itens
    # `verificada` DISTINTOS da faixa atual, completados com itens ainda
    # NÃO avaliados de OUTRA unidade da MESMA faixa.
    distintos = {
        str(i["item_id"]) for i in sub_itens if i.get("item_kind") == "verificada"
    }
    if len(distintos) < BAND_MIN_VERIFIED_ITEMS:
        for unidade in unidades_faixa:
            if str(unidade["id"]) == unidade_alvo:
                continue
            if _dominada(str(unidade["id"]), analise):
                continue
            passos_outra = curriculum.unit_steps(str(unidade["id"]))
            for passo_outra in passos_outra:
                rotulo_outra = str(passo_outra["step_id"]).rsplit("-", 1)[-1]
                if rotulo_outra not in ("s1", "s2"):
                    continue
                for item in passo_outra.get("items") or []:
                    item_id = str(item.get("item_id"))
                    if item_id in avaliados or item_id in distintos:
                        continue
                    sub_itens.append(
                        _item_de_sub_item(
                            item,
                            kind="new",
                            unidade=str(unidade["id"]),
                            variante="curta" if (exigencia_reduzida and rotulo_outra == "s2") else "normal",
                            apoio=False,
                        )
                    )
                    distintos.add(item_id)
                    if len(distintos) >= BAND_MIN_VERIFIED_ITEMS:
                        break
                if len(distintos) >= BAND_MIN_VERIFIED_ITEMS:
                    break
            if len(distintos) >= BAND_MIN_VERIFIED_ITEMS:
                break

    # (d) Fallback: nem a unidade alvo nem a faixa têm item fechado por
    # avaliar → o `new` oferece a PRÁTICA (o `s3` guiado e o `s4`
    # praticado) e a bateria fica incompleta para o dia (sinal honesto,
    # nunca repetição de trabalho).
    if not [i for i in sub_itens if i.get("item_kind") == "verificada"]:
        sub_itens = [i for i in sub_itens if i.get("item_kind") != "verificada"]
        passo_s4 = por_rotulo.get("s4")
        repetiu_s4 = bool(item_repeat) and item_repeat.get("step_id") == f"{unidade_alvo}-s4"
        if passo_s4 and not repetiu_s4 and analise["s4"].get(unidade_alvo):
            for item in passo_s4.get("items") or []:
                if not any(i["item_id"] == item.get("item_id") for i in sub_itens):
                    sub_itens.append(
                        _item_de_sub_item(
                            item, kind="new", unidade=unidade_alvo, variante="normal", apoio=False
                        )
                    )
        # A tarefa `new` EXISTE sempre (o mínimo do dia conta 5 min
        # para ela): sem item de produção, o `s3` guiado entra.
        if not sub_itens and passo_s3:
            for item in passo_s3.get("items") or []:
                sub_itens.append(
                    _item_de_sub_item(
                        item, kind="new", unidade=unidade_alvo, variante="normal", apoio=apoio_s3
                    )
                )

    if not sub_itens:
        return None

    # A ordem dos sub-itens é a PREFERÊNCIA do `goal` dentro da unidade:
    # é ela que decide o `item_id`/`step_id` primários da tarefa `new`.
    preferencia = [str(p) for p in GOAL_TASK_AFFINITY[goal]["passos"]]
    sub_itens.sort(key=lambda i: _ordem_do_sub_item(i, preferencia))

    primario = sub_itens[0]
    can_do = _can_do_da_unidade(unidade_alvo)
    foco = str(GOAL_TASK_AFFINITY[goal]["foco"])
    return {
        "kind": "new",
        "item_id": primario["item_id"],
        "opportunity_id": None,
        "unit_id": unidade_alvo,
        "step_id": primario["step_id"],
        "estimated_min": PLAN_PRODUCTION_MINUTES,
        "item_kind": primario.get("item_kind"),
        "reason": f"nova: {foco}",
        "can_do": can_do,
        "variante": primario.get("variante", "normal"),
        "sub_itens": sub_itens,
    }


def _passo_fechado_completo(passo: dict, avaliados: dict[str, float]) -> bool:
    """Passo fechado completo = TODOS os seus itens com score >= 0.8."""
    itens = passo.get("items") or []
    if not itens:
        return True
    for item in itens:
        item_id = str(item.get("item_id"))
        if avaliados.get(item_id, 0.0) < STEP_COMPLETE_MIN_SCORE:
            return False
    return True


def _ordem_do_sub_item(item: dict, preferencia: list[str]) -> tuple:
    """Ordena os sub-itens pela preferência do `goal` (desempate estável)."""
    rotulo = _rotulo_do_step(item.get("step_id"))
    try:
        posicao = preferencia.index(rotulo)
    except ValueError:
        posicao = len(preferencia)
    return (posicao, str(item.get("unit_id") or ""), str(item.get("item_id") or ""))


def _item_de_sub_item(
    item: dict,
    *,
    kind: str,
    unidade: str,
    variante: str,
    apoio: bool,
) -> dict[str, Any]:
    """Sub-item da tarefa `new` (payload do currículo + metadados)."""
    payload = dict(item)
    saida: dict[str, Any] = {
        "kind": kind,
        "item_id": str(payload.get("item_id")),
        "opportunity_id": None,
        "unit_id": str(payload.get("unit_id") or unidade),
        "step_id": str(payload.get("step_id")),
        "estimated_min": 0,
        "item_kind": str(payload.get("kind") or ""),
        "variante": variante,
        "apoio": bool(apoio),
    }
    for chave, valor in payload.items():
        if chave in ("kind",):
            continue
        saida[chave] = valor
    if variante == "curta":
        saida.update(_variante_curta(payload, unidade))
    return saida


def _variante_curta(item: dict, unidade: str) -> dict:
    """A VARIANTE CURTA do `s2` (2ª ação do plateau).

    O item mantém o **MESMO `item_id`** (só a `variante` muda): o
    enunciado é curto e a chave é uma palavra curada do vocabulário da
    unidade, ligada à frase da unidade. `language` e `answer_key` ficam
    EXPLÍCITOS no item — o servidor remove o gabarito ao serializar
    (todo 7), nunca o motor.
    """
    indice = _indice_do_item(str(item.get("item_id")))
    chave = _chave_curta(unidade, indice)
    return {
        "item_type": "translation",
        "language": curriculum.LANG_EN,
        "answer_key": chave,
        "keywords": [],
        "prompt_pt": (
            "Responda em inglês com UMA palavra (resposta curta) "
            "do vocabulário desta unidade."
        ),
        "variante": "curta",
    }


def _indice_do_item(item_id: str) -> int:
    """Índice do item dentro do passo (`...-s2-i2` → 1)."""
    partes = str(item_id).rsplit("-i", 1)
    if len(partes) != 2:
        return 0
    try:
        return max(0, int(partes[1]) - 1)
    except (TypeError, ValueError):
        return 0


def _chave_curta(unidade: str, indice: int) -> str:
    """Chave curta curada: uma palavra do vocabulário da unidade.

    Determinística e LIGADA à frase da unidade: a n-ésima frase modelo
    quando ela contém uma palavra do vocabulário; senão a n-ésima
    palavra do vocabulário (ordenada por `en`).
    """
    try:
        unit = curriculum.get_unit(unidade)
    except (curriculum.UnknownUnitError, KeyError, ValueError):
        return ""
    vocabulario = [
        str(w.get("en") or "")
        for w in unit.get("vocabulario") or []
        if str(w.get("en") or "")
    ]
    vocabulario.sort(key=lambda en: (en.casefold(), en))
    frases = list(unit.get("frases_modelo") or [])
    if indice < len(frases):
        frase = str(frases[indice])
        tokens = {re.sub(r"[^a-z0-9]", "", t.casefold()) for t in frase.split()}
        for palavra in vocabulario:
            if re.sub(r"[^a-z0-9]", "", palavra.casefold()) in tokens:
                return palavra
    if indice < len(vocabulario):
        return vocabulario[indice]
    return vocabulario[0] if vocabulario else ""


# ---------------------------------------------------------------------------
# (3) A sondagem da faixa seguinte (regra 14)
# ---------------------------------------------------------------------------


def _item_de_sondagem(
    user_id: int, agora: datetime, faixa: str, proxima_faixa: str | None
) -> dict | None:
    """O item de sondagem da faixa seguinte — só quando a REGRA 14 autoriza.

    Autorização (janela de OFERTA): `>= 2` sessões elegíveis
    ENCERRADAS com accuracy `>= LEVEL_MIN_ACCURACY_UP` E
    `retention_7d >= LEVEL_RETENTION_MIN`, lidas no instante da
    montagem. A sondagem NUNCA entra dentro das duas sessões que a
    autorizam (a 3ª é a primeira POSSÍVEL) e NUNCA conta para a
    retenção (é da faixa seguinte, avaliada à parte).
    """
    if not proxima_faixa:
        return None
    try:
        janela = level.offer_window(user_id, agora)
    except Exception:  # pragma: no cover - estado legado sem as colunas v10
        return None
    if len(janela) < level.LEVEL_MIN_SESSIONS:
        return None
    unidades = _unidades_da_faixa(proxima_faixa)
    if not unidades:
        return None
    unit_id = str(unidades[0]["id"])
    passos = curriculum.unit_steps(unit_id)
    if not passos:
        return None
    primeiro = (passos[0].get("items") or [])
    if not primeiro:
        return None
    item = dict(primeiro[0])
    payload = dict(item)
    saida: dict[str, Any] = {
        "kind": "sondagem",
        "item_id": str(payload.get("item_id")),
        "opportunity_id": None,
        "unit_id": str(payload.get("unit_id") or unit_id),
        "step_id": str(payload.get("step_id")),
        "estimated_min": PLAN_SONDAGEM_MINUTES,
        "item_kind": "verificada",
        "reason": "experimente a faixa seguinte",
        "variante": "normal",
        "faixa": proxima_faixa,
    }
    for chave, valor in payload.items():
        if chave == "kind":
            continue
        saida[chave] = valor
    return saida


# ---------------------------------------------------------------------------
# (4) Os itens SRS
# ---------------------------------------------------------------------------


def _oportunidades_vencidas(user_id: int, agora: datetime) -> list[dict]:
    """Oportunidades curadas PENDENTES e vencidas (nunca `vocab.due_at`).

    A ORDEM é fixa e faz parte da fórmula do `plan_id`:
    `review_due_at ASC, id ASC` (o desempate é pelo `id` da oportunidade,
    porque uma unidade semeada compartilha o mesmo `review_due_at`).
    """
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT o.id AS opportunity_id, o.vocab_id, o.unit_id,"
            " o.review_due_at, v.en AS en"
            " FROM review_opportunities o"
            " JOIN vocab v ON v.id = o.vocab_id AND v.user_id = o.user_id"
            " WHERE o.user_id = ? AND o.source = 'curated' AND o.status = 'pendente'",
            (int(user_id),),
        ).fetchall()
    saida: list[dict] = []
    for row in rows:
        due = _momento(row["review_due_at"])
        if due is None or due > agora:
            continue
        saida.append(
            {
                "opportunity_id": int(row["opportunity_id"]),
                "vocab_id": int(row["vocab_id"]),
                "unit_id": str(row["unit_id"] or ""),
                "review_due_at": due,
                "en": str(row["en"] or ""),
            }
        )
    saida.sort(key=lambda o: (o["review_due_at"], o["opportunity_id"]))
    return saida


def _item_srs(oportunidade: dict) -> dict[str, Any]:
    """O item SRS do dia (canal do plano).

    Carrega o payload COMPLETO: `{vocab_id, opportunity_id, en}` — o `en`
    para o card mostrar **só a palavra em inglês** (NUNCA `pt`, NUNCA a
    tradução curada). O `item_id` é o `vocab_id` (o item SRS não é um
    item de currículo) e o `step_id` é o LITERAL de canal `'srs'`.
    """
    return {
        "kind": "srs",
        "item_id": int(oportunidade["vocab_id"]),
        "opportunity_id": int(oportunidade["opportunity_id"]),
        "unit_id": str(oportunidade["unit_id"]),
        "step_id": SRS_STEP_ID,
        "estimated_min": PLAN_ITEM_MINUTES,
        "item_kind": "verificada",
        "reason": "revisar: palavra vencida",
        "vocab_id": int(oportunidade["vocab_id"]),
        "en": str(oportunidade["en"]),
        "variante": "normal",
    }


# ---------------------------------------------------------------------------
# (5) O `plan_id` determinístico
# ---------------------------------------------------------------------------


def _itens_achatados(itens: list[dict]) -> list[dict]:
    """A lista ACHATADA dos itens atribuídos (a base do hash).

    Os itens de TOPO que têm sub-itens (a tarefa `new`) são
    substituídos pelos seus sub-itens; os demais entram como estão.
    """
    achatado: list[dict] = []
    for item in itens:
        sub_itens = item.get("sub_itens")
        if sub_itens:
            achatado.extend(sub_itens)
        else:
            achatado.append(item)
    return achatado


def _plan_id(user_id: int, plan_date: str, achatado: list[dict], apoio: dict) -> str:
    """Hash determinístico do CONTEÚDO do plano.

    Entram: `user_id`, `plan_date`, a lista achatada (com `kind`,
    `item_id`, `opportunity_id`, `unit_id`, `step_id`, `estimated_min` e
    a `variante` de cada item de resposta fechada) e o **apoio efetivo**
    do dia (`support_level` + quais passos recebem o modelo de apoio).

    NUNCA entram: os gabaritos (`answer_key`, `keywords`, a chave curta,
    a frase-modelo), os `occurrence_id`, a `reason` textual e o `can_do`.
    """
    bruto = {
        "user_id": int(user_id),
        "plan_date": str(plan_date),
        "apoio": {
            "support_level": str(apoio.get("support_level") or ""),
            "passos": sorted(str(p) for p in (apoio.get("passos") or [])),
            "exigencia_reduzida": bool(apoio.get("exigencia_reduzida")),
        },
        "itens": [
            {
                "kind": str(i.get("kind") or ""),
                "item_id": i.get("item_id"),
                "opportunity_id": i.get("opportunity_id"),
                "unit_id": i.get("unit_id"),
                "step_id": i.get("step_id"),
                "estimated_min": int(i.get("estimated_min") or 0),
                "variante": i.get("variante"),
            }
            for i in achatado
        ],
    }
    serial = json.dumps(bruto, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(serial.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# (6) A razão do dia e o resumo da bateria
# ---------------------------------------------------------------------------


def _motivo_do_dia(
    *,
    n_srs: int,
    minimo: int,
    com_repeat: bool,
    com_sondagem: bool,
) -> str:
    """A razão do dia: o número REAL de palavras e o motivo do desvio.

    A razão NUNCA promete 3 palavras quando entregou menos: ela diz
    quantas entregou e POR QUÊ o alvo cedeu.
    """
    if n_srs == 1:
        plural = "palavra para revisar"
    else:
        plural = "palavras para revisar"
    partes = [f"hoje: {n_srs} {plural}"]
    if com_sondagem:
        partes.append(f"mínimo do dia: {minimo} min (inclui sondagem da faixa seguinte)")
    elif not com_repeat:
        partes.append(f"mínimo do dia: {minimo} min (dia 1 — sem repetição pendente)")
    else:
        partes.append(f"mínimo do dia: {minimo} min")
    if n_srs < PLAN_MIN_SRS_ITEMS:
        if n_srs == 0:
            partes.append("o tempo não coube revisão; amanhã retoma")
        elif com_sondagem:
            partes.append(
                f"o alvo de {PLAN_MIN_SRS_ITEMS} revisões cede "
                "(a sondagem da faixa seguinte ocupa 2 min)"
            )
        else:
            partes.append(
                f"o alvo de {PLAN_MIN_SRS_ITEMS} revisões cede "
                f"(o tempo do dia comportou {n_srs} revisões)"
            )
    else:
        partes.append(f"o tempo do dia comportou {n_srs} revisões")
    return "; ".join(partes)


def _resumo_da_bateria(tarefa_new: dict | None) -> dict:
    """Resumo da bateria fechada da tarefa `new` (regra 15)."""
    if not tarefa_new:
        return {"alvo": BAND_MIN_VERIFIED_ITEMS, "itens": 0, "completa": False}
    itens = {
        str(i["item_id"])
        for i in (tarefa_new.get("sub_itens") or [])
        if i.get("item_kind") == "verificada"
    }
    return {
        "alvo": BAND_MIN_VERIFIED_ITEMS,
        "itens": len(itens),
        "completa": len(itens) >= BAND_MIN_VERIFIED_ITEMS,
    }


# ---------------------------------------------------------------------------
# (7) A atribuição congelada
# ---------------------------------------------------------------------------


def _assignment_normalizada(plan_id: str, plan_date: str, payload) -> dict:
    """Normaliza o payload da atribuição (cada item com seu `unit_id`/`step_id`)."""
    if isinstance(payload, dict) and "itens" in payload:
        itens = list(payload.get("itens") or [])
        extras = {
            chave: valor
            for chave, valor in payload.items()
            if chave not in ("itens",)
        }
    elif isinstance(payload, list):
        itens = list(payload)
        extras = {}
    else:
        itens = []
        extras = {}

    itens_normalizados: list[dict] = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        normalizado = dict(item)
        normalizado.setdefault("unit_id", None)
        normalizado.setdefault("step_id", None)
        sub_itens = normalizado.get("sub_itens")
        if isinstance(sub_itens, list):
            normalizado["sub_itens"] = [
                {
                    **dict(sub),
                    "unit_id": dict(sub).get("unit_id") or normalizado.get("unit_id"),
                    "step_id": dict(sub).get("step_id") or normalizado.get("step_id"),
                }
                if isinstance(sub, dict)
                else sub
                for sub in sub_itens
            ]
        itens_normalizados.append(normalizado)

    saida = {
        "plan_id": str(plan_id) if plan_id is not None else None,
        "plan_date": str(plan_date),
        "itens": itens_normalizados,
    }
    for chave, valor in extras.items():
        if chave not in saida:
            saida[chave] = valor
    primeiro = itens_normalizados[0] if itens_normalizados else {}
    saida.setdefault("unit_id", primeiro.get("unit_id"))
    saida.setdefault("step_id", primeiro.get("step_id"))
    return saida
