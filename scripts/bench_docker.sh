#!/usr/bin/env bash
# bench_docker.sh — regressao Docker vs nativo (Todo 10, IS-8/IS-9/IS-10).
#
# Mede o MESMO modelo vencedor (Todo 1: gemma4:12b via Ollama) em:
#   (a) NATIVO re-medido NESTA sessao: servico Ollama do HOST
#       (http://127.0.0.1:11434, num_ctx=8192 por request);
#   (b) container llm do compose (mesma imagem 0.33.2, IP na rede interna);
# 3 repeticoes ALTERNADAS nativo/docker (1 warmup descartado antes de cada
# medicao: o outro lado e descarregado via API keep_alive=0 p/ os dois
# modelos nao co-residirem na GPU durante a comparacao — warmup carrega o
# lado da vez e esse tempo de carga e registrado, nunca medido como TTFT).
#   (c) CO-RESIDENCIA GPU: com o LLM do compose CARREGADO (1 chat real via
#       /api/chat antes), POST /api/stt com tests/fixtures/audio/en01.wav
#       (fixture do Todo 6); registra VRAM total (nvidia-smi memory.used),
#       device retornado pelo /api/stt, latencia e status
#       cuda-ok|fallback-cpu-pos-oom|error. Fallback so e aceito com
#       HTTP 200 + transcript nao-vazio (device=cpu logado no app).
#
# Exit: 0 se perda tok/s <=10% E TTFT pior <=25% E co-residencia valida;
#       !=0 caso contrario (inclusive --simulate-slow, que degrada os
#       numeros REPORTADOS do docker por fator explicito no JSON p/ provar
#       que o gate morde — nunca abaixar o limiar, nunca esconder).
# So envia requests: nunca reinicia/reconfigura o ollama.service do host,
# nunca toca portas 3000/443/80/8000. Se app/llm nao estiverem de pe, faz
# `docker compose up -d` (idempotente, stack 127.0.0.1:3100 do projeto).
#
# Uso: ./scripts/bench_docker.sh --out .omo/evidence/bench-docker.json
#      ./scripts/bench_docker.sh --simulate-slow --out /tmp/bench-slow.json
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR" || exit 1

exec python3 - "$@" <<'PYEOF'
import argparse, http.cookiejar, json, os, re, statistics, subprocess, sys, time
import urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path.cwd()
NUM_CTX = 8192
GEN_TIMEOUT_S = 300
TIMING_PROMPT = "Write a short story of about 120 words about a small robot learning to surf."
WARMUP_PROMPT = "Say hello in one short sentence."
TOK_S_LOSS_MAX_PCT = 10.0
TTFT_WORSE_MAX_PCT = 25.0


def log(m):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {m}", flush=True)


def http_json(base, path, payload=None, timeout=30, opener=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method="POST" if payload is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    op = opener or urllib.request.urlopen
    with op(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode() or "{}")


def vram_mib():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, timeout=30)
    return int(out.stdout.strip().splitlines()[0])


def ps_models(base):
    try:
        _, j = http_json(base, "/api/ps", timeout=15)
        return [m.get("name", "") for m in j.get("models", [])]
    except Exception as e:
        log(f"ps {base}: {e}")
        return []


def unload(base, model):
    """Descarrega via API (keep_alive=0). So request — nunca para servico."""
    try:
        http_json(base, "/api/generate",
                  {"model": model, "prompt": "", "keep_alive": 0, "think": False,
                   "options": {"num_ctx": NUM_CTX}}, timeout=120)
    except Exception as e:
        log(f"unload {base} ({model}): {e} (ignorado)")


def wait_empty(base, timeout_s=60):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if not ps_models(base):
            return True
        time.sleep(2)
    return False


