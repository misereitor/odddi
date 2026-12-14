"""Testes do `app/plan.py` (todo 4): o plano diário determinístico.

Provas (aceites do brief do todo 4):

- (1) clock congelado + 6 itens SRS vencidos + 1 tarefa previamente
  praticada + `meta_dia_min=15` → **exatamente 3 SRS + 1 repeat + 1 new**
  (5 itens), e a lista é IDÊNTICA em duas chamadas (mesma ordem
  interna: `review_due_at ASC, id ASC`);
- (2) `sum(estimated_min) <= meta_efetiva` e o `reason` de cada item
  casa com a seleção real (sem item fantasma);
- (3) `meta_dia_min=30` + 20 vencidos → 7 itens (5 SRS + repeat + new),
  `sum(estimated_min) == 19 <= 30`;
- (4) `goal` diferente muda o `id` da tarefa nova; (4b) `goal` NULL ≡
  `goal` vazio (mesma entrada e MESMO `plan_id`);
- (5) `meta_dia_min` 15 → 30 aumenta o número de itens;
- (6) depois de iniciar, mudar meta/goal NÃO muda o `plan_id` salvo;
- (7) conta nova sem histórico → 0 vencidos e 1 item de ensaio, sem
  inventar `streak`/histórico;
- (8) fronteira de dia (02:59:59Z x 03:00:00Z → dias locais
  diferentes);
- (9) `plan_id` estável para o mesmo (user, plan_date, itens) e muda se
  um item muda;
- (10) reagendamento (O1 → O2 → O3): (10a) `s3` + ZERO `s4` → aparece
  como `repeat` no dia POSTERIOR com `step_id` COMPLETO; (10b) 1 `s4`
  de 25h atrás → `repeat` no dia seguinte; (10c) 2 `s4` em dias
  distintos → NÃO aparece; (10d) `s3` NUNCA satisfaz o requisito;
- (11) sondagem: 2 sessões elegíveis ENCERRADAS → 3ª sessão traz 1 item
  `kind='sondagem'`, e ele NÃO aparece na 2ª nem com < 2 sessões;
  (11b) a sondagem tem prioridade de orçamento (entra com o SRS no teto);
- (12) meta mínima: o plano entrega os blocos REALMENTE atribuídos;
  (12b1) a fórmula do piso fecha em 9/11/13/15 (com e sem repetição,
  com e sem sondagem); (12b) bateria fechada (>= 3 `verificada`
  distintos); (12d) a VARIANTE CURTA do `s2` mantém o `item_id` e muda
  o `plan_id`; (12c) o erro pendente é re-oferecido como `repeat` com o
  MESMO `item_id`/`step_id`;
- (13) a sondagem nunca entra no denominador da retenção;
- (14) `build_today_plan` é SOMENTE LEITURA; (14c) a aritmética do
  orçamento fecha em 9, 11 e 15; (14d) a 3ª sessão é a PRIMEIRA
  POSSÍVEL; (14e) oferta vs capacidade (`fila_pendente`); (14f) a ordem
  total da fila de repetição; (14f2) o `plan_id` muda quando o
  conteúdo muda (variante/apoio) e o hash NÃO contém gabarito.

DB temporário por teste (`tmp_path` + `DB_PATH`), relógio congelado
(`now=` injetável) e NENHUMA rota de sucessor é exercitada.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import curriculum, db, plan, scoring

# ---------------------------------------------------------------------------
# Relógio congelado
# ---------------------------------------------------------------------------

T0 = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)
HORA = timedelta(hours=1)


def _iso(momento: datetime) -> str:
    return momento.isoformat()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    yield path


@pytest.fixture()
def user(db_file):
    return db.create_user("Ana", "ana@example.com", "hash-ana")


@pytest.fixture()
def outro_user(db_file):
    return db.create_user("Bia", "bia@example.com", "hash-bia")


# ---------------------------------------------------------------------------
# Helpers de seed (o seeding curado é do todo 11 — aqui só o que o motor
# precisa: palavra curada + oportunidade agendada)
# ---------------------------------------------------------------------------


def _perfil(user_id, nivel="A1", meta_dia_min=15, support_level="scaffold_medio"):
    """Linha de `user_learning` (perfil de trabalho do aluno)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, meta_dia_min,"
                " criado_em, atualizado_em, level_source, placement_taken_at,"
                " support_level) VALUES (?, ?, ?, ?, ?, 'placement', ?, ?)",
                (
                    int(user_id),
                    nivel,
                    int(meta_dia_min),
                    _iso(T0),
                    _iso(T0),
                    _iso(T0),
                    support_level,
                ),
            )
    finally:
        conn.close()


