"""Banco local: SQLite via sqlite3 da stdlib.

Escolha registrada (Todo 3): sqlite3 stdlib em vez de SQLAlchemy — nao
infla a imagem com ORM/dependencias e basta p/ SQLite em arquivo unico
na LAN. Migrations versionadas via PRAGMA user_version:
  v1 (Todo 3): users + sessions (auth, token opaco)
  v2 (Todo 5 inicial, SUBSTITUIDA): conversations/corrections/vocab_items
  v3 (Todo 5 plano-exato): learning_sessions/messages/vocab/attempts
  v4 (Todo 4): user_learning (nivel CEFR + meta diaria do aluno)
  v5 (Todo 7): api_usage (log local de chamadas STT via API, sem conteudo)
  v6 (R2): user_learning ganha level_source/placement_taken_at (verdade
    da origem do nivel) + user_prefs (onboarding/preferencias). Linhas
    existentes ficam com level_source NULL (nada de placement fake).
  v7 (R3): user_prefs ganha voice_en/voice_pt (vozes escolhidas pelo
    aluno, NULL = padrao do servidor). Dados existentes preservados.
  v8 (R6): user_prefs ganha conversation_mode TEXT NOT NULL DEFAULT
    'aprender' (modo de conversa padrao: aprender|praticar|imersao).
    Usuarios existentes nascem em 'aprender' pela migracao.
  v9 (R7): messages ganha client_turn_id TEXT NULL + indice unico
    parcial (session_id, client_turn_id) WHERE NOT NULL — dedupe de
    turno reenviado pela conversa por voz continua.
  v10 (plano de estudo): learning_sessions ganha unit_id/status/
    step_id/assignment_json/plan_date/band_evaluated_at/plan_id;
    user_learning ganha support_level/level_confidence/level_updated_at/
    level_reason/level_history_json; attempts ganha evidence_state/
    step_id/kind/item_id/details_json/submitted_at/submission_id/
    session_id/review_opportunity_id/stt_proof_id/occurrence_id/repair_of;
    vocab ganha source/unit_id/first_seen_at/review_source/state;
    user_prefs ganha study_time_min; tabelas novas review_opportunities
    (oportunidade de revisao por palavra x unidade x vencimento),
    ladder_state (degrau do reparo por OCORRENCIA) e stt_proofs
    (comprovante de STT). Migracao ADITIVA e transacional (BEGIN/
    COMMIT explicitos): nada e apagado, nada e reescrito.

COLLISOES resolvidas (plano l.140 x Todo 3):
- A tabela de aprendizado NAO se chama `sessions` (ja e a de auth);
  chama-se `learning_sessions`. Os paths de API continuam /api/sessions.
- Os helpers do plano tambem colidem em nome com os de auth neste
  modulo: create_session/get_session. create_session(token_hash,
  user_id, expira_em) e get_session(token_hash) sao de AUTH (Todo 3,
  chamados por app/auth.py, que nao muda neste todo); create_session
  (user_id, titulo) e get_session(user_id, session_id) sao da
  LEARNING (Todo 5, importados pelo Todo 4). As funcoes publicas fazem
  dispatch por aridade/tipo (ver abaixo) — assinaturas antigas e novas
  continuam funcionando nas duas formas.

Fase dev: bancos existentes sao residuo de QA descartavel (testes usam
DB temporario); a migracao v2->v3 DROPa as tabelas v2 se presentes.
users/sessions (auth) nunca sao tocados por nenhuma migracao.

Path vem da env DB_PATH (default /data/db/app.db, volume dados_db do
compose montado em /data/db). Todas as queries sao parametrizadas.

Isolamento: toda query de tabela com dono filtra por user_id obtido da
sessao (get_current_user em app/auth.py), nunca de payload do cliente.
Anti-enumeracao: recurso de outro usuario -> router responde 404.
"""

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

SCHEMA_USER_VERSION = 12

# Meta diaria de minutos do aluno (valor de LEITURA p/ linha ausente).
# O DDL de user_learning mantem o literal 15 (o SQLite nao aceita
# placeholder em DEFAULT); este nome e o que o codigo consome.
META_DIA_MIN_DEFAULT = 15

# Valores FIXOS das colunas novas da v10. Tabelas de valores no DDL
# para que divergencia de grafia entre dois modulos vire exclusao
# silenciosa (regra do contrato de evidencia).
EVIDENCE_STATES = ("verificada", "praticada", "desconhecida")
ATTEMPT_KINDS = (
    "closed_item",
    "free_production",
    "guided_production",
    "srs_closed_item",
    "sondagem",
    "manual_close",
)
REVIEW_OPPORTUNITY_STATUSES = ("pendente", "respondida", "expirada")
VOCAB_SOURCES = ("curated", "llm")
REVIEW_SOURCES = ("auto", "revisado")
VOCAB_STATES = ("due", "fresh")
SUPPORT_LEVELS = ("scaffold_alto", "scaffold_medio", "sem_scaffold")

# Seeding do SRS (todo 11). `SRS_SEED_WINDOW` e o TAMANHO do LOTE de
# escrita (nunca os 12 de uma vez); `SRS_SEED_WINDOW_HOURS` e o
# vencimento (em horas) da PRIMEIRA exposicao — o `review_due_at` da
# oportunidade inicial de cada associacao (palavra x unidade).
SRS_SEED_WINDOW = 8
SRS_SEED_WINDOW_HOURS = 24

# Sentinela de `unit_id` para linha convertida sem unidade conhecida:
# `unit_id` e NOT NULL (em SQLite os NULLs sao DISTINTOS num indice
# UNIQUE, entao uma linha com NULL passaria pelo indice e o 2o
# init_db() criaria duplicata).
UNIT_ID_LEGADO = "__legado__"


def db_path() -> str:
    return os.environ.get("DB_PATH", "/data/db/app.db")


def get_connection() -> sqlite3.Connection:
    path = db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _connect_for_migration() -> sqlite3.Connection:
    """Conexão em modo de transação EXPLICITA (isolation_level=None).

    O sqlite3 do Python nao abre transacao implicita antes de DDL:
    com o isolation_level padrao, um `ALTER TABLE` dentro de
    `with conn:` NAO reverte ao levantar excecao (o DDL e auto-
    commitado). Com isolation_level=None o controle e do codigo:
    `BEGIN` explicito abre a transacao, `COMMIT`/`ROLLBACK` fecham.
    """
    conn = get_connection()
    conn.isolation_level = None
    return conn


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_expired(expira_em: str) -> bool:
    try:
        exp = datetime.fromisoformat(expira_em)
    except (TypeError, ValueError):
        return True
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp <= datetime.now(timezone.utc)


def _parse_iso(value) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _now_arg(now=None) -> datetime:
    return _parse_iso(now) if now is not None else datetime.now(timezone.utc)


_V3_TABLES_DDL = [
    """
    CREATE TABLE IF NOT EXISTS learning_sessions (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        titulo TEXT,
        criado_em TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY,
        session_id INTEGER NOT NULL REFERENCES learning_sessions(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        text_en TEXT NOT NULL,
        text_pt_explicacao TEXT,
        correction_json TEXT,
        client_turn_id TEXT,
        criado_em TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS vocab (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        en TEXT NOT NULL COLLATE NOCASE,
        pt TEXT,
        example_en TEXT,
        ease REAL NOT NULL DEFAULT 2.5,
        repetitions INTEGER NOT NULL DEFAULT 0,
        interval_days INTEGER NOT NULL DEFAULT 0,
        due_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (user_id, en)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS attempts (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        unit_id TEXT NOT NULL,
        acertos INTEGER NOT NULL,
        total INTEGER NOT NULL,
        criado_em TEXT NOT NULL
    )
    """,
]

_V3_INDEXES_DDL = [
    "CREATE INDEX IF NOT EXISTS idx_learning_sessions_user_atualizado"
    " ON learning_sessions (user_id, atualizado_em DESC)",
    "CREATE INDEX IF NOT EXISTS idx_messages_user_session"
    " ON messages (user_id, session_id)",
    "CREATE INDEX IF NOT EXISTS idx_messages_session"
    " ON messages (session_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_vocab_user_due ON vocab (user_id, due_at)",
    "CREATE INDEX IF NOT EXISTS idx_attempts_user_unit"
    " ON attempts (user_id, unit_id)",
]

# Ordem filho->pai p/ FK ON: corrections referencia messages (v2),
# messages referencia conversations (v2).
# Todo 4: perfil de aprendizado por usuario (1 linha por user). Nivel e o
# resultado do placement (POST /api/learning/placement) ou ajuste manual
# (PATCH /api/learning/level); sem linha, o tutor usa A1 como default
# documentado em app/tutor.py (nunca inventa outro nivel).
_V4_TABLES_DDL = [
    """
    CREATE TABLE IF NOT EXISTS user_learning (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        nivel TEXT NOT NULL,
        meta_dia_min INTEGER NOT NULL DEFAULT 15,
        criado_em TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )
    """
]

# Todo 7: log local de TODA chamada STT via API (auditoria de gasto pelo
# dono). SEM conteudo: nunca grava audio/transcript/texto — so data,
# duracao do audio, provider, desfecho (ok|fallback) e status HTTP da API.
_V5_TABLES_DDL = [
    """
    CREATE TABLE IF NOT EXISTS api_usage (
        id INTEGER PRIMARY KEY,
        date TEXT NOT NULL,
        duration_sec REAL,
        provider TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'fallback')),
        status INTEGER
    )
    """
]

# R2 (v6): level_source ('placement'|'manual'|'onboarding'|NULL) e
# placement_taken_at tornam a origem do nivel explicita; NULL = nunca
# medido/escolhido (nunca fingir placement p/ usuario existente).
_LEARNING_PROFILE_COLS = (
    "user_id, nivel, meta_dia_min, criado_em, atualizado_em,"
    " level_source, placement_taken_at"
)

# R2 (v6): preferencias/onboarding por usuario (1 linha por user).
_V6_TABLES_DDL = [
    """
    CREATE TABLE IF NOT EXISTS user_prefs (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        display_name TEXT,
        goal TEXT,
        familiarity TEXT,
        pt_support INTEGER DEFAULT 1,
        tutor_style TEXT DEFAULT 'acolhedora',
        onboarding_done INTEGER DEFAULT 0,
        voice_en TEXT,
        voice_pt TEXT,
        conversation_mode TEXT NOT NULL DEFAULT 'aprender'
    )
    """
]

# R3 (v7): vozes escolhidas pelo aluno em user_prefs (NULL = padrao).
_V7_USER_PREFS_COLUMNS = [
    ("voice_en", "ALTER TABLE user_prefs ADD COLUMN voice_en TEXT"),
    ("voice_pt", "ALTER TABLE user_prefs ADD COLUMN voice_pt TEXT"),
]

# R6 (v8): modo de conversa padrao do aluno. NOT NULL com default:
# toda linha existente nasce 'aprender' na migracao.
_V8_USER_PREFS_COLUMNS = [
    (
        "conversation_mode",
        "ALTER TABLE user_prefs ADD COLUMN conversation_mode"
        " TEXT NOT NULL DEFAULT 'aprender'",
    ),
]

# R7 (v9): dedupe de turno do cliente (conversa continua). Coluna NULL
# em linhas legadas; o indice unico parcial so vale p/ turnos marcados.
_V9_MESSAGES_COLUMNS = [
    ("client_turn_id", "ALTER TABLE messages ADD COLUMN client_turn_id TEXT"),
]
_V9_INDEXES_DDL = [
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_client_turn"
    " ON messages (session_id, client_turn_id)"
    " WHERE client_turn_id IS NOT NULL",
]

# ---------------------------------------------------------------------------
# v10 (plano de estudo): sessao do dia, evidencia, nivel, SRS e preferencias.
# TUDO aditivo: colunas novas via ALTER TABLE guardado por PRAGMA
# table_info (mesmo padrao de init_db) e 3 tabelas novas criadas com a
# migracao (a retencao e o ladder dependem delas).
# ---------------------------------------------------------------------------

# (a) learning_sessions: sessao do dia ligada a unidade/passo. `status`
# tem DEFAULT OBRIGATORIO: o chat legado NAO grava status, entao as
# sessoes criadas pelo chat nascem 'em_andamento' (o unico estado
# aberto); sem DEFAULT nasceriam com status=NULL.
_V10_LEARNING_SESSIONS_COLUMNS = [
    ("unit_id", "ALTER TABLE learning_sessions ADD COLUMN unit_id TEXT"),
    (
        "status",
        "ALTER TABLE learning_sessions ADD COLUMN status TEXT"
        " DEFAULT 'em_andamento'",
    ),
    ("step_id", "ALTER TABLE learning_sessions ADD COLUMN step_id TEXT"),
    (
        "assignment_json",
        "ALTER TABLE learning_sessions ADD COLUMN assignment_json TEXT",
    ),
    ("plan_date", "ALTER TABLE learning_sessions ADD COLUMN plan_date TEXT"),
    (
        "band_evaluated_at",
        "ALTER TABLE learning_sessions ADD COLUMN band_evaluated_at TEXT",
    ),
    ("plan_id", "ALTER TABLE learning_sessions ADD COLUMN plan_id TEXT"),
]

