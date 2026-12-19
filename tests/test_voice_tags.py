"""Tags posicionais de entrega: o LLM marca ONDE e o TTS valida a tag."""

import json
from pathlib import Path

from app import tutor, tts

APP_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"


def test_tag_boson_entra_antes_do_trecho():
    texto = "I wake up at six. Then I have breakfast."
    saida = tts.apply_llm_voice_tags(
        texto,
        {"boson": [{"trecho": "at six", "tag": "<|prosody:speed_slow|>"}]},
        "boson",
    )
    assert saida == "I wake up <|prosody:speed_slow|> at six. Then I have breakfast."


def test_tag_invalida_do_boson_e_descartada():
    texto = "Hello there."
    saida = tts.apply_llm_voice_tags(
        texto,
        {"boson": [{"trecho": "Hello", "tag": "<|prosody:inventada|>"}]},
        "boson",
    )
    assert saida == texto


def test_cue_elevenlabs_vai_no_inicio_da_frase():
    texto = "First one. I wake up at six."
    saida = tts.apply_llm_voice_tags(
        texto,
        {"elevenlabs": [{"trecho": "wake up", "tag": "[slowly]"}]},
        "elevenlabs",
    )
    assert saida == "First one. [slowly] I wake up at six."


def test_provedor_sem_tags_ignora_voice_tags():
    texto = "I wake up at six."
    voz_tags = {"boson": [{"trecho": "six", "tag": "<|prosody:speed_slow|>"}]}
    assert tts.apply_llm_voice_tags(texto, voz_tags, "omnivoice") == texto


def test_parse_guarda_voice_tags_validas_e_descarta_lixo():
    raw = json.dumps(
        {
            "reply_pt": "Muito bem! Vamos devagar: I wake up at six.",
            "voice_tags": {
                "boson": [
                    {"trecho": "I wake up at six", "tag": "<|prosody:speed_slow|>"},
                    {"trecho": "", "tag": "x"},
                    {"trecho": "x", "tag": 1},
                ],
                "elevenlabs": [{"trecho": "I wake up at six", "tag": "[slowly]"}],
                "outro": [{"trecho": "x", "tag": "y"}],
            },
        }
    )
    saida = tutor.parse_tutor_payload(raw)
    assert saida["voice_tags"]["boson"] == [
        {"trecho": "I wake up at six", "tag": "<|prosody:speed_slow|>"}
    ]
    assert saida["voice_tags"]["elevenlabs"] == [
        {"trecho": "I wake up at six", "tag": "[slowly]"}
    ]
    assert "outro" not in saida["voice_tags"]


def test_app_js_envia_voice_tags_ao_tts():
    js = APP_JS.read_text(encoding="utf-8")
    assert "corpo.voice_tags = voiceTags;" in js
    assert js.count(", estiloVoz, direcaoVoz, tagsVoz)") == 4