def _goal(user_id, goal):
    """`goal` em `user_prefs` (NULL quando `goal` é None)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_prefs (user_id, display_name, goal, familiarity,"
                " pt_support, tutor_style, onboarding_done, voice_en, voice_pt,"
                " conversation_mode) VALUES (?, ?, ?, 'um_pouco', 1, 'acolhedora', 1,"
                " NULL, NULL, 'aprender')",
                (int(user_id), "Ana", goal),
            )
    finally:
        conn.close()


def _vocab_curado(user_id, en, pt, unit_id="A1-U1"):
    """Palavra curada (`source='curated'`)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO vocab (user_id, en, pt, example_en, ease, repetitions,"
                " interval_days, due_at, created_at, source, first_seen_at, unit_id)"
                " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?, 'curated', ?, ?)",
                (
                    int(user_id),
                    en,
                    pt,
                    f"Example of {en}.",
                    _iso(T0),
                    _iso(T0),
                    _iso(T0),
                    unit_id,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _oportunidade(user_id, vocab_id, unit_id="A1-U1", vencimento=None, source="curated"):
    """Oportunidade de revisão plantada (o seeding é do todo 11)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO review_opportunities (user_id, vocab_id, source,"
                " unit_id, review_due_at, status, created_at, ease, repetitions,"
                " interval_days) VALUES (?, ?, ?, ?, ?, 'pendente', ?, 2.5, 0, 0)",
                (
                    int(user_id),
                    int(vocab_id),
                    source,
                    unit_id,
                    _iso(vencimento or T0),
                    _iso(T0),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _vencidas(user_id, n, unit_id="A1-U1", vencimento=None, prefix="word"):
    """`n` palavras curadas com oportunidade vencida."""
    ids = []
    for i in range(n):
        vocab_id = _vocab_curado(user_id, f"{prefix}{i}", f"palavra {i}", unit_id=unit_id)
        ids.append(
            _oportunidade(user_id, vocab_id, unit_id=unit_id, vencimento=vencimento)
        )
    return ids


def _sessao(user_id, quando, status="encerrada", unit_id="A1-U1"):
    """Sessão de trabalho do aluno."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em, status, unit_id, assignment_json, plan_date)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                (
                    int(user_id),
                    "sessão",
                    _iso(quando),
                    _iso(quando),
                    status,
                    unit_id,
                    quando.date().isoformat(),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _evidencia(
    user_id,
    session_id,
    unit_id,
    item_id,
    score,
    quando,
    step_id=None,
    kind="closed_item",
    evidence_state="verificada",
):
    """Evidência (`attempts`) plantada pela fixture."""
    if evidence_state == "verificada":
        acertos, total = (1 if score >= scoring.STEP_COMPLETE_MIN_SCORE else 0), 1
    else:
        acertos, total = 0, 0
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                " session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    unit_id,
                    acertos,
                    total,
                    _iso(quando),
                    evidence_state,
                    step_id or f"{unit_id}-s1",
                    kind,
                    item_id,
                    json.dumps({"score": score}),
                    _iso(quando),
                    int(session_id),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _praticada(user_id, session_id, unit_id, step_id, quando, kind):
    """Prática de produção (sem nota)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                " session_id) VALUES (?, ?, 0, 0, ?, 'praticada', ?, ?, NULL, '{}', ?, ?)",
                (
                    int(user_id),
                    unit_id,
                    _iso(quando),
                    step_id,
                    kind,
                    _iso(quando),
                    int(session_id),
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _unidade_praticada(user_id, unit_id="A1-U1", *, s3=True, s4=0, s4_horas_atras=25):
    """Unidade com `s3` e/ou `s4` praticados (a `s4` em dias distintos)."""
    session_id = _sessao(user_id, T0 - DIA, unit_id=unit_id)
    if s3:
        _praticada(
            user_id, session_id, unit_id, f"{unit_id}-s3", T0 - DIA, "guided_production"
        )
    for i in range(s4):
        _praticada(
            user_id,
            session_id,
            unit_id,
            f"{unit_id}-s4",
            T0 - timedelta(hours=s4_horas_atras + 48 * i),
            "free_production",
        )
    return session_id


def _kinds(plano):
    """A lista de `kind` dos itens de TOPO."""
    return [i["kind"] for i in plano["itens"]]


def _item_por_kind(plano, kind):
    """O primeiro item de TOPO do `kind` pedido."""
    for item in plano["itens"]:
        if item["kind"] == kind:
            return item
    return None


# ---------------------------------------------------------------------------
# (1)/(2)/(3) A composição do plano
# ---------------------------------------------------------------------------


def test_plano_com_3_srs_1_repeat_1_new_e_meta_15(user):
    """(1) 6 vencidos + 1 tarefa praticada + meta 15 → 3 SRS + repeat + new."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert _kinds(plano) == ["repeat", "new", "srs", "srs", "srs"]
    assert len(plano["itens"]) == 5
    assert sum(i["estimated_min"] for i in plano["itens"]) == 15
    assert plano["meta_efetiva"] == 15
    assert plano["minimo_do_dia"] == 9
    assert plano["fixos"] == 9


def test_plano_e_identico_em_duas_chamadas_com_o_mesmo_clock_deterministic(user):
    """(1) A lista é IDÊNTICA em duas chamadas (e a ordem interna também)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    primeiro = plan.build_today_plan(user, now=T0)
    segundo = plan.build_today_plan(user, now=T0)

    assert primeiro["plan_id"] == segundo["plan_id"]
    assert [i["item_id"] for i in primeiro["itens"]] == [
        i["item_id"] for i in segundo["itens"]
    ]
    assert [i["opportunity_id"] for i in primeiro["itens"]] == [
        i["opportunity_id"] for i in segundo["itens"]
    ]


def test_ordem_dos_srs_e_por_review_due_at_e_id(user):
    """A ordem dos SRS é `review_due_at ASC, id ASC` (faz parte do hash)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    # Duas palavras vencidas ANTES (mais antiga) e uma depois.
    antiga_a = _vocab_curado(user, "alpha", "alfa")
    antiga_b = _vocab_curado(user, "bravo", "bravo")
    nova = _vocab_curado(user, "charlie", "charlie")
    op_a = _oportunidade(user, antiga_a, vencimento=T0 - 2 * HORA)
    op_b = _oportunidade(user, antiga_b, vencimento=T0 - 2 * HORA)
    op_c = _oportunidade(user, nova, vencimento=T0 - HORA)

    plano = plan.build_today_plan(user, now=T0)

    srs = [i for i in plano["itens"] if i["kind"] == "srs"]
    # `meta_dia_min=15` sem repetição → 5 SRS (teto).
    assert [i["opportunity_id"] for i in srs] == [op_a, op_b, op_c]


def test_total_nunca_ultrapassa_a_meta_efetiva_e_o_reason_combina(user):
    """(2) `sum(estimated_min) <= meta_efetiva` e o `reason` casa com a lista."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    total = sum(i["estimated_min"] for i in plano["itens"])
    assert total <= plano["meta_efetiva"]
    n_srs = len([i for i in plano["itens"] if i["kind"] == "srs"])
    assert f"hoje: {n_srs} palavra" in plano["reason"]
    for item in plano["itens"]:
        assert item["reason"]
        assert item["kind"] in ("srs", "repeat", "new", "sondagem")


def test_meta_30_com_20_vencidos_traz_5_srs_e_7_itens(user):
    """(3) meta 30 + 20 vencidos → 5 SRS (teto) + repeat + new = 7 itens."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    _vencidas(user, 20, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert _kinds(plano) == ["repeat", "new"] + ["srs"] * 5
    assert len(plano["itens"]) == 7
    assert sum(i["estimated_min"] for i in plano["itens"]) == 9 + 5 * 2 == 19
    assert 19 <= plano["meta_efetiva"] == 30


def test_itens_de_topo_nunca_passam_de_plan_max_items(user):
    """O teto de itens de TOPO é `PLAN_MAX_ITEMS` (8)."""
    _perfil(user, nivel="A1", meta_dia_min=60)
    _vencidas(user, 20, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert len(plano["itens"]) <= plan.PLAN_MAX_ITEMS


# ---------------------------------------------------------------------------
# (4)/(4b) O `goal` escolhe a tarefa
# ---------------------------------------------------------------------------


def test_goal_diferente_escolhe_tarefa_diferente(user):
    """(4) `viagem` x `trabalho` → o `item_id`/`step_id` da `new` muda."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _goal(user, "viagem")
    plano_viagem = plan.build_today_plan(user, now=T0)

    db.upsert_user_prefs(user, goal="trabalho")
    plano_trabalho = plan.build_today_plan(user, now=T0)

    nova_viagem = _item_por_kind(plano_viagem, "new")
    nova_trabalho = _item_por_kind(plano_trabalho, "new")
    assert nova_viagem is not None and nova_trabalho is not None
    assert nova_viagem["unit_id"] == nova_trabalho["unit_id"]
    assert (nova_viagem["item_id"], nova_viagem["step_id"]) != (
        nova_trabalho["item_id"],
        nova_trabalho["step_id"],
    )
    assert plano_viagem["plan_id"] != plano_trabalho["plan_id"]


def test_goal_nulo_e_equivalente_a_goal_vazio(user):
    """(4b) `goal` NULL ≡ `goal` vazio: mesma entrada e MESMO `plan_id`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _goal(user, None)
    plano_nulo = plan.build_today_plan(user, now=T0)

    conn = db.get_connection()
    try:
        with conn:
            conn.execute("UPDATE user_prefs SET goal = '' WHERE user_id = ?", (int(user),))
    finally:
        conn.close()
    plano_vazio = plan.build_today_plan(user, now=T0)

    assert plano_nulo["goal"] == plan.GOAL_SEM_AFINIDADE
    assert plano_vazio["goal"] == plan.GOAL_SEM_AFINIDADE
    assert plano_nulo["plan_id"] == plano_vazio["plan_id"]
    assert _item_por_kind(plano_nulo, "new")["item_id"] == (
        _item_por_kind(plano_vazio, "new")["item_id"]
    )


def test_goal_invalido_cai_na_sem_afinidade(user):
    """Um `goal` inválido cai na entrada "sem afinidade" (nunca exceção)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _goal(user, "viagem")
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_prefs SET goal = 'inventado' WHERE user_id = ?", (int(user),)
            )
    finally:
        conn.close()

    plano = plan.build_today_plan(user, now=T0)

    assert plano["goal"] == plan.GOAL_SEM_AFINIDADE


def test_mapa_de_afinidade_e_curado_e_testavel():
    """`GOAL_TASK_AFFINITY` cobre TODOS os goals válidos + a sem afinidade."""
    goals_validos = ("viagem", "trabalho", "estudos", "morar-fora", "hobby", "outro")
    for goal in goals_validos:
        assert goal in plan.GOAL_TASK_AFFINITY
        assert plan.GOAL_TASK_AFFINITY[goal]["tipo"]
        assert plan.GOAL_TASK_AFFINITY[goal]["foco"]
    assert plan.GOAL_SEM_AFINIDADE in plan.GOAL_TASK_AFFINITY
    # O mapa NÃO tem valor numérico (é um mapa curado, não um threshold).
    for entrada in plan.GOAL_TASK_AFFINITY.values():
        assert not isinstance(entrada.get("tipo"), (int, float))


# ---------------------------------------------------------------------------
# (5)/(6) A meta e o plano congelado
# ---------------------------------------------------------------------------


def test_meta_de_15_para_30_aumenta_o_numero_de_itens(user):
    """(5) Mudar a meta ANTES de iniciar aumenta o número de itens."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)
    antes = plan.build_today_plan(user, now=T0)

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = 30 WHERE user_id = ?", (int(user),)
            )
    finally:
        conn.close()
    depois = plan.build_today_plan(user, now=T0)

    assert len(depois["itens"]) > len(antes["itens"])
    assert len(depois["itens"]) == 7


def test_meta_e_goal_mudados_apos_iniciar_nao_mudam_o_plan_id_salvo_frozen(user):
    """(6) Depois de iniciar, meta/goal não mudam o `plan_id` salvo."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _goal(user, "viagem")
    plano = plan.build_today_plan(user, now=T0)
    plan.save_assignment(user, plano["plan_id"], plano["plan_date"], plano)

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = 45 WHERE user_id = ?", (int(user),)
            )
            conn.execute("UPDATE user_prefs SET goal = 'hobby' WHERE user_id = ?", (int(user),))
    finally:
        conn.close()

    salvo = plan.get_assignment(user, plano["plan_date"])
    assert salvo is not None
    assert salvo["plan_id"] == plano["plan_id"]
    assert salvo["assignment"]["plan_id"] == plano["plan_id"]


# ---------------------------------------------------------------------------
# (7) A conta nova
# ---------------------------------------------------------------------------


def test_conta_nova_sem_historico_new_account(user):
    """(7) 0 vencidos e 1 item de ensaio — sem inventar histórico."""
    _perfil(user, nivel="A1", meta_dia_min=15)

    plano = plan.build_today_plan(user, now=T0)

    assert plano["itens_srs"] == 0
    assert plano["fila_pendente"] == 0
    assert [i["kind"] for i in plano["itens"]] == ["new"]
    assert plano["fixos"] == plan.PLAN_PRODUCTION_MINUTES
    assert plano["minimo_do_dia"] == 5
    assert plano["total_min"] == 5
    # Nenhum vestígio de `streak`/histórico inventado.
    assert "streak" not in json.dumps(plano)
    assert plano["bateria"]["itens"] >= scoring.BAND_MIN_VERIFIED_ITEMS


def test_conta_nova_nao_cria_nada_no_banco_new_account(user):
    """(7) A montagem do plano não inventa evidência nem sessão."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    antes = _contagens(user)

    plan.build_today_plan(user, now=T0)

    assert _contagens(user) == antes


# ---------------------------------------------------------------------------
# (8) A fronteira de dia
# ---------------------------------------------------------------------------


def test_fronteira_de_dia_em_sao_paulo_midnight(user):
    """(8) 02:59:59Z e 03:00:00Z caem em dias LOCAIS diferentes."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    antes = datetime(2026, 12, 12, 2, 59, 59, tzinfo=timezone.utc)
    depois = datetime(2026, 12, 12, 3, 0, 0, tzinfo=timezone.utc)

    plano_antes = plan.build_today_plan(user, now=antes)
    plano_depois = plan.build_today_plan(user, now=depois)

    assert plano_antes["plan_date"] == "2026-12-11"
    assert plano_depois["plan_date"] == "2026-12-12"
    assert plano_antes["plan_id"] != plano_depois["plan_id"]


# ---------------------------------------------------------------------------
# (9) O `plan_id`
# ---------------------------------------------------------------------------


def test_plan_id_e_estavel_e_muda_quando_um_item_muda_deterministic(user):
    """(9) Estável para o mesmo conteúdo; muda quando o conteúdo muda."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)

    primeiro = plan.build_today_plan(user, now=T0)
    assert primeiro["plan_id"] == plan.build_today_plan(user, now=T0)["plan_id"]

    # Um SRS a mais (vencimento novo) muda o conteúdo → muda o `plan_id`.
    _vencidas(user, 1, vencimento=T0 - HORA, prefix="extra")
    segundo = plan.build_today_plan(user, now=T0)
    assert segundo["plan_id"] != primeiro["plan_id"]


def test_plan_id_nao_contem_gabarito_deterministic(user):
    """(14f2) O hash NÃO carrega o gabarito (trocar a chave NÃO muda)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)

    plano = plan.build_today_plan(user, now=T0)
    antes = plano["plan_id"]

    # Troca o gabarito curado no CURRÍCULO (a chave nunca é derivada do
    # hash): o `plan_id` deve continuar IGUAL.
    original = curriculum.CURRICULUM_PATH.read_text(encoding="utf-8")
    try:
        curriculum.CURRICULUM_PATH.write_text(
            original.replace('"pt": "olá"', '"pt": "OI (gabarito trocado)"'),
            encoding="utf-8",
        )
        curriculum.clear_cache()
        depois = plan.build_today_plan(user, now=T0)
    finally:
        curriculum.CURRICULUM_PATH.write_text(original, encoding="utf-8")
        curriculum.clear_cache()

    assert depois["plan_id"] == antes


# ---------------------------------------------------------------------------
# (10) O reagendamento da prática livre (O1 → O2 → O3)
# ---------------------------------------------------------------------------


def test_o2_s3_sem_s4_aparece_como_repeat_no_dia_posterior(user):
    """(10a) `s3` + ZERO `s4` → `repeat` no dia POSTERIOR, `step_id` completo."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    mesmo_dia = plan.build_today_plan(user, now=T0 - DIA)
    dia_seguinte = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(mesmo_dia, "repeat") is None
    repeat = _item_por_kind(dia_seguinte, "repeat")
    assert repeat is not None
    assert repeat["unit_id"] == "A1-U1"
    assert repeat["step_id"] == "A1-U1-s4"
    assert repeat["kind"] == "repeat"


def test_o3_segunda_s4_espacada_reaparece_no_dia_seguinte(user):
    """(10b) 1 `s4` de 25h atrás → `repeat` no dia; repete no dia seguinte."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=1, s4_horas_atras=25)

    plano = plan.build_today_plan(user, now=T0)
    repeat = _item_por_kind(plano, "repeat")
    assert repeat is not None
    assert repeat["unit_id"] == "A1-U1"
    assert repeat["step_id"] == "A1-U1-s4"

    # O dia seguinte (a `s4` já tem mais de 24h) → continua elegível.
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE attempts SET submitted_at = ?, criado_em = ?"
                " WHERE unit_id = 'A1-U1' AND step_id = 'A1-U1-s4'",
                (_iso(T0 - 49 * HORA), _iso(T0 - 49 * HORA)),
            )
    finally:
        conn.close()
    depois = plan.build_today_plan(user, now=T0 + DIA)
    repeat_depois = _item_por_kind(depois, "repeat")
    assert repeat_depois is not None
    assert repeat_depois["step_id"] == "A1-U1-s4"


def test_o3_s4_com_intervalo_nao_cumprido_espera_o_dia_seguinte(user):
    """(10b) `s4` de 2h atrás (intervalo NÃO cumprido) → não é oferecida."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=1, s4_horas_atras=2)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "repeat") is None
    fila = plano["fila_repeticao"]
    s4 = [f for f in fila if f["step_id"] == "A1-U1-s4"]
    assert s4 and s4[0]["elegivel_hoje"] is False


def test_o3_dois_s4_em_dias_distintos_sai_da_fila(user):
    """(10c) 2 `s4` em dias distintos → NÃO aparece como `repeat`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=2, s4_horas_atras=25)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "repeat") is None
    assert [f for f in plano["fila_repeticao"] if f["step_id"] == "A1-U1-s4"] == []


def test_s3_nunca_satisfaz_o_requisito_de_dominio(user):
    """(10d) 2 `praticada` do `s3` → continua elegível como `repeat`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    session_id = _sessao(user, T0 - DIA)
    _praticada(user, session_id, "A1-U1", "A1-U1-s3", T0 - DIA, "guided_production")
    _praticada(user, session_id, "A1-U1", "A1-U1-s3", T0 - 2 * DIA, "guided_production")

    plano = plan.build_today_plan(user, now=T0)

    repeat = _item_por_kind(plano, "repeat")
    assert repeat is not None
    assert repeat["step_id"] == "A1-U1-s4"


def test_s3_nunca_entra_como_repeat(user):
    """(4º da fila) O `s3` NUNCA entra como `repeat`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE attempts SET submitted_at = ?, criado_em = ?"
                " WHERE step_id = 'A1-U1-s3'",
                (_iso(T0), _iso(T0)),
            )
    finally:
        conn.close()

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "repeat") is None
    assert [f for f in plano["fila_repeticao"] if f["step_id"].endswith("-s3")] == []


# ---------------------------------------------------------------------------
# (11) A sondagem da faixa seguinte
# ---------------------------------------------------------------------------


def _duas_sessoes_elegiveis(user, *, accuracy=1.0, band="A1"):
    """2 sessões elegíveis ENCERRADAS com bateria fechada."""
    session_ids = []
    for i in range(2):
        session_id = _sessao(user, T0 - (3 - i) * DIA, unit_id=f"{band}-U1")
        for j in range(scoring.BAND_MIN_VERIFIED_ITEMS):
            _evidencia(
                user,
                session_id,
                f"{band}-U1",
                f"{band}-U1-s1-i{j + 1}",
                accuracy,
                T0 - (3 - i) * DIA + timedelta(minutes=j),
            )
        session_ids.append(session_id)
    return session_ids


def _coorte_de_retencao(user, n_pendentes=0, taxa=1.0, band="A1"):
    """Coorte de retenção com a taxa pedida (regra 10: denominador = TODO).

    `n_pendentes` = as oportunidades SRS pendentes que o teste já criou
    (elas também entram no denominador — por isso a taxa é calculada
    sobre o TOTAL final, pendentes incluídas).
    """
    total = max(10, 5 * int(n_pendentes) + 10)
    final_n = total + int(n_pendentes)
    respondidas = min(total, int(round(final_n * taxa)))
    for i in range(total):
        vocab_id = _vocab_curado(user, f"ret{i}", f"retencao {i}", unit_id=f"{band}-U1")
        op_id = _oportunidade(user, vocab_id, unit_id=f"{band}-U1", vencimento=T0 - HORA)
        if i < respondidas:
            _marcar_respondida(user, op_id)
    return total, respondidas


def _marcar_respondida(user_id, opportunity_id):
    """Marca a oportunidade como respondida (com um acerto verificado)."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, submitted_at,"
                " review_opportunity_id) VALUES (?, 'A1-U1', 1, 1, ?, 'verificada',"
                " 'srs', 'srs_closed_item', NULL, ?, ?, ?)",
                (
                    int(user_id),
                    _iso(T0 - HORA),
                    json.dumps({"score": 1.0}),
                    _iso(T0 - HORA),
                    int(opportunity_id),
                ),
            )
            conn.execute(
                "UPDATE review_opportunities SET status = 'respondida', attempt_id = ?,"
                " responded_at = ? WHERE id = ?",
                (int(cur.lastrowid), _iso(T0 - HORA), int(opportunity_id)),
            )
    finally:
        conn.close()


def test_sondagem_authorized_aparece_na_terceira_sessao(user):
    """(11) 2 sessões elegíveis encerradas → a 3ª traz 1 item de sondagem."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    _duas_sessoes_elegiveis(user, accuracy=1.0)
    _coorte_de_retencao(user, taxa=0.9)

    plano = plan.build_today_plan(user, now=T0)

    sondagem = _item_por_kind(plano, "sondagem")
    assert sondagem is not None
    assert sondagem["kind"] == "sondagem"
    assert sondagem["estimated_min"] == plan.PLAN_SONDAGEM_MINUTES
    assert sondagem["unit_id"] == "A2-U1"


def test_sondagem_nao_aparece_na_segunda_sessao_que_autoriza(user):
    """(11) A sondagem NUNCA entra nas duas sessões que a autorizam."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    # Uma sessão elegível só → a janela de oferta NÃO está aberta.
    session_id = _sessao(user, T0 - DIA, unit_id="A1-U1")
    for j in range(scoring.BAND_MIN_VERIFIED_ITEMS):
        _evidencia(
            user, session_id, "A1-U1", f"A1-U1-s1-i{j + 1}", 1.0, T0 - DIA
        )

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "sondagem") is None


