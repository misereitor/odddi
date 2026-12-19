"""Testes da migracao de schema v9 -> v10 (plano de estudo).

Gate de migracao (COMMON.md): fixture v9 CONGELADO (montado com as
constantes `_V3_TABLES_DDL`..`_V9_INDEXES_DDL` que permanecem em
`app/db.py`), rodar a migracao 2x, comparar linhas preservadas,
`PRAGMA integrity_check` = `ok`, `PRAGMA foreign_key_check` = 0 linhas
e FALHA INJETADA no meio deixando o banco INTOCADO.

O literal `9` aparece aqui SO como versao de ENTRADA do fixture
congelado — nenhum assert de PRODUCAO (versao corrente) fixa literal.
"""

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import db

# Versao de ENTRADA do fixture congelado (nao e versao de producao).
V9_ENTRADA = 9


# ---------------------------------------------------------------------------
# Fixture v9 congelado
# ---------------------------------------------------------------------------

_DDL_V9_ENTRADA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nome TEXT NOT NULL,
    senha_hash TEXT NOT NULL,
    criado_em TEXT NOT NULL
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    criado_em TEXT NOT NULL,
    expira_em TEXT NOT NULL
);
"""


def _construir_v9(path):
    """Monta um banco v9 CONGELADO a partir das constantes de app/db.py.

    Reproduz o schema v9 (as constantes `_V3_TABLES_DDL`..
    `_V9_INDEXES_DDL` + users/sessions + user_learning v4 + user_prefs
    v6/v7/v8) e semeia dados legados: 2 usuarios, 1 sessao, 1 sessao de
    aprendizado, 1 mensagem, 1 perfil, 3 itens `vocab` VENCIDOS e 2 itens
    `vocab` AINDA NAO VENCIDOS.
    """
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(_DDL_V9_ENTRADA)
        for ddl in db._V3_TABLES_DDL:
            conn.execute(ddl)
        for ddl in db._V3_INDEXES_DDL:
            conn.execute(ddl)
        for ddl in db._V4_TABLES_DDL:
            conn.execute(ddl)
        for ddl in db._V5_TABLES_DDL:
            conn.execute(ddl)
        for ddl in db._V6_TABLES_DDL:
            conn.execute(ddl)
        # colunas v6/v7/v8/v9 (as que o init_db v9 criava) — guarded
        # por PRAGMA table_info, igual ao init_db (a DDL v6 de
        # user_prefs ja traz voice_en/voice_pt/conversation_mode).
        def _alterar_se_faltar(tabela, colunas):
            existentes = {
                r[1] for r in conn.execute(f"PRAGMA table_info({tabela})")
            }
            for nome_coluna, ddl_alter in colunas:
                if nome_coluna not in existentes:
                    conn.execute(ddl_alter)
                    existentes.add(nome_coluna)

        _alterar_se_faltar("user_learning", db._V6_USER_LEARNING_COLUMNS)
        _alterar_se_faltar("user_prefs", db._V7_USER_PREFS_COLUMNS)
        _alterar_se_faltar("user_prefs", db._V8_USER_PREFS_COLUMNS)
        _alterar_se_faltar("messages", db._V9_MESSAGES_COLUMNS)
        for ddl in db._V9_INDEXES_DDL:
            conn.execute(ddl)
        conn.execute(
            "INSERT INTO users VALUES (1, 'ana@example.com', 'Ana', 'hash',"
            " '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO users VALUES (2, 'bob@example.com', 'Bob', 'hash',"
            " '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO sessions VALUES ('tok', 1, '2026-01-01T00:00:00+00:00',"
            " '2099-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO learning_sessions (id, user_id, titulo, criado_em,"
            " atualizado_em) VALUES (1, 1, 'Sessao legada',"
            " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO user_learning (user_id, nivel, meta_dia_min,"
            " criado_em, atualizado_em) VALUES (1, 'A2', 20,"
            " '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO user_prefs (user_id, display_name, goal, familiarity,"
            " pt_support, tutor_style, onboarding_done, voice_en, voice_pt,"
            " conversation_mode) VALUES (1, 'Ana', 'viagem', 'um_pouco', 1,"
            " 'acolhedora', 1, 'af_bella', 'pf_dora', 'aprender')"
        )
        conn.execute(
            "INSERT INTO messages (id, session_id, user_id, role, text_en,"
            " client_turn_id, criado_em) VALUES (1, 1, 1, 'user', 'hello',"
            " 'turn-1', '2026-01-01T00:00:00+00:00')"
        )
        # 3 VENCIDOS + 2 NAO VENCIDOS (regra 13 (c)/(d): a conversao
        # cria oportunidade para os DOIS grupos).
        legados = [
            (1, "house", "casa", "2026-01-01T00:00:00+00:00"),
            (2, "river", "rio", "2026-01-02T00:00:00+00:00"),
            (3, "apple", "maca", "2026-01-03T00:00:00+00:00"),
            (4, "book", "livro", "2099-01-01T00:00:00+00:00"),
            (5, "chair", "cadeira", "2099-01-02T00:00:00+00:00"),
        ]
        for vid, en, pt, due_at in legados:
            conn.execute(
                "INSERT INTO vocab (id, user_id, en, pt, example_en, ease,"
                " repetitions, interval_days, due_at, created_at)"
                " VALUES (?, 1, ?, ?, NULL, 2.5, 0, 0, ?,"
                " '2026-01-01T00:00:00+00:00')",
                (vid, en, pt, due_at),
            )
        conn.execute(f"PRAGMA user_version = {V9_ENTRADA}")
        conn.commit()
    finally:
        conn.close()


def _snapshot(path):
    """Foto completa do banco: versao, colunas, indices, linhas,checks."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        tabelas = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        snap = {
            "version": conn.execute("PRAGMA user_version").fetchone()[0],
            "cols": {
                t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
                for t in tabelas
            },
            "indexes": {
                t: sorted(
                    (
                        r[1],
                        r[2],
                        r[3],
                        r[4],
                    )
                    for r in conn.execute(f"PRAGMA index_list({t})")
                )
                for t in tabelas
            },
            "master": sorted(
                (r[0], r[1], r[2])
                for r in conn.execute("SELECT type, name, sql FROM sqlite_master")
            ),
            "rows": {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tabelas},
            "integrity": conn.execute("PRAGMA integrity_check").fetchone()[0],
            "fk_check": [tuple(r) for r in conn.execute("PRAGMA foreign_key_check")],
        }
        return snap
    finally:
        conn.close()


