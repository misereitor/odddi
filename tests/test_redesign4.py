"""Testes R4: PWA instalavel, pagina de privacidade, guia Android.

- /manifest.webmanifest: conteudo/identity/cores da paleta + icones
  PNG reais (assinatura + dimensoes) referenciados.
- /sw.js: guardas anti-/api/ no codigo, cache versionado, limpeza de
  versoes antigas, fallback offline; precache nunca inclui /api/.
- Paginas: meta theme-color + link manifest + apple-touch-icon.
- /privacidade: guarda de sessao (anon -> /login, logado -> 200) com
  as secoes obrigatorias e o texto honesto de exclusao de conta.
- node: helpers puros de contexto inseguro / SW / linha viva de provider.
- docs/android.md + runbook + .env.example: Opcoes A/B/C, BIND_ADDR,
  LLM_WARMUP. E varredura anti-branding externo em app/ e docs/.
"""

import ast
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "app" / "static"
EMAIL = "r4@exemplo.local"
SENHA = "senha-forte-123"


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def client(db_file):
    with TestClient(app) as c:
        yield c


def registrar(client):
    resp = client.post("/api/auth/register", json={
        "nome": "Aluna R4", "email": EMAIL, "senha": SENHA})
    assert resp.status_code == 201, resp.text
    return resp


# ---------------- manifesto PWA ----------------

def test_manifest_rota_e_conteudo(client):
    resp = client.get("/manifest.webmanifest")
    assert resp.status_code == 200
    assert "application/manifest+json" in resp.headers["content-type"]
    m = resp.json()
    assert m["name"] == "Inglês com a Mia"
    assert m["short_name"] == "Inglês com a Mia"
    assert m["display"] == "standalone"
    assert m["start_url"] == "/" and m["scope"] == "/"
    assert m["theme_color"] == "#1f3a5f"      # cabecalho (style.css)
    assert m["background_color"] == "#f4f6f8"  # fundo do body (style.css)
    icones = {i["sizes"]: i for i in m["icons"]}
    assert "192x192" in icones and "512x512" in icones
    assert any(i.get("purpose") == "maskable" for i in m["icons"])


def test_icones_png_reais_e_servidos(client):
    for nome, tam in [("icon-192.png", 192), ("icon-512.png", 512),
                      ("icon-maskable-512.png", 512), ("apple-touch-icon.png", 180)]:
        arquivo = STATIC_DIR / "icons" / nome
        assert arquivo.exists(), nome
        dados = arquivo.read_bytes()
        assert dados[:8] == b"\x89PNG\r\n\x1a\n", nome
        larg, alt = struct.unpack(">II", dados[16:24])
        assert (larg, alt) == (tam, tam), nome
        resp = client.get(f"/static/icons/{nome}")
        assert resp.status_code == 200
        assert "image/png" in resp.headers["content-type"]


def test_script_icones_stdlib_e_reproduzivel():
    script = REPO_ROOT / "scripts" / "gen_pwa_icons.py"
    assert script.exists()
    arvore = ast.parse(script.read_text(encoding="utf-8"))
    imports = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            imports.update(a.name.split(".")[0] for a in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module:
            imports.add(no.module.split(".")[0])
    assert imports <= {"struct", "zlib", "pathlib"}, imports
    antes = {p.name: p.read_bytes() for p in (STATIC_DIR / "icons").glob("*.png")}
    subprocess.run([sys.executable, str(script)], check=True,
                   capture_output=True, text=True)
    depois = {p.name: p.read_bytes() for p in (STATIC_DIR / "icons").glob("*.png")}
    assert antes == depois


# ---------------- service worker ----------------

def test_sw_rota_escopo_e_guardas(client):
    resp = client.get("/sw.js")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]
    assert resp.headers.get("service-worker-allowed") == "/"
    sw = resp.text
    # (todo 18 (g)) o bump do CACHE_NAME e' defensavel; o assert nao
    # fixa a tag literal — exige a NOVA tag (a de hoje) ou a serie
    # versionada. As demais guardas do SW continuam travadas abaixo.
    assert re.search(r'CACHE_NAME = "mia-shell-v\d+"', sw), sw[:400]
    assert int(re.search(r'CACHE_NAME = "mia-shell-v(\d+)"', sw).group(1)) >= 2
    assert 'caches.match("/offline.html")' in sw          # fallback offline
    assert "caches.delete" in sw                           # limpa versoes antigas
    assert 'url.pathname.indexOf("/api/") === 0' in sw     # nunca intercepta API
    assert 'request.method !== "GET"' in sw
    # precache: so assets estaticos da casca, nunca /api/
    precache = sw.split("PRECACHE = [")[1].split("]")[0]
    assert "/api/" not in precache
    assert "/static/style.css" in precache and "/offline.html" in precache


def test_offline_publica(client):
    resp = client.get("/offline.html")
    assert resp.status_code == 200
    assert "sem conexão" in resp.text.lower()


def test_paginas_tem_meta_pwa(client):
    paginas = ["login.html", "index.html", "conversa.html", "plano.html",
               "progresso.html", "onboarding.html", "privacidade.html"]
    for nome in paginas:
        html = (STATIC_DIR / nome).read_text(encoding="utf-8")
        assert 'rel="manifest" href="/manifest.webmanifest"' in html, nome
        assert 'name="theme-color" content="#1f3a5f"' in html, nome
        assert 'rel="apple-touch-icon"' in html, nome


