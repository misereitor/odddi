"""Worker residente para Qwen3-ASR em venv isolado (.venv-qwen-asr).

Comunica via JSON lines em stdin/stdout para evitar conflito de versao do
pacote `transformers` com o processo principal (OmniVoice exige >=5.3;
qwen-asr exige 4.57.6). Todos os logs/avisos das libs vao para stderr.
"""

import json
import os
import sys
from pathlib import Path

_LANG_ALLOWLIST = {
    "en": "English",
    "english": "English",
    "pt": "Portuguese",
    "portuguese": "Portuguese",
    None: None,
    "": None,
}

_LANG_REVERSE_MAP = {
    "english": "en",
    "en": "en",
    "portuguese": "pt",
    "pt": "pt",
}


def _configure_hf_cache() -> None:
    """Aponta HF_HUB_CACHE para STT_MODEL_DIR apenas quando houver cache hub ali."""
    stt_dir = (os.environ.get("STT_MODEL_DIR") or "").strip()
    if not stt_dir:
        return
    stt_path = Path(stt_dir)
    if not stt_path.is_dir():
        return
    if (stt_path / "models--Qwen--Qwen3-ASR-1.7B").is_dir() or any(
        stt_path.glob("models--*")
    ):
        os.environ.setdefault("HF_HUB_CACHE", str(stt_path))


def _device_candidates(torch_mod) -> list[str]:
    stt_device = (os.environ.get("STT_DEVICE") or "auto").strip().lower()
    qwen_device = (os.environ.get("QWEN_ASR_DEVICE") or "").strip()
    if stt_device == "cpu" or qwen_device.lower() == "cpu":
        return ["cpu"]
    if qwen_device:
        return [qwen_device, "cpu"]
    if torch_mod.cuda.is_available():
        return ["cuda:0", "cpu"]
    return ["cpu"]


def _load_qwen_model(torch_mod, qwen_asr_mod, model_id: str):
    last_error = None
    for dev in _device_candidates(torch_mod):
        is_cuda = dev.startswith("cuda")
        dtype = torch_mod.bfloat16 if is_cuda else torch_mod.float32
        try:
            model = qwen_asr_mod.Qwen3ASRModel.from_pretrained(
                model_id,
                device_map=dev,
                dtype=dtype,
            )
            reported_device = "cuda" if is_cuda else "cpu"
            return model, reported_device
        except Exception as exc:
            last_error = exc
            print(
                f"[qwen_asr_worker] falha ao carregar {model_id} em {dev}: {exc}",
                file=sys.stderr,
                flush=True,
            )
    raise RuntimeError(f"falha ao carregar modelo {model_id}: {last_error}")


def _emit(stream, payload: dict) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stream.flush()


def main() -> int:
    # Salva stdout real para JSON lines e desvia qualquer print de libs para stderr.
    real_stdout = sys.stdout
    sys.stdout = sys.stderr

    _configure_hf_cache()

    try:
        import qwen_asr
        import torch
    except Exception as exc:
        _emit(real_stdout, {"ready": False, "error": f"import falhou: {exc}"})
        return 1

    model_id = (os.environ.get("QWEN_ASR_MODEL") or "Qwen/Qwen3-ASR-1.7B").strip()
    try:
        model, reported_device = _load_qwen_model(torch, qwen_asr, model_id)
    except Exception as exc:
        _emit(real_stdout, {"ready": False, "error": str(exc)})
        return 1

    _emit(
        real_stdout,
        {"ready": True, "device": reported_device, "model": model_id},
    )

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("requisicao invalida")
            wav_path = req.get("wav_path")
            if not isinstance(wav_path, str) or not os.path.isfile(wav_path):
                raise ValueError("wav_path inexistente")

            raw_lang = req.get("language")
            norm_lang = raw_lang.strip().lower() if isinstance(raw_lang, str) else None
            qwen_lang = _LANG_ALLOWLIST.get(norm_lang, None)

            allow_ctx = (os.environ.get("QWEN_ASR_ALLOW_CONTEXT") or "").strip() == "1"
            ctx = str(req.get("context") or "").strip()[:300] if allow_ctx else ""
            if req.get("verbatim"):
                # Fidelidade da fala do aluno: gagueira, repeticoes e
                # erros fazem parte da transcricao (e da correcao).
                regra = (
                    "Transcreva literalmente o que foi falado, sem corrigir: "
                    "mantenha gagueira, repeticoes, silabas engolidas e erros."
                )
                ctx = (ctx + " " + regra).strip()[:300]

            res = model.transcribe(audio=wav_path, language=qwen_lang, context=ctx)
            first = res[0] if res else None
            text = (getattr(first, "text", "") or "").strip()
            detected_raw = (getattr(first, "language", None) or "").strip().lower()
            lang_code = _LANG_REVERSE_MAP.get(detected_raw, detected_raw or None)

            _emit(
                real_stdout,
                {
                    "ok": True,
                    "transcript": text,
                    "lang_detected": lang_code,
                    "device": reported_device,
                },
            )
        except Exception as exc:
            _emit(real_stdout, {"ok": False, "error": str(exc)})

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