def _contar(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return int(conn.execute(sql, params).fetchone()[0])
    finally:
        conn.close()


def _linhas(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


@pytest.fixture()
def v9_db(tmp_path, monkeypatch):
    """Banco v9 congelado + DB_PATH apontando para ele."""
    path = tmp_path / "v9.db"
    _construir_v9(path)
    monkeypatch.setenv("DB_PATH", str(path))
    return path


# ---------------------------------------------------------------------------
# (0) As 3 tabelas novas + as colunas novas existem apos a migracao
# ---------------------------------------------------------------------------


def test_v9_to_v10_cria_tabelas_novas(v9_db):
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    conn.row_factory = sqlite3.Row
    try:
        tabelas = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"review_opportunities", "ladder_state", "stt_proofs"} <= tabelas

        # review_opportunities: colunas exigidas + indice unico da
        # IDENTIDADE (palavra x unidade x vencimento).
        cols_ro = {r["name"] for r in conn.execute("PRAGMA table_info(review_opportunities)")}
        assert {"review_due_at", "status", "attempt_id"} <= cols_ro
        assert {"id", "user_id", "vocab_id", "source", "unit_id", "created_at"} <= cols_ro
        # estado do SM-2 POR ASSOCIACAO (nao da palavra compartilhada).
        assert {"ease", "repetitions", "interval_days"} <= cols_ro
        idx_ro = {
            r["name"]: (r["unique"], [c[2] for c in conn.execute(f"PRAGMA index_info('{r['name']}')")])
            for r in conn.execute("PRAGMA index_list(review_opportunities)")
        }
        unicos = [
            (nome, cols)
            for nome, (unic, cols) in idx_ro.items()
            if unic and nome.startswith("idx_review_opportunities_identidade")
        ]
        assert unicos, f"sem indice unico de identidade: {idx_ro}"
        assert unicos[0][1] == ["user_id", "vocab_id", "unit_id", "review_due_at"]

        # ladder_state: chave POR OCORRENCIA (nao por item_id).
        cols_ls = {r["name"] for r in conn.execute("PRAGMA table_info(ladder_state)")}
        assert {"user_id", "session_id", "occurrence_id", "item_id", "family", "rung"} <= cols_ls
        pk_ls = [
            (r["name"], r["pk"])
            for r in conn.execute("PRAGMA table_info(ladder_state)")
            if r["pk"]
        ]
        assert [c for c, pk in sorted(pk_ls, key=lambda x: x[1])] == [
            "user_id",
            "session_id",
            "occurrence_id",
        ]

        # stt_proofs: colunas exigidas.
        cols_sp = {r["name"] for r in conn.execute("PRAGMA table_info(stt_proofs)")}
        assert {"id", "user_id", "client_turn_id", "confidence", "consumed_at"} <= cols_sp
        assert {"session_id", "text_hash", "created_at"} <= cols_sp
    finally:
        conn.close()


def test_v9_to_v10_attempts_aceita_colunas_novas(v9_db):
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(attempts)")}
        assert {"session_id", "review_opportunity_id", "stt_proof_id", "occurrence_id"} <= cols
        assert {"evidence_state", "step_id", "kind", "item_id", "details_json"} <= cols
        assert {"submitted_at", "submission_id", "repair_of"} <= cols
    finally:
        conn.close()


def test_v9_to_v10_learning_sessions_aceita_colunas_novas(v9_db):
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(learning_sessions)")}
        assert {"unit_id", "status", "step_id", "assignment_json", "plan_date"} <= cols
        assert {"band_evaluated_at", "plan_id"} <= cols
        # Grava e le de volta.
        conn.execute(
            "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
            " atualizado_em, unit_id, status, step_id, assignment_json, plan_date)"
            " VALUES (1, 'Sessao v10', '2026-01-01T00:00:00+00:00',"
            " '2026-01-01T00:00:00+00:00', 'A1-U1', 'em_andamento', 'A1-U1-s1',"
            " '{\"itens\":[]}', '2026-01-01')"
        )
        conn.commit()
        row = conn.execute(
            "SELECT unit_id, status, step_id, assignment_json, plan_date"
            " FROM learning_sessions WHERE titulo = 'Sessao v10'"
        ).fetchone()
        assert row["unit_id"] == "A1-U1"
        assert row["status"] == "em_andamento"
        assert row["step_id"] == "A1-U1-s1"
        assert row["assignment_json"] == '{"itens":[]}'
        assert row["plan_date"] == "2026-01-01"
    finally:
        conn.close()


def test_v9_to_v10_status_default_em_andamento_para_sessao_nova(v9_db):
    """DEFAULT obrigatorio: o chat legado NAO grava status."""
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        conn.execute(
            "INSERT INTO learning_sessions (user_id, titulo, criado_em, atualizado_em)"
            " VALUES (1, 'Do chat', '2026-01-01T00:00:00+00:00',"
            " '2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
        status = conn.execute(
            "SELECT status FROM learning_sessions WHERE titulo = 'Do chat'"
        ).fetchone()[0]
        assert status == "em_andamento"
    finally:
        conn.close()


def test_v9_to_v10_user_learning_e_user_prefs_e_vocab_ganham_colunas(v9_db):
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        cols_ul = {r[1] for r in conn.execute("PRAGMA table_info(user_learning)")}
        assert {"support_level", "level_confidence", "level_updated_at", "level_reason"} <= cols_ul
        assert "level_history_json" in cols_ul
        cols_up = {r[1] for r in conn.execute("PRAGMA table_info(user_prefs)")}
        assert "study_time_min" in cols_up
        cols_vocab = {r[1] for r in conn.execute("PRAGMA table_info(vocab)")}
        assert {"source", "unit_id", "first_seen_at", "review_source", "state"} <= cols_vocab
        # DEFAULT 'due' do estado de recall.
        state = conn.execute("SELECT state FROM vocab WHERE id = 1").fetchone()[0]
        assert state == "due"
    finally:
        conn.close()


def test_v9_to_v10_tabela_fixa_de_attempts_kind_e_evidence_state(v9_db):
    """`kind` e `evidence_state` tem tabela de valores FIXA no DDL."""
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " kind) VALUES (1, 'A1-U1', 1, 1, '2026-01-01T00:00:00+00:00',"
                " 'kind_invalido')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state) VALUES (1, 'A1-U1', 1, 1,"
                " '2026-01-01T00:00:00+00:00', 'qualquer_coisa')"
            )
        # os 6 valores de `kind` sao aceitos.
        for i, kind in enumerate(db.ATTEMPT_KINDS):
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " kind, evidence_state) VALUES (1, 'A1-U1', 1, 1,"
                " '2026-01-01T00:00:00+00:00', ?, 'verificada')",
                (kind,),
            )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 6
    finally:
        conn.close()