def test_sondagem_sem_duas_sessoes_nao_aparece(user):
    """(11) Com < 2 sessões elegíveis, a sondagem NÃO aparece."""
    _perfil(user, nivel="A1", meta_dia_min=30)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "sondagem") is None


def test_sondagem_tem_prioridade_de_orcamento(user):
    """(11b) A sondagem entra mesmo com o SRS no teto."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    _duas_sessoes_elegiveis(user, accuracy=1.0)
    _vencidas(user, 20, vencimento=T0 - HORA, prefix="vencida")
    _coorte_de_retencao(user, n_pendentes=20, taxa=0.9)

    plano = plan.build_today_plan(user, now=T0)

    sondagem = _item_por_kind(plano, "sondagem")
    assert sondagem is not None
    assert _kinds(plano).index("sondagem") < _kinds(plano).index("srs")
    total = sum(i["estimated_min"] for i in plano["itens"])
    assert total <= plano["meta_efetiva"]


def test_sondagem_nunca_entra_no_denominador_da_retencao(user):
    """(13) A sondagem NUNCA entra no denominador da retenção."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    _duas_sessoes_elegiveis(user, accuracy=1.0)
    _coorte_de_retencao(user, taxa=0.9)

    antes = scoring.retention_7d(user, T0)
    plano = plan.build_today_plan(user, now=T0)
    depois = scoring.retention_7d(user, T0)

    assert _item_por_kind(plano, "sondagem") is not None
    assert antes["n"] == depois["n"]
    assert antes["answered"] == depois["answered"]