def stream_generate(base, model, prompt, num_predict):
    payload = {"model": model, "prompt": prompt, "stream": True, "keep_alive": "10m",
               "think": False,
               "options": {"num_ctx": NUM_CTX, "num_predict": num_predict, "temperature": 0}}
    req = urllib.request.Request(base + "/api/generate", data=json.dumps(payload).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    t0 = time.time(); ttft = None; text = ""; final = {}
    with urllib.request.urlopen(req, timeout=GEN_TIMEOUT_S) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line:
                continue
            chunk = json.loads(line)
            piece = chunk.get("response", "")
            if piece and ttft is None:
                ttft = (time.time() - t0) * 1000
            text += piece
            if chunk.get("done"):
                final = chunk
    ec = final.get("eval_count"); ed = (final.get("eval_duration") or 0) / 1e9
    return {"ttft_ms": ttft, "tok_s": (ec / ed if ec and ed > 0 else None),
            "eval_count": ec, "eval_duration_s": ed, "text_len": len(text)}


def median(xs):
    xs = [x for x in xs if x is not None]
    return float(statistics.median(xs)) if xs else None


def compose(*args, timeout=120):
    return subprocess.run(["docker", "compose", *args], capture_output=True, text=True,
                          timeout=timeout, cwd=str(REPO))


def docker_llm_url():
    cid = compose("ps", "-q", "llm").stdout.strip().splitlines()
    if not cid:
        raise RuntimeError("container llm nao encontrado (suba a stack: docker compose up -d)")
    out = subprocess.run(["docker", "inspect", "-f",
                          "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", cid[0]],
                         capture_output=True, text=True, timeout=30)
    ip = out.stdout.strip()
    if not ip:
        raise RuntimeError("sem IP de rede interna p/ container llm")
    return f"http://{ip}:11434"


def app_healthy(app_url, timeout_s=10):
    try:
        with urllib.request.urlopen(app_url + "/health", timeout=timeout_s) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_stack(app_url):
    if app_healthy(app_url):
        log("app ja saudavel em " + app_url)
        return
    log("app fora do ar: docker compose up -d (idempotente)...")
    r = compose("up", "-d", timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"docker compose up -d falhou: rc={r.returncode} {r.stderr[-800:]}")
    t0 = time.time()
    while time.time() - t0 < 240:
        if app_healthy(app_url):
            log("app saudavel apos up")
            return
        time.sleep(3)
    raise RuntimeError("app nao ficou saudavel em 240s apos docker compose up -d (ver: docker compose logs app)")


def multipart_stt(opener, app_url, audio_path, lang="en"):
    data_bytes = audio_path.read_bytes()
    boundary = "----benchTodo10" + str(int(time.time() * 1000))
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="file"; filename="en01.wav"\r\n'
    body += b"Content-Type: audio/wav\r\n\r\n" + data_bytes + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{app_url}/api/stt?lang={lang}", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    t0 = time.time()
    try:
        with opener.open(req, timeout=600) as r:
            return r.status, json.loads(r.read().decode() or "{}"), (time.time() - t0) * 1000
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")
        try:
            j = json.loads(txt)
        except Exception:
            j = {"detail": txt[:300]}
        return e.code, j, (time.time() - t0) * 1000


def stt_log_device():
    try:
        lpgs = compose("logs", "--tail", "80", "app", timeout=60).stdout
        hits = re.findall(r"STT: transcrito device=(\w+)", lpgs)
        return hits[-1] if hits else None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="Bench Docker vs nativo (Todo 10)")
    ap.add_argument("--out", default=".omo/evidence/bench-docker.json")
    ap.add_argument("--simulate-slow", action="store_true",
                    help="degrada numeros reportados do docker (tok_s x0.5, TTFT x2) p/ provar o gate; JSON rotulado")
    ap.add_argument("--model", default=os.environ.get("TUTOR_MODEL", "gemma4:12b"))
    ap.add_argument("--native-url", default=os.environ.get("BENCH_NATIVE_URL", "http://127.0.0.1:11434"))
    ap.add_argument("--app-url", default=os.environ.get("BENCH_APP_URL", "http://127.0.0.1:3100"))
    ap.add_argument("--audio", default="tests/fixtures/audio/en01.wav")
    args = ap.parse_args()

    out_path = Path(args.out) if Path(args.out).is_absolute() else REPO / args.out
    audio_path = Path(args.audio) if Path(args.audio).is_absolute() else REPO / args.audio
    result = {"generated_at": datetime.now(timezone.utc).isoformat(),
              "model": args.model, "num_ctx": NUM_CTX, "prompt": TIMING_PROMPT,
              "native_url": args.native_url, "simulate_slow": bool(args.simulate_slow),
              "thresholds": {"tok_s_loss_max_pct": TOK_S_LOSS_MAX_PCT,
                             "ttft_worse_max_pct": TTFT_WORSE_MAX_PCT},
              "note": ("nativo re-medido nesta sessao (servico Ollama do host, so requests via API; "
                       "servico nao reiniciado/reconfigurado); docker = container llm do compose "
                       "pelo IP da rede interna; warmup descartado antes de cada medicao, com o "
                       "outro lado descarregado via keep_alive=0")}
    try:
        ensure_stack(args.app_url)
        docker_url = docker_llm_url()
        result["docker_url"] = docker_url
        result["docker_url_label"] = "compose-llm container IP (rede interna, sem porta publicada)"
        log(f"docker llm: {docker_url}")
        try:
            _, hv = http_json(args.native_url, "/api/version", timeout=15)
            result["host_ollama_version"] = hv.get("version")
        except Exception as e:
            raise RuntimeError(f"Ollama do host inacessivel em {args.native_url}: {e}")

        sides = {"native": args.native_url, "docker": docker_url}
        runs = {"native": [], "docker": []}
        order = []
        for i in range(3):
            for side in ("native", "docker"):
                base = sides[side]; other = sides["docker" if side == "native" else "native"]
                unload(other, args.model)
                wait_empty(other)
                tw = time.time()
                stream_generate(base, args.model, WARMUP_PROMPT, 24)  # warmup descartado (carrega)
                warm_s = round(time.time() - tw, 1)
                r = stream_generate(base, args.model, TIMING_PROMPT, 220)
                if r["ttft_ms"] is None or r["tok_s"] is None:
                    raise RuntimeError(f"{side} rep{i}: ttft/tok_s nulos ({r})")
                entry = {"rep": i, "ttft_ms": r["ttft_ms"], "tok_s": r["tok_s"],
                         "eval_count": r["eval_count"], "warmup_s_before": warm_s,
                         "vram_mib_after": vram_mib()}
                runs[side].append(entry); order.append(side)
                log(f"{side} rep{i}: ttft={r['ttft_ms']:.0f}ms tok_s={r['tok_s']:.1f} "
                    f"warmup={warm_s}s vram={entry['vram_mib_after']}MiB")

        nat_tok = median([x["tok_s"] for x in runs["native"]])
        nat_ttft = median([x["ttft_ms"] for x in runs["native"]])
        doc_tok = median([x["tok_s"] for x in runs["docker"]])
        doc_ttft = median([x["ttft_ms"] for x in runs["docker"]])
        rep_tok, rep_ttft = doc_tok, doc_ttft
        if args.simulate_slow:
            rep_tok, rep_ttft = doc_tok * 0.5, doc_ttft * 2.0
            result["simulate_slow_detail"] = ("numeros REPORTADOS do docker = medidos x0.5 tok/s, "
                                              "x2 TTFT (runs crus preservados abaixo)")
        loss = (nat_tok - rep_tok) / nat_tok * 100 if nat_tok else None
        ttft_worse = (rep_ttft - nat_ttft) / nat_ttft * 100 if nat_ttft else None
        perf_ok = bool(loss is not None and ttft_worse is not None
                       and loss <= TOK_S_LOSS_MAX_PCT and ttft_worse <= TTFT_WORSE_MAX_PCT)
        result["runs_order"] = order
        result["native"] = {"tok_s_median": nat_tok, "ttft_ms_median": nat_ttft, "runs": runs["native"]}
        result["docker"] = {"tok_s_median_measured": doc_tok, "ttft_ms_median_measured": doc_ttft,
                            "tok_s_median": rep_tok, "ttft_ms_median": rep_ttft, "runs": runs["docker"]}
        result["comparison"] = {"tok_s_loss_pct": loss, "ttft_worse_pct": ttft_worse,
                                "tok_s_loss_max_pct": TOK_S_LOSS_MAX_PCT,
                                "ttft_worse_max_pct": TTFT_WORSE_MAX_PCT, "pass": perf_ok}
        log(f"mediana nativo tok_s={nat_tok:.1f} ttft={nat_ttft:.0f}ms | docker tok_s={rep_tok:.1f} "
            f"ttft={rep_ttft:.0f}ms | perda={loss:.1f}% ttft_pior={ttft_worse:.1f}% pass={perf_ok}")

        # ---- (c) co-residencia: LLM do compose carregado + POST /api/stt
        cores = {"audio_fixture": str(audio_path.relative_to(REPO)) if audio_path.exists() else str(audio_path)}
        try:
            unload(args.native_url, args.model); wait_empty(args.native_url)
            t0 = time.time()
            _, chat_j = http_json(docker_url, "/api/chat",
                                  {"model": args.model,
                                   "messages": [{"role": "user", "content": "Say hello in one short sentence."}],
                                   "stream": False, "keep_alive": "10m", "think": False,
                                   "options": {"num_ctx": NUM_CTX, "num_predict": 32, "temperature": 0}},
                                  timeout=GEN_TIMEOUT_S)
            cores["chat_request_s"] = round(time.time() - t0, 1)
            cores["chat_response_snippet"] = ((chat_j.get("message") or {}).get("content") or "")[:120]
            loaded = ps_models(docker_url)
            cores["llm_ps_models"] = loaded
            cores["llm_loaded_before_stt"] = any(m.startswith(args.model) for m in loaded)
            cores["vram_before_stt_mib"] = vram_mib()
            if not audio_path.exists():
                raise RuntimeError(f"fixture de audio ausente: {audio_path}")

            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            # conta temporaria p/ o /api/stt (auth obrigatoria). Se o registro
            # estiver fechado (ALLOW_REGISTRATION=0), BENCH_EMAIL/BENCH_PASSWORD
            # de um usuario existente sao usados (login nao e bloqueado).
            email = f"bench10-{int(time.time())}@example.local"
            senha = "bench-senha-123"
            status_reg, _, _ = (None, None, None)
            try:
                status_reg, _j = http_json(args.app_url, "/api/auth/register",
                                           {"nome": "Bench Todo10", "email": email, "senha": senha},
                                           timeout=60, opener=opener.open)
            except urllib.error.HTTPError as e:
                status_reg = e.code
            cores["bench_user_register_status"] = status_reg
            if status_reg != 201:
                be = os.environ.get("BENCH_EMAIL"); bp = os.environ.get("BENCH_PASSWORD")
                if not (be and bp):
                    raise RuntimeError(
                        f"registro do usuario de bench falhou (HTTP {status_reg}); defina "
                        "BENCH_EMAIL/BENCH_PASSWORD de usuario existente (registro fechado?)")
                http_json(args.app_url, "/api/auth/login", {"email": be, "senha": bp},
                          timeout=60, opener=opener.open)
                email = be
            cores["bench_user_email"] = email

            http_status, body, lat_ms = multipart_stt(opener, args.app_url, audio_path, "en")
            time.sleep(2)
            cores["stt_http_status"] = http_status
            cores["stt_latency_ms"] = round(lat_ms, 1)
            cores["transcript"] = body.get("transcript", "")
            cores["stt_device"] = body.get("device")
            cores["stt_log_device"] = stt_log_device()
            if cores["stt_device"] is None:
                cores["stt_device"] = cores["stt_log_device"]
            cores["vram_total_llm_whisper_mib"] = vram_mib()
            if http_status == 200 and (cores["transcript"] or "").strip():
                if cores["stt_device"] == "cuda":
                    cores["status"] = "cuda-ok"
                elif cores["stt_device"] == "cpu":
                    cores["status"] = "fallback-cpu-pos-oom"
                else:
                    cores["status"] = "error"
                    cores["error"] = f"device nao reconhecido: {cores['stt_device']!r}"
            else:
                cores["status"] = "error"
                cores["error"] = f"HTTP {http_status} body={json.dumps(body)[:300]}"
        except Exception as e:
            cores["status"] = "error"
            cores["error"] = str(e)
            log(f"co-residencia ERRO: {e}")
            try:
                cores.setdefault("vram_total_llm_whisper_mib", vram_mib())
            except Exception:
                cores.setdefault("vram_total_llm_whisper_mib", None)
            cores.setdefault("stt_device", None)
        result["co_residence"] = cores

        cores_ok = bool(cores.get("status") in ("cuda-ok", "fallback-cpu-pos-oom")
                        and cores.get("llm_loaded_before_stt")
                        and cores.get("stt_http_status") == 200)
        overall = bool(perf_ok and cores_ok)
        result["verdict"] = {"pass": overall, "perf_pass": perf_ok, "co_residence_pass": cores_ok,
                             "reason": ("ok" if overall else
                                        f"perf={perf_ok} (perda={loss}, ttft_pior={ttft_worse}) "
                                        f"co_residence={cores.get('status')} llm_loaded={cores.get('llm_loaded_before_stt')}")}

        # limpeza da GPU: descarrega os dois lados (so via API); o teardown
        # do compose (down sem -v) e do operador/runbook ou do QA.
        unload(docker_url, args.model)
        unload(args.native_url, args.model)
        wait_empty(docker_url, timeout_s=30); wait_empty(args.native_url, timeout_s=30)
        try:
            result["vram_after_cleanup_mib"] = vram_mib()
        except Exception:
            result["vram_after_cleanup_mib"] = None

        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False))
        tmp.replace(out_path)
        log(f"JSON -> {out_path} verdict={result['verdict']}")
        return 0 if overall else 1
    except Exception as e:
        result["verdict"] = {"pass": False, "error": str(e)}
        result.setdefault("co_residence", {"status": "error", "error": str(e),
                                           "vram_total_llm_whisper_mib": None, "stt_device": None})
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = out_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False))
            tmp.replace(out_path)
        except Exception:
            pass
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
PYEOF