# (d) user_learning: nivel de apoio vigente + confianca/razao/historico
# da faixa. `support_level` tem DEFAULT 'scaffold_medio' (e o valor de
# LEITURA p/ NULL): um aluno novo NAO pode ser tratado como
# 'sem_scaffold' (que significaria "sem apoio" e o passo s3 deixaria
# de ensinar). 'sem_scaffold' e exclusivamente o valor explicito
# gravado pelo plateau/regressao.
_V10_USER_LEARNING_COLUMNS = [
    (
        "support_level",
        "ALTER TABLE user_learning ADD COLUMN support_level TEXT"
        " DEFAULT 'scaffold_medio'",
    ),
    (
        "level_confidence",
        "ALTER TABLE user_learning ADD COLUMN level_confidence REAL",
    ),
    (
        "level_updated_at",
        "ALTER TABLE user_learning ADD COLUMN level_updated_at TEXT",
    ),
    (
        "level_reason",
        "ALTER TABLE user_learning ADD COLUMN level_reason TEXT",
    ),
    (
        "level_history_json",
        "ALTER TABLE user_learning ADD COLUMN level_history_json TEXT",
    ),
]

# (b)/(c)/(i) attempts: contrato de evidencia de 3 estados.
#   - `kind` tem tabela de valores FIXA (CHECK no DDL).
#   - `evidence_state` tem tabela de valores FIXA (CHECK no DDL).
#   - `details_json` guarda o DIGEST DUPLO do payload (digest_bruto +
#     digest_canonico) e os marcadores normativos (origin/edited/
#     confidence_low/sondagem) — NUNCA a transcricao do aluno, NUNCA o
#     gabarito, NUNCA audio.
#   - `submitted_at` = instante da submissao.
#   - indice unico parcial (user_id, submission_id) WHERE submission_id
#     IS NOT NULL = idempotencia por (usuario, submission_id).
_V10_ATTEMPTS_COLUMNS = [
    (
        "evidence_state",
        "ALTER TABLE attempts ADD COLUMN evidence_state TEXT"
        " CHECK (evidence_state IN ('verificada','praticada','desconhecida'))",
    ),
    ("step_id", "ALTER TABLE attempts ADD COLUMN step_id TEXT"),
    (
        "kind",
        "ALTER TABLE attempts ADD COLUMN kind TEXT"
        " CHECK (kind IN ('closed_item','free_production','guided_production',"
        "'srs_closed_item','sondagem','manual_close'))",
    ),
    ("item_id", "ALTER TABLE attempts ADD COLUMN item_id TEXT"),
    ("details_json", "ALTER TABLE attempts ADD COLUMN details_json TEXT"),
    ("submitted_at", "ALTER TABLE attempts ADD COLUMN submitted_at TEXT"),
    ("submission_id", "ALTER TABLE attempts ADD COLUMN submission_id TEXT"),
    ("session_id", "ALTER TABLE attempts ADD COLUMN session_id INTEGER"),
    (
        "review_opportunity_id",
        "ALTER TABLE attempts ADD COLUMN review_opportunity_id INTEGER",
    ),
    ("stt_proof_id", "ALTER TABLE attempts ADD COLUMN stt_proof_id TEXT"),
    ("occurrence_id", "ALTER TABLE attempts ADD COLUMN occurrence_id TEXT"),
    (
        "repair_of",
        "ALTER TABLE attempts ADD COLUMN repair_of INTEGER",
    ),
]

# (e) vocab: origem (curated|llm), unidade, primeira exposicao, canal da
# ultima revisao e o estado de recall ('due'|'fresh'). DEFAULT 'due'.
_V10_VOCAB_COLUMNS = [
    (
        "source",
        "ALTER TABLE vocab ADD COLUMN source TEXT"
        " CHECK (source IS NULL OR source IN ('curated','llm'))",
    ),
    ("unit_id", "ALTER TABLE vocab ADD COLUMN unit_id TEXT"),
    ("first_seen_at", "ALTER TABLE vocab ADD COLUMN first_seen_at TEXT"),
    (
        "review_source",
        "ALTER TABLE vocab ADD COLUMN review_source TEXT"
        " CHECK (review_source IS NULL OR review_source IN ('auto','revisado'))",
    ),
    (
        "state",
        "ALTER TABLE vocab ADD COLUMN state TEXT NOT NULL DEFAULT 'due'"
        " CHECK (state IN ('due','fresh'))",
    ),
]

# (f) user_prefs: horario preferido de estudo (opcional). NAO e a meta
# diaria (essa vive em user_learning.meta_dia_min).
_V10_USER_PREFS_COLUMNS = [
    (
        "study_time_min",
        "ALTER TABLE user_prefs ADD COLUMN study_time_min INTEGER DEFAULT NULL",
    ),
]

# (g) review_opportunities: a oportunidade de revisao tem CHAVE PROPRIA
# (palavra x unidade x vencimento). O SM-2 legado reescreve
# `vocab.due_at` a cada revisao, entao `vocab.due_at` nao serve para
# distinguir "revisao nao respondida" de "revisao retirada da janela".
# O estado do SM-2 e POR ASSOCIACAO (ease/repetitions/interval_days
# aqui), nao da palavra compartilhada: `vocab` tem UNIQUE(user_id,en),
# logo a mesma palavra em duas unidades compartilharia o estado.
# `unit_id` NOT NULL (sentinela '__legado__' na conversao).
_V10_REVIEW_OPPORTUNITIES_TABLE = """
    CREATE TABLE IF NOT EXISTS review_opportunities (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,
        vocab_id INTEGER NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('curated','llm')),
        unit_id TEXT NOT NULL,
        review_due_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pendente'
            CHECK (status IN ('pendente','respondida','expirada')),
        attempt_id INTEGER,
        responded_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        ease REAL DEFAULT 2.5,
        repetitions INTEGER DEFAULT 0,
        interval_days INTEGER DEFAULT 0
    )
"""

_V10_REVIEW_OPPORTUNITIES_INDEXES_DDL = [
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_review_opportunities_identidade"
    " ON review_opportunities (user_id, vocab_id, unit_id, review_due_at)",
    "CREATE INDEX IF NOT EXISTS idx_review_opportunities_pendentes"
    " ON review_opportunities (user_id, status, review_due_at)",
]

# (h) ladder_state: degrau do reparo POR OCORRENCIA (nao por item_id):
# o mesmo item_id pode aparecer duas vezes na mesma sessao (erro
# pendente como `repeat` + sub-item da `new`) e, com a chave por
# item_id, as duas ocorrencias compartilhariam o degrau.
_V10_LADDER_STATE_TABLE = """
    CREATE TABLE IF NOT EXISTS ladder_state (
        user_id INTEGER NOT NULL,
        session_id INTEGER NOT NULL,
        occurrence_id TEXT NOT NULL,
        item_id TEXT,
        family TEXT,
        rung INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, session_id, occurrence_id)
    )
"""

# (j) stt_proofs: comprovante emitido por /api/stt e consumido pela
# tentativa. `consumed_at` garante que um comprovante nao serve para
# duas tentativas; `session_id` amarra a prova a sessao do dia e
# `text_hash` amarra a prova ao texto reconhecido (hash do texto
# normalizado, calculado no servidor no momento do STT).
_V10_STT_PROOFS_TABLE = """
    CREATE TABLE IF NOT EXISTS stt_proofs (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        client_turn_id TEXT,
        session_id INTEGER,
        text_hash TEXT,
        confidence REAL,
        created_at TEXT NOT NULL,
        consumed_at TEXT
    )
"""

_V10_INDEXES_DDL = [
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_attempts_submission_id"
    " ON attempts (user_id, submission_id)"
    " WHERE submission_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_attempts_session ON attempts (session_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_attempts_occurrence"
    " ON attempts (user_id, occurrence_id)",
    "CREATE INDEX IF NOT EXISTS idx_review_opportunities_vocab"
    " ON review_opportunities (vocab_id)",
    "CREATE INDEX IF NOT EXISTS idx_stt_proofs_user ON stt_proofs (user_id)",
]

_V6_USER_LEARNING_COLUMNS = [
    ("level_source", "ALTER TABLE user_learning ADD COLUMN level_source TEXT"),
    (
        "placement_taken_at",
        "ALTER TABLE user_learning ADD COLUMN placement_taken_at TEXT",
    ),
]

_USER_PREFS_COLS = (
    "user_id, display_name, goal, familiarity, pt_support, tutor_style,"
    " onboarding_done, voice_en, voice_pt, conversation_mode"
)
_USER_PREFS_COLS_V7 = (
    "user_id, display_name, goal, familiarity, pt_support, tutor_style,"
    " onboarding_done, voice_en, voice_pt"
)
_USER_PREFS_COLS_V6 = (
    "user_id, display_name, goal, familiarity, pt_support, tutor_style,"
    " onboarding_done"
)

_V2_TABLES_TO_DROP = ["corrections", "messages", "vocab_items", "conversations"]


def _add_columns_if_missing(conn, table: str, columns) -> None:
    """ALTER TABLE ADD COLUMN guardado por PRAGMA table_info.

    Mesmo padrao do init_db: a coluna so e criada quando falta, entao
    rodar 2x nao duplica nem erro.
    """
    existentes = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for nome_coluna, ddl_alter in columns:
        if nome_coluna not in existentes:
            conn.execute(ddl_alter)
            existentes.add(nome_coluna)


def _marcar_vocab_legado(conn) -> None:
    """Marca a palavra que EXISTIA antes da v10 como legado.

    Roda SO na transicao v9->v10 (nao em todo init_db()): no schema v9
    a coluna `unit_id` nao existe, entao TODA linha e legado e ganha
    a sentinela `__legado__` (a palavra nao tem unidade) e a origem
    materializada 'llm' (o seeding curado do todo 11 e o unico
    produtor de 'curated').

    A marca `unit_id='__legado__'` e o que separa o legado de uma
    palavra que o `new_vocab` do LLM cria DEPOIS da migracao (que
    fica com `unit_id` NULL): a conversao so alcanca o legado
    marcado, entao uma palavra nova nao ganha uma oportunidade que
    ninguem agendou.
    """
    colunas = {r["name"] for r in conn.execute("PRAGMA table_info(vocab)")}
    if "unit_id" in colunas:
        conn.execute(
            "UPDATE vocab SET unit_id = ? WHERE unit_id IS NULL",
            (UNIT_ID_LEGADO,),
        )
    if "source" in colunas:
        conn.execute("UPDATE vocab SET source = 'llm' WHERE source IS NULL")