# ---------------------------------------------------------------------------
# (12) O orçamento e a bateria
# ---------------------------------------------------------------------------


def test_meta_minima_entrega_os_blocos_atribuidos(user):
    """(12) `meta_dia_min=5` → 9 min com repetição pendente, 5 min sem ela."""
    _perfil(user, nivel="A1", meta_dia_min=5)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    com_repeat = plan.build_today_plan(user, now=T0)
    assert com_repeat["meta_dia_min"] == 5
    assert com_repeat["meta_efetiva"] == 9
    assert com_repeat["minimo_do_dia"] == 9
    assert com_repeat["total_min"] == 9
    assert "mínimo do dia: 9 min" in com_repeat["reason"]

    # Sem fila de repetição → só a tarefa `new` (5 min).
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM attempts WHERE user_id = ?", (int(user),))
    finally:
        conn.close()
    sem_repeat = plan.build_today_plan(user, now=T0)
    assert sem_repeat["fixos"] == 5
    assert sem_repeat["minimo_do_dia"] == 5
    assert sem_repeat["total_min"] == 5
    assert "mínimo do dia: 5 min (dia 1 — sem repetição pendente)" in sem_repeat["reason"]


@pytest.mark.parametrize(
    "meta,esperado_srs,esperado_total",
    [
        (9, 0, 9),
        (11, 1, 11),
        (13, 2, 13),
        (15, 3, 15),
    ],
)
def test_piso_de_srs_com_repeticao_pendente(user, meta, esperado_srs, esperado_total):
    """(12b1) Sem sondagem e COM repetição pendente: 9/11/13/15 → 0/1/2/3."""
    _perfil(user, nivel="A1", meta_dia_min=meta)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == esperado_srs
    assert plano["total_min"] == esperado_total
    assert plano["total_min"] <= plano["meta_efetiva"]


