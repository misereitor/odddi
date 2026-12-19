"""Fallback automático entre modelos gratuitos do xKiro (anti-503)."""

import json

import pytest

from app import llm


@pytest.fixture(autouse=True)
def _limpar(monkeypatch):
    for key in (
        "LLM_PROVIDER",
        "LLM_BASE_URL",
        "TUTOR_MODEL",
        "LLM_MODEL",
        "LLM_API_KEY",
        "XKIRO_API_KEY",
        "LLM_FALLBACK_MODELS",
        "LLM_MODEL_COOLDOWN_SECONDS",
        "LLM_REASONING_EFFORT",
    ):
        monkeypatch.delenv(key, raising=False)
    llm.reset_model_failures()
    yield
    llm.reset_model_failures()


def _ok_body(text: str = '{"reply_en":"Hi"}') -> dict:
    return {"choices": [{"message": {"content": text}}]}


def test_fallback_usa_proximo_modelo_quando_primario_da_503(monkeypatch):
    tentados = []

    def fake_post(url, payload, headers, timeout):
        tentados.append(payload["model"])
        if payload["model"] == "z-ai/glm-5.3-flash-free":
            raise llm.LLMConnectionError("HTTP 503 do provedor LLM", status_code=503)
        return _ok_body()

    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-teste")
    monkeypatch.setattr(llm, "_post_json", fake_post)

    saida = llm.call_llm_chat([{"role": "user", "content": "Oi"}])
    assert saida == '{"reply_en":"Hi"}'
    assert tentados[0] == "z-ai/glm-5.3-flash-free"
    assert tentados[1] == llm.DEFAULT_XKIRO_FALLBACK_MODELS[0]


def test_modelo_com_falha_recente_fica_em_cooldown_e_vai_direto_ao_bom(monkeypatch):
    tentados = []

    def fake_post(url, payload, headers, timeout):
        tentados.append(payload["model"])
        if payload["model"] == "z-ai/glm-5.3-flash-free":
            raise llm.LLMConnectionError("HTTP 503 do provedor LLM", status_code=404)
        return _ok_body()

    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-teste")
    monkeypatch.setenv("LLM_MODEL_COOLDOWN_SECONDS", "60")
    monkeypatch.setattr(llm, "_post_json", fake_post)

    llm.call_llm_chat([{"role": "user", "content": "Oi"}])
    assert len(tentados) == 2
    tentados.clear()

    # Segunda mensagem nao paga de novo o 503 do primario.
    llm.call_llm_chat([{"role": "user", "content": "Oi de novo"}])
    assert tentados == [llm.DEFAULT_XKIRO_FALLBACK_MODELS[0]]


def test_resposta_vazia_cai_para_o_proximo_modelo(monkeypatch):
    tentados = []

    def fake_post(url, payload, headers, timeout):
        tentados.append(payload["model"])
        if payload["model"] == "z-ai/glm-5.3-flash-free":
            return _ok_body("   ")
        return _ok_body()

    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-teste")
    monkeypatch.setattr(llm, "_post_json", fake_post)

    assert llm.call_llm_chat([{"role": "user", "content": "Oi"}])
    assert tentados == ["z-ai/glm-5.3-flash-free", llm.DEFAULT_XKIRO_FALLBACK_MODELS[0]]


def test_llm_fallback_models_permite_configurar_lista_ordenada(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("TUTOR_MODEL", "modelo/primario:free")
    monkeypatch.setenv(
        "LLM_FALLBACK_MODELS",
        "qwen/qwen3.5-omni-flash:free, qwen/qwen3-omni-flash:free\nmodelo/primario:free",
    )
    assert llm.resolve_model_candidates() == [
        "modelo/primario:free",
        "qwen/qwen3.5-omni-flash:free",
        "qwen/qwen3-omni-flash:free",
    ]


def test_llm_fallback_models_vazio_desliga_cadeia(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("TUTOR_MODEL", "modelo/unico:free")
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "")
    assert llm.resolve_model_candidates() == ["modelo/unico:free"]


def test_erro_de_autenticacao_nao_sai_trocando_de_modelo(monkeypatch):
    tentados = []

    def fake_post(url, payload, headers, timeout):
        tentados.append(payload["model"])
        raise llm.LLMConnectionError("HTTP 401 do provedor LLM", status_code=401)

    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-teste")
    monkeypatch.setattr(llm, "_post_json", fake_post)

    with pytest.raises(llm.LLMConnectionError) as exc:
        llm.call_llm_chat([{"role": "user", "content": "Oi"}])
    assert exc.value.status_code == 401
    assert tentados == ["z-ai/glm-5.3-flash-free"]
    assert "sk-teste" not in str(exc.value)


def test_todos_falharem_levanta_ultimo_erro_sem_vazar_chave(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-segredo")
    monkeypatch.setenv("TUTOR_MODEL", "modelo/a:free")
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "modelo/b:free")
    monkeypatch.setattr(
        llm,
        "_post_json",
        lambda *a, **k: (_ for _ in ()).throw(
            llm.LLMConnectionError("HTTP 503 do provedor LLM", status_code=503)
        ),
    )

    with pytest.raises(llm.LLMConnectionError) as exc:
        llm.call_llm_chat([{"role": "user", "content": "Oi"}])
    assert "sk-segredo" not in str(exc.value)