def _convert_legacy_vocab_to_opportunities(conn, now_iso: str) -> int:
    """Converte itens `vocab` legados em oportunidades de revisao.

    REGRA 13 (c)/(d): a conversao e UNICA e cobre VENCIDAS E NAO
    VENCIDAS (o item ja agendado ganha sua oportunidade antes de
    vencer, senao a coorte de retencao fica sem denominador).

    A garantia de nao-duplicacao NAO vem so do indice unico
    (user_id, vocab_id, unit_id, review_due_at): esse indice nao
    impede uma 2a linha com OUTRO review_due_at, e o SM-2 legado
    reescreve `vocab.due_at` a cada revisao. Por isso a conversao
    checa EXISTENCIA por (user_id, vocab_id, unit_id) — a associacao
    (palavra x unidade) — e nao cria outra linha para a mesma
    associacao.

    A `source` legada ausente e materializada como 'llm' (um legado
    sem `source` nunca foi exposto por seeding curado, veio do
    new_vocab do LLM): nenhum legado vira 'curated' e o denominador
    de retention_7d fica inalterado.

    A conversao e feita pelo PRODUTOR da linha (o seeding curado do
    todo 11), nao por este migrador: por isso a conversao aqui e
    ADITIVA e nao compete com ela. Uma linha ja curada (source
    'curated') que a conversao encontra NAO ganha uma oportunidade
    extra — o seeding curado cria a oportunidade dela com o
    vencimento PROPRIO da exposicao (nao o `vocab.due_at` herdado).

    A conversao so alcanca a palavra que EXISTIA antes da v10: a
    conversao roda na TRANSICAO v9->v10 (e no caso de recuperacao em
    que a tabela de oportunidades foi perdida), e nao a cada
    `init_db()` de um banco ja v10 — assim uma palavra que o
    `new_vocab` do LLM cria DEPOIS da migracao nao ganha uma
    oportunidade que ninguem agendou. Alem disso, a conversao so
    alcanca a linha com `source` NULO (o legado nunca foi exposto por
    seeding); a linha ja curada mantem a origem e nao ganha
    oportunidade extra (o seeding curado do todo 11 e o dono dela).
    O legado convertido e marcado com `source='llm'` +
    `first_seen_at` = o `created_at` original, de modo que a marca
    `__legado__` na `review_opportunities` e a prova de que a
    conversao rodou.
    """
    if conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"
        " AND name = 'review_opportunities'"
    ).fetchone()[0] == 0:
        return 0
    colunas_vocab = {r["name"] for r in conn.execute("PRAGMA table_info(vocab)")}
    if "unit_id" not in colunas_vocab:
        return 0
    tem_source = "source" in colunas_vocab
    # A coluna `source` no schema v9 NAO existe (o seeding curado so
    # passa a existir na v10) -> NULL -> materializada como 'llm'.
    expr_source = "source" if tem_source else "NULL"
    sql_vocab = (
        f"SELECT id, user_id, {expr_source} AS source, unit_id, due_at, ease,"
        " repetitions, interval_days FROM vocab WHERE unit_id = ?",
        (UNIT_ID_LEGADO,),
    )
    linhas = conn.execute(*sql_vocab).fetchall()
    criadas = 0
    for linha in linhas:
        source = linha["source"] if linha["source"] else "llm"
        if source not in ("curated", "llm"):
            source = "llm"
        if source == "curated":
            # Linha ja curada: o seeding (todo 11) e o dono da
            # oportunidade dela — a conversao nao compete.
            continue
        unit_id = UNIT_ID_LEGADO
        if linha["unit_id"]:
            unit_id = linha["unit_id"]
        ja_existe = conn.execute(
            "SELECT COUNT(*) FROM review_opportunities"
            " WHERE user_id = ? AND vocab_id = ? AND unit_id = ?",
            (linha["user_id"], linha["id"], unit_id),
        ).fetchone()[0]
        if ja_existe:
            continue
        due_at = linha["due_at"]
        if not due_at:
            continue
        conn.execute(
            "INSERT INTO review_opportunities (user_id, vocab_id, source,"
            " unit_id, review_due_at, status, created_at, ease, repetitions,"
            " interval_days) VALUES (?, ?, ?, ?, ?, 'pendente', ?, ?, ?, ?)",
            (
                linha["user_id"],
                linha["id"],
                source,
                unit_id,
                due_at,
                now_iso,
                float(linha["ease"]) if linha["ease"] is not None else 2.5,
                int(linha["repetitions"]) if linha["repetitions"] is not None else 0,
                int(linha["interval_days"]) if linha["interval_days"] is not None else 0,
            ),
        )
        criadas += 1
    return criadas


def _migrate_to_v10(conn, current: int) -> None:
    """Migracao v9 -> v10 (plano de estudo), aditiva e idempotente.

    Roda DENTRO da transacao aberta por init_db() (BEGIN explicito).
    Sem `PRAGMA user_version` aqui: o bump e o ULTIMO passo de init_db(),
    dentro da MESMA transacao — assim uma falha no meio deixa o banco
    INTOCADO (versao anterior + colunas + indices + dados).

    Os passos de DDL rodam em TODO init_db() (sao idempotentes). A
    MARCACAO do legado roda SO na transicao v9->v10 (e o que separa o
    legado de uma palavra criada pelo `new_vocab` do LLM depois da
    migracao); a CONVERSAO roda em todo init_db() e so alcanca o
    legado marcado, com garantia de unicidade por EXISTENCIA (nao so
    pelo indice unico) — assim ela e autocorretiva (se a tabela de
    oportunidades for perdida, ela recria as linhas) sem duplicar.
    """
    # 1) Colunas novas (ALTER TABLE guardado por PRAGMA table_info).
    _add_columns_if_missing(
        conn, "learning_sessions", _V10_LEARNING_SESSIONS_COLUMNS
    )
    _add_columns_if_missing(conn, "user_learning", _V10_USER_LEARNING_COLUMNS)
    _add_columns_if_missing(conn, "attempts", _V10_ATTEMPTS_COLUMNS)
    _add_columns_if_missing(conn, "vocab", _V10_VOCAB_COLUMNS)
    _add_columns_if_missing(conn, "user_prefs", _V10_USER_PREFS_COLUMNS)

    # 2) Tabelas novas (criadas COM a migracao: a retencao e o ladder
    # dependem delas).
    conn.execute(_V10_REVIEW_OPPORTUNITIES_TABLE)
    conn.execute(_V10_LADDER_STATE_TABLE)
    conn.execute(_V10_STT_PROOFS_TABLE)

    # 3) Indices.
    for ddl in _V10_REVIEW_OPPORTUNITIES_INDEXES_DDL:
        conn.execute(ddl)
    for ddl in _V10_INDEXES_DDL:
        conn.execute(ddl)

    # 4) MARCA + CONVERSAO dos `vocab` legados. A marcacao (`unit_id`
    # = '__legado__') roda SO na transicao v9->v10: e ela que separa
    # o legado de uma palavra que o `new_vocab` do LLM cria DEPOIS
    # da migracao (que fica com `unit_id` NULL). A conversao entao
    # so alcanca o legado marcado, e a garantia de nao-duplicacao e
    # por EXISTENCIA (user_id, vocab_id, unit_id) — nao so pelo
    # indice unico (que nao impede outro `review_due_at`, e o SM-2
    # reescreve `vocab.due_at`).
    if current < 10:
        _marcar_vocab_legado(conn)
    _convert_legacy_vocab_to_opportunities(conn, utcnow_iso())