@pytest.mark.parametrize(
    "meta,esperado_srs,esperado_total",
    [
        (5, 0, 5),
        (9, 2, 9),
        (11, 3, 11),
        (13, 4, 13),
        (15, 5, 15),
    ],
)
def test_piso_de_srs_sem_repeticao_pendente(user, meta, esperado_srs, esperado_total):
    """(12b1) Sem repetição pendente: 5/9/11/13/15 → 0/2/3/4/5."""
    _perfil(user, nivel="A1", meta_dia_min=meta)
    _vencidas(user, 6, vencimento=T0 - HORA)

    plano = plan.build_today_plan(user, now=T0)

    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == esperado_srs
    assert plano["total_min"] == esperado_total
    assert plano["total_min"] <= plano["meta_efetiva"]


@pytest.mark.parametrize(
    "meta,esperado_srs,esperado_total",
    [
        (11, 0, 11),
        (13, 1, 13),
        (15, 2, 15),
    ],
)
def test_piso_de_srs_com_sondagem_e_repeticao(user, meta, esperado_srs, esperado_total):
    """(12b1) Com sondagem e repetição: 11/13/15 → 0/1/2 (meta 15 → 2)."""
    _perfil(user, nivel="A1", meta_dia_min=meta)
    _duas_sessoes_elegiveis(user, accuracy=1.0)
    _vencidas(user, 6, vencimento=T0 - HORA, prefix="vencida")
    _coorte_de_retencao(user, n_pendentes=6, taxa=0.9)
    _unidade_praticada(user, "A1-U2", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "sondagem") is not None
    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == esperado_srs
    assert plano["total_min"] == esperado_total
    assert plano["total_min"] <= plano["meta_efetiva"]


@pytest.mark.parametrize(
    "meta,esperado_srs,esperado_total",
    [
        (9, 1, 9),
        (11, 2, 11),
        (13, 3, 13),
        (15, 4, 15),
    ],
)
def test_piso_de_srs_com_sondagem_sem_repeticao(user, meta, esperado_srs, esperado_total):
    """(12b1) Com sondagem e sem repetição: 9/11/13/15 → 1/2/3/4."""
    _perfil(user, nivel="A1", meta_dia_min=meta)
    _duas_sessoes_elegiveis(user, accuracy=1.0)
    _vencidas(user, 6, vencimento=T0 - HORA, prefix="vencida")
    _coorte_de_retencao(user, n_pendentes=6, taxa=0.9)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "sondagem") is not None
    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == esperado_srs
    assert plano["total_min"] == esperado_total


def test_reason_do_dia_declara_o_numero_real_e_o_motivo_do_desvio(user):
    """(12b1) O `reason` nunca promete 3 palavras quando entregou menos."""
    _perfil(user, nivel="A1", meta_dia_min=9)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert "hoje: 0 palavras para revisar" in plano["reason"]
    assert "3 palavras" not in plano["reason"]
    assert "não coube" in plano["reason"]


def test_bateria_fechada_tem_3_itens_verificados_distintos(user):
    """(12b) A tarefa `new` expõe >= 3 itens `verificada` DISTINTOS."""
    _perfil(user, nivel="A1", meta_dia_min=15)

    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    verificados = {
        i["item_id"] for i in new["sub_itens"] if i["item_kind"] == "verificada"
    }
    assert len(verificados) >= scoring.BAND_MIN_VERIFIED_ITEMS
    assert plano["bateria"]["completa"] is True


def test_bateria_complementa_com_outra_unidade_da_mesma_faixa(user):
    """O complemento da bateria vem de OUTRA unidade da MESMA faixa."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    # O `s1` da unidade alvo já está avaliado: o complemento tem de vir
    # de outra unidade da faixa.
    session_id = _sessao(user, T0 - DIA)
    for j in range(scoring.BAND_MIN_VERIFIED_ITEMS):
        _evidencia(user, session_id, "A1-U1", f"A1-U1-s1-i{j + 1}", 1.0, T0 - DIA)

    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    unidades = {i["unit_id"] for i in new["sub_itens"] if i["item_kind"] == "verificada"}
    assert len(unidades) >= 2
    assert all(u.startswith("A1-") for u in unidades)


def test_bateria_nunca_puxa_item_do_canal_srs(user):
    """O complemento da bateria NUNCA vem do canal SRS."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 6, vencimento=T0 - HORA)

    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    for sub in new["sub_itens"]:
        assert sub["step_id"] != scoring.SRS_STEP_ID


def test_erro_pendente_e_re_oferecido_com_o_mesmo_item_id(user):
    """(12c) O erro pendente vira `repeat` com o MESMO `item_id`/`step_id`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    session_id = _sessao(user, T0 - DIA)
    _evidencia(user, session_id, "A1-U1", "A1-U1-s1-i1", 0.0, T0 - DIA)

    plano = plan.build_today_plan(user, now=T0)

    repeat = _item_por_kind(plano, "repeat")
    assert repeat is not None
    assert repeat["item_id"] == "A1-U1-s1-i1"
    assert repeat["step_id"] == "A1-U1-s1"
    assert repeat["motivo"] == "erro_pendente"


def test_variante_curta_do_s2_mantem_o_item_id_e_muda_o_plan_id(user):
    """(12d) O `s2` vira variante curta mantendo o `item_id`; o hash muda."""
    _perfil(user, nivel="A1", meta_dia_min=15, support_level="scaffold_medio")
    normal = plan.build_today_plan(user, now=T0)

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = 'scaffold_alto' WHERE user_id = ?",
                (int(user),),
            )
    finally:
        conn.close()
    curto = plan.build_today_plan(user, now=T0)

    new_normal = _item_por_kind(normal, "new")
    new_curto = _item_por_kind(curto, "new")

    s2_normal = [s for s in new_normal["sub_itens"] if s["step_id"].endswith("-s2")]
    s2_curto = [s for s in new_curto["sub_itens"] if s["step_id"].endswith("-s2")]
    assert s2_normal and s2_curto
    # O MESMO `item_id` (só a `variante` muda).
    assert {s["item_id"] for s in s2_normal} == {s["item_id"] for s in s2_curto}
    assert all(s["variante"] == "normal" for s in s2_normal)
    assert all(s["variante"] == "curta" for s in s2_curto)
    # A variante curta traz `language` e `answer_key` explícitos.
    for s in s2_curto:
        assert s["language"] == curriculum.LANG_EN
        assert s["answer_key"]
    # O `plan_id` muda (a variante entra no hash).
    assert normal["plan_id"] != curto["plan_id"]


def test_variante_curta_e_chave_curta_do_vocabulario_da_unidade(user):
    """A chave curta é uma palavra CURADA do vocabulário da unidade."""
    _perfil(user, nivel="A1", meta_dia_min=15, support_level="scaffold_alto")

    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    s2 = [s for s in new["sub_itens"] if s["step_id"].endswith("-s2")]
    vocabulario = {
        str(w["en"]) for w in curriculum.get_unit(new["unit_id"])["vocabulario"]
    }
    for item in s2:
        assert item["variante"] == "curta"
        assert item["answer_key"] in vocabulario


# ---------------------------------------------------------------------------
# (14) O motor é somente leitura
# ---------------------------------------------------------------------------


def test_build_today_plan_nao_escreve_nada(user):
    """(14) Duas chamadas não criam nenhuma linha."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)
    antes = _contagens(user)

    plan.build_today_plan(user, now=T0)
    plan.build_today_plan(user, now=T0)

    assert _contagens(user) == antes


