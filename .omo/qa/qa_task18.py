"""QA manual do todo 18 (Playwright) — placement single-source, autoplay,
hashes (#revisao/#pratica) e service worker.

Roda o backend REAL (uvicorn, na MESMA processo, para injetar o engine
de TTS falso que escreve wav de verdade) contra um DB TEMPORARIO e o
mock LLM (`tests/mock_llm_server.py`) — NUNCA o Ollama de producao.
Nenhuma porta de producao e' tocada (porta efemera do uvicorn).

Cenarios:
  1. placement: a API devolve 8 itens e a tela mostra 8 (fonte unica).
  2. gloss PT-BR visivel em cada enunciado (regra 19: nao revela a
     resposta).
  3. autoplay OFF na voz continua -> ZERO requisicoes de TTS ate o
     clique EXPLICITO de ouvir (contador de requests).
  4. autoplay ON na voz continua -> a chamada existe (comportamento
     antigo preservado).
  5. /plano#revisao abre o painel SRS; /plano#pratica abre a pratica.
  6. service worker: CacheStorage NAO recebe resposta de /api/.

Uso:
    python3 .omo/evidence/plano-estudo-real/qa_task18.py
"""

import importlib.util
import json
import math
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "mock_llm_server", REPO_ROOT / "tests" / "mock_llm_server.py"
)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

RESULTS = []


def check(nome, ok, detalhe=""):
    RESULTS.append((nome, bool(ok), detalhe))
    print(
        f"{'PASS' if ok else 'FALHA'} :: {nome}" + (f" :: {detalhe}" if detalhe else ""),
        flush=True,
    )
    return bool(ok)