# ---------------- pagina de privacidade ----------------

def test_privacidade_guarda_e_secoes(client):
    anon = client.get("/privacidade", follow_redirects=False)
    assert anon.status_code == 302
    assert anon.headers["location"] == "/login"
    registrar(client)
    resp = client.get("/privacidade")
    assert resp.status_code == 200
    for trecho in [
        'id="privacidade-provedor-atual"',   # linha viva (config real)
        "mensagens que você troca com a Mia",
        "transcrições do que você falou",
        "apagada logo após a transcrição",
        "cookie: o da sua sessão",
        "fale com o operador deste servidor",  # sem endpoint de exclusao: honesto
        'id="android-access"',
        "tailscale serve",
        "bloqueia o microfone",
    ]:
        assert trecho in resp.text, trecho


def test_link_privacidade_na_navegacao(client):
    registrar(client)
    for caminho in ["/", "/conversa", "/plano", "/progresso"]:
        resp = client.get(caminho)
        assert resp.status_code == 200, caminho
        assert 'href="/privacidade"' in resp.text, caminho


def test_banner_contexto_inseguro_na_conversa():
    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    assert 'id="aviso-contexto-inseguro"' in html
    assert "O microfone do navegador exige conexão segura" in html
    assert 'href="/privacidade#android-access"' in html


# ---------------- node: helpers puros R4 ----------------

def test_node_helpers_pwa_e_privacidade():
    if shutil.which("node") is None:
        pytest.skip("node nao disponivel neste ambiente (precedente R1-R3)")
    codigo = (
        "const m = require('./app/static/app.js');"
        "const assert = require('assert');"
        # contexto inseguro: so quando isSecureContext === false explicito
        "assert.strictEqual(m.deveMostrarAvisoContextoInseguro({isSecureContext:false}), true);"
        "assert.strictEqual(m.deveMostrarAvisoContextoInseguro({isSecureContext:true}), false);"
        "assert.strictEqual(m.deveMostrarAvisoContextoInseguro(null), false);"
        # linha viva: local vs api vs fallback honesto
        "assert.ok(m.textoProviderPrivacidade({effective_provider:'local'}, {tts_enabled:true}).includes('transcrição das suas falas é local'));"
        "assert.ok(m.textoProviderPrivacidade({effective_provider:'api'}, {}).includes('serviço externo de API'));"
        "assert.ok(m.textoProviderPrivacidade(null, {stt_provider:'local'}).includes('é local'));"
        "assert.ok(m.textoProviderPrivacidade(null, null).includes('Não consegui consultar'));"
        # SW: registra so em contexto seguro com suporte
        "let regs=[];"
        "const navOk={serviceWorker:{register:(u)=>{regs.push(u); return Promise.resolve();}}};"
        "assert.strictEqual(m.registrarServiceWorker(navOk,{isSecureContext:true}), true);"
        "assert.deepStrictEqual(regs,['/sw.js']);"
        "assert.strictEqual(m.registrarServiceWorker(navOk,{isSecureContext:false}), false);"
        "assert.strictEqual(m.registrarServiceWorker({}, {isSecureContext:true}), false);"
        "assert.strictEqual(m.registrarServiceWorker(null, null), false);"
        "console.log('ok')"
    )
    resp = subprocess.run(["node", "-e", codigo], cwd=str(REPO_ROOT),
                          capture_output=True, text=True)
    assert resp.returncode == 0, resp.stderr
    assert "ok" in resp.stdout


def test_app_js_registra_sw_e_privacidade():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "registrarServiceWorker(" in js
    assert '"/sw.js"' in js
    assert 'apiFetch("/api/stt/config")' in js
    assert 'apiFetch("/health")' in js
    assert "initPrivacidade" in js and "aviso-contexto-inseguro" in js


# ---------------- docs / env / compose ----------------

def test_doc_android_e_runbook():
    doc = (REPO_ROOT / "docs" / "android.md").read_text(encoding="utf-8")
    for trecho in ["adb reverse tcp:3100 tcp:3100", "tailscale serve",
                   "BIND_ADDR=0.0.0.0", "127.0.0.1:3100",
                   "microfone BLOQUEADO", "Instalar o PWA", "mesma rede"]:
        assert trecho in doc, trecho
    runbook = (REPO_ROOT / "docs" / "runbook.md").read_text(encoding="utf-8")
    assert "docs/android.md" in runbook
    assert "127.0.0.1" in runbook  # semantica do BIND_ADDR inalterada


def test_env_example_bind_e_warmup():
    env = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "BIND_ADDR=0.0.0.0" in env  # aviso de exposicao na LAN
    assert "LLM_WARMUP=1" in env
    compose = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "LLM_WARMUP" in compose
    assert "${BIND_ADDR:-127.0.0.1}" in compose  # bind padrao NAO mudou


def test_sem_marca_externa_em_produto_e_docs():
    proibido = "od" + "di"  # o padrao vive aqui (tests/), nao nos produtos
    for base in [STATIC_DIR, REPO_ROOT / "docs"]:
        for arquivo in sorted(base.rglob("*")):
            if arquivo.is_file() and arquivo.suffix in {
                    ".html", ".js", ".css", ".md", ".py", ".json", ".webmanifest"}:
                texto = arquivo.read_text(encoding="utf-8", errors="ignore").lower()
                assert proibido not in texto, arquivo