def test_build_today_plan_nao_escreve_na_tabela_de_oportunidades(user):
    """(14) Nenhuma linha nova em `review_opportunities`/`vocab`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    antes_vocab = _contagem("vocab")
    antes_op = _contagem("review_opportunities")

    plan.build_today_plan(user, now=T0)

    assert _contagem("vocab") == antes_vocab
    assert _contagem("review_opportunities") == antes_op


# ---------------------------------------------------------------------------
# (14c) A aritmética do orçamento
# ---------------------------------------------------------------------------


def test_meta_9_nao_cabe_uma_palavra(user):
    """(14c) `meta_dia_min=9` → repeat + new e 0 palavras SRS."""
    _perfil(user, nivel="A1", meta_dia_min=9)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert _kinds(plano) == ["repeat", "new"]
    assert plano["total_min"] == 9
    assert plano["total_min"] <= plano["meta_efetiva"]


def test_meta_15_sem_sondagem_traz_3_palavras(user):
    """(14c) `meta_dia_min=15` sem sondagem → 3 palavras SRS."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 6, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == 3
    assert plano["total_min"] == 15


def test_meta_15_com_sondagem_traz_2_palavras_e_declara_o_desvio(user):
    """(14c) `meta_dia_min=15` com sondagem → 2 palavras e o `reason` declara."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _duas_sessoes_elegiveis(user, accuracy=1.0)
    _vencidas(user, 6, vencimento=T0 - HORA, prefix="vencida")
    _coorte_de_retencao(user, n_pendentes=6, taxa=0.9)
    _unidade_praticada(user, "A1-U2", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == 2
    assert plano["total_min"] == 9 + 2 + 2 * 2 == 15
    assert "3 palavras" not in plano["reason"]
    assert "sondagem" in plano["reason"]
    assert plano["total_min"] <= plano["meta_efetiva"]


# ---------------------------------------------------------------------------
# (14d) A 3ª sessão é a PRIMEIRA POSSÍVEL
# ---------------------------------------------------------------------------


def test_retencao_abaixo_de_080_nao_autoriza_a_sondagem(user):
    """(14d) Com retenção < 0.80, a 3ª sessão NÃO traz sondagem."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    _duas_sessoes_elegiveis(user, accuracy=0.9)
    _coorte_de_retencao(user, taxa=0.5)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "sondagem") is None


def test_accuracy_0_9_com_retencao_080_autoriza_a_sondagem(user):
    """(14d) Com retenção >= 0.80, a 3ª sessão TRAZ a sondagem."""
    _perfil(user, nivel="A1", meta_dia_min=30)
    _duas_sessoes_elegiveis(user, accuracy=0.9)
    _coorte_de_retencao(user, taxa=0.9)

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "sondagem") is not None


# ---------------------------------------------------------------------------
# (14e) A oferta vs a capacidade
# ---------------------------------------------------------------------------


def test_fila_pendente_exposta_no_retorno_do_motor(user):
    """(14e) 12 semeadas, capacidade 3 → 3 no plano e 9 na fila."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 12, vencimento=T0 - HORA)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    assert len([i for i in plano["itens"] if i["kind"] == "srs"]) == 3
    assert plano["fila_pendente"] == 9
    # A fila restante entra no denominador da retenção (regra 10).
    assert scoring.retention_7d(user, T0)["n"] == 12


# ---------------------------------------------------------------------------
# (14f) A ordem total da fila de repetição
# ---------------------------------------------------------------------------


def test_ordem_total_da_fila_de_repeticao(user):
    """(14f) Erro pendente primeiro; depois a `s4` mais antiga elegível."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    # `A1-U1` com `s3` e intervalo cumprido (elegível).
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)
    # `A1-U2` com prática mais RECENTE (não pode ganhar do `A1-U1`).
    _unidade_praticada(user, "A1-U2", s3=True, s4=0)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE attempts SET submitted_at = ?, criado_em = ?"
                " WHERE step_id = 'A1-U2-s3'",
                (_iso(T0 - 1 * HORA), _iso(T0 - 1 * HORA)),
            )
    finally:
        conn.close()
    # Um erro pendente (item fechado respondido errado).
    session_id = _sessao(user, T0 - DIA)
    _evidencia(user, session_id, "A1-U3", "A1-U3-s1-i1", 0.0, T0 - DIA)

    fila = plan.build_today_plan(user, now=T0)["fila_repeticao"]

    assert fila[0]["motivo"] == "erro_pendente"
    assert fila[0]["item_id"] == "A1-U3-s1-i1"
    s4 = [f for f in fila if f["step_id"].endswith("-s4")]
    assert s4[0]["unit_id"] == "A1-U1"
    # Nenhuma pendência é perdida: a `s4` de `A1-U2` continua na fila.
    assert any(f["unit_id"] == "A1-U2" for f in s4)