class FakeKokoroEngine:
    """Kokoro falso: escreve wav real (mesma superficie do engine true)."""

    def synthesise(self, text, lang, voice, out_path):
        rate = 24000
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate // 2)
        )
        with wave.open(out_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(frames)

    synthesize = synthesise


def porta_livre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def esper_porta(porta, timeout=40):
    limite = time.time() + timeout
    while time.time() < limite:
        try:
            with socket.create_connection(("127.0.0.1", porta), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def main():
    run_root = Path(tempfile.mkdtemp(prefix="qa-task18-"))
    db_path = run_root / "qa.db"
    porta = porta_livre()

    # --- mock LLM (o Ollama real NUNCA e' chamado) ---
    llm_server, llm_url = mock_llm_server.start_mock_llm(mode="valid")
    print(f"mock LLM em {llm_url}", flush=True)

    os.environ["DB_PATH"] = str(db_path)
    os.environ["LLM_BASE_URL"] = llm_url
    os.environ["TUTOR_MODEL"] = "mock-model"
    os.environ["LLM_WARMUP"] = "0"
    os.environ["ALLOW_REGISTRATION"] = "1"
    os.environ["TTS_CACHE_DIR"] = str(run_root / "tts-cache")
    os.environ.pop("TTS_ENABLED", None)

    import uvicorn

    from app import tts
    from app.main import app as fastapi_app

    tts._engine = FakeKokoroEngine()

    config = uvicorn.Config(
        fastapi_app, host="127.0.0.1", port=porta, log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        if not esper_porta(porta):
            print("SERVIDOR NAO SUBIU", flush=True)
            return 1
        base = f"http://127.0.0.1:{porta}"
        print(f"backend em {base}", flush=True)

        with sync_playwright() as p:
            browser = p.chromium.launch(args=[
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                "--autoplay-policy=no-user-gesture-required",
            ])
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      permissions=["microphone"])
            page = ctx.new_page()

            tts_calls = []

            def on_request(req):
                if "/api/tts" in req.url:
                    tts_calls.append(req.url)

            page.on("request", on_request)

            def conta_tts():
                return len(tts_calls)

            def conta_tts_reply():
                return len([u for u in tts_calls if "/api/tts/reply" in u])

            # ---------- registro + onboarding ----------
            resp = ctx.request.post(
                base + "/api/auth/register",
                data=json.dumps({"nome": "Ana", "email": "ana@qa.local",
                                 "senha": "senha-forte-1"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA registro do aluno", resp.status == 201, f"HTTP {resp.status}")
            resp = ctx.request.post(
                base + "/api/learning/onboarding",
                data=json.dumps({"display_name": "Ana", "goal": "viagem",
                                 "familiarity": "um_pouco", "pt_support": 1,
                                 "tutor_style": "acolhedora", "onboarding_done": True,
                                 "conversation_mode": "aprender"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA onboarding concluido", resp.status == 200, f"HTTP {resp.status}")

            # ---------- (1)(2) placement: fonte unica + gloss ----------
            resp = ctx.request.get(base + "/api/learning/placement/tasks")
            tarefas = resp.json()
            check("QA (1) API devolve 8 tarefas de placement",
                  resp.status == 200 and len(tarefas) == 8,
                  f"HTTP {resp.status}, {len(tarefas)} itens")

            page.goto(base + "/plano#placement", wait_until="networkidle")
            page.wait_for_selector("#form-placement [data-task-id]", timeout=15000)
            campos = page.query_selector_all("#form-placement [data-task-id]")
            check("QA (1) tela mostra os 8 campos de placement",
                  len(campos) == 8, f"{len(campos)} campos")

            ids_tela = [c.get_attribute("data-task-id") for c in campos]
            ids_api = [t["id"] for t in tarefas]
            check("QA (1) os ids da tela batem com os da API",
                  ids_tela == ids_api, f"{ids_tela} vs {ids_api}")

            gloses = page.query_selector_all("#form-placement [data-gloss-task-id]")
            textos_gloss = [g.inner_text().strip() for g in gloses]
            check("QA (2) gloss PT-BR visivel nas 8 perguntas",
                  len(gloses) == 8 and all(t for t in textos_gloss),
                  f"{len(gloses)} glosses: {textos_gloss[:1]}")

            gab = {t["id"]: t for t in json.loads(
                (REPO_ROOT / "app" / "curriculum.json").read_text(encoding="utf-8")
            )["placement"]}
            vazamento = []
            for g in gloses:
                gid = g.get_attribute("data-gloss-task-id")
                txt = g.inner_text().casefold()
                task = gab[gid]
                termos = list(task.get("options") or []) + list(task.get("keywords") or [])
                for termo in termos:
                    if re.search(r"(?<!\w)" + re.escape(termo.casefold()) + r"(?!\w)", txt):
                        vazamento.append((gid, termo))
            check("QA (2) gloss nao revela a resposta (regra 19)",
                  not vazamento, f"vazamentos: {vazamento}")

            # ---------- (3)(4) autoplay na voz continua ----------
            # A voz continua abre um turno de abertura (chat + render do
            # balao). E' esse caminho que decide se fala sozinho.
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#autoplay-toggle", timeout=15000)
            page.uncheck("#autoplay-toggle")
            time.sleep(0.3)
            tts_calls.clear()

            page.click("#btn-voz-iniciar")
            page.wait_for_selector(".balao-tutor", timeout=20000)
            page.wait_for_timeout(2000)
            off_tts = conta_tts()
            off_reply = conta_tts_reply()
            check("QA (3) autoplay OFF: ZERO requisicoes de TTS na voz continua",
                  off_tts == 0 and off_reply == 0,
                  f"/api/tts={off_tts} /api/tts/reply={off_reply}")

            # o botao explicito de ouvir continua disponivel
            botoes_ouvir = page.query_selector_all(".balao-tutor button")
            rotulos = [b.inner_text().strip() for b in botoes_ouvir]
            check("QA (3) botao explicito de ouvir disponivel",
                  any("Ouvir" in r for r in rotulos), f"{rotulos}")

            # clique EXPLICITO de ouvir -> a chamada acontece
            for b in botoes_ouvir:
                if "Ouvir" in b.inner_text():
                    b.click()
                    break
            page.wait_for_timeout(2500)
            depois = conta_tts()
            check("QA (3) clique explicito de ouvir DISPARA a chamada de TTS",
                  depois > off_tts, f"{off_tts} -> {depois}")

            # autoplay ON: a voz continua fala sozinha (comportamento antigo)
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#autoplay-toggle", timeout=15000)
            page.check("#autoplay-toggle")
            time.sleep(0.3)
            tts_calls.clear()
            page.click("#btn-voz-iniciar")
            page.wait_for_selector(".balao-tutor", timeout=20000)
            page.wait_for_timeout(2500)
            on_tts = conta_tts()
            check("QA (4) autoplay ON: a voz continua chama o TTS",
                  on_tts >= 1, f"{on_tts} requisicoes de TTS")

            # ---------- (5) hashes ----------
            page.goto(base + "/plano#revisao", wait_until="networkidle")
            page.wait_for_timeout(2500)
            srs_visivel = page.eval_on_selector(
                "#srs-painel", "el => !el.classList.contains('oculto')"
            )
            check("QA (5) /plano#revisao abre o painel SRS", srs_visivel)

            page.goto(base + "/plano#pratica", wait_until="networkidle")
            page.wait_for_timeout(2500)
            pratica_visivel = page.eval_on_selector(
                "#pratica-painel", "el => !el.classList.contains('oculto')"
            )
            check("QA (5) /plano#pratica abre a pratica", pratica_visivel)

            # ---------- (6) service worker: CacheStorage sem /api/ ----------
            page.goto(base + "/", wait_until="networkidle")
            page.wait_for_timeout(2500)
            sw_ok = page.evaluate("""async () => {
                if (!('serviceWorker' in navigator)) return {ok:false, motivo:'sem sw'};
                const regs = await navigator.serviceWorker.getRegistrations();
                return {ok: regs.length > 0, n: regs.length};
            }""")
            caches_info = page.evaluate("""async () => {
                if (!('caches' in window)) return {ok:false, motivo:'sem cacheStorage'};
                const nomes = await caches.keys();
                const entradas = [];
                for (const nome of nomes) {
                    const cache = await caches.open(nome);
                    const reqs = await cache.keys();
                    for (const r of reqs) entradas.push(r.url);
                }
                return {ok:true, nomes, entradas};
            }""")
            api_no_cache = [u for u in caches_info.get("entradas", []) if "/api/" in u]
            check("QA (6) CacheStorage NAO tem resposta de /api/",
                  caches_info.get("ok") and not api_no_cache,
                  f"entradas={caches_info.get('entradas', [])[:8]} api={api_no_cache}")
            check("QA (6) service worker registrado", sw_ok.get("ok"), str(sw_ok))

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        llm_server.shutdown()
        llm_server.server_close()
        import shutil
        shutil.rmtree(run_root, ignore_errors=True)

    falhas = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n=== QA todo 18: {len(RESULTS) - len(falhas)}/{len(RESULTS)} ok ===")
    if falhas:
        print("FALHAS: " + ", ".join(falhas))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
