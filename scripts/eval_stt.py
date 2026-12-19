#!/usr/bin/env python3
"""Eval STT (Todo 6): WER normalizado sobre fixtures sintetizadas.

Uso:
  python3 scripts/eval_stt.py --cases tests/fixtures/stt_cases.json \
      --out .omo/evidence/stt-wer.json
  python3 scripts/eval_stt.py --cases tests/fixtures/stt_cases.json --generate
      # (re)gera os wavs via edge-tts (rede) + ffmpeg; uso SOMENTE como
      # gerador de fixture offline. Sem --generate, os wavs versionados
      # em tests/fixtures/audio/ sao usados como estao.
  python3 scripts/eval_stt.py --amostras amostras_stt
      # avalia gravacoes REAIS (wav/mp3/m4a/ogg/webm/...). Se existir um
      # .txt ao lado do audio com o que foi realmente falado, calcula WER.
      # Ex.: amostras_stt/gagueira-01.webm + amostras_stt/gagueira-01.txt

LIMITACAO registrada: voz sintetizada (edge-tts) != sotaque humano real
(nem EN com sotaque BR). Este eval prova pipeline + WER sintetico,
nao precisao com falantes reais.

WER: normalizacao = lowercase, remove pontuacao, colapsa espacos;
distancia de edicao por palavra (Levenshtein) somada / total de
palavras da referencia. Transcreve via app.stt.transcribe_file (o
mesmo engine do endpoint, sem HTTP/auth).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import stt  # noqa: E402

LIMITATION = (
    "Voz sintetizada via edge-tts != sotaque humano real (nem EN com "
    "sotaque BR); prova pipeline + WER sintetico, nao fluencia humana."
)


def normalize(text: str) -> list:
    text = unicodedata.normalize("NFC", text).lower()
    text = re.sub(r"[^\w\sÀ-ÿ]", " ", text, flags=re.UNICODE)
    return text.split()


def word_edit_distance(ref: list, hyp: list) -> int:
    if not ref:
        return len(hyp)
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def generate_fixtures(cases_doc: dict, root: Path) -> None:
    voice_en = cases_doc.get("voice_en", "en-US-AvaNeural")
    voice_pt = cases_doc.get("voice_pt", "pt-BR-AntonioNeural")
    for case in cases_doc["cases"]:
        dst = root / case["audio"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        voice = voice_en if case["lang"] == "en" else voice_pt
        mp3 = dst.with_suffix(".mp3")
        subprocess.run(
            ["edge-tts", "--voice", voice, "--text", case["text"],
             "--write-media", str(mp3)],
            check=True, capture_output=True, text=True, timeout=120,
        )
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(mp3),
             "-ac", "1", "-ar", "16000", str(dst)],
            check=True, capture_output=True, timeout=120,
        )
        mp3.unlink(missing_ok=True)
        print(f"gerado {dst}")


def _wer_do_texto(ref: str, hyp: str):
    ref_tokens = normalize(ref)
    if not ref_tokens:
        return None
    erros = word_edit_distance(ref_tokens, normalize(hyp))
    return erros / len(ref_tokens)


AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".opus", ".webm", ".flac", ".aac"}


def _transcrever(audio: Path, lang: str, provider: str) -> dict:
    """Transcreve pelo engine local ou por uma API compativel com a OpenAI."""
    if provider == "api":
        wav = stt.convert_to_wav16k(str(audio))
        try:
            return stt.ApiWhisper().transcribe(wav, None if lang == "auto" else lang)
        finally:
            try:
                Path(wav).unlink()
            except OSError:
                pass
    return stt.transcribe_file(audio, lang=lang)


def avaliar_amostras(diretorio: Path, lang: str, out: Path | None,
                     provider: str = "local") -> int:
    """Transcreve gravacoes reais e mede WER quando ha um .txt de referencia."""
    audios = sorted(p for p in diretorio.iterdir() if p.suffix.lower() in AUDIO_EXTS)
    if not audios:
        print(f"nenhum audio em {diretorio}", file=sys.stderr)
        return 2
    resultados = []
    for audio in audios:
        ref_path = audio.with_suffix(".txt")
        ref = ref_path.read_text(encoding="utf-8").strip() if ref_path.exists() else ""
        result = _transcrever(audio, lang, provider)
        wer = _wer_do_texto(ref, result["transcript"]) if ref else None
        item = {
            "audio": str(audio),
            "ref": ref or None,
            "hyp": result["transcript"],
            "lang_detected": result["lang_detected"],
            "confidence": result.get("confidence"),
            "wer": wer,
        }
        resultados.append(item)
        sufixo = f" wer={wer:.3f}" if wer is not None else ""
        print(f"{audio.name}{sufixo} hyp={result['transcript']!r}")
        if ref:
            print(f"  ref={ref!r}")
    com_ref = [r["wer"] for r in resultados if r["wer"] is not None]
    relatorio = {
        "model": os.environ.get("STT_API_MODEL") if provider == "api" else stt.model_name(),
        "lang": lang,
        "n": len(resultados),
        "wer_medio": (sum(com_ref) / len(com_ref)) if com_ref else None,
        "amostras": resultados,
    }
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"escrito {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases")
    parser.add_argument("--amostras", help="diretorio com gravacoes reais (.txt opcional ao lado)")
    parser.add_argument("--lang", default="auto", help="auto|en|pt (modo --amostras)")
    parser.add_argument("--provider", choices=("local", "api"), default="local",
                        help="local (engine do app) ou api (STT_API_* compativel OpenAI)")
    parser.add_argument("--model", default=None,
                        help="sobrescreve STT_API_MODEL no modo --provider api")
    parser.add_argument("--out", default=None)
    parser.add_argument("--generate", action="store_true",
                        help="(re)gerar wavs via edge-tts antes de rodar")
    args = parser.parse_args()
    if args.model:
        os.environ["STT_API_MODEL"] = args.model

    root = Path.cwd()
    if args.amostras:
        diretorio = Path(args.amostras)
        if not diretorio.is_absolute():
            diretorio = root / diretorio
        out_path = None
        if args.out:
            out_path = Path(args.out)
            if not out_path.is_absolute():
                out_path = root / out_path
        return avaliar_amostras(diretorio, args.lang, out_path, args.provider)
    if not args.cases:
        parser.error("informe --cases ou --amostras")

    root = Path.cwd()
    cases_path = Path(args.cases)
    if not cases_path.is_absolute():
        cases_path = root / cases_path
    cases_doc = json.loads(cases_path.read_text(encoding="utf-8"))

    if args.generate:
        generate_fixtures(cases_doc, root)

    results = []
    totals = {}  # lang -> (errors, ref_words, n)
    for case in cases_doc["cases"]:
        audio = root / case["audio"]
        if not audio.exists():
            print(f"fixture ausente: {audio} (rode com --generate)", file=sys.stderr)
            return 2
        result = _transcrever(audio, case["lang"], args.provider)
        ref_tokens = normalize(case["text"])
        hyp_tokens = normalize(result["transcript"])
        errors = word_edit_distance(ref_tokens, hyp_tokens)
        wer = errors / len(ref_tokens) if ref_tokens else 0.0
        results.append({
            "id": case["id"],
            "lang": case["lang"],
            "ref": case["text"],
            "hyp": result["transcript"],
            "lang_detected": result["lang_detected"],
            "confidence": result.get("confidence"),
            "needs_confirmation": result["needs_confirmation"],
            "wer": wer,
        })
        err, words, n = totals.get(case["lang"], (0, 0, 0))
        totals[case["lang"]] = (err + errors, words + len(ref_tokens), n + 1)
        print(f"{case['id']} wer={wer:.3f} hyp={result['transcript']!r}")

    def _wer(lang):
        err, words, _n = totals.get(lang, (0, 0, 0))
        return err / words if words else None

    total_err = sum(v[0] for v in totals.values())
    total_words = sum(v[1] for v in totals.values())
    report = {
        "model": stt.model_name(),
        "model_dir": stt.model_dir(),
        "limitation": LIMITATION,
        "wer_en": _wer("en"),
        "wer_pt": _wer("pt"),
        "wer_overall": total_err / total_words if total_words else None,
        "n_en": totals.get("en", (0, 0, 0))[2],
        "n_pt": totals.get("pt", (0, 0, 0))[2],
        "cases": results,
    }
    print(f"WER EN={report['wer_en']} PT={report['wer_pt']} "
          f"overall={report['wer_overall']}")

    if args.out:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = root / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"escrito {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
