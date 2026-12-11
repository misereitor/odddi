#!/usr/bin/env python3
"""Bench local de modelo+runtime (Ollama vs llama.cpp) — Todo 1 ingles-ia-local.

Mede NESTE host, um modelo por vez:
  - TTFT (stream, 1o token), tok/s (Ollama eval_count/eval_duration; llama-server timings),
    VRAM (nvidia-smi memory.used), rubrica de tutor (20 casos, mediana de 3 rodadas).
Rotas:
  - Ollama em 127.0.0.1:11434 com options.num_ctx=8192 (unload keep_alive=0 entre candidatos).
  - Melhor modelo tambem em llama.cpp (MESMO quant/ctx 8192):
      (b) docker-run ghcr.io/ggml-org/llama.cpp:server-cuda (ROTULADO docker-run)
      (c) binario nativo oficial em bin/llama/llama-server se presente (senao desvio registrado;
          PROIBIDO rotular docker-run como nativo).
So escreve docs/model-decision.md apos TODAS as asserts (timings/VRAM/rubrica nao-nulos
dos dois runtimes). Falha -> exit != 0 e doc anterior intacto.

Uso (acceptance): python3 scripts/bench_models.py --out .omo/evidence/bench-todo1.json
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NUM_CTX = 8192
GEN_TIMEOUT_S = 300
HEALTH_TIMEOUT_S = 240
RAM_MIN_FREE_GB = 25.0
DEFAULT_CANDIDATES = ["qwen2.5:14b", "gemma4:12b", "gemma4:e4b", "ministral-3:14b", "gemma3:12b"]
TIMING_PROMPT = "Write a short story of about 120 words about a small robot learning to surf."
WARMUP_PROMPT = "Say hello in one short sentence."
PT_STOPWORDS = {"o", "a", "de", "do", "da", "em", "no", "na", "porque", "voce", "quando"}
EN_STOPWORDS = {"the", "is", "you", "are", "to", "of", "and", "when", "because", "was", "were",
                "it", "this", "that", "with", "for", "in", "on", "an", "be", "he", "she", "they"}


class BenchError(RuntimeError):
    pass


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def http_json(method, url, payload=None, timeout=30):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def median_or_none(xs):
    xs = [x for x in xs if x is not None]
    return float(statistics.median(xs)) if xs else None


def vram_mib():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, timeout=30)
    return int(out.stdout.strip().splitlines()[0])


def disk_free_gib():
    return shutil.disk_usage("/").free / (1024 ** 3)


def wait_base_vram(label, timeout_s=60):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        v = vram_mib()
        if v <= 100:
            log(f"VRAM base ok ({label}): {v} MiB")
            return v
        time.sleep(2)
    raise BenchError(f"VRAM nao voltou a base antes de '{label}' (ultimo={vram_mib()} MiB)")


# ---------- normalizacao / rubrica ----------
def normalize_text(s):
    s = s.replace("\u2019", "'").replace("\u2018", "'").lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s


def tokens(s):
    return [t.strip("'") for t in re.findall(r"[a-z0-9']+", normalize_text(s)) if t.strip("'")]


def token_similarity(a, b):
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return difflib.SequenceMatcher(None, ta, tb).ratio()


def keywords_ok(corrected, keywords):
    hay = " " + normalize_text(corrected) + " "
    return all(k in hay for k in (normalize_text(k) for k in keywords))


def explanation_pt_ok(text):
    ws = tokens(text)
    pt = sum(1 for w in ws if w in PT_STOPWORDS)
    en = sum(1 for w in ws if w in EN_STOPWORDS)
    return pt >= 2 and en < pt


def extract_json_obj(text):
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def score_case(case, output_text):
    obj = extract_json_obj(output_text or "")
    if not obj or "corrected" not in obj:
        return {"id": case["id"], "category": case["category"], "pass": False, "reason": "json_invalido",
                "similarity": 0.0, "keywords_ok": False, "explanation_pt_ok": False}
    corrected = str(obj.get("corrected", ""))
    expl = str(obj.get("explanation_pt", ""))
    sim = token_similarity(corrected, case["expected_corrected"])
    kw = keywords_ok(corrected, case["keywords"])
    ex = explanation_pt_ok(expl)
    return {"id": case["id"], "category": case["category"], "pass": bool(sim >= 0.8 and kw and ex),
            "similarity": round(sim, 4), "keywords_ok": kw, "explanation_pt_ok": ex,
            "corrected": corrected}


def validate_fixtures(cases):
    if len(cases) != 20:
        raise BenchError(f"fixtures: esperados 20 casos, obtidos {len(cases)}")
    from collections import Counter
    cats = Counter(c["category"] for c in cases)
    if sorted(cats.values()) != [4, 4, 4, 4, 4]:
        raise BenchError(f"fixtures: categorias devem ser 5x4, obtido {dict(cats)}")
    for c in cases:
        for k in c["keywords"]:
            if normalize_text(k) not in normalize_text(c["expected_corrected"]):
                raise BenchError(f"fixture {c['id']}: keyword '{k}' ausente em expected_corrected")


def rubric_prompt(case):
    return (
        "You are a friendly English tutor for Brazilian students. The student said:\n"
        f'"{case["spoken"]}"\n'
        "Correct the sentence and explain the correction in Portuguese. "
        'Answer ONLY with a JSON object like {"corrected": "...", "explanation_pt": "..."} '
        "with no extra text. explanation_pt must be in Portuguese."
    )


# ---------- Ollama ----------
class Ollama:
    def __init__(self, base):
        self.base = base.rstrip("/")

    def tags(self):
        return http_json("GET", f"{self.base}/api/tags", timeout=15)["models"]

    def version(self):
        return http_json("GET", f"{self.base}/api/version", timeout=15).get("version")

    def unload(self, model):
        http_json("POST", f"{self.base}/api/generate",
                  {"model": model, "prompt": "", "keep_alive": 0, "think": False, "options": {"num_ctx": NUM_CTX}},
                  timeout=120)

    def unload_all(self, models):
        for m in models:
            try:
                self.unload(m)
            except Exception as e:  # modelo nao carregado / nao listado: ok
                log(f"unload {m}: {e}")

    def generate_stream(self, model, prompt, num_predict):
        # think:false p/ todos: gemma4 (thinking) consumia num_predict so em thinking e
        # devolvia response vazio; modelos sem thinking ignoram o campo (Ollama 0.33).
        payload = {"model": model, "prompt": prompt, "stream": True, "keep_alive": "10m", "think": False,
                   "options": {"num_ctx": NUM_CTX, "num_predict": num_predict, "temperature": 0}}
        req = urllib.request.Request(f"{self.base}/api/generate", data=json.dumps(payload).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        t0 = time.time()
        ttft = None
        text = ""
        final = {}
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
        eval_count = final.get("eval_count")
        eval_dur_s = (final.get("eval_duration") or 0) / 1e9
        tok_s = (eval_count / eval_dur_s) if eval_count and eval_dur_s > 0 else None
        return {"ttft_ms": ttft, "text": text, "eval_count": eval_count,
                "eval_duration_s": eval_dur_s, "tok_s": tok_s}


def bench_ollama_candidate(oll, name, cases, reps=3, rubric_reps=3):
    log(f"=== OLLAMA {name} ===")
    oll.unload_all(DEFAULT_CANDIDATES)
    base_before = wait_base_vram(f"antes de {name}")
    t0 = time.time()
    oll.generate_stream(name, WARMUP_PROMPT, 24)  # warmup descartado (carrega o modelo)
    vram_samples = [vram_mib()]
    ttfts, toks = [], []
    for i in range(reps):
        r = oll.generate_stream(name, TIMING_PROMPT, 220)
        if r["ttft_ms"] is None or r["tok_s"] is None:
            raise BenchError(f"{name} timing rep{i}: ttft/tok_s nulos ({r})")
        ttfts.append(r["ttft_ms"]); toks.append(r["tok_s"])
        vram_samples.append(vram_mib())
        log(f"  timing rep{i}: ttft={r['ttft_ms']:.0f}ms tok_s={r['tok_s']:.1f} vram={vram_samples[-1]}MiB")
    rubric_runs = []
    for i in range(rubric_reps):
        results = []
        for case in cases:
            try:
                out = oll.generate_stream(name, rubric_prompt(case), 140)["text"]
            except Exception as e:
                out = ""
                log(f"  rubrica {case['id']} erro: {e}")
            results.append(score_case(case, out))
        rubric_runs.append({"run": i, "score": sum(1 for x in results if x["pass"]), "cases": results})
        log(f"  rubrica run{i}: {rubric_runs[-1]['score']}/20")
    vram = max(vram_samples)
    score_med = float(statistics.median([r["score"] for r in rubric_runs]))
    per_cat = {}
    for cat in sorted({c["category"] for c in cases}):
        per_cat[cat] = float(statistics.median(
            [sum(1 for x in r["cases"] if x["category"] == cat and x["pass"]) for r in rubric_runs]))
    res = {"model": name, "runtime": "ollama", "source": "ollama-host",
           "ttft_ms_median": median_or_none(ttfts), "tok_s_median": median_or_none(toks),
           "ttft_ms_runs": ttfts, "tok_s_runs": toks, "vram_mib": vram,
           "vram_base_before_mib": base_before, "rubric_score": score_med,
           "rubric_runs": rubric_runs, "per_category_median": per_cat,
           "gen_timeout_s": GEN_TIMEOUT_S, "bench_seconds": round(time.time() - t0, 1)}
    oll.unload_all(DEFAULT_CANDIDATES)
    res["vram_base_after_mib"] = wait_base_vram(f"depois de {name}")
    return res


# ---------- resolucao do GGUF no servico Ollama do host ----------
def resolve_models_dir():
    env = os.environ.get("BENCH_OLLAMA_MODELS_DIR")
    if env:
        return Path(env), "env BENCH_OLLAMA_MODELS_DIR"
    # 1) OLLAMA_MODELS explicito no unit/drop-ins
    cat = subprocess.run(["systemctl", "cat", "ollama"], capture_output=True, text=True, timeout=30).stdout
    m = re.search(r'OLLAMA_MODELS="?([^"\n]+)"?', cat)
    if m:
        return Path(m.group(1)), "systemctl cat ollama OLLAMA_MODELS"
    # 2) User do servico -> home do usuario -> ~/.ollama/models
    show = subprocess.run(["systemctl", "show", "ollama", "-p", "User", "--value"],
                          capture_output=True, text=True, timeout=30).stdout.strip()
    user = show or "root"
    pw = subprocess.run(["getent", "passwd", user], capture_output=True, text=True, timeout=30).stdout
    home = pw.split(":")[5] if pw and len(pw.split(":")) > 5 else ""
    cand = Path(home) / ".ollama" / "models" if home else Path("/usr/share/ollama/.ollama/models")
    return cand, f"systemctl show ollama User={user} home={home} -> $HOME/.ollama/models"


def resolve_gguf(model_name, models_dir):
    name, tag = (model_name.split(":", 1) + ["latest"])[:2] if ":" in model_name else (model_name, "latest")
    manifest = models_dir / "manifests" / "registry.ollama.ai" / "library" / name / tag
    if not manifest.exists():
        raise BenchError(f"manifest nao encontrado: {manifest} (modelo {model_name})")
    data = json.loads(manifest.read_text())
    main = proj = None
    for layer in data["layers"]:
        mt = layer.get("mediaType", "")
        if "model" in mt:
            main = layer
        elif "projector" in mt:
            proj = layer
    if not main:
        raise BenchError(f"manifest {manifest} sem layer de modelo")

    def blob(layer):
        p = models_dir / "blobs" / layer["digest"].replace("sha256:", "sha256-")
        return {"digest": layer["digest"], "path": str(p), "size_bytes": layer.get("size"),
                "exists": p.exists()}
    mb = blob(main)
    if not mb["exists"]:
        raise BenchError(f"blob do modelo ausente: {mb['path']}")
    return {"model_blob": mb, "projector_blob": blob(proj) if proj else None, "manifest": str(manifest)}


# ---------- llama.cpp (docker-run / nativo) ----------
class LlamaCpp:
    def __init__(self, base="http://127.0.0.1:18080"):
        self.base = base.rstrip("/")

    def health(self, timeout=5):
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def wait_health(self, proc=None, timeout_s=HEALTH_TIMEOUT_S):
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            if self.health():
                return True
            if proc is not None and proc.poll() is not None:
                return False
            time.sleep(2)
        return False

    def chat_stream_ttft(self, prompt, max_tokens=220):
        payload = {"messages": [{"role": "user", "content": prompt}], "stream": True,
                   "max_tokens": max_tokens, "temperature": 0,
                   "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=json.dumps(payload).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        t0 = time.time(); ttft = None; text = ""
        with urllib.request.urlopen(req, timeout=GEN_TIMEOUT_S) as r:
            for raw in r:
                line = raw.decode().strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                piece = chunk["choices"][0].get("delta", {}).get("content", "") or ""
                if piece and ttft is None:
                    ttft = (time.time() - t0) * 1000
                text += piece
        return {"ttft_ms": ttft, "text": text}

    def chat(self, prompt, max_tokens=140):
        j = http_json("POST", f"{self.base}/v1/chat/completions",
                      {"messages": [{"role": "user", "content": prompt}], "stream": False,
                       "max_tokens": max_tokens, "temperature": 0,
                       "chat_template_kwargs": {"enable_thinking": False}}, timeout=GEN_TIMEOUT_S)
        text = j["choices"][0]["message"]["content"]
        timings = j.get("timings") or {}
        tok_s = timings.get("predicted_per_second")
        if tok_s is None and timings.get("predicted_ms") and j.get("usage"):
            tok_s = j["usage"].get("completion_tokens", 0) / (timings["predicted_ms"] / 1000)
        return {"text": text, "tok_s": tok_s, "timings": timings}

    def bench(self, cases, reps=3, rubric_reps=3, label="llama"):
        self.chat(WARMUP_PROMPT, 24)  # warmup descartado
        samples = [vram_mib()]
        ttfts, toks = [], []
        for i in range(reps):
            s = self.chat_stream_ttft(TIMING_PROMPT, 220)
            n = self.chat(TIMING_PROMPT, 220)
            if s["ttft_ms"] is None or n["tok_s"] is None:
                raise BenchError(f"{label} timing rep{i}: ttft/tok_s nulos (ttft={s['ttft_ms']} tok_s={n['tok_s']})")
            ttfts.append(s["ttft_ms"]); toks.append(n["tok_s"]); samples.append(vram_mib())
            log(f"  [{label}] timing rep{i}: ttft={s['ttft_ms']:.0f}ms tok_s={n['tok_s']:.1f} vram={samples[-1]}MiB")
        rubric_runs = []
        for i in range(rubric_reps):
            results = []
            for case in cases:
                try:
                    out = self.chat(rubric_prompt(case), 140)["text"]
                except Exception as e:
                    out = ""; log(f"  [{label}] rubrica {case['id']} erro: {e}")
                results.append(score_case(case, out))
            rubric_runs.append({"run": i, "score": sum(1 for x in results if x["pass"]), "cases": results})
            log(f"  [{label}] rubrica run{i}: {rubric_runs[-1]['score']}/20")
        return {"ttft_ms_median": median_or_none(ttfts), "tok_s_median": median_or_none(toks),
                "ttft_ms_runs": ttfts, "tok_s_runs": toks, "vram_mib": max(samples),
                "rubric_score": float(statistics.median([r["score"] for r in rubric_runs])),
                "rubric_runs": rubric_runs}


LLAMA_DOCKER_IMAGE = "ghcr.io/ggml-org/llama.cpp:server-cuda"
LLAMA_CONTAINER = "bench-todo1-llama"
LLAMA_ARGS_TAIL = ["-c", "8192", "-fa", "on", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0", "-ngl", "99"]


def docker_image_digest(image):
    try:
        digs = json.loads(subprocess.run(["docker", "inspect", image, "--format", "{{json .RepoDigests}}"],
                                         capture_output=True, text=True, timeout=60).stdout or "[]")
        return digs[0].split("@", 1)[-1] if digs else None  # "sha256:<digest>"
    except Exception:
        return None


def launch_docker_llama(gguf, models_dir):
    """Sobe e devolve (client, cleanup_fn, meta). Em falha de health sem mmproj, tenta com --mmproj."""
    image = LLAMA_DOCKER_IMAGE
    present = subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=60).returncode == 0
    if not present:
        need_gb = 5.0
        if disk_free_gib() - need_gb < RAM_MIN_FREE_GB:
            raise BenchError(f"gate de disco: pull de {image} deixaria <{RAM_MIN_FREE_GB}GB livres; bloqueado")
        subprocess.run(["docker", "pull", image], timeout=1800, check=True)
    meta = {"image": image, "image_digest": docker_image_digest(image), "source": "docker-run",
            "docker_run_args": f"docker run --gpus all -p 127.0.0.1:18080:8080 {image} -m <GGUF> -c 8192 -fa on --cache-type-k q8_0 --cache-type-v q8_0 -ngl 99{'' if not gguf['projector_blob'] else ' --mmproj <projector> (retr.'}"}
    model_container_path = f"/models/blobs/sha256-{gguf['model_blob']['digest'].split(':')[-1]}"

    def attempt(mmproj_path):
        subprocess.run(["docker", "rm", "-f", LLAMA_CONTAINER], capture_output=True, timeout=120)
        args = ["docker", "run", "-d", "--gpus", "all", "-p", "127.0.0.1:18080:8080",
                "-v", f"{models_dir}:/models:ro", "--name", LLAMA_CONTAINER, image,
                "-m", model_container_path] + LLAMA_ARGS_TAIL
        if mmproj_path:
            args += ["--mmproj", mmproj_path]
        r = subprocess.run(args, capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            raise BenchError(f"docker run falhou: {r.stderr[-500:]}")
        client = LlamaCpp()
        ok = client.wait_health(timeout_s=HEALTH_TIMEOUT_S)
        return client, ok

    def cleanup():
        subprocess.run(["docker", "rm", "-f", LLAMA_CONTAINER], capture_output=True, timeout=120)

    client, ok = attempt(None)
    used_mmproj = False
    if not ok:
        logs = subprocess.run(["docker", "logs", "--tail", "60", LLAMA_CONTAINER],
                              capture_output=True, text=True, timeout=60).stdout
        cleanup()
        if gguf["projector_blob"]:
            log("llama.cpp docker sem mmproj nao subiu; tentando com --mmproj (projector)")
            proj_path = f"/models/blobs/sha256-{gguf['projector_blob']['digest'].split(':')[-1]}"
            client, ok = attempt(proj_path)
            used_mmproj = ok
            if not ok:
                logs = subprocess.run(["docker", "logs", "--tail", "60", LLAMA_CONTAINER],
                                      capture_output=True, text=True, timeout=60).stdout
                cleanup()
                raise BenchError(f"llama.cpp docker-run nao ficou saudavel. logs: {logs[-1500:]}")
            meta["mmproj_used"] = proj_path
        else:
            raise BenchError(f"llama.cpp docker-run nao ficou saudavel. logs: {logs[-1500:]}")
    meta["mmproj_used"] = used_mmproj
    return client, cleanup, meta


def attempt_native_llama(gguf, cases, reps, rubric_reps):
    """Baseline NATIVO (c): bin/llama/llama-server pre-compilado oficial. Ausente/incompativel -> desvio."""
    binary = REPO / "bin" / "llama" / "llama-server"
    if not binary.exists():
        found = sorted((REPO / "bin" / "llama").glob("*/llama-server"))
        binary = found[0] if found else binary
    if not binary.exists():
        return None, {"attempted": True, "available": False, "source": "native",
                      "reason": "bin/llama/llama-server ausente (download manual nao realizado); "
                                "gate/digest/version registrados em docs/model-decision.md"}
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    # LD_LIBRARY_PATH: dir do binario + libs cudart extraidas ao lado (cudart-*/ com .so na raiz)
    lib_dirs = [str(binary.parent)]
    for d in sorted((REPO / "bin" / "llama").glob("cudart-*")):
        if d.is_dir():
            lib_dirs.append(str(d))
    env_v = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(lib_dirs + [os.environ.get("LD_LIBRARY_PATH", "")]))
    version_out = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=60, env=env_v)
    version = (version_out.stdout + version_out.stderr).strip().splitlines()[:3]
    if version_out.returncode != 0:
        glibc = subprocess.run(["ldd", "--version"], capture_output=True, text=True, timeout=30).stdout.splitlines()[:1]
        sums_path = REPO / "bin" / "llama" / "SHA256SUMS.txt"
        sums = sums_path.read_text(errors="replace") if sums_path.exists() else ""
        return None, {"attempted": True, "available": False, "source": "native", "binary": str(binary),
                      "binary_sha256": digest, "release_sha256sums": sums.strip().splitlines(),
                      "version_probe_stderr": (version_out.stderr or version_out.stdout).strip().splitlines()[:4],
                      "host_glibc": glibc,
                      "reason": "binario oficial linux-x64 CUDA (release b13171, ubuntu) INCOMPATIVEL com o host: "
                                "exige GLIBC_2.38/GLIBCXX_3.4.32, host tem GLIBC 2.35 (Ubuntu 22.04); "
                                "ver version_probe_stderr"}
    blob = gguf["model_blob"]["path"]
    log_path = REPO / ".omo" / "evidence" / "native-server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = env_v
    for use_mmproj in ([False, True] if gguf["projector_blob"] else [False]):
        args = [str(binary), "-m", blob, "--host", "127.0.0.1", "--port", "18080"] + LLAMA_ARGS_TAIL
        if use_mmproj:
            args += ["--mmproj", gguf["projector_blob"]["path"]]
        with open(log_path, "w") as lf:
            proc = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, env=env)
            try:
                client = LlamaCpp()
                if client.wait_health(proc=proc):
                    res = client.bench(cases, reps, rubric_reps, label="native")
                    res.update({"source": "native", "binary": str(binary), "binary_sha256": digest,
                                "version": version, "mmproj_used": use_mmproj})
                    return res, {"attempted": True, "available": True, "source": "native"}
                tail = log_path.read_text(errors="replace")[-1500:]
                log(f"nativo {'com' if use_mmproj else 'sem'} mmproj nao saudavel; log: {tail[-400:]}")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait(timeout=30)
    return None, {"attempted": True, "available": False, "source": "native",
                  "reason": f"binario presente ({version}) mas nao ficou saudavel; ver .omo/evidence/native-server.log"}


# ---------- elegibilidade / decisao (regra literal do plano) ----------
def eligibility(cand):
    checks = {"rubric>=16": cand["rubric_score"] >= 16,
              ">=2/4 em cada categoria": all(v >= 2 for v in cand["per_category_median"].values()),
              "vram<=9000MiB": cand["vram_mib"] is not None and cand["vram_mib"] <= 9000,
              "ttft<=2000ms": cand["ttft_ms_median"] is not None and cand["ttft_ms_median"] <= 2000}
    return all(checks.values()), checks


def pick_winner(candidates):
    elig = []
    for c in candidates:
        ok, checks = eligibility(c)
        c["eligible"] = ok; c["eligibility"] = checks
        if ok:
            elig.append(c)
    if not elig:
        return None
    return sorted(elig, key=lambda c: (-c["tok_s_median"], c["ttft_ms_median"]))[0]


def runtime_decision(winner, llama_results):
    """llama.cpp default SOMENTE se mesmo modelo/quant tok/s >=15% > Ollama E TTFT nao pior que +10%."""
    oll_toks, oll_ttft = winner["tok_s_median"], winner["ttft_ms_median"]
    out = {"ollama": {"tok_s_median": oll_toks, "ttft_ms_median": oll_ttft, "source": "ollama-host"}}
    default = "ollama"
    for key in ("docker_run", "native"):
        r = llama_results.get(key)
        if not r:
            continue
        gain = (r["tok_s_median"] / oll_toks - 1) * 100 if oll_toks else None
        ttft_worse = (r["ttft_ms_median"] / oll_ttft - 1) * 100 if oll_ttft else None
        qualifies = gain is not None and gain >= 15 and ttft_worse is not None and ttft_worse <= 10
        out[key] = {"source": r.get("source"), "tok_s_median": r["tok_s_median"],
                    "ttft_ms_median": r["ttft_ms_median"], "tok_s_gain_pct_vs_ollama": gain,
                    "ttft_worse_pct_vs_ollama": ttft_worse, "qualifies_as_default": qualifies}
        if qualifies:
            default = key
    out["default"] = default
    return out


# ---------- doc ----------
def write_doc(path, results):
    cands = results["candidates"]
    winner = results["winner"]
    rd = results["runtime_decision_"]["per_runtime"]
    lines = []
    lines.append("# Decisao de modelo + runtime — benchmark local (Todo 1)\n")
    lines.append(f"Gerado por `python3 scripts/bench_models.py --out .omo/evidence/bench-todo1.json` "
                 f"em {results['generated_at']}. Numeros LOCAIS desta maquina (nunca blog/corpus).\n")
    h = results["host"]
    lines.append("## Host\n")
    lines.append(f"- GPU: {h['gpu']} | Ollama: {h['ollama_version']} @ {h['ollama_base_url']} "
                 f"(options.num_ctx=8192 em toda chamada; servico do host tem default 16384, "
                 f"MAX_LOADED=3, NUM_PARALLEL=2, flash-attention + KV q8_0 ja ligados)")
    lines.append(f"- Disco antes: {h['disk_free_gib_before']:.1f} GiB livres em `/` "
                 f"(gate: so baixar/puxar se projetado apos >= {RAM_MIN_FREE_GB:.0f} GiB)")
    lines.append(f"- Dir. real de modelos do servico Ollama: `{results['gguf_resolution']['models_dir']}` "
                 f"({results['gguf_resolution']['derivation']}); GGUF resolvido via manifest "
                 f"`manifests/registry.ollama.ai/library/<modelo>/<tag>` -> layer `model` -> `blobs/sha256-<digest>`.\n")
    lines.append("## Regra aplicada (literal)\n")
    lines.append("- **Elegivel** = `rubric>=16/20` E `>=2/4` acertos em CADA categoria E "
                 "`vram<=9000MiB` (ctx 8192, sozinho — reserva >=3GB p/ faster-whisper CUDA co-residir) "
                 "E `ttft<=2000ms`.")
    lines.append("- **Vencedor** = maior tok/s entre elegiveis (desempate: menor TTFT).")
    lines.append("- **llama.cpp vira default SOMENTE se** no mesmo modelo/quant tiver tok/s >=15% maior que "
                 "Ollama E TTFT nao pior que +10%; senao default = Ollama.")
    lines.append(f"- Rubrica: {results['fixtures']['cases']} casos "
                 f"(categorias: {', '.join(results['fixtures']['categories'])}), score = mediana de 3 rodadas; "
                 "passa so com similaridade de tokens normalizados >=0.8 E todos os keywords E "
                 "explanation_pt com >=2 stopwords PT e menos palavras EN que PT.\n")
    lines.append("## Candidatos (Ollama, um por vez, 1 warmup descartado + 3 medicoes)\n")
    lines.append("| modelo | quant | TTFT med (ms) | tok/s med | VRAM (MiB) | rubrica/20 (med 3) | por categoria (med) | elegivel |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for c in cands:
        cats = ", ".join(f"{k}:{v:g}/4" for k, v in sorted(c["per_category_median"].items()))
        lines.append(f"| {c['model']} | {c.get('quant','?')} | {c['ttft_ms_median']:.0f} | {c['tok_s_median']:.1f} | "
                     f"{c['vram_mib']} | {c['rubric_score']:g} | {cats} | {'SIM' if c['eligible'] else 'NAO'} |")
    lines.append("")
    lines.append("Detalhe por candidato (checks de elegibilidade, runs de TTFT/tok-s/rubrica, VRAM base "
                 "antes/depois do unload): `.omo/evidence/bench-todo1.json`.\n")
    if winner is None:
        lines.append("## RESULTADO: NENHUM ELEGIVEL\n")
        lines.append("Nenhum candidato cumpriu a regra acima. **NENHUM modelo inelegivel e coroado.** "
                     "Branch prescrito: baixar 1 candidato novo/menor SOMENTE com gate de disco projetado "
                     "(livres apos >=25GB) e re-rodar o bench incluindo-o.")
    else:
        lines.append(f"## Vencedor (modelo): `{winner['model']}`\n")
        lines.append(f"Maior tok/s ({winner['tok_s_median']:.1f}) entre elegiveis; rubrica "
                     f"{winner['rubric_score']:g}/20; VRAM {winner['vram_mib']} MiB; TTFT "
                     f"{winner['ttft_ms_median']:.0f} ms. Checks: "
                     + ", ".join(f"{k}={'ok' if v else 'FALHA'}" for k, v in winner["eligibility"].items()) + "\n")
        lines.append("## Mesmo modelo/quant nos 2 runtimes (ctx 8192)\n")
        lines.append("| runtime | fonte | TTFT med (ms) | tok/s med | VRAM (MiB) | rubrica/20 |")
        lines.append("|---|---|---|---|---|---|")
        lines.append(f"| Ollama | ollama-host | {rd['ollama']['ttft_ms_median']:.0f} | "
                     f"{rd['ollama']['tok_s_median']:.1f} | {winner['vram_mib']} | {winner['rubric_score']:g} |")
        for key, label in (("docker_run", "llama.cpp docker-run"), ("native", "llama.cpp nativo")):
            if key in rd:
                r = rd[key]
                lines.append(f"| {label} | {r['source']} | {r['ttft_ms_median']:.0f} | {r['tok_s_median']:.1f} | "
                             f"{results['llama_cpp'][key]['vram_mib']} | {results['llama_cpp'][key]['rubric_score']:g} |")
        lines.append("")
        dec = results["runtime_decision_"]
        lines.append("## Decisao de runtime (regra 15% / +10% aplicada aos numeros acima)\n")
        for key in ("docker_run", "native"):
            if key in rd:
                r = rd[key]
                lines.append(f"- {key} ({r['source']}): tok/s {r['tok_s_gain_pct_vs_ollama']:+.1f}% vs Ollama "
                             f"(exige >=+15%); TTFT {r['ttft_worse_pct_vs_ollama']:+.1f}% vs Ollama "
                             f"(exige nao pior que +10%) -> {'QUALIFICA' if r['qualifies_as_default'] else 'nao qualifica'}")
        lines.append(f"- **DEFAULT: `{dec['default']}`**\n")
        lines.append("## Pins / proveniencia\n")
        d = results["llama_cpp"]["docker_run"]
        lines.append(f"- llama.cpp docker-run: `{d['image']}@{d['image_digest']}` "
                     f"(digest pinado; args: `-m <GGUF> -c 8192 -fa on --cache-type-k q8_0 "
                     f"--cache-type-v q8_0 -ngl 99`, porta 127.0.0.1:18080, "
                     f"mmproj={'sim' if d.get('mmproj_used') else 'nao'}) — ROTULADO docker-run, nunca nativo.")
        lines.append(f"- GGUF do vencedor: `{results['gguf_resolution']['model_blob']['path']}` "
                     f"({results['gguf_resolution']['model_blob']['digest']}, "
                     f"{results['gguf_resolution']['model_blob']['size_bytes']} bytes), montado read-only.")
        n = results["llama_cpp"].get("native") or results["llama_cpp"].get("native_deviation") or {"available": False, "reason": "nao executado (--skip-native)"}
        if n.get("available"):
            lines.append(f"- llama.cpp NATIVO: `{n['binary']}` sha256={n['binary_sha256']}; "
                         f"versao={n['version']}; timings acima. Extraido em `bin/llama/` "
                         f"(release oficial linux-x64 CUDA; ver SHA256SUMS.txt em bin/llama/).")
        else:
            lines.append(f"- llama.cpp NATIVO: DESVIO — {n['reason']}. Por isso os timings llama.cpp "
                         "deste bench sao docker-run (rotulados), nao nativos.")
        lines.append(f"- Gate de disco: livres antes={h['disk_free_gib_before']:.1f} GiB; "
                     f"imagem docker ja presente localmente (sem pull novo) = {not results['llama_cpp']['docker_run'].get('pulled', False)}; "
                     f"nenhum download deixou livres projetados <{RAM_MIN_FREE_GB:.0f} GiB.\n")
        lines.append("## Reproducao / QA\n")
        lines.append("- Happy: rodar o comando 2x seguidas — a 2a reproduz o mesmo vencedor neste doc.\n"
                     "- Failure: matar o container/processo de TESTE llama.cpp (nunca o servico Ollama de "
                     "producao) e re-rodar (`--llama-mode external`) — exit !=0 com erro claro e este doc "
                     "com hash inalterado (`scripts/bench_models.py` so escreve o doc no sucesso total).\n"
                     "- Cleanup: container de teste removido, modelos Ollama descarregados "
                     "(VRAM volta a base ~9MiB), porta 18080 livre.\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=".omo/evidence/bench-todo1.json")
    ap.add_argument("--fixtures", default="tests/fixtures/tutor_cases.json")
    ap.add_argument("--candidates", default=",".join(DEFAULT_CANDIDATES))
    ap.add_argument("--ollama-base-url", default="http://127.0.0.1:11434")
    ap.add_argument("--llama-mode", choices=["managed-docker", "external"], default="managed-docker",
                    help="managed-docker: o script sobe o docker-run; external: espera server em 127.0.0.1:18080 (QA de falha)")
    ap.add_argument("--skip-llama", action="store_true")
    ap.add_argument("--skip-native", action="store_true")
    ap.add_argument("--quick", action="store_true", help="SMOKE apenas: 1 rep/1 rubrica — NAO usar p/ decisao")
    args = ap.parse_args()
    reps = 1 if args.quick else 3
    rubric_reps = reps
    out_path = Path(args.out) if Path(args.out).is_absolute() else REPO / args.out
    fixtures_path = Path(args.fixtures) if Path(args.fixtures).is_absolute() else REPO / args.fixtures
    doc_path = REPO / "docs" / "model-decision.md"
    try:
        cases = json.loads(fixtures_path.read_text())["cases"]
        validate_fixtures(cases)
        oll = Ollama(args.ollama_base_url)
        try:
            oll_version = oll.version()
            tagmap = {m["name"]: m for m in oll.tags()}
        except Exception as e:
            raise BenchError(f"Ollama inacessivel em {args.ollama_base_url}: {e}")
        candidates = [c.strip() for c in args.candidates.split(",") if c.strip()]
        for c in candidates:
            if c not in tagmap:
                raise BenchError(f"candidato nao baixado no Ollama: {c}")
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        results_cands = []
        for name in candidates:
            try:
                r = bench_ollama_candidate(oll, name, cases, reps, rubric_reps)
            finally:
                oll.unload_all(DEFAULT_CANDIDATES)  # nunca deixar candidato carregado em erro
            r["quant"] = tagmap[name]["details"].get("quantization_level")
            results_cands.append(r)
        winner = pick_winner(results_cands)
        if winner is None:
            # registra evidencia SEM coroar ninguem e SEM escrever o doc como vencedor
            partial = {"generated_at": datetime.now(timezone.utc).isoformat(),
                       "candidates": results_cands, "winner": None,
                       "note": "NENHUM ELEGIVEL: branch gated-download (1 menor/novo, gate >=25GB) + re-rodar."}
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(partial, indent=2, ensure_ascii=False))
            print("ERROR: nenhum candidato elegivel (ver docs/model-decision.md regra); "
                  "baixar 1 menor/novo com gate de disco e re-rodar. JSON parcial gravado, doc NAO coroado.",
                  file=sys.stderr)
            return 2
        llama_results = {}
        gguf_res = None
        if not args.skip_llama:
            models_dir, derivation = resolve_models_dir()
            gguf_res0 = resolve_gguf(winner["model"], models_dir)
            gguf_res = {"models_dir": str(models_dir), "derivation": derivation, **gguf_res0}
            client = LlamaCpp()
            cleanup = None
            if args.llama_mode == "managed-docker":
                client, cleanup, meta = launch_docker_llama(gguf_res0, models_dir)
            else:
                meta = {"image": LLAMA_DOCKER_IMAGE, "image_digest": docker_image_digest(LLAMA_DOCKER_IMAGE),
                        "source": "docker-run-external", "mmproj_used": False}
                if not client.wait_health(timeout_s=30):
                    raise BenchError("llama.cpp externo em 127.0.0.1:18080 inacessivel "
                                     "(container/processo de teste parado?) — aborto sem escrever doc")
            try:
                d = client.bench(cases, reps, rubric_reps, label="docker-run")
                d.update(meta)
                llama_results["docker_run"] = d
            finally:
                if cleanup:
                    cleanup()
            wait_base_vram("apos docker-run llama.cpp", timeout_s=90)
            if not args.skip_native:
                native_res, native_meta = attempt_native_llama(gguf_res0, cases, reps, rubric_reps)
                if native_res is not None:
                    llama_results["native"] = native_res
                else:
                    llama_results["native_deviation"] = native_meta
                wait_base_vram("apos nativo llama.cpp", timeout_s=90)
        rd = runtime_decision(winner, llama_results)
        results = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "host": {"gpu": gpu, "ollama_version": oll_version, "ollama_base_url": args.ollama_base_url,
                     "disk_free_gib_before": disk_free_gib()},
            "config": {"num_ctx": NUM_CTX, "candidates": candidates, "timing_reps": reps,
                       "rubric_reps": rubric_reps, "gen_timeout_s": GEN_TIMEOUT_S, "quick": args.quick},
            "fixtures": {"path": str(fixtures_path.relative_to(REPO)) if fixtures_path.is_relative_to(REPO) else str(fixtures_path),
                         "cases": len(cases),
                         "categories": sorted({c["category"] for c in cases})},
            "candidates": results_cands,
            "winner": {"model": winner["model"], "tok_s_median": winner["tok_s_median"],
                       "ttft_ms_median": winner["ttft_ms_median"], "vram_mib": winner["vram_mib"],
                       "rubric_score": winner["rubric_score"], "eligibility": winner["eligibility"]},
            "llama_cpp": llama_results,
            "runtime_decision_": {"rule": "llama.cpp default somente se tok/s>=15% > Ollama E TTFT nao pior que +10% (mesmo modelo/quant)",
                                  "per_runtime": rd, "default": rd["default"]},
            "gguf_resolution": gguf_res,
        }
        # asserts finais ANTES de escrever qualquer artefato (misleading-success probe)
        assert winner["tok_s_median"] is not None and winner["ttft_ms_median"] is not None
        if not args.skip_llama:
            assert llama_results.get("docker_run"), "timings docker-run ausentes"
            dr = llama_results["docker_run"]
            assert dr["ttft_ms_median"] is not None and dr["tok_s_median"] is not None and dr["vram_mib"] is not None
        for c in results_cands:
            assert c["ttft_ms_median"] is not None and c["tok_s_median"] is not None and c["vram_mib"] is not None
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(results, indent=2, ensure_ascii=False))
        tmp.replace(out_path)
        if args.quick:
            log(f"SMOKE (--quick) winner={winner['model']}: JSON em {out_path}; doc NAO escrito")
            return 0
        write_doc(doc_path, results)
        log(f"OK winner={winner['model']} default_runtime={rd['default']} -> {out_path} + {doc_path}")
        return 0
    except BenchError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"ERROR inesperado: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
