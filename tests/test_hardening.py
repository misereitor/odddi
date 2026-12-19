"""Testes do Todo 11 (plano l.199-207): hardening E2E / seguranca.

Reusa as superficies dos todos anteriores num nivel de varredura final:
- upload de audio tipo/tamanho (Todo 6: .txt -> 400, >25MB -> 413,
  vazio/corrompido -> 400, sempre sem stacktrace);
- login rate-limit (Todo 3: 10 falhas/15min/IP -> 429);
- headers: cookie de sessao HttpOnly/SameSite=Lax no register E no login;
  CORS ausente por padrao (nenhum header Access-Control-* para origem
  externa, nem no preflight OPTIONS);
- segredos: grep por padroes de chave nos arquivos do repo = 0 hits
  (exceto .env.example vazio, que nem entra no escopo: nao e copiado
  para a imagem e seus valores sao vazios por construcao);
- LLM morto -> chat degrada com mensagem amigavel em PT (502 tratado,
  nunca stacktrace), nada e persistido e o app segue respondendo /health
  (llm=down) — caminho JSON e SSE.

Cada teste usa DB temporario via DB_PATH (como os demais arquivos).
"""

import io
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, stt
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
EVIL_ORIGIN = "https://evil.example.com"
STACKTRACE_TOKENS = ("Traceback", 'File "', "LLMConnectionError", "urllib.error")


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def client(db_file):
    with TestClient(app) as c:
        yield c


class _ExplodingEngine:
    """Falha se for chamado: os casos rejeitados nao chegam ao engine."""

    def __init__(self):
        self.calls = []

    def transcribe(self, wav_path, language=None):
        self.calls.append(wav_path)
        raise AssertionError("engine STT nao deveria ser chamado")


@pytest.fixture()
def exploding_engine(monkeypatch):
    fake = _ExplodingEngine()
    monkeypatch.setattr(stt, "_engine", fake)
    return fake


def _register(client, email="ana@example.com", senha="senha-forte-1", nome="Ana"):
    resp = client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": senha}
    )
    assert resp.status_code == 201, resp.text
    return resp


def _assert_no_stacktrace(resp):
    for token in STACKTRACE_TOKENS:
        assert token not in resp.text, (token, resp.text[:300])


# ------------------------------------------------------------------ cookies

def test_cookie_httponly_samesite_register_and_login(client):
    resp = _register(client)
    set_cookie = resp.headers.get("set-cookie", "")
    assert "session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Path=/" in set_cookie

    client.post("/api/auth/logout")
    login = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-forte-1"},
    )
    assert login.status_code == 200, login.text
    set_cookie = login.headers.get("set-cookie", "")
    assert "session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie


# --------------------------------------------------------------------- CORS

