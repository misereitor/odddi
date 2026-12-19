"""Testes do botão de repetir a última fala e do dedupe de alvoEn."""

from pathlib import Path
import subprocess

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def _corpo_funcao(js: str, nome: str) -> str:
    inicio = js.index(f"function {nome}")
    abre = js.index("{", inicio)
    nivel = 0
    for i in range(abre, len(js)):
        if js[i] == "{":
            nivel += 1
        elif js[i] == "}":
            nivel -= 1
            if nivel == 0:
                return js[inicio : i + 1]
    raise AssertionError(f"função {nome} não fechou")


def test_botao_repetir_fala_reutiliza_audio_sem_tts():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")

    assert 'id="btn-repetir-fala"' in html
    assert "Repetir a última fala da Mia" in html

    assert "var ultimaFalaUrl = null;" in js
    assert "var ultimaFalaEmocao = null;" in js
    assert "function atualizarBotaoRepetirFala" in js
    assert "function falaContemFrase" in js
    assert "function normalizarFalaComparacao" in js
    assert 'var btnRepetirFala = $("btn-repetir-fala");' in js
    assert 'if (alvoEn && falaContemFrase(principal, alvoEn)) alvoEn = "";' in js
    assert "ultimaFalaUrl = url;" in js

    corpo = _corpo_funcao(js, "repetirUltimaFala")
    assert "tocarAudio(ultimaFalaUrl" in corpo
    assert "buscarAudioDireto" not in corpo
    assert "fetchTtsReply" not in corpo
    assert "/api/tts" not in corpo
    assert "fetch(" not in corpo


def test_fala_contem_frase_ignora_caixa_e_pontuacao():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    inicio = js.index("function normalizarFalaComparacao")
    fim = js.index("function atualizarBotaoRepetirFala")
    helpers = js[inicio:fim]
    script = helpers + r"""
const assert = require('assert');
assert.strictEqual(falaContemFrase('Olá! Você disse "Good morning!" hoje.', 'good morning'), true);
assert.strictEqual(falaContemFrase("I'm fine, thanks!", "I'm fine"), true);
assert.strictEqual(falaContemFrase('This is a test.', 'his'), false);
assert.strictEqual(falaContemFrase('Poxa, vamos tentar mais uma vez.', 'Good morning'), false);
console.log('REPETIR_HELPERS_OK');
"""
    out = subprocess.run(
        ["node", "-e", script],
        cwd=str(STATIC_DIR.parent.parent),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert "REPETIR_HELPERS_OK" in out.stdout
