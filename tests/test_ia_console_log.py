"""O console mostra provedor, modelo, voz e tempo de cada chamada de IA."""

from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
APP_JS = RAIZ / "app" / "static" / "app.js"
TTS = RAIZ / "app" / "tts.py"


def test_app_js_loga_as_chamadas_de_ia_no_console():
    js = APP_JS.read_text(encoding="utf-8")
    assert 'var IA_CAMINHOS = ["/api/chat", "/api/tts", "/api/stt"];' in js
    assert "function registrarIA(evento, dados)" in js
    assert 'console.info("%c[IA "' in js
    # apiFetch instrumenta só os caminhos de IA (não polui o resto).
    inicio = js.index("async function apiFetch(")
    corpo = js[inicio : js.index("\n}\n", inicio)]
    assert "ehCaminhoIA(caminho)" in corpo
    assert "registrarIA(" in corpo
    # Pedido e resposta de TTS/STT têm logs dedicados com tempo.
    assert '"TTS → pedido"' in js or 'TTS → pedido' in js
    assert 'X-TTS-Provider' in js
    assert 'X-Speech-Duration-Sec' in js


def test_backend_tts_loga_tags_aplicadas_e_expoe_provedor():
    py = TTS.read_text(encoding="utf-8")
    assert "tags_no_texto" in py
    assert '"X-TTS-Provider": provider_name' in py
    assert '"X-TTS-Model": _api_model_name(provider_name)' in py


def test_velocidade_manual_e_restaurada_quando_salva():
    js = APP_JS.read_text(encoding="utf-8")
    inicio = js.index("function initControlesConversaV3()")
    corpo = js[inicio : js.index("\n}\n", inicio)]
    assert "speechRateAtual = lerVelocidadeSalva();" in corpo
    assert "speechRateDefinida = temVelocidadeSalva();" in corpo