def test_cors_absent_by_default_external_origin(client):
    # Resposta simples com Origin externa: nenhum header CORS concedido.
    resp = client.get("/health", headers={"Origin": EVIL_ORIGIN})
    assert resp.status_code == 200
    headers = {k.lower() for k in resp.headers}
    assert not any(h.startswith("access-control-") for h in headers), headers

    # Preflight de origem externa: nao concede nada (sem middleware CORS
    # o OPTIONS nao casa rota POST -> 405, e nenhum Access-Control-* volta).
    pre = client.options(
        "/api/chat",
        headers={
            "Origin": EVIL_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert pre.status_code in (400, 405), pre.status_code
    headers = {k.lower() for k in pre.headers}
    assert "access-control-allow-origin" not in headers
    assert "access-control-allow-methods" not in headers
    assert "access-control-allow-headers" not in headers

    # Endpoint protegido com Origin externa: segue 401 e sem CORS.
    me = client.get("/api/auth/me", headers={"Origin": EVIL_ORIGIN})
    assert me.status_code == 401
    headers = {k.lower() for k in me.headers}
    assert not any(h.startswith("access-control-") for h in headers), headers


# --------------------------------------------------------------- rate-limit

def test_login_rate_limit_429_after_10_failures(client):
    _register(client)
    client.post("/api/auth/logout")
    for i in range(10):
        resp = client.post(
            "/api/auth/login",
            json={"email": "ana@example.com", "senha": "senha-errada-1"},
        )
        assert resp.status_code == 401, f"tentativa {i + 1}: {resp.status_code}"
    resp = client.post(
        "/api/auth/login",
        json={"email": "ana@example.com", "senha": "senha-errada-1"},
    )
    assert resp.status_code == 429
    _assert_no_stacktrace(resp)


# --------------------------------------------------------- upload de audio

def _post_stt(client, data, filename):
    return client.post(
        "/api/stt",
        files={"file": (filename, io.BytesIO(data), "application/octet-stream")},
    )


def test_audio_upload_type_and_size_rejected(client, exploding_engine):
    _register(client)

    # Tipo nao suportado pela extensao -> 400 antes de ler/converter.
    resp = _post_stt(client, b"conteudo qualquer", "clip.txt")
    assert resp.status_code == 400, resp.text
    _assert_no_stacktrace(resp)

    # Acima de 25MB -> 413.
    big = b"\x00" * (stt.MAX_AUDIO_BYTES + 1)
    resp = _post_stt(client, big, "clip.webm")
    assert resp.status_code == 413, resp.text
    _assert_no_stacktrace(resp)

    # Vazio -> 400.
    resp = _post_stt(client, b"", "clip.webm")
    assert resp.status_code == 400, resp.text
    _assert_no_stacktrace(resp)

    # Nome sem extensao de audio -> 400.
    resp = _post_stt(client, b"conteudo", "clip")
    assert resp.status_code == 400, resp.text
    _assert_no_stacktrace(resp)

    assert exploding_engine.calls == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sem ffmpeg")
def test_audio_upload_corrupted_400_no_stacktrace(client, exploding_engine):
    _register(client)
    resp = _post_stt(client, b"this is not audio at all", "clip.mp3")
    assert resp.status_code == 400, resp.text
    _assert_no_stacktrace(resp)
    assert exploding_engine.calls == []


# ------------------------------------------------------- degradacao sem LLM

def test_llm_dead_chat_friendly_pt_health_ok(client, monkeypatch):
    _register(client)
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1")

    # JSON: 502 amigavel em PT, nada de stacktrace, nada persistido.
    resp = client.post("/api/chat", json={"message_en": "Hello"})
    assert resp.status_code == 502, resp.text
    detail = resp.json()["detail"]
    assert "tutora" in detail.lower()
    assert "indisponivel" in detail.lower()
    assert "tente de novo" in detail.lower()
    _assert_no_stacktrace(resp)
    assert client.get("/api/sessions").json() == []

    # SSE: a falha acontece antes do streaming -> mesmo 502 tratado,
    # nenhum evento token/done emitido.
    resp = client.post(
        "/api/chat",
        json={"message_en": "Hello again"},
        headers={"Accept": "text/event-stream"},
    )
    assert resp.status_code == 502, resp.text
    assert "event:" not in resp.text
    assert "tutora" in resp.json()["detail"].lower()
    _assert_no_stacktrace(resp)
    assert client.get("/api/sessions").json() == []

    # O app segue vivo: /health 200 continua respondendo, llm=down.
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["llm"] == "down"


# ------------------------------------------------------------------ segredos

# Padroes de chave/tokens conhecidos + atribuicao com valor entre aspas.
# Este arquivo (que contem os proprios padroes como literais) e excluido
# da varredura — ver _scan_skip_file. .env (gitignored, nao e arquivo de
# repo) e .env.example (vazio por construcao) tambem ficam fora.
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"rk-[A-Za-z0-9]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"glpat-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|client[_-]?secret|access[_-]?token|auth[_-]?token)"
        r"\s*[:=]\s*['\"][A-Za-z0-9_\-]{8,}['\"]"
    ),
]
_SCAN_EXTENSIONS = {".py", ".md", ".sh", ".yaml", ".yml", ".json", ".txt", ".example"}
_SCAN_SKIP_DIRS = {".git", ".omo", ".pytest_cache", "__pycache__", "bin", "node_modules", ".venv", ".venv-qwen-asr"}


def _scan_skip_file(path: Path) -> bool:
    rel = path.relative_to(REPO_ROOT)
    if rel.parts[0] in _SCAN_SKIP_DIRS:
        return True
    if str(rel) in {".env", ".env.example", "tests/test_hardening.py"}:
        return True
    return path.suffix not in _SCAN_EXTENSIONS and path.name != "Dockerfile"


def test_secrets_grep_zero_hits_in_repo():
    hits = []
    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file() or _scan_skip_file(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), start=1):
            for pat in _SECRET_PATTERNS:
                if pat.search(line):
                    hits.append(f"{path.relative_to(REPO_ROOT)}:{i}: {line.strip()[:160]}")
                    break
    assert hits == [], "padroes de segredo encontrados:\n" + "\n".join(hits)