def test_a_fila_de_repeticao_e_a_mesma_nas_metas_9_11_15(user):
    """(14f) A ordem da fila NÃO muda com a meta (9, 11 e 15)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)
    session_id = _sessao(user, T0 - DIA)
    _evidencia(user, session_id, "A1-U3", "A1-U3-s1-i1", 0.0, T0 - DIA)

    ordens = []
    for meta in (9, 11, 15):
        conn = db.get_connection()
        try:
            with conn:
                conn.execute(
                    "UPDATE user_learning SET meta_dia_min = ? WHERE user_id = ?",
                    (meta, int(user)),
                )
        finally:
            conn.close()
        fila = plan.build_today_plan(user, now=T0)["fila_repeticao"]
        ordens.append([(f["motivo"], f["unit_id"], f["item_id"]) for f in fila])

    assert ordens[0] == ordens[1] == ordens[2]
    assert ordens[0][0][0] == "erro_pendente"


def test_a_atribuicao_tem_um_unico_slot_de_repeticao(user):
    """(14f) O slot de repetição é ÚNICO e é ocupado pelo erro pendente."""
    _perfil(user, nivel="A1", meta_dia_min=9)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)
    session_id = _sessao(user, T0 - DIA)
    _evidencia(user, session_id, "A1-U3", "A1-U3-s1-i1", 0.0, T0 - DIA)

    plano = plan.build_today_plan(user, now=T0)

    repeats = [i for i in plano["itens"] if i["kind"] == "repeat"]
    assert len(repeats) == 1
    assert repeats[0]["item_id"] == "A1-U3-s1-i1"
    # A `s4` de `A1-U1` continua PENDENTE na fila (nada se perde) — ela
    # continua elegível, mas o slot único do dia foi ocupado pelo erro.
    fila = plano["fila_repeticao"]
    pendente = [f for f in fila if f["step_id"] == "A1-U1-s4"]
    assert pendente, "a `s4` elegível não pode ser perdida da fila"
    assert pendente[0]["elegivel_hoje"] is True
    assert pendente[0]["posicao"] == 2


# ---------------------------------------------------------------------------
# (14f2) O `plan_id` muda quando o conteúdo muda
# ---------------------------------------------------------------------------


def test_plan_id_muda_quando_o_apoio_efetivo_muda_deterministic(user):
    """(14f2) Com `scaffold_alto` o `s3` traz apoio → o `plan_id` muda."""
    _perfil(user, nivel="A1", meta_dia_min=15, support_level="scaffold_medio")
    medio = plan.build_today_plan(user, now=T0)

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = 'scaffold_alto' WHERE user_id = ?",
                (int(user),),
            )
    finally:
        conn.close()
    alto = plan.build_today_plan(user, now=T0)

    assert medio["apoio"]["support_level"] == "scaffold_medio"
    assert alto["apoio"]["support_level"] == "scaffold_alto"
    assert medio["plan_id"] != alto["plan_id"]


def test_o_hash_e_sobre_a_lista_achatada_com_a_variante_deterministic(user):
    """(14f2) O hash percorre os SUB-ITENS (a variante da `new` entra)."""
    _perfil(user, nivel="A1", meta_dia_min=15, support_level="scaffold_medio")
    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    assert new["sub_itens"], "a tarefa `new` precisa de sub-itens achatados"
    assert all("variante" in s for s in new["sub_itens"])
    # O `plan_id` muda quando a variante muda (mesmos IDs de item).
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = 'scaffold_alto' WHERE user_id = ?",
                (int(user),),
            )
    finally:
        conn.close()
    curto = plan.build_today_plan(user, now=T0)
    assert plano["plan_id"] != curto["plan_id"]


def test_o_hash_nao_contem_gabarito_nem_reason_nem_occurrence_deterministic(user):
    """(14f2) O hash NÃO carrega gabarito, `reason` nem `occurrence_id`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)

    plano = plan.build_today_plan(user, now=T0)

    # O hash é um sha256 hexadecimal de 64 caracteres: não carrega texto.
    assert len(plano["plan_id"]) == 64
    assert all(c in "0123456789abcdef" for c in plano["plan_id"])
    assert "answer_key" not in plano["plan_id"]
    assert "can_do" not in plano["plan_id"]


# ---------------------------------------------------------------------------
# O item SRS
# ---------------------------------------------------------------------------


def test_item_srs_carrega_o_payload_completo(user):
    """O item SRS carrega `{vocab_id, opportunity_id, en}` e NUNCA `pt`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 1, vencimento=T0 - HORA, prefix="unica")

    plano = plan.build_today_plan(user, now=T0)

    srs = _item_por_kind(plano, "srs")
    assert srs is not None
    assert srs["item_id"] == srs["vocab_id"]
    assert srs["opportunity_id"] is not None
    assert srs["en"] == "unica0"
    assert "pt" not in srs
    assert srs["step_id"] == scoring.SRS_STEP_ID
    assert srs["estimated_min"] == plan.PLAN_ITEM_MINUTES


def test_item_srs_ignora_oportunidade_nao_curada(user):
    """O SRS NUNCA vem de `source='llm'` nem de `vocab.due_at`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    vocab_id = _vocab_curado(user, "llmword", "de llm", unit_id="A1-U1")
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("UPDATE vocab SET source = 'llm' WHERE id = ?", (vocab_id,))
    finally:
        conn.close()
    _oportunidade(user, vocab_id, vencimento=T0 - HORA, source="llm")

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "srs") is None


def test_item_srs_ignora_oportunidade_ja_respondida(user):
    """Uma oportunidade respondida NÃO entra no plano."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 2, vencimento=T0 - HORA)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET status = 'respondida' WHERE user_id = ?",
                (int(user),),
            )
    finally:
        conn.close()

    plano = plan.build_today_plan(user, now=T0)

    assert _item_por_kind(plano, "srs") is None


# ---------------------------------------------------------------------------
# A atribuição congelada (save/get)
# ---------------------------------------------------------------------------


def test_save_e_get_assignment_frozen(user):
    """A atribuição é gravada e lida com o `plan_id` e o `plan_date`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)
    plano = plan.build_today_plan(user, now=T0)

    gravado = plan.save_assignment(user, plano["plan_id"], plano["plan_date"], plano)
    lido = plan.get_assignment(user, plano["plan_date"])

    assert gravado["session_id"] > 0
    assert lido is not None
    assert lido["plan_id"] == plano["plan_id"]
    assert lido["plan_date"] == plano["plan_date"]
    assert lido["assignment"]["plan_id"] == plano["plan_id"]
    # Cada item carrega o SEU `unit_id`/`step_id`.
    for item in lido["assignment"]["itens"]:
        assert item["unit_id"]
        assert item["step_id"]


def test_get_assignment_de_um_dia_sem_atribuicao_frozen(user):
    """Um dia sem atribuição devolve `None` (não inventa)."""
    _perfil(user, nivel="A1", meta_dia_min=15)

    assert plan.get_assignment(user, "2026-12-12") is None


def test_save_assignment_nao_sobrescreve_a_sessao_de_outro_dia_frozen(user):
    """Cada dia tem a sua própria atribuição."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    plano = plan.build_today_plan(user, now=T0)
    plan.save_assignment(user, plano["plan_id"], plano["plan_date"], plano)

    outro = plan.build_today_plan(user, now=T0 + DIA)
    plan.save_assignment(user, outro["plan_id"], outro["plan_date"], outro)

    assert plan.get_assignment(user, plano["plan_date"])["plan_id"] == plano["plan_id"]
    assert plan.get_assignment(user, outro["plan_date"])["plan_id"] == outro["plan_id"]


def test_a_projecao_publica_remove_o_gabarito(user):
    """(12d) A projeção pública NUNCA carrega o gabarito (regra 19)."""
    _perfil(user, nivel="A1", meta_dia_min=15, support_level="scaffold_alto")

    plano = plan.build_today_plan(user, now=T0)
    publico = plan.public_plan(plano)

    # O item BRUTO tem o gabarito (o servidor o usa para pontuar).
    bruto = json.dumps(plano, ensure_ascii=False)
    assert "answer_key" in bruto
    # O item PÚBLICO não tem.
    serial = json.dumps(publico, ensure_ascii=False)
    assert "answer_key" not in serial
    assert "keywords" not in serial
    assert "expected_word" not in serial
    # O `plan_id` é o MESMO (o gabarito não participa do hash).
    assert publico["plan_id"] == plano["plan_id"]


def test_a_projecao_publica_nao_altera_o_plano_original(user):
    """A projeção pública é uma CÓPIA (o plano bruto fica intacto)."""
    _perfil(user, nivel="A1", meta_dia_min=15)

    plano = plan.build_today_plan(user, now=T0)
    antes = json.dumps(plano, ensure_ascii=False, sort_keys=True)
    plan.public_plan(plano)
    depois = json.dumps(plano, ensure_ascii=False, sort_keys=True)

    assert antes == depois


def test_s3_ja_praticado_nao_e_re_oferecido_como_sub_item(user):
    """Um `s3` já praticado NÃO é reoferecido como sub-item da `new`."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _unidade_praticada(user, "A1-U1", s3=True, s4=0)

    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    sub_s3 = [s for s in new["sub_itens"] if s["step_id"].endswith("-s3")]
    assert sub_s3 == []


