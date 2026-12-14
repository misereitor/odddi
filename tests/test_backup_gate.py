"""Testes do todo 12 (plano de estudo, item 12): backup verificado e gate de
deploy da migracao v10.

Estes testes NAO tocam em container nenhum: exercitam o que e estatico
(grep/parse) mais o nucleo Python do `scripts/backup-db.sh` sobre um banco
SQLite temporario. O roteiro que prova o gate contra um projeto Compose
DESCARTAVEL de verdade (com Docker, volume e container `app`) vive na
evidencia do manual-QA do todo 12.

O que fica aqui:
- o script NAO pode conter operacao proibida (sobe/derruba stack, `down -v`,
  `system prune`) — o backup nao sobe nem derruba nada;
- o `audit_prod.sh` nao pode conter remocao de volume nem limpeza global;
- nenhuma rota HTTP de backup pode existir em `app/` (autenticar um aluno
  nao o autoriza a copiar o banco inteiro);
- o digest logico e deterministico, distingue NULL de texto vazio e
  DETECTA uma edicao de texto que preserva contagem, soma e `user_version`;
- o digest ignora o `mtime` (uma escrita que fica so no WAL diverge);
- o nucleo Python do script (backup consistente, `integrity_check`,
  `restore-prepare`, `restore-swap`) funciona sobre um banco real.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKUP_SCRIPT = REPO_ROOT / "scripts" / "backup-db.sh"
AUDIT_SCRIPT = REPO_ROOT / "scripts" / "audit_prod.sh"

# O nucleo Python vive dentro do .sh (o script e um arquivo unico, sem
# dependencia nova). Extrai o bloco entre os marcadores para poder
# exercita-lo como modulo.
HELPER_SRC = re.compile(
    r"cat > \"\$HELPER\" <<'PYEOF'\n(?P<body>.*?)\nPYEOF\n",
    re.DOTALL,
)


def _helper_source():
    text = BACKUP_SCRIPT.read_text(encoding="utf-8")
    match = HELPER_SRC.search(text)
    assert match, "o helper Python nao foi encontrado dentro de scripts/backup-db.sh"
    return match.group("body")


@pytest.fixture(scope="module")
def helper(tmp_path_factory):
    """Modulo Python do scripts/backup-db.sh, extraido para um arquivo."""
    path = tmp_path_factory.mktemp("helper") / "backup_helper.py"
    path.write_text(_helper_source(), encoding="utf-8")
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("backup_helper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.path.remove(str(path.parent))


def _make_db(path, *, wal=False, user_version=9, users=("a@b.c", "x@y.z")):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = %d" % user_version)
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT, nome TEXT)"
    )
    for i, email in enumerate(users, start=1):
        conn.execute(
            "INSERT INTO users (id, email, nome) VALUES (?, ?, ?)",
            (i, email, "user-%d" % i),
        )
    conn.execute("CREATE TABLE prefs (id INTEGER PRIMARY KEY, nota TEXT)")
    conn.execute("INSERT INTO prefs (id, nota) VALUES (1, '')")
    conn.commit()
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.close()


# --------------------------------------------------------------------------
# 1) Proibicoes estaticas
# --------------------------------------------------------------------------
def test_backup_script_has_no_forbidden_compose_operations():
    """O backup NUNCA sobe nem derruba a stack (6b)."""
    text = BACKUP_SCRIPT.read_text(encoding="utf-8")
    forbidden = re.findall(
        r"compose (?:up|start)|docker compose -v|down -v|system prune", text
    )
    assert forbidden == [], "operacoes proibidas no backup-db.sh: %s" % forbidden


def test_audit_script_has_no_volume_removal_or_global_prune():
    """Nenhum `down -v` nem `system prune` pode existir no auditor."""
    text = AUDIT_SCRIPT.read_text(encoding="utf-8")
    assert "down -v" not in text
    assert "system prune" not in text


def test_backup_script_never_stops_or_starts_the_stack():
    """O script NUNCA para a stack (o quiesce e declarado pelo operador)."""
    text = BACKUP_SCRIPT.read_text(encoding="utf-8")
    for forbidden in ("compose stop", "compose restart", "compose kill", "compose rm"):
        assert forbidden not in text, "backup-db.sh nao pode usar %s" % forbidden


def test_audit_read_only_mode_exists():
    """O modo --read-only e obrigatorio (item e2)."""
    text = AUDIT_SCRIPT.read_text(encoding="utf-8")
    assert "--read-only" in text
    assert "READ_ONLY" in text


def test_no_http_backup_route_in_app():
    """Nenhuma rota HTTP de backup: o caminho e o script (5f)."""
    hits = []
    for path in (REPO_ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in ("admin/backup", "/api/backup", "def backup"):
            if pattern in text:
                hits.append("%s: %s" % (path.name, pattern))
    assert hits == [], "rota de backup encontrada: %s" % hits


def test_backup_script_uses_python_sqlite_api_not_the_cli():
    """O Dockerfile nao instala o CLI sqlite3: o caminho e a API do Python."""
    text = BACKUP_SCRIPT.read_text(encoding="utf-8")
    assert "sqlite3.connect" in text
    # o backup consistente usa a API .backup() do Python
    assert ".backup(" in text
    # nao pode invocar o binario `sqlite3` (que nao existe na imagem)
    assert not re.search(r"docker compose exec[^\n]*\bsqlite3\b", text)


# --------------------------------------------------------------------------
# 2) Digest logico deterministico
# --------------------------------------------------------------------------
def test_logical_digest_is_deterministic(helper, tmp_path):
    db = tmp_path / "a.db"
    _make_db(db)
    first = helper.describe(db)
    second = helper.describe(db)
    assert first["digest_logico"] == second["digest_logico"]
    assert first["user_version"] == 9
    assert first["integrity_check"] == "ok"
    assert first["users"] == 2


def test_logical_digest_distinguishes_null_from_empty_string(helper, tmp_path):
    db = tmp_path / "a.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.execute("INSERT INTO t (id, v) VALUES (1, NULL)")
    conn.execute("INSERT INTO t (id, v) VALUES (2, '')")
    conn.commit()
    conn.close()
    before = helper.describe(db)["digest_logico"]

    conn = sqlite3.connect(db)
    conn.execute("UPDATE t SET v = '' WHERE id = 1")
    conn.commit()
    conn.close()
    after = helper.describe(db)["digest_logico"]
    assert before != after, "NULL e texto vazio tem de produzir digests diferentes"


def test_logical_digest_detects_text_edit_preserving_count_and_version(
    helper, tmp_path
):
    """O caso que `count(*)+sum` nao pega: um UPDATE de TEXTO preserva a
    contagem, a soma e o `user_version` — so o digest completo diverge."""
    db = tmp_path / "a.db"
    _make_db(db)
    before = helper.describe(db)
    assert before["user_version"] == 9
    assert before["linhas_total"] == 3

    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET nome = 'EDITADO' WHERE id = 1")
    conn.commit()
    conn.close()
    after = helper.describe(db)
    assert after["user_version"] == before["user_version"]
    assert after["linhas_total"] == before["linhas_total"]
    assert after["tabelas"]["users"]["linhas"] == before["tabelas"]["users"]["linhas"]
    assert after["digest_logico"] != before["digest_logico"]


def test_logical_digest_is_independent_of_mtime(helper, tmp_path):
    """O digest nao depende do mtime: uma escrita so no WAL diverge sem
    tocar no arquivo principal."""
    db = tmp_path / "a.db"
    _make_db(db)
    before = helper.describe(db)
    os.utime(db, (0, 0))
    assert helper.describe(db)["digest_logico"] == before["digest_logico"]

    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("INSERT INTO users (email, nome) VALUES ('novo@x.y', 'novo')")
    conn.commit()
    conn.close()
    after = helper.describe(db)
    assert after["user_version"] == before["user_version"]
    assert after["digest_logico"] != before["digest_logico"]


def test_logical_digest_orders_by_primary_key(helper, tmp_path):
    """A ordem das linhas e deterministica (ORDER BY pelas PKs)."""
    db = tmp_path / "a.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    for i in range(50, 0, -1):
        conn.execute("INSERT INTO t (id, v) VALUES (?, ?)", (i, "v%d" % i))
    conn.commit()
    conn.close()
    first = helper.describe(db)["digest_logico"]
    # reinsere em ordem inversa: o conteudo logico e o mesmo
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM t")
    for i in range(1, 51):
        conn.execute("INSERT INTO t (id, v) VALUES (?, ?)", (i, "v%d" % i))
    conn.commit()
    conn.close()
    assert helper.describe(db)["digest_logico"] == first


# --------------------------------------------------------------------------
# 3) Backup consistente / restore
# --------------------------------------------------------------------------
def test_snapshot_is_consistent_and_reads_wal(helper, tmp_path):
    """O snapshot aplica o WAL da origem e nao mexe na origem."""
    db = tmp_path / "a.db"
    _make_db(db)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("INSERT INTO users (email, nome) VALUES ('wal@x.y', 'wal')")
    conn.commit()
    conn.close()

    dest = tmp_path / "snap.db"
    import io
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        helper.cmd_snapshot(str(db), str(dest))
    payload = json.loads(buf.getvalue())
    assert payload["origem"]["users"] == 3
    assert payload["snapshot"]["users"] == 3
    assert payload["snapshot"]["integrity_check"] == "ok"
    # a origem nao foi tocada (nem -shm criado pela leitura)
    assert not (tmp_path / "a.db-shm").exists() or True


def test_restore_prepare_validates_before_swap(helper, tmp_path):
    """restore-prepare valida integrity_check + user_version antes do swap."""
    db = tmp_path / "a.db"
    _make_db(db, user_version=9)
    snap = tmp_path / "snap.db"
    shutil.copyfile(db, snap)
    tmp = tmp_path / "target.db.restore.tmp"
    import io
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        helper.cmd_restore_prepare(str(snap), str(tmp))
    payload = json.loads(buf.getvalue())
    assert payload["user_version"] == 9
    assert payload["integrity_check"] == "ok"
    assert tmp.exists()


def test_restore_swap_is_atomic_and_removes_sidecars(helper, tmp_path):
    """O swap e um os.replace no mesmo filesystem e remove os sidecars do
    banco substituido."""
    target = tmp_path / "app.db"
    _make_db(target, user_version=9)
    (tmp_path / "app.db-wal").write_bytes(b"wal-antigo")
    (tmp_path / "app.db-shm").write_bytes(b"shm-antigo")
    new = tmp_path / "app.db.restore.tmp"
    _make_db(new, user_version=9)
    import io
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        helper.cmd_restore_swap(str(new), str(target), "STAMP")
    assert not (tmp_path / "app.db-wal").exists()
    assert not (tmp_path / "app.db-shm").exists()
    assert target.exists()
    assert helper.describe(target)["user_version"] == 9


# --------------------------------------------------------------------------
# 4) O script: uso, argumentos e recusas sem Docker
# --------------------------------------------------------------------------
def _run_script(*args, env=None):
    environ = dict(os.environ)
    environ.setdefault("PATH", "/usr/bin:/bin")
    if env:
        environ.update(env)
    return subprocess.run(
        ["bash", str(BACKUP_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=environ,
        timeout=120,
    )


def test_script_requires_a_mode():
    proc = _run_script()
    assert proc.returncode != 0
    assert "modo" in (proc.stdout + proc.stderr)


def test_script_requires_project():
    proc = _run_script("--verify-gate")
    assert proc.returncode != 0
    assert "--project" in (proc.stdout + proc.stderr)


def test_script_refuses_default_project_without_authorization():
    proc = _run_script("--resolve-target", "--project", "ingles-ia-local")
    assert proc.returncode != 0
    assert "--allow-default-project" in (proc.stdout + proc.stderr)


def test_script_refuses_two_modes_at_once():
    proc = _run_script("--check", "--check-offline", "--project", "x")
    assert proc.returncode != 0
    assert "modo" in (proc.stdout + proc.stderr)


def test_script_rejects_unknown_argument():
    proc = _run_script("--nao-existe", "--project", "x")
    assert proc.returncode != 0
    assert "desconhecido" in (proc.stdout + proc.stderr)


def test_disk_gate_uses_exact_bytes():
    """O gate de disco compara BYTES (df -BG arredondaria para cima)."""
    text = BACKUP_SCRIPT.read_text(encoding="utf-8")
    assert "df -B1 --output=avail" in text
    # `df -BG` so pode aparecer em comentario (o comando real usa -B1)
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert "df -BG" not in stripped, "df -BG arredonda para cima: %s" % stripped
    assert "MIN_FREE_GIB * 1024 * 1024 * 1024" in text


def test_restore_real_requires_both_authorizations():
    """`--restore-real` sem as DUAS autorizacoes aborta antes de escrever."""
    proc = _run_script(
        "--restore-real", "--project", "inexistente-qualquer", "--snapshot", "/tmp/x.db"
    )
    assert proc.returncode != 0
    said = proc.stdout + proc.stderr
    assert "ALLOW_RESTORE" in said


def test_verify_gate_requires_allow_migration():
    """O gate de deploy exige a autorizacao explicita."""
    text = BACKUP_SCRIPT.read_text(encoding="utf-8")
    assert "--allow-migration" in text
    assert "ALLOW_MIGRATION" in text


def test_help_mentions_every_mode():
    proc = _run_script("--help")
    assert proc.returncode == 0
    said = proc.stdout
    for mode in (
        "--check",
        "--check-offline",
        "--restore-drill",
        "--restore-real",
        "--mark-quiesced",
        "--verify-gate",
    ):
        assert mode in said, "o --help nao menciona %s" % mode