def init_db() -> None:
    """Migracao versionada idempotente ate SCHEMA_USER_VERSION (12).

    - v0/v1: cria users/sessions (auth) + tabelas v3 + v4 + v5.
    - v2 (schema inicial do Todo 5, divergente do plano): DROPa as
      tabelas v2 (conversations/corrections/vocab_items/messages v2)
      e cria as v3 + v4 + v5. Fase dev, sem dados de producao.
    - v3: cria user_learning (v4) via CREATE IF NOT EXISTS (no-op p/
      dados v3 existentes; nao apaga nada).
    - v4: cria api_usage (v5) via CREATE IF NOT EXISTS (no-op; nao
      apaga nada).
    - v5: apenas CREATE IF NOT EXISTS (no-op; nao apaga nada).
    - v6 (R2): cria user_prefs + ALTER user_learning
      (level_source/placement_taken_at) SO se a coluna faltar; dados
      v5 ficam intactos e com level_source NULL.
    - v7 (R3): ALTER user_prefs (voice_en/voice_pt) SO se faltar;
      dados v6 ficam intactos (vozes NULL = padrao do servidor).
    - v8 (R6): ALTER user_prefs (conversation_mode NOT NULL DEFAULT
      'aprender') SO se faltar; dados v7 intactos, todos em aprender.
    - v9 (R7): ALTER messages (client_turn_id) SO se faltar + indice
      unico parcial (session_id, client_turn_id); legados ficam NULL.
    - v10 (plano de estudo): ALTER learning_sessions/user_learning/
      attempts/vocab/user_prefs (colunas novas, SO se faltarem) + as 3
      tabelas novas (review_opportunities, ladder_state, stt_proofs) +
      a conversao UNICA dos `vocab` legados em oportunidades de
      revisao (vencidas E nao vencidas, `source='llm'` para legado sem
      origem). ADITIVA: nada e apagado, nada e reescrito.
    - v11: cria as tabelas independentes da carreira e seu progresso.
    users/sessions (auth) nunca sao alterados.

    A v10 roda DENTRO de uma transacao EXPLICITA (BEGIN/COMMIT): o
    sqlite3 do Python nao abre transacao implicita antes de DDL, entao
    um `ALTER TABLE` dentro de `with conn:` NAO reverte ao levantar
    excecao. `PRAGMA user_version = 10` e o ULTIMO passo, dentro da
    mesma transacao — se algo falhar no meio, o banco fica
    INTOCADO (versao anterior + colunas + indices + dados).
    """
    conn = _connect_for_migration()
    try:
        # BEGIN IMMEDIATE: pega o lock de escrita JA no inicio, para
        # que duas migracoes concorrentes nao se intercalem (a segunda
        # espera o lock em vez de falhar com "database is locked" no
        # meio da transacao).
        conn.execute("BEGIN IMMEDIATE")
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_USER_VERSION:
            # Banco de um schema MAIS NOVO: escrever aqui seria
            # downgrade destrutivo. Recusa em vez de tocar.
            raise RuntimeError(
                f"schema do banco (v{current}) e mais novo que o suportado"
                f" (v{SCHEMA_USER_VERSION}); migrate o codigo antes"
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                nome TEXT NOT NULL,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL,
                expira_em TEXT NOT NULL
            )
            """
        )
        if current == 2:
            for table in _V2_TABLES_TO_DROP:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        for ddl in _V3_TABLES_DDL:
            conn.execute(ddl)
        for ddl in _V3_INDEXES_DDL:
            conn.execute(ddl)
        for ddl in _V4_TABLES_DDL:
            conn.execute(ddl)
        for ddl in _V5_TABLES_DDL:
            conn.execute(ddl)
        for ddl in _V6_TABLES_DDL:
            conn.execute(ddl)
        _add_columns_if_missing(conn, "user_learning", _V6_USER_LEARNING_COLUMNS)
        _add_columns_if_missing(conn, "user_prefs", _V7_USER_PREFS_COLUMNS)
        _add_columns_if_missing(conn, "user_prefs", _V8_USER_PREFS_COLUMNS)
        _add_columns_if_missing(conn, "messages", _V9_MESSAGES_COLUMNS)
        for ddl in _V9_INDEXES_DDL:
            conn.execute(ddl)
        _migrate_to_v10(conn, current)
        for ddl in (
            """CREATE TABLE IF NOT EXISTS career_levels (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, position INTEGER NOT NULL,
                archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)))""",
            """CREATE TABLE IF NOT EXISTS career_units (
                id TEXT PRIMARY KEY, level_id TEXT NOT NULL REFERENCES career_levels(id),
                title TEXT NOT NULL, position INTEGER NOT NULL,
                archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)))""",
            """CREATE TABLE IF NOT EXISTS career_lessons (
                id TEXT PRIMARY KEY, unit_id TEXT NOT NULL REFERENCES career_units(id),
                title TEXT NOT NULL, position INTEGER NOT NULL,
                published_revision_id INTEGER REFERENCES career_revisions(id),
                archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)))""",
            """CREATE TABLE IF NOT EXISTS career_revisions (
                id INTEGER PRIMARY KEY, lesson_id TEXT NOT NULL REFERENCES career_lessons(id),
                content_json TEXT NOT NULL, created_at TEXT NOT NULL,
                UNIQUE(id, lesson_id))""",
            """CREATE TABLE IF NOT EXISTS career_progress (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                lesson_id TEXT NOT NULL REFERENCES career_lessons(id),
                revision_id INTEGER NOT NULL,
                cursor INTEGER NOT NULL DEFAULT 0 CHECK(cursor >= 0),
                completed_at TEXT,
                PRIMARY KEY(user_id, lesson_id),
                FOREIGN KEY(revision_id, lesson_id) REFERENCES career_revisions(id, lesson_id))""",
            """CREATE TABLE IF NOT EXISTS career_attempts (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                lesson_id TEXT NOT NULL, activity_index INTEGER NOT NULL,
                answer TEXT NOT NULL, correct INTEGER NOT NULL CHECK(correct IN (0, 1)),
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id, lesson_id) REFERENCES career_progress(user_id, lesson_id))""",
            """CREATE TABLE IF NOT EXISTS career_practice_attempts (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                lesson_id TEXT NOT NULL, activity_index INTEGER NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('write', 'speak')),
                answer TEXT NOT NULL, created_at TEXT NOT NULL,
                FOREIGN KEY(user_id, lesson_id) REFERENCES career_progress(user_id, lesson_id))""",
            """CREATE TABLE IF NOT EXISTS career_replays (
                user_id INTEGER NOT NULL, lesson_id TEXT NOT NULL, revision_id INTEGER NOT NULL,
                cursor INTEGER NOT NULL DEFAULT 0, completed_at TEXT, run_id TEXT NOT NULL,
                PRIMARY KEY(user_id, lesson_id),
                FOREIGN KEY(user_id, lesson_id) REFERENCES career_progress(user_id, lesson_id),
                FOREIGN KEY(revision_id, lesson_id) REFERENCES career_revisions(id, lesson_id))""",
            """CREATE TABLE IF NOT EXISTS career_replay_attempts (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, lesson_id TEXT NOT NULL,
                revision_id INTEGER NOT NULL, activity_index INTEGER NOT NULL, kind TEXT NOT NULL,
                answer TEXT NOT NULL, correct INTEGER, created_at TEXT NOT NULL,
                FOREIGN KEY(user_id, lesson_id) REFERENCES career_progress(user_id, lesson_id),
                FOREIGN KEY(revision_id, lesson_id) REFERENCES career_revisions(id, lesson_id))""",
            """CREATE TABLE IF NOT EXISTS career_content_packs (
                id TEXT PRIMARY KEY, installed_at TEXT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS career_access_grants (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                lesson_id TEXT NOT NULL REFERENCES career_lessons(id),
                PRIMARY KEY(user_id, lesson_id))""",
        ):
            conn.execute(ddl)
        # `PRAGMA user_version` e o ULTIMO passo, dentro da MESMA
        # transacao: se algo falhar antes, o ROLLBACK devolve a
        # versao anterior E desfaz as colunas/indices/dados.
        conn.execute(f"PRAGMA user_version = {SCHEMA_USER_VERSION}")
        conn.execute("COMMIT")
    except Exception:
        # ROLLBACK pode falhar se a transacao ja foi encerrada (ex.: o
        # proprio COMMIT falhou): nesse caso o erro original e o que
        # importa.
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Auth (Todo 3) — assinaturas preservadas; create_session/get_session
# publicos abaixo fazem dispatch p/ estes privados (forma auth).
# ---------------------------------------------------------------------------


def count_users() -> int:
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return int(row["n"])


def get_user_by_email(email: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, email, nome, senha_hash, criado_em FROM users WHERE email = ?",
            (email,),
        ).fetchone()


def get_user_by_id(user_id: int):
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, email, nome, senha_hash, criado_em FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()


def create_user(nome: str, email: str, senha_hash: str) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO users (email, nome, senha_hash, criado_em) VALUES (?, ?, ?, ?)",
            (email, nome, senha_hash, utcnow_iso()),
        )
        return int(cur.lastrowid)


def _create_auth_session(token_hash: str, user_id: int, expira_em: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, criado_em, expira_em)"
            " VALUES (?, ?, ?, ?)",
            (token_hash, user_id, utcnow_iso(), expira_em),
        )


def _get_auth_session(token_hash: str):
    with get_connection() as conn:
        return conn.execute(
            "SELECT token_hash, user_id, criado_em, expira_em FROM sessions"
            " WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()


def delete_session(token_hash: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


# ---------------------------------------------------------------------------
# Todo 5 (plano-exato): aprendizado por usuario.
# TODA query filtra user_id (da sessao, nunca do payload). O router
# traduz LookupError/None em 404 (anti-enumeracao, nunca 403).
# ---------------------------------------------------------------------------

_LEARNING_SESSION_COLS = "id, user_id, titulo, criado_em, atualizado_em"
_MESSAGE_COLS = (
    "id, session_id, user_id, role, text_en, text_pt_explicacao,"
    " correction_json, client_turn_id, criado_em"
)
_VOCAB_COLS = (
    "id, user_id, en, pt, example_en, ease, repetitions, interval_days,"
    " due_at, created_at"
)
_ATTEMPT_COLS = "id, user_id, unit_id, acertos, total, criado_em"


def _create_learning_session(user_id: int, titulo=None):
    now = utcnow_iso()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO learning_sessions (user_id, titulo, criado_em, atualizado_em)"
            " VALUES (?, ?, ?, ?)",
            (user_id, titulo, now, now),
        )
        return conn.execute(
            f"SELECT {_LEARNING_SESSION_COLS} FROM learning_sessions WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()


def _get_learning_session(user_id: int, session_id: int):
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_LEARNING_SESSION_COLS} FROM learning_sessions"
            " WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()


def create_session(*args, **kwargs):
    """Dispatch por colisao de nome (ver docstring do modulo).

    Forma AUTH (Todo 3): create_session(token_hash, user_id, expira_em)
    Forma LEARNING (Todo 5): create_session(user_id, titulo=None)
    """
    if "token_hash" in kwargs or "expira_em" in kwargs or len(args) == 3:
        token_hash = kwargs.get("token_hash", args[0] if len(args) > 0 else None)
        user_id = kwargs.get("user_id", args[1] if len(args) > 1 else None)
        expira_em = kwargs.get("expira_em", args[2] if len(args) > 2 else None)
        return _create_auth_session(token_hash, user_id, expira_em)
    user_id = kwargs.get("user_id", args[0] if len(args) > 0 else None)
    titulo = kwargs.get("titulo", args[1] if len(args) > 1 else None)
    return _create_learning_session(user_id, titulo)


def get_session(*args, **kwargs):
    """Dispatch por colisao de nome (ver docstring do modulo).

    Forma AUTH (Todo 3): get_session(token_hash:str)
    Forma LEARNING (Todo 5): get_session(user_id, session_id)
    """
    if "token_hash" in kwargs or (len(args) == 1 and isinstance(args[0], str)):
        token_hash = kwargs.get("token_hash", args[0] if args else None)
        return _get_auth_session(token_hash)
    user_id = kwargs.get("user_id", args[0] if len(args) > 0 else None)
    session_id = kwargs.get(
        "session_id", kwargs.get("id", args[1] if len(args) > 1 else None)
    )
    return _get_learning_session(user_id, session_id)


_SESSION_V10_COLS = (
    "id, user_id, titulo, criado_em, atualizado_em, status, unit_id, step_id,"
    " assignment_json, plan_date, plan_id, band_evaluated_at"
)


def get_session_full(user_id: int, session_id: int):
    """A sessao de APRENDIZAGEM com TODAS as colunas da v10 (ou None).

    `get_session` (o legado) devolve so as colunas base — o `status`,
    o `assignment_json` e o `plan_id` (todo 7/8) ficam de fora. Esta
    funcao devolve a linha COMPLETA da sessao do dia.

    Leitura TOLERANTE: banco pre-v10 (sem as colunas novas) cai no
    formato antigo (nunca levanta).
    """
    with get_connection() as conn:
        try:
            return conn.execute(
                f"SELECT {_SESSION_V10_COLS} FROM learning_sessions"
                " WHERE id = ? AND user_id = ?",
                (int(session_id), int(user_id)),
            ).fetchone()
        except sqlite3.OperationalError:
            return conn.execute(
                f"SELECT {_LEARNING_SESSION_COLS} FROM learning_sessions"
                " WHERE id = ? AND user_id = ?",
                (int(session_id), int(user_id)),
            ).fetchone()


def list_sessions(user_id: int):
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_LEARNING_SESSION_COLS} FROM learning_sessions"
            " WHERE user_id = ? ORDER BY atualizado_em DESC, id DESC",
            (user_id,),
        ).fetchall()


def _correction_json_value(correction):
    if correction is None or isinstance(correction, str):
        return correction
    return json.dumps(correction, ensure_ascii=False)


def add_message(session_id, user_id, role, text_en, correction=None, text_pt_explicacao=None, client_turn_id=None):
    """Insere mensagem na learning_session do user e toca atualizado_em.

    correction: dict (serializado em correction_json) ou str ja-JSON ou
    None. LookupError se a sessao nao e do user (router -> 404).
    client_turn_id (R7): id do turno no cliente, so na msg do aluno;
    o indice unico parcial barra duplicado na mesma sessao.
    """
    correction_json = _correction_json_value(correction)
    now = utcnow_iso()
    with get_connection() as conn:
        owned = conn.execute(
            "SELECT id FROM learning_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if owned is None:
            raise LookupError("sessao nao encontrada para este usuario")
        cur = conn.execute(
            "INSERT INTO messages (session_id, user_id, role, text_en,"
            " text_pt_explicacao, correction_json, client_turn_id, criado_em)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, user_id, role, text_en, text_pt_explicacao, correction_json, client_turn_id, now),
        )
        conn.execute(
            "UPDATE learning_sessions SET atualizado_em = ?"
            " WHERE id = ? AND user_id = ?",
            (now, session_id, user_id),
        )
        return conn.execute(
            f"SELECT {_MESSAGE_COLS} FROM messages WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()


def add_message_pair(session_id, user_id, user_text_en, assistant_text_en,
                     correction=None, text_pt_explicacao=None, client_turn_id=None):
    """Insere aluno+tutora do turno numa UNICA transacao (R7-fix).

    user_text_en None = abertura (so a msg da tutora, como antes).
    Atomicidade: ou o par inteiro commita ou nada fica — um POST
    concorrente com o mesmo client_turn_id estoura o indice unico
    parcial no insert do aluno e a transacao inteira faz rollback
    (sqlite3.IntegrityError propagado p/ a rota tratar como dedupe);
    nunca sobra aluno orfao nem tutora duplicada. Devolve
    (user_row|None, assistant_row). LookupError se a sessao nao e
    do user (router -> 404), sem gravar nada.
    """
    correction_json = _correction_json_value(correction)
    now = utcnow_iso()
    with get_connection() as conn:
        owned = conn.execute(
            "SELECT id FROM learning_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if owned is None:
            raise LookupError("sessao nao encontrada para este usuario")
        user_row = None
        if user_text_en is not None:
            cur_user = conn.execute(
                "INSERT INTO messages (session_id, user_id, role, text_en,"
                " text_pt_explicacao, correction_json, client_turn_id, criado_em)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, user_id, "user", user_text_en, None, None,
                 client_turn_id, now),
            )
            user_row = conn.execute(
                f"SELECT {_MESSAGE_COLS} FROM messages WHERE id = ?",
                (cur_user.lastrowid,),
            ).fetchone()
        cur_assistant = conn.execute(
            "INSERT INTO messages (session_id, user_id, role, text_en,"
            " text_pt_explicacao, correction_json, client_turn_id, criado_em)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, user_id, "assistant", assistant_text_en,
             text_pt_explicacao, correction_json, None, now),
        )
        conn.execute(
            "UPDATE learning_sessions SET atualizado_em = ?"
            " WHERE id = ? AND user_id = ?",
            (now, session_id, user_id),
        )
        assistant_row = conn.execute(
            f"SELECT {_MESSAGE_COLS} FROM messages WHERE id = ?",
            (cur_assistant.lastrowid,),
        ).fetchone()
        return (user_row, assistant_row)


def find_turn_by_client_id(user_id: int, session_id: int, client_turn_id: str):
    """R7 dedupe: (msg do aluno, msg seguinte da tutora) do turno, ou
    None. Filtra user_id+session_id (anti-enumeracao alem do 404 da
    rota); tolera banco pre-v9 sem a coluna devolvendo None."""
    if not client_turn_id:
        return None
    with get_connection() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        if "client_turn_id" not in cols:
            return None
        user_row = conn.execute(
            f"SELECT {_MESSAGE_COLS} FROM messages"
            " WHERE session_id = ? AND user_id = ? AND role = 'user'"
            " AND client_turn_id = ? ORDER BY id ASC LIMIT 1",
            (session_id, user_id, client_turn_id),
        ).fetchone()
        if user_row is None:
            return None
        assistant_row = conn.execute(
            f"SELECT {_MESSAGE_COLS} FROM messages"
            " WHERE session_id = ? AND user_id = ? AND role = 'assistant'"
            " AND id > ? ORDER BY id ASC LIMIT 1",
            (session_id, user_id, user_row["id"]),
        ).fetchone()
        return (user_row, assistant_row)


def list_messages(user_id: int, session_id: int):
    """Mensagens em ordem cronologica. LookupError se sessao nao e do user."""
    with get_connection() as conn:
        owned = conn.execute(
            "SELECT id FROM learning_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if owned is None:
            raise LookupError("sessao nao encontrada para este usuario")
        return conn.execute(
            f"SELECT {_MESSAGE_COLS} FROM messages"
            " WHERE session_id = ? AND user_id = ? ORDER BY id ASC",
            (session_id, user_id),
        ).fetchall()


def _normalize_en(en: str) -> str:
    normalized = (en or "").strip().lower()
    if not normalized:
        raise ValueError("palavra vazia")
    return normalized


def upsert_vocab(user_id: int, en: str, pt=None, example_en=None, now=None):
    """Dedup por (user_id, en normalizada minusculas).

    Novo: due_at=now (ja vencido), ease 2.5, repetitions/interval 0.
    Duplicado: atualiza pt/example_en, NAO reseta o estado SRS.

    v10: a palavra nasce com `source='llm'` (o `new_vocab` do LLM e
    a origem desta palavra — ela nunca foi exposta por seeding
    curado) e com `first_seen_at` = o instante da 1a exposicao. O
    seeding curado (todo 11) e o unico produtor de `source='curated'`.

    A escrita passa por `upsert_vocab_preserving` (a regra UNICA de
    escrita em `vocab`): a traducao CURADA nunca e sobrescrita por
    texto do LLM (nem por NULL) e o historico de revisao de uma
    palavra existente nunca e resetado.
    """
    with _escrita_vocab(None) as c:
        linha = upsert_vocab_preserving(
            user_id, en, pt=pt, example_en=example_en, source="llm", now=now, conn=c
        )
        if linha is None:
            return None
        return c.execute(
            f"SELECT {_VOCAB_COLS} FROM vocab WHERE user_id = ? AND en = ?",
            (int(user_id), _normalize_en(en)),
        ).fetchone()


def _colunas_vocab(conn) -> set:
    """Colunas de `vocab` disponiveis (tolerante a banco pre-v10)."""
    return {r["name"] for r in conn.execute("PRAGMA table_info(vocab)")}


@contextmanager
def _escrita_vocab(conn=None):
    """Transação de escrita ÚNICA (regra 17).

    Com `conn` do CHAMADOR: usa a conexão/transação dele e NÃO faz
    commit (o seeding roda DENTRO da transação do `plan/start`/
    `plan/finish` — uma falha no meio reverte a operação inteira).
    Sem `conn`: abre a própria transação com `BEGIN IMMEDIATE` (o lock
    de escrita é adquirido ANTES de qualquer leitura) e faz COMMIT no
    fim (ROLLBACK em erro).
    """
    if conn is not None:
        yield conn
        return
    c = get_connection()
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


def upsert_vocab_preserving(
    user_id: int,
    en: str,
    pt=None,
    example_en=None,
    source: str = "llm",
    now=None,
    *,
    conn=None,
    due_at=None,
    state=None,
    unit_id=None,
):
    """ESCRITA UNICA em `vocab` (todo 11 (b)) — preserva o que existe.

    Regras (as MESMAS para o seeding curado e para o `new_vocab` do
    LLM — por isso os dois passam por aqui):

    (i) a traducao CURADA sempre prevalece: uma escrita de
        `source='llm'` NUNCA sobrescreve o `pt` curado (nem com NULL,
        nem com o texto do LLM) e NUNCA troca o `source` de 'curated'
        para 'llm'; uma escrita curada REPLACE o `pt` do LLM (a
        curadoria sempre vence, em qualquer ordem de chegada);
    (ii) NUNCA reseta o historico de revisao (`repetitions`, `ease`,
        `interval_days`, `due_at`, `state`) de uma palavra existente:
        o seeding e o `new_vocab` so acrescentam o que FALTA (traducao
        ausente, `source`, `unit_id`, `first_seen_at`);
    (iii) a chave de comparacao e `lower(en)` normalizado.

    `conn=` usa a transacao do CHAMADOR; sem `conn=` a funcao abre a
    propria transacao.

    `due_at`/`state`/`unit_id` valem SO na INSERCAO (a linha nova):
    o `due_at` do item curado comeca no dia seguinte
    (`now + SRS_SEED_WINDOW_HOURS`) e o `state` nasce 'fresh' (exposto
    e ainda nao vencido). Em uma linha EXISTENTE esses campos NUNCA
    sao mexidos (regra (ii)).

    Devolve a linha gravada (ou None se o `user_id`/`en` e invalido).
    """
    normalized = _normalize_en(en)
    origem = source if source in VOCAB_SOURCES else "llm"
    agora_dt = _now_arg(now)
    agora_iso = agora_dt.isoformat()
    vencimento = due_at if due_at is not None else agora_iso
    estado = state if state in VOCAB_STATES else "due"
    with _escrita_vocab(conn) as c:
        cols = _colunas_vocab(c)
        tem_v10 = {"source", "first_seen_at"} <= cols
        existente = c.execute(
            "SELECT * FROM vocab WHERE user_id = ? AND en = ?",
            (int(user_id), normalized),
        ).fetchone()
        if existente is None:
            if tem_v10:
                c.execute(
                    "INSERT INTO vocab (user_id, en, pt, example_en, ease,"
                    " repetitions, interval_days, due_at, created_at, source,"
                    " first_seen_at, unit_id, state)"
                    " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?, ?, ?, ?, ?)",
                    (
                        int(user_id),
                        normalized,
                        pt,
                        example_en,
                        vencimento,
                        agora_iso,
                        origem,
                        agora_iso,
                        unit_id,
                        estado,
                    ),
                )
            else:
                c.execute(
                    "INSERT INTO vocab (user_id, en, pt, example_en, ease,"
                    " repetitions, interval_days, due_at, created_at)"
                    " VALUES (?, ?, ?, ?, 2.5, 0, 0, ?, ?)",
                    (
                        int(user_id),
                        normalized,
                        pt,
                        example_en,
                        vencimento,
                        agora_iso,
                    ),
                )
            return c.execute(
                "SELECT * FROM vocab WHERE user_id = ? AND en = ?",
                (int(user_id), normalized),
            ).fetchone()

        # A palavra JA EXISTE: so acrescenta o que falta, nunca reseta.
        eh_curada = str(existente["source"] or "") == "curated"
        novo_pt = existente["pt"]
        novo_example = existente["example_en"]
        novo_source = existente["source"]
        if origem == "curated":
            # A curadoria SEMPRE prevalece sobre o texto do LLM.
            if pt is not None:
                novo_pt = pt
            novo_source = "curated"
        elif eh_curada:
            # Preenche SO o que falta (traducao/exemplo) — o `pt` curado
            # e o `source` curado sao INTOCAVEIS.
            if novo_pt is None and pt is not None:
                novo_pt = pt
            if novo_example is None and example_en is not None:
                novo_example = example_en
        else:
            if pt is not None:
                novo_pt = pt
            if example_en is not None:
                novo_example = example_en
            if novo_source is None:
                novo_source = "llm"
        campos = [novo_pt, novo_example]
        sql = "UPDATE vocab SET pt = ?, example_en = ?"
        if tem_v10:
            sql += ", source = ?"
            campos.append(novo_source)
            if unit_id is not None:
                sql += ", unit_id = COALESCE(unit_id, ?)"
                campos.append(unit_id)
            if origem == "curated":
                # Re-exposicao: o `first_seen_at` e o instante da
                # exposicao (nao do agendamento).
                sql += ", first_seen_at = ?"
                campos.append(agora_iso)
        sql += " WHERE id = ? AND user_id = ?"
        campos.extend([int(existente["id"]), int(user_id)])
        c.execute(sql, tuple(campos))
        return c.execute(
            "SELECT * FROM vocab WHERE id = ? AND user_id = ?",
            (int(existente["id"]), int(user_id)),
        ).fetchone()


def get_due_vocab(user_id: int, limit: int = 20, now=None):
    """Palavras VENCIDAS do user (a FORMA e uma LISTA de linhas).

    A forma NAO muda (compat obrigatorio): `app/learning.py` faz
    `[dict(r) for r in db.get_due_vocab(...)]` e `app/tutor.py` itera
    `r["en"]` das mesmas linhas — se a forma mudasse, o `/api/chat`
    quebraria com TypeError e o `/api/vocab/due` deixaria de ser uma
    lista.

    O filtro continua sendo `due_at <= now`: so devolve linhas VENCIDAS.
    A distincao `due` x `fresh` (exposto e ainda nao vencido) vive na
    COLUNA `state` de cada linha e e lida pela leitura NOVA
    `get_vocab_by_state` — o `get_due_vocab` NAO passa a devolver
    `fresh`.
    """
    now_iso = _now_arg(now).isoformat() if now is not None else utcnow_iso()
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_VOCAB_COLS} FROM vocab"
            " WHERE user_id = ? AND due_at <= ? ORDER BY due_at ASC, id ASC LIMIT ?",
            (user_id, now_iso, int(limit)),
        ).fetchall()


def get_vocab_by_state(user_id: int, state: str = "fresh", limit: int = 100, now=None):
    """Palavras do user no `state` dado (`fresh` = exposto e ainda nao
    vencido) — a leitura NOVA do painel do `/plano` (todo 14).

    NAO e o `get_due_vocab`: este devolve so as linhas do estado pedido
    (a `state` e uma COLUNA de cada linha). O `get_due_vocab` continua
    devolvendo as VENCIDAS (filtro `due_at <= now`) — os dois nunca
    se misturam.
    """
    alvo = state if state in VOCAB_STATES else "fresh"
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_VOCAB_COLS} FROM vocab"
            " WHERE user_id = ? AND state = ? ORDER BY id ASC LIMIT ?",
            (int(user_id), alvo, int(limit)),
        ).fetchall()


def seed_unit_vocab(user_id: int, unit_id: str, limit=None, now=None, *, conn=None):
    """Semeia o vocabulario CURADO da unidade na fila de revisao (todo 11).

    Para cada palavra curada da unidade:

    - grava (ou preserva) a linha de `vocab` com `source='curated'`,
      `unit_id` da unidade, `first_seen_at` = a exposicao e
      `state='fresh'` (exposto e ainda nao vencido — o item recem
      exposto nao entra em `/api/vocab/due`);
    - o `due_at` da PALAVRA comeca no dia seguinte
      (`now + SRS_SEED_WINDOW_HOURS`): o item curado so entra na
      revisao no dia seguinte, para nao estourar a meta de 15 min com
      8 itens novos + 8 vencidos;
    - cria a oportunidade INICIAL da associacao (palavra x unidade) em
      `review_opportunities` com `source='curated'`, `unit_id` da
      unidade, `status='pendente'` e `review_due_at = now +
      SRS_SEED_WINDOW_HOURS` — o vencimento PROPRIO da exposicao, NAO
      o `due_at` herdado da palavra (o SM-2 reescreve o `due_at` da
      palavra compartilhada).

    A CHAVE da primeira exposicao e `(user_id, vocab_id, unit_id)`
    (consulta a `review_opportunities`, NUNCA o `vocab.unit_id`): se a
    associacao ja tem historia, o seeding NAO cria uma segunda cadeia
    de oportunidades — a palavra pode ser re-exposta (atualiza o
    `first_seen_at` e o que falta), mas a oportunidade inicial
    continua a original. Cada associacao tem, no maximo, UMA cadeia.

    LOTES: a lista e consumida do comeco para o fim em lotes de
    `SRS_SEED_WINDOW` (8) itens. Os lotes sao agrupamentos de
    ESCRITA, nao commits: todos sao gravados na MESMA transacao do
    chamador — se o segundo lote falhar, a operacao inteira e revertida
    (nenhuma sessao, nenhum item de `vocab`, nenhuma oportunidade).

    `conn=` = a transacao do CHAMADOR (regra 17). Sem `conn=`, a
    funcao abre a propria transacao (utilitario avulso de teste).

    `limit=` limita o numero de itens desta chamada (teste de lote):
    `limit=8` cria 8; a chamada seguinte cria os 4 restantes; a 3a
    cria 0 e NAO reagenda os existentes.

    Devolve `{"itens": N, "oportunidades": M}` (quantos itens e
    quantas oportunidades esta chamada gravou).
    """
    from app import curriculum  # import local: evita ciclo (curriculum nao importa db)

    agora_dt = _now_arg(now)
    agora_iso = agora_dt.isoformat()
    palavras = curriculum.unit_vocab(unit_id)
    if not palavras:
        return {"itens": 0, "oportunidades": 0}
    teto = None if limit is None else max(0, int(limit))

    vencimento = (agora_dt + timedelta(hours=SRS_SEED_WINDOW_HOURS)).isoformat()
    itens_gravados = 0
    oportunidades_gravadas = 0
    with _escrita_vocab(conn) as c:
        for inicio in range(0, len(palavras), SRS_SEED_WINDOW):
            lote = palavras[inicio : inicio + SRS_SEED_WINDOW]
            for palavra in lote:
                if teto is not None and itens_gravados >= teto:
                    # O teto desta chamada: nada mais e criado (os
                    # existentes NAO sao reagendados).
                    break
                linha = upsert_vocab_preserving(
                    int(user_id),
                    palavra["en"],
                    pt=palavra["pt"],
                    source="curated",
                    now=agora_dt,
                    conn=c,
                    due_at=vencimento,
                    state="fresh",
                    unit_id=unit_id,
                )
                if linha is None:
                    continue
                vocab_id = int(linha["id"])
                # A associacao (palavra x unidade) ja tem historia?
                ja_existe = c.execute(
                    "SELECT 1 FROM review_opportunities"
                    " WHERE user_id = ? AND vocab_id = ? AND unit_id = ? LIMIT 1",
                    (int(user_id), vocab_id, str(unit_id)),
                ).fetchone()
                if ja_existe is not None:
                    # Re-exposicao: NAO cria uma segunda cadeia. A
                    # palavra pode ser re-exposta (o `first_seen_at` foi
                    # atualizado acima), mas a oportunidade inicial
                    # continua a original.
                    continue
                c.execute(
                    "INSERT INTO review_opportunities (user_id, vocab_id, source,"
                    " unit_id, review_due_at, status, created_at, ease,"
                    " repetitions, interval_days)"
                    " VALUES (?, ?, 'curated', ?, ?, 'pendente', ?, 2.5, 0, 0)",
                    (
                        int(user_id),
                        vocab_id,
                        str(unit_id),
                        vencimento,
                        agora_iso,
                    ),
                )
                itens_gravados += 1
                oportunidades_gravadas += 1
            if teto is not None and itens_gravados >= teto:
                break
    return {"itens": itens_gravados, "oportunidades": oportunidades_gravadas}


def review_vocab(user_id: int, vocab_id: int, grade: int, now=None):
    """SM-2 simplificado, grade 0..5 (plano l.140). None se nao e do user.

    - grade <= 2 (erro): repetitions=0, interval_days=0, due_at=now
      (relearn hoje), ease inalterado.
    - grade == 3 (meio; plano silencioso — escolha documentada):
      repetitions+=1, interval_days=1, ease=max(1.3, ease-0.2).
    - grade >= 4 (acerto): repetitions+=1; intervalo pela NOVA
      repetitions: 1 -> 1d, 2 -> 3d, >=3 -> round(intervalo_anterior
      * ease) (sequencia 1,3,9.. aprox. via ease); ease =
      max(1.3, ease + (0.1 se grade==5 senao 0.0)); due_at=now+intervalo.
    """
    if not isinstance(grade, int) or isinstance(grade, bool) or not 0 <= grade <= 5:
        raise ValueError("grade deve ser inteiro entre 0 e 5")
    now_dt = _now_arg(now)
    with get_connection() as conn:
        row = conn.execute(
            f"SELECT {_VOCAB_COLS} FROM vocab WHERE id = ? AND user_id = ?",
            (vocab_id, user_id),
        ).fetchone()
        if row is None:
            return None
        ease_old = float(row["ease"])
        if grade <= 2:
            repetitions = 0
            interval_days = 0
            ease = ease_old
        elif grade == 3:
            repetitions = int(row["repetitions"]) + 1
            interval_days = 1
            ease = max(1.3, ease_old - 0.2)
        else:
            repetitions = int(row["repetitions"]) + 1
            if repetitions == 1:
                interval_days = 1
            elif repetitions == 2:
                interval_days = 3
            else:
                interval_days = round(int(row["interval_days"]) * ease_old)
            ease = max(1.3, ease_old + (0.1 if grade == 5 else 0.0))
        due_at = now_dt + timedelta(days=interval_days)
        # v10 (todo 11 (d)): o SM-2 AGENDA a palavra -> ela passa de
        # 'fresh' (exposta e ainda nao vencida) para 'due'. O `state`
        # so muda aqui (o agendamento); a exposicao (`first_seen_at`) e
        # o `source` NAO sao tocados pelo SM-2.
        tem_state = "state" in _colunas_vocab(conn)
        sql = (
            "UPDATE vocab SET ease = ?, interval_days = ?, repetitions = ?,"
            " due_at = ?"
        )
        params = [ease, int(interval_days), int(repetitions), due_at.isoformat()]
        if tem_state:
            sql += ", state = 'due'"
        sql += " WHERE id = ? AND user_id = ?"
        params.extend([vocab_id, user_id])
        conn.execute(sql, tuple(params))
        return conn.execute(
            f"SELECT {_VOCAB_COLS} FROM vocab WHERE id = ? AND user_id = ?",
            (vocab_id, user_id),
        ).fetchone()


def record_attempt(
    user_id: int,
    unit_id,
    acertos: int,
    total: int,
    *,
    evidence_state: str | None = None,
    kind: str | None = None,
    now=None,
):
    """Grava UMA tentativa em `attempts` (o produtor LEGADO).

    `evidence_state`/`kind` sao OPCIONAIS (o banco pre-v10 nao tem as
    colunas: o INSERT cai no formato antigo). O caminho legado do
    todo 8 usa `evidence_state='desconhecida'` + `kind='manual_close'`
    (a "entrega sem nota" do autodeclarado).
    """
    agora_iso = _now_arg(now).isoformat()
    if evidence_state is None and kind is None:
        with get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em)"
                " VALUES (?, ?, ?, ?, ?)",
                (user_id, unit_id, int(acertos), int(total), agora_iso),
            )
            return conn.execute(
                f"SELECT {_ATTEMPT_COLS} FROM attempts WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
    with get_connection() as conn:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, kind, submitted_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    unit_id,
                    int(acertos),
                    int(total),
                    agora_iso,
                    str(evidence_state),
                    str(kind),
                    agora_iso,
                ),
            )
            return conn.execute(
                f"SELECT {_ATTEMPT_COLS} FROM attempts WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()


# ---------------------------------------------------------------------------
# (j) O comprovante de STT (todo 8 (g3))
# ---------------------------------------------------------------------------
#
# O `text_hash` e calculado NO SERVIDOR, no momento do STT, sobre o texto
# reconhecido normalizado (o cliente NUNCA informa o hash — um hash do
# navegador seria falsificavel). A prova amarra a transcricao a sessao
# do dia e e consumida por UMA tentativa (`consumed_at`).

_STT_PROOF_COLS = (
    "id, user_id, client_turn_id, session_id, text_hash, confidence,"
    " created_at, consumed_at"
)


def create_stt_proof(
    user_id: int,
    text_hash: str,
    confidence: float | None = None,
    *,
    client_turn_id: str | None = None,
    session_id: int | None = None,
    now=None,
    conn=None,
) -> str:
    """Grava o comprovante de STT e devolve o SEU `id` (opaco).

    O `id` e um `uuid4` hex (o cliente so encaminha, nunca escolhe).
    `text_hash` e o hash do texto reconhecido, calculado pelo servidor.
    """
    agora_iso = _now_arg(now).isoformat()
    proof_id = uuid.uuid4().hex
    sql = (
        "INSERT INTO stt_proofs (id, user_id, client_turn_id, session_id,"
        " text_hash, confidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
    )
    params = (
        proof_id,
        int(user_id),
        str(client_turn_id) if client_turn_id else None,
        int(session_id) if session_id is not None else None,
        str(text_hash) if text_hash else None,
        float(confidence) if confidence is not None else None,
        agora_iso,
    )
    if conn is not None:
        conn.execute(sql, params)
        return proof_id
    with get_connection() as c:
        with c:
            c.execute(sql, params)
    return proof_id


def get_stt_proof(proof_id: str, *, conn=None):
    """O comprovante de STT pelo `id` (ou None).

    Leitura tolerante: banco pre-v10 (sem a tabela) devolve `None`
    (nunca levanta) — a prova e entao tratada como AUSENTE pela rota.
    """
    if not proof_id:
        return None
    sql = f"SELECT {_STT_PROOF_COLS} FROM stt_proofs WHERE id = ?"

    def _leitura(c):
        try:
            return c.execute(sql, (str(proof_id),)).fetchone()
        except sqlite3.OperationalError:
            return None

    if conn is not None:
        linha = _leitura(conn)
    else:
        with get_connection() as c:
            linha = _leitura(c)
    return linha


def consume_stt_proof(conn, proof_id: str, now_iso: str) -> None:
    """Marca o comprovante como CONSUMIDO (uma prova = uma tentativa)."""
    conn.execute(
        "UPDATE stt_proofs SET consumed_at = ? WHERE id = ? AND consumed_at IS NULL",
        (now_iso, str(proof_id)),
    )


# ---------------------------------------------------------------------------
# Leitura das oportunidades de revisao (todo 11 (e))
# ---------------------------------------------------------------------------

_REVIEW_OPPORTUNITY_COLS = (
    "id, user_id, vocab_id, source, unit_id, review_due_at, status,"
    " attempt_id, responded_at, created_at, ease, repetitions, interval_days"
)


def get_review_opportunity(user_id: int, opportunity_id: int):
    """Oportunidade de revisao do user (ou None).

    A identidade da oportunidade e `palavra x unidade x vencimento` —
    a MESMA palavra pode ter varias oportunidades na janela, entao o
    `vocab_id` sozinho NAO identifica a oportunidade (regra 13).
    """
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_REVIEW_OPPORTUNITY_COLS} FROM review_opportunities"
            " WHERE id = ? AND user_id = ?",
            (int(opportunity_id), int(user_id)),
        ).fetchone()


def list_review_opportunities(
    user_id: int,
    status: str | None = "pendente",
    source: str | None = "curated",
    now=None,
    limit: int = 50,
    conn=None,
):
    """Oportunidades de revisao do user (as MESMA coorte que a retencao
    le), na ordem do vencimento.

    A leitura e SEMPRE por `review_opportunities` — nunca por
    `vocab.due_at` (que o SM-2 reescreve).

    `now` filtra as VENCIDAS (`review_due_at <= now`); sem `now`, a
    lista traz todas as do `status` pedido.
    """
    condicoes = ["user_id = ?"]
    params: list = [int(user_id)]
    if status is not None:
        condicoes.append("status = ?")
        params.append(str(status))
    if source is not None:
        condicoes.append("source = ?")
        params.append(str(source))
    if now is not None:
        condicoes.append("review_due_at <= ?")
        params.append(_now_arg(now).isoformat())
    params.append(int(limit))
    sql = (
        f"SELECT {_REVIEW_OPPORTUNITY_COLS} FROM review_opportunities"
        f" WHERE {' AND '.join(condicoes)}"
        " ORDER BY review_due_at ASC, id ASC LIMIT ?"
    )
    if conn is not None:
        return conn.execute(sql, tuple(params)).fetchall()
    with get_connection() as c:
        return c.execute(sql, tuple(params)).fetchall()


def opportunity_ids_do_assignment(assignment) -> set[int]:
    """`opportunity_id`s atribuidos a um plano (do `assignment_json`).

    Usado pela rota do SRS para saber se uma oportunidade esta
    RESERVADA por um plano ABERTO (regra 13 (3b)): o canal EXTRA nao
    pode consumir uma oportunidade que o plano atribuiu.
    """
    ids: set[int] = set()
    if not isinstance(assignment, dict):
        return ids
    itens = assignment.get("itens")
    if not isinstance(itens, list):
        return ids
    for item in itens:
        if not isinstance(item, dict):
            continue
        bruto = item.get("opportunity_id")
        if bruto is None:
            continue
        try:
            ids.add(int(bruto))
        except (TypeError, ValueError):
            continue
    return ids


_PLAN_SESSION_COLS = (
    "id, user_id, status, unit_id, step_id, assignment_json, plan_date, plan_id"
)


def get_plan_session(user_id: int, session_id: int):
    """Sessao de PLANO do user (ou None).

    Uma sessao de plano e a que tem `plan_id` preenchido — e o que a
    distingue da sessao de chat (regra 12/17). O `status` diz se ela
    esta ABERTA (`em_andamento`) ou encerrada.
    """
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_PLAN_SESSION_COLS} FROM learning_sessions"
            " WHERE id = ? AND user_id = ? AND plan_id IS NOT NULL",
            (int(session_id), int(user_id)),
        ).fetchone()


def get_active_plan_session(user_id: int):
    """Sessao de PLANO ABERTA do user (ou None).

    A mais recente ainda `em_andamento` — a que o painel extra usa
    para saber quais oportunidades estao RESERVADAS por um plano
    aberto (regra 13 (3b)).
    """
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_PLAN_SESSION_COLS} FROM learning_sessions"
            " WHERE user_id = ? AND plan_id IS NOT NULL AND status = 'em_andamento'"
            " ORDER BY id DESC LIMIT 1",
            (int(user_id),),
        ).fetchone()


def assignment_do_plano(row) -> dict:
    """`assignment_json` de uma sessao de plano, como dict (ou {}).

    Leitura tolerante: `assignment_json` invalido ou ausente devolve
    um dict vazio (nunca levanta).
    """
    if row is None:
        return {}
    bruto = row["assignment_json"] if not isinstance(row, dict) else row.get("assignment_json")
    if not bruto:
        return {}
    try:
        dados = json.loads(bruto)
    except (TypeError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


# Campos que carregam a POSICAO do cursor do plano (o dono do formato e
# o todo 7). A leitura e TOLERANTE: qualquer um destes nomes serve; se
# o assignment nao declarar cursor nenhum, o item ativo e o primeiro
# item do plano que nao foi pulado.
_CHAVES_DE_CURSOR = (
    "cursor",
    "cursor_index",
    "indice",
    "indice_cursor",
    "posicao",
    "posicao_cursor",
    "occurrence_ativa",
    "occurrence_id_ativo",
)


def item_ativo_do_assignment(assignment) -> dict | None:
    """O item ATIVO do plano (o cursor) — ou None.

    O cursor e uma POSICAO na lista de itens atribuidos (nunca um
    `step_id`): o formato exato do `assignment_json` e do todo 7, entao
    a leitura e TOLERANTE — aceita qualquer um dos nomes de cursor
    conhecidos e, sem nenhum deles, cai no primeiro item que nao foi
    pulado.
    """
    if not isinstance(assignment, dict):
        return None
    itens = assignment.get("itens")
    if not isinstance(itens, list):
        return None

    for chave in _CHAVES_DE_CURSOR:
        if chave not in assignment:
            continue
        bruto = assignment.get(chave)
        indice = None
        if isinstance(bruto, bool):
            continue
        if isinstance(bruto, int):
            indice = bruto
        elif isinstance(bruto, str):
            try:
                indice = int(bruto)
            except ValueError:
                indice = None
        if indice is not None and 0 <= indice < len(itens):
            item = itens[indice]
            return item if isinstance(item, dict) else None
        if isinstance(bruto, str) and bruto:
            for item in itens:
                if isinstance(item, dict) and item.get("occurrence_id") == bruto:
                    return item
                if isinstance(item, dict) and item.get("opportunity_id") == bruto:
                    return item
        if indice is not None:
            # O cursor DECLARADO aponta para fora da lista: o plano
            # ACABOU (todos os itens atribuidos foram executados). O
            # item ativo e NONE — nunca o "primeiro item nao pulado"
            # (que reofereceria um item ja entregue).
            return None

    # Sem cursor declarado: o primeiro item NAO pulado.
    for item in itens:
        if not isinstance(item, dict):
            continue
        estado = str(item.get("status") or "")
        if estado in ("pulado", "respondido", "concluido"):
            continue
        return item
    return None


def avancar_cursor_do_plano(conn, session_id: int, assignment: dict) -> int | None:
    """Avança o cursor do plano EXATAMENTE 1 posição (todo 7 (9e1)).

    O cursor é uma POSIÇÃO na lista ACHATADA de itens atribuídos (nunca
    um `step_id`): o item ativo é o da posição atual e o novo cursor é
    a posição seguinte. O `assignment_json` é devolvido para o chamador
    gravar (o chamador é o dono da transação — regra 17).

    Devolve o NOVO cursor (o índice) ou `None` quando o plano já acabou
    (não há item seguinte).
    """
    if not isinstance(assignment, dict):
        return None
    itens = assignment.get("itens")
    if not isinstance(itens, list) or not itens:
        return None
    ativo = item_ativo_do_assignment(assignment)
    if ativo is None:
        return None
    # A posição do item ativo (a ocorrência manda: o mesmo `item_id`
    # pode aparecer em `repeat` e em `new`).
    occurrence = ativo.get("occurrence_id")
    indice = None
    for posicao, item in enumerate(itens):
        if isinstance(item, dict) and occurrence and item.get("occurrence_id") == occurrence:
            indice = posicao
            break
    if indice is None:
        return None
    novo = indice + 1
    assignment["cursor"] = novo
    return novo


def get_user_learning(user_id: int):
    """Linha de user_learning do user (v4) ou None se nunca fez placement
    nem ajustou o nivel. Leitura tolerante: sem a tabela (banco pre-v4
    nao migrado) retorna None, como _progress_nivel."""
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name = 'user_learning'"
        ).fetchone()
        if exists is None:
            return None
        return conn.execute(
            f"SELECT {_LEARNING_PROFILE_COLS} FROM user_learning WHERE user_id = ?",
            (user_id,),
        ).fetchone()


def set_user_learning(
    user_id: int,
    nivel: str,
    meta_dia_min=None,
    level_source=None,
    placement_taken_at=None,
):
    """Grava (upsert) nivel/meta do user e devolve a linha atualizada.

    meta_dia_min None: preserva a meta existente (ou o DEFAULT 15 na
    primeira gravacao). criado_em so na primeira gravacao;
    atualizado_em sempre toca. Requer init_db() ja rodado (a rota de
    auth/lifespan garante a tabela v4).

    R2/v6 — origem do nivel:
    - level_source None: PRESERVA a origem existente (NULL p/ linha
      nova ou legada v5: nunca fingir placement).
    - level_source='placement': grava a origem e, se
      placement_taken_at for None, carimba placement_taken_at=now.
    - 'manual'/'onboarding': troca a origem mas PRESERVA um
      placement_taken_at anterior (o teste continua tendo sido feito).
    """
    now = utcnow_iso()
    with get_connection() as conn:
        existing = conn.execute(
            "SELECT meta_dia_min, level_source, placement_taken_at"
            " FROM user_learning WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        meta = meta_dia_min
        if meta is None:
            meta = (
                int(existing["meta_dia_min"])
                if existing is not None
                else META_DIA_MIN_DEFAULT
            )
        fonte = level_source
        if fonte is None:
            fonte = existing["level_source"] if existing is not None else None
        carimbo = placement_taken_at
        if carimbo is None:
            if level_source == "placement":
                carimbo = now
            elif existing is not None:
                carimbo = existing["placement_taken_at"]
        conn.execute(
            "INSERT INTO user_learning (user_id, nivel, meta_dia_min,"
            " criado_em, atualizado_em, level_source, placement_taken_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (user_id) DO UPDATE SET"
            " nivel = excluded.nivel, meta_dia_min = excluded.meta_dia_min,"
            " atualizado_em = excluded.atualizado_em,"
            " level_source = excluded.level_source,"
            " placement_taken_at = excluded.placement_taken_at",
            (user_id, nivel, int(meta), now, now, fonte, carimbo),
        )
        return conn.execute(
            f"SELECT {_LEARNING_PROFILE_COLS} FROM user_learning WHERE user_id = ?",
            (user_id,),
        ).fetchone()


def _prefs_cols_present(conn) -> str:
    """Colunas de user_prefs disponiveis (v6 / v7 com vozes / v8 com modo)."""
    cols = {
        r["name"] for r in conn.execute("PRAGMA table_info(user_prefs)")
    }
    if "conversation_mode" in cols and {"voice_en", "voice_pt"} <= cols:
        return _USER_PREFS_COLS
    if {"voice_en", "voice_pt"} <= cols:
        return _USER_PREFS_COLS_V7
    return _USER_PREFS_COLS_V6


def get_user_prefs(user_id: int):
    """Linha de user_prefs (v6/v7) do user ou None. Leitura tolerante:
    sem a tabela (banco pre-v6 nao migrado) retorna None; banco v6 sem
    as colunas de voz devolve a linha v6 (voice_* ausentes = None)."""
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name = 'user_prefs'"
        ).fetchone()
        if exists is None:
            return None
        return conn.execute(
            f"SELECT {_prefs_cols_present(conn)} FROM user_prefs WHERE user_id = ?",
            (user_id,),
        ).fetchone()


# Sentinela R3: "nao tocar" nas vozes (None explicito LIMPA a voz).
_PRESERVE = object()


def upsert_user_prefs(
    user_id: int,
    display_name=None,
    goal=None,
    familiarity=None,
    pt_support=None,
    tutor_style=None,
    onboarding_done=None,
    voice_en=_PRESERVE,
    voice_pt=_PRESERVE,
    conversation_mode=None,
):
    """Grava (upsert) prefs do user e devolve a linha atualizada.

    Campo None = PRESERVA o valor existente (ou o DEFAULT na 1a
    gravacao: pt_support=1, tutor_style='acolhedora',
    onboarding_done=0, conversation_mode='aprender'). Excecao R3:
    voice_en/voice_pt usam a sentinela _PRESERVE — omitir preserva,
    passar None LIMPA (volta ao padrao do servidor). Requer init_db()
    ja rodado (v8; garante as colunas de voz/modo se chamado sobre um
    banco v6/v7 ainda nao migrado).
    """
    with get_connection() as conn:
        colunas = {
            r["name"] for r in conn.execute("PRAGMA table_info(user_prefs)")
        }
        for nome_coluna, ddl_alter in _V7_USER_PREFS_COLUMNS:
            if nome_coluna not in colunas:
                conn.execute(ddl_alter)
                colunas.add(nome_coluna)
        for nome_coluna, ddl_alter in _V8_USER_PREFS_COLUMNS:
            if nome_coluna not in colunas:
                conn.execute(ddl_alter)
                colunas.add(nome_coluna)
        existing = conn.execute(
            f"SELECT {_USER_PREFS_COLS} FROM user_prefs WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        def _pick(novo, coluna, padrao):
            if novo is not None:
                return novo
            if existing is not None:
                return existing[coluna]
            return padrao

        def _pick_voice(novo, coluna):
            if novo is not _PRESERVE:
                return novo
            if existing is not None:
                return existing[coluna]
            return None

        nome = _pick(display_name, "display_name", None)
        meta_goal = _pick(goal, "goal", None)
        fam = _pick(familiarity, "familiarity", None)
        pt = _pick(pt_support, "pt_support", 1)
        estilo = _pick(tutor_style, "tutor_style", "acolhedora")
        feito = _pick(onboarding_done, "onboarding_done", 0)
        voz_en = _pick_voice(voice_en, "voice_en")
        voz_pt = _pick_voice(voice_pt, "voice_pt")
        modo_conv = _pick(conversation_mode, "conversation_mode", "aprender")
        conn.execute(
            "INSERT INTO user_prefs (user_id, display_name, goal, familiarity,"
            " pt_support, tutor_style, onboarding_done, voice_en, voice_pt,"
            " conversation_mode)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (user_id) DO UPDATE SET"
            " display_name = excluded.display_name, goal = excluded.goal,"
            " familiarity = excluded.familiarity,"
            " pt_support = excluded.pt_support,"
            " tutor_style = excluded.tutor_style,"
            " onboarding_done = excluded.onboarding_done,"
            " voice_en = excluded.voice_en, voice_pt = excluded.voice_pt,"
            " conversation_mode = excluded.conversation_mode",
            (
                user_id,
                nome,
                meta_goal,
                fam,
                int(pt),
                estilo,
                int(feito),
                voz_en,
                voz_pt,
                modo_conv,
            ),
        )
        return conn.execute(
            f"SELECT {_USER_PREFS_COLS} FROM user_prefs WHERE user_id = ?",
            (user_id,),
        ).fetchone()


def list_vocab(user_id: int):
    """Todas as palavras SRS do user, em ordem de criacao (id ASC)."""
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_VOCAB_COLS} FROM vocab WHERE user_id = ? ORDER BY id ASC",
            (user_id,),
        ).fetchall()


def list_correction_messages(user_id: int, limit: int = 50):
    """Mensagens com correction_json do user, mais recentes primeiro.

    Fonte das frases corrigidas da pratica de frases (R3): so linhas
    que realmente tem correcao gravada, nunca texto inventado."""
    with get_connection() as conn:
        return conn.execute(
            f"SELECT {_MESSAGE_COLS} FROM messages"
            " WHERE user_id = ? AND correction_json IS NOT NULL"
            " ORDER BY id DESC LIMIT ?",
            (user_id, int(limit)),
        ).fetchall()


def get_latest_attempts_by_unit(user_id: int, *, only_legacy: bool = False):
    """Ultima attempt (maior id) por unit_id do user: {unit_id: row}.

    Usado pelo Todo 4 (GET /api/learning/path) p/ derivar o status
    sequencial concluida/em_andamento/bloqueada sem expor as tentativas
    de outro usuario.

    `only_legacy=True` (todo 8 (d)) restringe a selecao as tentativas
    LEGADAS (`evidence_state IS NULL` OU `kind='manual_close'`). O
    FILTRO e aplicado DENTRO da selecao — ANTES do `MAX(id)` — para que
    a linha devolvida seja a tentativa **legada** mais recente por
    unidade. Filtrar DEPOIS do `MAX(id)` faria uma evidencia nova
    `verificada` (posterior ao `manual_close`) esconder a linha legada e
    a rota legada MENTIRIA (a unidade voltaria a `em_andamento`).
    """
    filtro = (
        " AND (evidence_state IS NULL OR kind = 'manual_close')"
        if only_legacy
        else ""
    )
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT {_ATTEMPT_COLS} FROM attempts"
            " WHERE user_id = ? AND id IN"
            " (SELECT MAX(id) FROM attempts WHERE user_id = ?"
            f"{filtro} GROUP BY unit_id)",
            (user_id, user_id),
        ).fetchall()
    return {r["unit_id"]: r for r in rows}


def _progress_nivel(conn, user_id: int):
    """nivel de user_learning (tabela do Todo 4) se existir; senao None."""
    exists = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'user_learning'"
    ).fetchone()
    if exists is None:
        return None
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(user_learning)").fetchall()]
    if "nivel" not in cols or "user_id" not in cols:
        return None
    try:
        row = conn.execute(
            "SELECT nivel FROM user_learning WHERE user_id = ? ORDER BY rowid DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    except sqlite3.Error:
        return None
    return row["nivel"] if row is not None else None


def _progress_streak(conn, user_id: int, now_dt: datetime) -> int:
    """Dias consecutivos de ESTUDO, ancorado em hoje ou ontem.

    Um dia conta como dia de estudo quando houve **mensagem** do aluno
    OU **qualquer sessão de aprendizado** gravada em
    `learning_sessions` (a sessão de plano do dia, todo 7, e também as
    sessões de conversa). O filtro é o `user_id` — a sessão não precisa
    ser a de plano.

    Antes contava só `messages`, o que zerava a sequência de quem só
    revisou vocabulário pelo painel SRS. A semântica é "dias com
    atividade de estudo".
    """
    days = set()
    for sql in (
        "SELECT criado_em FROM messages WHERE user_id = ?",
        "SELECT criado_em FROM learning_sessions WHERE user_id = ?",
    ):
        try:
            rows = conn.execute(sql, (user_id,)).fetchall()
        except sqlite3.Error:
            continue
        for r in rows:
            try:
                days.add(_parse_iso(r["criado_em"]).date())
            except (TypeError, ValueError):
                continue
    today = now_dt.date()
    if today in days:
        anchor = today
    elif today - timedelta(days=1) in days:
        anchor = today - timedelta(days=1)
    else:
        return 0
    streak = 0
    day = anchor
    while day in days:
        streak += 1
        day -= timedelta(days=1)
    return streak


def _progress_dias_de_estudo(conn, user_id: int) -> int:
    """Quantos dias distintos tiveram atividade de ESTUDO.

    Mesmo critério do `_progress_streak` (mensagem OU qualquer sessão de
    aprendizado em `learning_sessions`), mas contando o TOTAL de dias
    (não a sequência) — é o "dias com atividade" que a tela mostra ao
    lado da sequência.
    """
    dias = set()
    for sql in (
        "SELECT criado_em FROM messages WHERE user_id = ?",
        "SELECT criado_em FROM learning_sessions WHERE user_id = ?",
    ):
        try:
            rows = conn.execute(sql, (user_id,)).fetchall()
        except sqlite3.Error:
            continue
        for r in rows:
            try:
                dias.add(_parse_iso(r["criado_em"]).date())
            except (TypeError, ValueError):
                continue
    return len(dias)


def _progress_itens_verificados(conn, user_id: int) -> int:
    """Itens `verificada` AVALIADOS (o novo significado de `frases_revisadas`).

    A chave `frases_revisadas` SOBREVIVE no payload (é o contrato de
    tela do `pickProgress`), mas o NÚMERO mudou: não é mais
    `COUNT(attempts)` (que contava qualquer tentativa, inclusive o
    autodeclarado `desconhecida`), e sim os itens com evidência
    `verificada` — o reparo (`repair_of`) NÃO conta (a evidência que
    vale é a do erro original).
    """
    try:
        linha = conn.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ?"
            " AND evidence_state = 'verificada' AND repair_of IS NULL",
            (user_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        # Banco pre-v10 (sem `evidence_state`): não há evidência
        # verificada — NUNCA volta ao `COUNT(attempts)` mentiroso.
        return 0
    return int(linha["n"])


def _progress_vocab_dominio(conn, user_id: int) -> int:
    """Palavras com `repetitions >= 3` — SÓ NO CANAL VERIFICADO.

    O auto-relato (`review_source='auto'`) é um atalho de estudo, não
    uma medida (regra 4): ele NÃO empurra o contador de domínio. As
    palavras do autoteste (`review_source='revisado'`) e as legadas
    (`review_source` NULL, revisadas antes da v10) CONTAM.

    A coluna `review_source` é gravada SÓ PELA ROTA (todo 11): as
    chamadas legadas diretas a `db.review_vocab` deixam a coluna NULL e
    a palavra continua contando.
    """
    try:
        linha = conn.execute(
            "SELECT COUNT(*) AS n FROM vocab WHERE user_id = ?"
            " AND repetitions >= 3 AND (review_source IS NULL OR review_source != 'auto')",
            (user_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        # Banco pre-v10 (sem `review_source`): todas as palavras contam.
        linha = conn.execute(
            "SELECT COUNT(*) AS n FROM vocab WHERE user_id = ? AND repetitions >= 3",
            (user_id,),
        ).fetchone()
    return int(linha["n"])


def _progress_ultima_atividade(conn, user_id: int):
    """ISO da atividade mais recente derivavel do schema, ou None.

    Candidatos reais: messages.criado_em, attempts.criado_em e
    learning_sessions.atualizado_em. Sem nenhum registro = None
    (nunca inventar uma data)."""
    candidatos = []
    for sql in (
        "SELECT MAX(criado_em) AS v FROM messages WHERE user_id = ?",
        "SELECT MAX(criado_em) AS v FROM attempts WHERE user_id = ?",
        "SELECT MAX(atualizado_em) AS v FROM learning_sessions WHERE user_id = ?",
    ):
        valor = conn.execute(sql, (user_id,)).fetchone()["v"]
        if valor:
            candidatos.append(str(valor))
    return max(candidatos) if candidatos else None


def _progress_unidades_dominadas(conn, user_id: int) -> tuple:
    """Unidades DOMINADAS pelo derive, agrupadas por nível.

    `dominada` é o derive de `app.scoring.unit_mastery` (regra 12): a
    linha legada (sem `evidence_state`) e o autodeclarado
    (`desconhecida`) NUNCA contam.

    O `app.scoring` importa o `app.db` — por isso o import aqui é
    TARDIO (dentro da função): na hora da chamada os dois módulos já
    estão carregados e o derive fica em UM lugar só.
    """
    try:
        from app import curriculum, scoring
    except ImportError:  # pragma: no cover - o app esta sempre completo
        return 0, {}

    colunas = {r["name"] for r in conn.execute("PRAGMA table_info(attempts)")}
    if "evidence_state" in colunas:
        linhas = conn.execute(
            "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC", (user_id,)
        ).fetchall()
    else:
        # Banco pre-v10: sem `evidence_state` nenhuma unidade é dominada.
        return 0, {}
    tentativas = [dict(r) for r in linhas]

    por_nivel: dict = {}
    total = 0
    for unidade in curriculum.all_units():
        derive = scoring.unit_mastery(unidade["id"], tentativas)
        if derive.get("status") != "dominada":
            continue
        nivel = str(unidade.get("nivel") or "")
        por_nivel[nivel] = por_nivel.get(nivel, 0) + 1
        total += 1
    return total, por_nivel


def get_progress(user_id: int, now=None) -> dict:
    """Campos do plano: nivel, unidades_concluidas, streak_dias,
    total_correcoes, vocab_dominio (+ extras total_* p/ UI/testes;
    R3 aditivo: sessoes_total, frases_revisadas, ultima_atividade=ISO
    mais recente ou None).

    SEMANTICA HONESTA (todo 17) — o que cada número significa:

    - `frases_revisadas`: a CHAVE sobrevive (é o contrato de tela do
      `pickProgress`), mas o NÚMERO passou a ser os ITENS `verificada`
      AVALIADOS (`_progress_itens_verificados`) — nunca mais
      `COUNT(attempts)`, que contava o autodeclarado `desconhecida`.
      O rótulo visível é "Itens verificados".
    - `unidades_concluidas`: as unidades DOMINADAS pelo derive
      (`app.scoring.unit_mastery`), agrupadas por nível
      (`unidades_por_nivel`). O derive é do `app/scoring.py` — quem o
      roda é a ROTA (`app/learning.py`), que tem o `scoring` importado
      (aqui não há como: `scoring` importa `db`).
    - `vocab_dominio`: `repetitions >= 3` SÓ NO CANAL VERIFICADO — o
      auto-relato (`review_source='auto'`) não empurra o contador
      (regra 4); o autoteste (`'revisado'`) e as legadas (NULL) contam.
    - `streak_dias`: dias consecutivos de ESTUDO — um dia conta quando
      houve mensagem do aluno OU QUALQUER sessão de aprendizado
      gravada em `learning_sessions` (a sessão de plano do dia e também
      as sessões de conversa; o filtro é o `user_id`, e a sessão não
      precisa ser a de plano). A semântica é "dias com atividade".
    - `dias_estudo`: quantos dias distintos tiveram atividade (mesmo
      critério do `streak_dias`, contando o total e não a sequência).
    """
    now_dt = _now_arg(now)
    now_iso = now_dt.isoformat()
    with get_connection() as conn:

        def _count(sql, params):
            return int(conn.execute(sql, params).fetchone()["n"])

        sessoes_total = _count(
            "SELECT COUNT(*) AS n FROM learning_sessions WHERE user_id = ?",
            (user_id,),
        )
        frases_revisadas = _progress_itens_verificados(conn, user_id)
        unidades_dominadas, unidades_por_nivel = _progress_unidades_dominadas(
            conn, user_id
        )
        return {
            "nivel": _progress_nivel(conn, user_id),
            # As unidades DOMINADAS pelo derive, agrupadas por nível.
            "unidades_concluidas": unidades_dominadas,
            "unidades_por_nivel": unidades_por_nivel,
            "streak_dias": _progress_streak(conn, user_id, now_dt),
            "total_correcoes": _count(
                "SELECT COUNT(*) AS n FROM messages"
                " WHERE user_id = ? AND correction_json IS NOT NULL",
                (user_id,),
            ),
            "vocab_dominio": _progress_vocab_dominio(conn, user_id),
            "total_sessions": _count(
                "SELECT COUNT(*) AS n FROM learning_sessions WHERE user_id = ?",
                (user_id,),
            ),
            "total_messages": _count(
                "SELECT COUNT(*) AS n FROM messages WHERE user_id = ?", (user_id,)
            ),
            "vocab_due": _count(
                "SELECT COUNT(*) AS n FROM vocab WHERE user_id = ? AND due_at <= ?",
                (user_id, now_iso),
            ),
            "vocab_total": _count(
                "SELECT COUNT(*) AS n FROM vocab WHERE user_id = ?", (user_id,)
            ),
            # R3 (aditivo): so valores derivaveis das tabelas acima.
            "sessoes_total": sessoes_total,
            "frases_revisadas": frases_revisadas,
            "ultima_atividade": _progress_ultima_atividade(conn, user_id),
            # Todo 17: dias com atividade de ESTUDO (mensagem OU sessão
            # de plano iniciada) — a sequência (`streak_dias`) e o total.
            "dias_estudo": _progress_dias_de_estudo(conn, user_id),
        }


# ---------------------------------------------------------------------------
# Todo 7: log de uso da API de STT (sem conteudo — nunca transcript/audio).
# ---------------------------------------------------------------------------

_API_USAGE_COLS = "id, date, duration_sec, provider, outcome, status"


def record_api_usage(duration_sec=None, provider="api", outcome="ok", status=None):
    """Grava 1 linha em api_usage (v5). outcome: 'ok' | 'fallback'.

    `date` = instante UTC ISO da chamada. `status` = HTTP da API (None
    se a falha foi de rede/parse antes de um status). Nenhum texto de
    audio/transcript entra aqui por construcao da assinatura.
    """
    if outcome not in ("ok", "fallback"):
        raise ValueError("outcome deve ser 'ok' ou 'fallback'")
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO api_usage (date, duration_sec, provider, outcome, status)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                utcnow_iso(),
                float(duration_sec) if duration_sec is not None else None,
                str(provider),
                outcome,
                int(status) if status is not None else None,
            ),
        )
        return conn.execute(
            f"SELECT {_API_USAGE_COLS} FROM api_usage WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()


def recent_api_usage(since_iso):
    """Linhas de api_usage a partir de `since_iso` (prefixo ISO de data).

    Devolve colunas na ordem de _API_USAGE_COLS como dicionarios. Usada
    pelo painel /admin; nunca grava conteudo de audio/transcript.
    """
    with get_connection() as conn:
        linhas = conn.execute(
            "SELECT date, duration_sec, provider, outcome, status"
            " FROM api_usage WHERE date >= ? ORDER BY date",
            (str(since_iso),),
        ).fetchall()
    return [dict(linha) for linha in linhas]