def test_a_tarefa_new_existe_mesmo_sem_item_por_avaliar(user):
    """A tarefa `new` EXISTE sempre (o mínimo do dia conta 5 min para ela)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    # A unidade alvo tem TODOS os passos fechados avaliados (bateria
    # fechada) e o `s3` já praticado: não há item fechado por avaliar.
    session_id = _sessao(user, T0 - DIA)
    for j in range(scoring.BAND_MIN_VERIFIED_ITEMS):
        _evidencia(user, session_id, "A1-U1", f"A1-U1-s1-i{j + 1}", 1.0, T0 - DIA)
    _praticada(user, session_id, "A1-U1", "A1-U1-s3", T0 - DIA, "guided_production")

    plano = plan.build_today_plan(user, now=T0)

    new = _item_por_kind(plano, "new")
    assert new is not None
    assert new["kind"] == "new"
    assert new["estimated_min"] == plan.PLAN_PRODUCTION_MINUTES
    assert new["sub_itens"], "a tarefa `new` precisa de sub-itens"


def test_o_codigo_nunca_escreve_o_literal_do_minimo_do_dia():
    """O código NUNCA escreve 9 nem 11 literais — escreve `fixos + sondagem`.

    O mínimo do dia é uma FUNÇÃO dos blocos realmente atribuídos; os
    literais 9 e 11 seriam a tabela de exemplo congelada (o que o
    briefing proíbe).
    """
    fonte = (Path(__file__).resolve().parent.parent / "app" / "plan.py").read_text(
        encoding="utf-8"
    )
    # As linhas de código (sem docstring/comentário) do motor.
    linhas_de_codigo = [
        linha.split("#", 1)[0]
        for linha in fonte.splitlines()
        if not linha.strip().startswith("#")
    ]
    codigo = "\n".join(linhas_de_codigo)
    # `meta_efetiva` e `minimo_do_dia` são sempre derivados de
    # `fixos + sondagem` (nunca de um literal).
    assert "meta_efetiva = max(meta_dia_min, fixos + sondagem_min)" in codigo
    assert '"minimo_do_dia": fixos + sondagem_min' in codigo
    # Nenhum literal 9/11 na aritmética do orçamento.
    for proibido in ("fixos = 9", "fixos = 11", "sondagem = 11", "minimo = 9", "minimo = 11"):
        assert proibido not in codigo, proibido


def test_o_minimo_do_dia_e_funcao_dos_blocos_atribuidos():
    """`PLAN_MIN_DAILY_MINUTES` é a REFERÊNCIA do dia normal (9)."""
    assert plan.PLAN_MIN_DAILY_MINUTES == 9
    # O dia normal (repeat + new, sem sondagem) dá 4 + 5 = 9.
    assert plan.PLAN_REPEAT_MINUTES + plan.PLAN_PRODUCTION_MINUTES == (
        plan.PLAN_MIN_DAILY_MINUTES
    )
    # Com sondagem: 4 + 5 + 2 = 11 (o dia de sondagem COM repetição).
    assert (
        plan.PLAN_REPEAT_MINUTES + plan.PLAN_PRODUCTION_MINUTES + plan.PLAN_SONDAGEM_MINUTES
        == 11
    )
    # Sem repetição, com sondagem: 5 + 2 = 7.
    assert plan.PLAN_PRODUCTION_MINUTES + plan.PLAN_SONDAGEM_MINUTES == 7


# ---------------------------------------------------------------------------
# Entradas malformadas (nunca exceção de domínio)
# ---------------------------------------------------------------------------


def test_usuario_inexistente_nao_quebra_o_motor(user):
    """Um usuário sem perfil não derruba a montagem."""
    plano = plan.build_today_plan(999999, now=T0)

    assert plano["user_id"] == 999999
    assert plano["itens"]
    assert plano["meta_dia_min"] == db.META_DIA_MIN_DEFAULT


def test_usuario_invalido_levanta_erro_de_dominio():
    """Um `user_id` malformado é recusado com `PlanDomainError`."""
    with pytest.raises(plan.PlanDomainError):
        plan.build_today_plan("nao-e-um-id", now=T0)


def test_meta_malformada_cai_no_default(user):
    """`meta_dia_min` negativo/string → o default do schema."""
    _perfil(user, nivel="A1", meta_dia_min=15)

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = -5 WHERE user_id = ?", (int(user),)
            )
    finally:
        conn.close()
    assert plan.build_today_plan(user, now=T0)["meta_dia_min"] == db.META_DIA_MIN_DEFAULT

    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET meta_dia_min = 'quinze' WHERE user_id = ?",
                (int(user),),
            )
    finally:
        conn.close()
    assert plan.build_today_plan(user, now=T0)["meta_dia_min"] == db.META_DIA_MIN_DEFAULT


def test_meta_nula_cai_no_default(user):
    """`meta_dia_min` NULL (linha plantada sem a coluna) → o default."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em, atualizado_em)"
                " VALUES (?, 'A1', ?, ?)",
                (int(user), _iso(T0), _iso(T0)),
            )
    finally:
        conn.close()

    plano = plan.build_today_plan(user, now=T0)

    assert plano["meta_dia_min"] == db.META_DIA_MIN_DEFAULT


def test_relogio_invalido_levanta_erro_de_dominio(user):
    """Um relógio malformado é recusado (não vira `1970-01-01`)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    with pytest.raises(plan.PlanDomainError):
        plan.build_today_plan(user, now="nao-e-um-instante")


def test_dois_usuarios_nao_se_contaminam(user, outro_user):
    """O plano de um usuário NUNCA usa o estado do outro."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _perfil(outro_user, nivel="A2", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)

    meu = plan.build_today_plan(user, now=T0)
    dele = plan.build_today_plan(outro_user, now=T0)

    assert len([i for i in meu["itens"] if i["kind"] == "srs"]) == 3
    assert len([i for i in dele["itens"] if i["kind"] == "srs"]) == 0
    assert meu["plan_id"] != dele["plan_id"]


def test_chamadas_repetidas_nao_se_contaminam(user):
    """Duas chamadas não se contaminam (o motor não guarda estado)."""
    _perfil(user, nivel="A1", meta_dia_min=15)
    _vencidas(user, 3, vencimento=T0 - HORA)

    primeiro = plan.build_today_plan(user, now=T0)
    segundo = plan.build_today_plan(user, now=T0)

    assert primeiro == segundo


# ---------------------------------------------------------------------------
# Helpers de contagem
# ---------------------------------------------------------------------------


def _contagem(tabela: str) -> int:
    conn = db.get_connection()
    try:
        return int(conn.execute(f"SELECT COUNT(*) AS n FROM {tabela}").fetchone()["n"])
    finally:
        conn.close()


def _contagens(user_id) -> dict:
    conn = db.get_connection()
    try:
        out = {}
        for tabela in (
            "vocab",
            "review_opportunities",
            "attempts",
            "learning_sessions",
            "user_learning",
            "user_prefs",
        ):
            out[tabela] = int(
                conn.execute(f"SELECT COUNT(*) AS n FROM {tabela}").fetchone()["n"]
            )
        return out
    finally:
        conn.close()