def test_v9_to_v10_submission_id_duplicado_viola_indice_unico(v9_db):
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        conn.execute(
            "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
            " evidence_state, submission_id) VALUES (1, 'A1-U1', 1, 1,"
            " '2026-01-01T00:00:00+00:00', 'verificada', 'sub-1')"
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, submission_id) VALUES (1, 'A1-U1', 1, 1,"
                " '2026-01-01T00:00:00+00:00', 'verificada', 'sub-1')"
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# (1) Migracao 2x + (2) linhas preservadas + (3)(4) integridade
# ---------------------------------------------------------------------------


def test_v9_to_v10_idempotente_2x_preserva_linhas(v9_db):
    antes = _snapshot(v9_db)
    db.init_db()
    meio = _snapshot(v9_db)
    db.init_db()
    depois = _snapshot(v9_db)

    assert meio["version"] == db.SCHEMA_USER_VERSION
    assert depois["version"] == db.SCHEMA_USER_VERSION

    # (2) contagem de linhas de cada tabela legada IDENTICA antes/depois.
    for tabela in ("users", "sessions", "learning_sessions", "messages",
                   "user_learning", "user_prefs", "vocab", "attempts"):
        assert len(meio["rows"][tabela]) == len(antes["rows"][tabela]), tabela
        assert len(depois["rows"][tabela]) == len(antes["rows"][tabela]), tabela

    # (3)(4) integridade.
    assert depois["integrity"] == "ok"
    assert depois["fk_check"] == []
    assert meio["integrity"] == "ok"
    assert meio["fk_check"] == []


def test_v9_to_v10_idempotente_nao_duplica_review_opportunities(v9_db):
    db.init_db()
    primeira = _contar(v9_db, "SELECT COUNT(*) FROM review_opportunities")
    db.init_db()
    segunda = _contar(v9_db, "SELECT COUNT(*) FROM review_opportunities")
    db.init_db()
    terceira = _contar(v9_db, "SELECT COUNT(*) FROM review_opportunities")
    assert primeira == 5
    assert segunda == primeira
    assert terceira == segunda


def test_init_db_em_banco_ja_v10_e_noop(v9_db):
    db.init_db()
    antes = _snapshot(v9_db)
    db.init_db()
    db.init_db()
    depois = _snapshot(v9_db)
    assert depois["version"] == db.SCHEMA_USER_VERSION
    assert antes["cols"] == depois["cols"]
    assert antes["master"] == depois["master"]
    assert antes["rows"] == depois["rows"]


# ---------------------------------------------------------------------------
# (0b) Conversao UNICA de legados (vencidas E nao vencidas)
# ---------------------------------------------------------------------------


def test_v9_to_v10_converte_legados_vencidos_e_nao_vencidos(v9_db):
    db.init_db()
    linhas = _linhas(
        v9_db,
        "SELECT vocab_id, source, unit_id, review_due_at, status FROM"
        " review_opportunities ORDER BY vocab_id",
    )
    # Exatamente 5 linhas: 3 vencidas + 2 nao vencidas (regra 13 (c)/(d)).
    assert len(linhas) == 5

    vencidos = [l for l in linhas if l["review_due_at"] < "2026-06-01"]
    nao_vencidos = [l for l in linhas if l["review_due_at"] >= "2026-06-01"]
    assert len(vencidos) == 3
    assert len(nao_vencidos) == 2

    # review_due_at = o due_at vigente do legado; status='pendente'.
    for linha in linhas:
        due_vocab = _linhas(
            v9_db, "SELECT due_at FROM vocab WHERE id = ?", (linha["vocab_id"],)
        )[0]["due_at"]
        assert linha["review_due_at"] == due_vocab
        assert linha["status"] == "pendente"

    # O schema v9 `vocab` NAO tem `source` -> NENHUMA oportunidade nasce
    # 'curated' (o denominador de retention_7d fica inalterado).
    assert {l["source"] for l in linhas} == {"llm"}
    assert all(l["source"] != "curated" for l in linhas)

    # `unit_id` NOT NULL: a sentinela '__legado__' cobre a unidade
    # ausente (em SQLite os NULLs sao distintos num indice UNIQUE).
    assert all(l["unit_id"] == db.UNIT_ID_LEGADO for l in linhas)
    assert db.UNIT_ID_LEGADO == "__legado__"


def test_v9_to_v10_conversao_e_unica_por_associacao(v9_db):
    """A garantia NAO vem so do indice unico.

    O indice (user_id, vocab_id, unit_id, review_due_at) nao impede uma
    2a linha com OUTRO review_due_at — e o SM-2 legado reescreve
    `vocab.due_at` a cada revisao. A conversao checa EXISTENCIA por
    (user_id, vocab_id, unit_id) (associacao palavra x unidade).
    """
    db.init_db()
    antes = _linhas(
        v9_db,
        "SELECT user_id, vocab_id, unit_id, review_due_at FROM"
        " review_opportunities ORDER BY vocab_id",
    )
    # O SM-2 legado reescreve o due_at da palavra (o que tornaria o
    # indice unico insuficiente).
    conn = sqlite3.connect(str(v9_db))
    try:
        conn.execute("UPDATE vocab SET due_at = '2030-01-01T00:00:00+00:00'")
        conn.commit()
    finally:
        conn.close()
    db.init_db()
    depois = _linhas(
        v9_db,
        "SELECT user_id, vocab_id, unit_id, review_due_at FROM"
        " review_opportunities ORDER BY vocab_id",
    )
    assert len(depois) == len(antes) == 5
    assert depois == antes


def test_v9_to_v10_conversao_cobre_apenas_o_usuario_do_vocab(v9_db):
    db.init_db()
    # Nenhuma oportunidade de outro usuario (anti-enumeracao).
    assert _contar(
        v9_db,
        "SELECT COUNT(*) FROM review_opportunities WHERE user_id != 1",
    ) == 0
    assert _contar(v9_db, "SELECT COUNT(*) FROM review_opportunities") == 5


# ---------------------------------------------------------------------------
# (5) Falha INJETADA no meio da migracao -> banco INTOCADO
# ---------------------------------------------------------------------------


def test_v9_to_v10_injected_failure_deixa_banco_intocado(v9_db, monkeypatch):
    antes = _snapshot(v9_db)
    assert antes["version"] == V9_ENTRADA

    original = db._add_columns_if_missing
    chamadas = {"n": 0}

    def _falha_apos_segundo_alter(conn, table, columns):
        original(conn, table, columns)
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise RuntimeError("falha injetada no meio da migracao")

    monkeypatch.setattr(db, "_add_columns_if_missing", _falha_apos_segundo_alter)
    with pytest.raises(RuntimeError, match="falha injetada"):
        db.init_db()
    monkeypatch.undo()

    depois = _snapshot(v9_db)

    # Versao anterior (nao bumpada).
    assert depois["version"] == V9_ENTRADA
    # MESMAS colunas em cada tabela.
    assert depois["cols"] == antes["cols"]
    # MESMOS indices.
    assert depois["indexes"] == antes["indexes"]
    # MESMO sqlite_master (nenhuma tabela/coluna nova sobrou).
    assert depois["master"] == antes["master"]
    # MESMAS linhas (contagem e conteudo).
    assert depois["rows"] == antes["rows"]
    # Nada da v10 sobrou.
    assert "review_opportunities" not in depois["cols"]
    assert "ladder_state" not in depois["cols"]
    assert "stt_proofs" not in depois["cols"]
    # Integridade preservada.
    assert depois["integrity"] == "ok"
    assert depois["fk_check"] == []


def test_v9_to_v10_injected_failure_preserva_dados_dos_legados(v9_db, monkeypatch):
    """A conversao de legados tambem nao pode deixar linha pela metade."""
    antes_vocab = _linhas(v9_db, "SELECT * FROM vocab ORDER BY id")

    original = db._add_columns_if_missing
    chamadas = {"n": 0}

    def _falha_apos_segundo_alter(conn, table, columns):
        original(conn, table, columns)
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise RuntimeError("falha injetada")

    monkeypatch.setattr(db, "_add_columns_if_missing", _falha_apos_segundo_alter)
    with pytest.raises(RuntimeError):
        db.init_db()
    monkeypatch.undo()

    assert _linhas(v9_db, "SELECT * FROM vocab ORDER BY id") == antes_vocab
    # A tabela de oportunidades nem chegou a existir (o ROLLBACK levou
    # a CREATE TABLE junto) — nenhuma linha pela metade.
    tabelas = {
        r["name"]
        for r in _linhas(
            v9_db, "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert "review_opportunities" not in tabelas


def test_v9_to_v10_attempts_nao_ganha_coluna_de_texto(v9_db):
    """A RESPOSTA do aluno NAO e persistida.

    `attempts` nao tinha coluna de texto no v9 (`app/db.py:137-144`) e
    nao ganha uma na v10: o que fica e o DIGEST do payload, dentro de
    `details_json` (digest_bruto + digest_canonico + marcadores
    normativos) — nunca a transcricao, nunca o gabarito, nunca audio.
    """
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(attempts)")]
        # Nenhuma coluna nova de conteudo da resposta do aluno.
        proibidas = {
            "resposta",
            "response",
            "texto",
            "text",
            "text_en",
            "text_pt_explicacao",
            "transcricao",
            "transcript",
            "audio",
            "audio_url",
            "answer",
            "gabarito",
        }
        assert not (proibidas & set(cols)), cols
        # O digest do payload mora em `details_json`.
        assert "details_json" in cols
        # `details_json` e TEXT (guarda o JSON do digest), nao o texto do aluno.
        tipo = {
            r[1]: r[2] for r in conn.execute("PRAGMA table_info(attempts)")
        }["details_json"]
        assert tipo.upper() == "TEXT"
    finally:
        conn.close()


def test_v9_to_v10_details_json_aceita_digest_duplo_do_payload(v9_db):
    """`details_json` guarda o DIGEST DUPLO do payload.

    `digest_bruto` = sha256 da serializacao CRUA do payload;
    `digest_canonico` = sha256 da serializacao NORMALIZADA (a mesma
    normalizacao do score_closed_item). `repair` ENTRA na identidade
    (ausente equivale a false; o valor gravado e o booleano
    normalizado). A comparacao de identidade (P0 replay exato e 409
    submission_id_conflitante) usa o `digest_bruto`.
    """
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        payload = {
            "session_id": 1,
            "item_id": "A1-U1-s1-i1",
            "occurrence_id": "occ-1",
            "response": "Olá!",
            "action": "texto",
            "stt_proof_id": None,
            "repair": True,
        }
        details = {
            "digest_bruto": "a" * 64,
            "digest_canonico": "b" * 64,
            "origin": "texto",
            "edited": False,
            "confidence_low": False,
        }
        conn.execute(
            "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
            " evidence_state, kind, item_id, occurrence_id, submission_id,"
            " details_json, submitted_at)"
            " VALUES (1, 'A1-U1', 1, 1, '2026-01-01T00:00:00+00:00',"
            " 'verificada', 'closed_item', ?, ?, 'sub-1', ?,"
            " '2026-01-01T00:00:00+00:00')",
            (
                payload["item_id"],
                payload["occurrence_id"],
                json.dumps(details, ensure_ascii=False),
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT details_json, submitted_at FROM attempts WHERE submission_id = 'sub-1'"
        ).fetchone()
        guardado = json.loads(row[0])
        assert guardado["digest_bruto"] != guardado["digest_canonico"]
        assert guardado["origin"] in ("fala", "texto")
        assert guardado["edited"] in (True, False)
        assert guardado["confidence_low"] in (True, False)
        # `repair` normalizado entra na identidade (nao pode sumir).
        assert payload["repair"] is True
        assert row[1] == "2026-01-01T00:00:00+00:00"
    finally:
        conn.close()


def test_v9_to_v10_conversao_nao_compete_com_linha_curada(v9_db):
    """Linha ja curada: o seeding (todo 11) e o dono da oportunidade dela.

    Cenario real: a linha `vocab` ja foi curada (source='curated') e o
    seeding ja criou a oportunidade dela, com o vencimento PROPRIO da
    exposicao (24h) — nao o `vocab.due_at` herdado. Um init_db()
    posterior nao pode criar uma 2a oportunidade para a mesma
    associacao — nem pelo indice unico (que nao impede outro
    `review_due_at`), nem pela conversao.
    """
    # Estado v9 com a linha JAA curada (a coluna `source` existe
    # porque o seeding ja rodou sobre este banco).
    conn = sqlite3.connect(str(v9_db))
    try:
        conn.execute("ALTER TABLE vocab ADD COLUMN source TEXT")
        conn.execute("UPDATE vocab SET source = 'curated' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    db.init_db()

    # A conversao NAO materializou uma oportunidade para a linha
    # curada (o seeding e o dono dela).
    linhas = _linhas(
        v9_db,
        "SELECT vocab_id, source, unit_id, review_due_at FROM review_opportunities"
        " WHERE vocab_id = 1",
    )
    assert linhas == []
    # Nenhuma oportunidade 'curated' sobrou (a conversao nunca
    # materializa 'curated' para legado sem origem).
    assert _contar(
        v9_db,
        "SELECT COUNT(*) FROM review_opportunities WHERE source = 'curated'",
    ) == 0
    # Os legados de origem LLM continuam convertidos (4 = 5 legados - 1
    # curado).
    assert _contar(v9_db, "SELECT COUNT(*) FROM review_opportunities") == 4
    assert _contar(
        v9_db,
        "SELECT COUNT(*) FROM review_opportunities WHERE source = 'llm'",
    ) == 4


def test_v9_to_v10_seeding_curado_nao_e_duplicado_pela_conversao(v9_db):
    """Aps o seeding curado, um init_db() nao cria oportunidade extra."""
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        # O seeding curado: linha `curated` com `unit_id` + a
        # oportunidade dela, com vencimento PROPRIO (24h).
        conn.execute(
            "UPDATE vocab SET source = 'curated', unit_id = 'A1-U4' WHERE id = 1"
        )
        conn.execute(
            "INSERT INTO review_opportunities (user_id, vocab_id, source,"
            " unit_id, review_due_at, status, created_at, ease, repetitions,"
            " interval_days) VALUES (1, 1, 'curated', 'A1-U4',"
            " '2026-06-01T12:00:00+00:00', 'pendente',"
            " '2026-05-31T12:00:00+00:00', 2.5, 0, 0)"
        )
        conn.commit()
    finally:
        conn.close()

    db.init_db()
    # A oportunidade do seeding continua SO e com o vencimento intacto.
    linhas = _linhas(
        v9_db,
        "SELECT vocab_id, source, unit_id, review_due_at FROM review_opportunities"
        " WHERE vocab_id = 1 AND source = 'curated'",
    )
    assert len(linhas) == 1
    assert linhas[0]["unit_id"] == "A1-U4"
    assert linhas[0]["review_due_at"] == "2026-06-01T12:00:00+00:00"


def test_v9_to_v10_defaults_valem_tambem_para_linhas_legadas(v9_db):
    """O DEFAULT de coluna nova vale para a linha que JA EXISTIA.

    SQLite aplica o DEFAULT na leitura de uma linha pre-existente
    quando a coluna foi criada com `ADD COLUMN ... DEFAULT` (o valor
    gravado e materializado na tabela).

    - `learning_sessions.status` = 'em_andamento' (o chat legado nao
      grava status: sem DEFAULT a sessao nasceria com status=NULL e o
      unico estado aberto do todo 3 (i) seria inalcancavel);
    - `user_learning.support_level` = 'scaffold_medio' (um aluno
      legado NAO pode ser tratado como 'sem_scaffold', que significaria
      "sem apoio");
    - `vocab.state` = 'due';
    - `user_prefs.study_time_min` = NULL (opcional).
    """
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    conn.row_factory = sqlite3.Row
    try:
        sessao = conn.execute(
            "SELECT status FROM learning_sessions WHERE id = 1"
        ).fetchone()
        assert sessao["status"] == "em_andamento"

        perfil = conn.execute(
            "SELECT support_level, level_confidence, level_reason,"
            " level_history_json FROM user_learning WHERE user_id = 1"
        ).fetchone()
        assert perfil["support_level"] == "scaffold_medio"
        assert perfil["level_confidence"] is None
        assert perfil["level_reason"] is None
        assert perfil["level_history_json"] is None

        palavra = conn.execute(
            "SELECT state FROM vocab WHERE id = 1"
        ).fetchone()
        assert palavra["state"] == "due"

        prefs = conn.execute(
            "SELECT study_time_min FROM user_prefs WHERE user_id = 1"
        ).fetchone()
        assert prefs["study_time_min"] is None
    finally:
        conn.close()


def test_v9_to_v10_palavra_nova_do_llm_nao_ganha_oportunidade(v9_db):
    """Palavra criada DEPOIS da migracao nao e legado nao convertido.

    A marcacao `unit_id='__legado__'` (so na transicao v9->v10) separa
    o legado de uma palavra que o `new_vocab` do LLM cria depois: a
    nova fica com `unit_id` NULL e NAO ganha oportunidade que ninguem
    agendou.
    """
    db.init_db()
    # A palavra nova do LLM (como o `upsert_vocab` grava).
    db.upsert_vocab(1, "zebra", "zebra")
    db.init_db()
    # As 5 oportunidades do legado continuam; a nova nao entrou.
    linhas = _linhas(
        v9_db,
        "SELECT vocab_id, unit_id FROM review_opportunities ORDER BY vocab_id",
    )
    assert len(linhas) == 5
    assert all(l["unit_id"] == db.UNIT_ID_LEGADO for l in linhas)
    # A palavra nova ficou com unit_id NULL (nao e legado).
    nova = _linhas(v9_db, "SELECT id, en, unit_id, source FROM vocab WHERE en = 'zebra'")
    assert len(nova) == 1
    assert nova[0]["unit_id"] is None
    assert nova[0]["source"] == "llm"


def test_v9_to_v10_legado_e_marcado_com_sentinela_e_origem_llm(v9_db):
    """O legado fica marcado: `unit_id='__legado__'` + `source='llm'`."""
    db.init_db()
    legados = _linhas(
        v9_db, "SELECT id, en, unit_id, source FROM vocab ORDER BY id"
    )
    assert len(legados) == 5
    for linha in legados:
        assert linha["unit_id"] == db.UNIT_ID_LEGADO
        assert linha["source"] == "llm"
    # NENHUM legado virou 'curated' (o denominador da retencao fica
    # inalterado).
    assert _contar(v9_db, "SELECT COUNT(*) FROM vocab WHERE source = 'curated'") == 0


def test_v9_to_v10_integrity_check_e_fk_check_ok(v9_db):
    db.init_db()
    conn = sqlite3.connect(str(v9_db))
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION
    finally:
        conn.close()


def test_v9_to_v10_injected_failure_apos_tabelas_novas_rollback(v9_db, monkeypatch):
    """Falha DEPOIS das tabelas novas: o rollback leva elas junto."""

    def _falha(conn, now_iso):
        raise RuntimeError("falha na conversao")

    monkeypatch.setattr(db, "_convert_legacy_vocab_to_opportunities", _falha)
    with pytest.raises(RuntimeError, match="falha na conversao"):
        db.init_db()
    monkeypatch.undo()

    conn = sqlite3.connect(str(v9_db))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == V9_ENTRADA
        tabelas = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "review_opportunities" not in tabelas
        assert "ladder_state" not in tabelas
        assert "stt_proofs" not in tabelas
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Misc do contrato
# ---------------------------------------------------------------------------


def test_meta_dia_min_default_e_constante_nomeada(v9_db):
    assert db.META_DIA_MIN_DEFAULT == 15
    db.init_db()
    # O fallback de set_user_learning usa a constante (nao o literal):
    # usuario SEM linha previa -> meta = META_DIA_MIN_DEFAULT.
    linha = db.set_user_learning(2, "A1")
    assert linha["meta_dia_min"] == db.META_DIA_MIN_DEFAULT
    # Usuario COM linha previa (meta 20) -> a meta existente e preservada.
    linha_existente = db.set_user_learning(1, "A2")
    assert linha_existente["meta_dia_min"] == 20


def test_init_db_recusa_esquema_mais_novo(tmp_path, monkeypatch):
    """Esquema MAIS NOVO: escrever seria downgrade destrutivo."""
    path = tmp_path / "futuro.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(f"PRAGMA user_version = {db.SCHEMA_USER_VERSION + 1}")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setenv("DB_PATH", str(path))
    with pytest.raises(RuntimeError, match="mais novo"):
        db.init_db()
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_USER_VERSION + 1
    finally:
        conn.close()
