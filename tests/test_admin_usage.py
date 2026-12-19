"""Testes do painel de uso (/admin): mestre, agregacao e pagina."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.main import app


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.delenv("MASTER_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def client(db_file):
    with TestClient(app) as c:
        yield c


def _registrar(client, email, nome):
    resp = client.post(
        "/api/auth/register",
        json={"nome": nome, "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _semear_uso():
    db.record_api_usage(duration_sec=2.0, provider="llm:xkiro:qwen/modelo-a", outcome="ok", status=200)
    db.record_api_usage(duration_sec=1.0, provider="llm:xkiro:qwen/modelo-b", outcome="fallback", status=503)
    db.record_api_usage(duration_sec=0.5, provider="tts:elevenlabs", outcome="ok", status=200)
    db.record_api_usage(duration_sec=0.2, provider="api", outcome="fallback", status=None)


def test_mestre_por_env_ve_o_painel_e_outro_usuario_recebe_403(client, monkeypatch):
    monkeypatch.setenv("MASTER_EMAIL", "ana@example.com")
    _registrar(client, "ana@example.com", "Ana")
    _semear_uso()

    resp = client.get("/api/admin/usage?days=30")
    assert resp.status_code == 200, resp.text
    dados = resp.json()
    assert dados["mestre"] == "ana@example.com"
    assert dados["totais"]["chamadas"] == 4
    assert dados["totais"]["falhas"] == 2
    assert dados["totais"]["segundos"] == pytest.approx(3.7)

    _registrar(client, "bia@example.com", "Bia")
    resp = client.get("/api/admin/usage")
    assert resp.status_code == 403


def test_sem_env_o_primeiro_usuario_e_o_mestre(client):
    _registrar(client, "primeiro@example.com", "Primeiro")
    assert client.get("/api/admin/usage").status_code == 200
    _registrar(client, "segundo@example.com", "Segundo")
    assert client.get("/api/admin/usage").status_code == 403


def test_agregacao_separa_tipo_provedor_modelo_e_dia(client):
    _registrar(client, "ana@example.com", "Ana")
    _semear_uso()
    dados = client.get("/api/admin/usage?days=7").json()

    por_tipo = {item["kind"]: item for item in dados["por_tipo"]}
    assert por_tipo["llm"]["chamadas"] == 2
    assert por_tipo["llm"]["falhas"] == 1
    assert por_tipo["tts"]["chamadas"] == 1
    # provider legado "api" sem prefixo e tratado como stt
    assert por_tipo["stt"]["chamadas"] == 1

    modelos = {(item["provider"], item["model"]): item for item in dados["por_modelo"]}
    assert modelos[("xkiro", "qwen/modelo-a")]["chamadas"] == 1
    assert modelos[("xkiro", "qwen/modelo-b")]["falhas"] == 1

    assert len(dados["por_dia"]) == 1


def test_pagina_admin_exige_login_e_serve_html(client, monkeypatch):
    monkeypatch.setenv("MASTER_EMAIL", "ana@example.com")
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("/login")

    _registrar(client, "ana@example.com", "Ana")
    resp = client.get("/admin")
    assert resp.status_code == 200
    assert "Uso do sistema" in resp.text
    assert "/static/admin.js" in resp.text
