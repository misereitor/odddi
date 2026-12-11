"""Gera os 2 wavs de referencia do Todo 8 (1 EN tutor + 1 PT explicacao).

Uso (dentro do container do app, com o volume modelos_voz montado):
    python3 scripts/gen_tts_fixtures.py

Escreve tests/fixtures/audio/tts_en_ref.wav (voz af_heart) e
tests/fixtures/audio/tts_pt_ref.wav (voz pf_dora) — mesmos ids de
docs/tts-decision.md. Na 1a vez o Kokoro baixa os pesos p/ HF_HOME
(volume modelos_voz); rode scripts/check-budget.sh antes. Sem kokoro
instalado (host sem o pacote), sai com erro claro em vez de gerar
silencio: rode no container do app.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app import tts  # noqa: E402

OUT_DIR = REPO_ROOT / "tests" / "fixtures" / "audio"
CASES = [
    ("en", "Hello! How are you today? Let's practice English together.",
     "tts_en_ref.wav"),
    ("pt", "Ola! Tudo bem com voce? Vamos praticar ingles juntos.",
     "tts_pt_ref.wav"),
]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    engine = tts.get_engine()
    for lang, text, filename in CASES:
        voice = tts.voice_for_lang(lang)
        out_path = OUT_DIR / filename
        try:
            engine.synthesize(text, lang, voice, str(out_path))
        except tts.TTSEngineError as exc:
            print(f"ERRO ao sintetizar {filename} (lang={lang} voice={voice}): {exc}")
            print("Dica: rode dentro do container do app "
                  "(docker compose run --rm app python3 scripts/gen_tts_fixtures.py) "
                  "com o volume modelos_voz montado.")
            return 1
        duration = tts.wav_duration_seconds(out_path)
        print(f"OK {out_path} lang={lang} voice={voice} duracao={duration:.2f}s",
              flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
