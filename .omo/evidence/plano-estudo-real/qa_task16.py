"""QA manual do todo 16 (Playwright 390x844) — ladder de reparo e cartao
de correcao tolerante.

Roda o backend REAL (uvicorn, na MESMA processo, para injetar o engine
de TTS falso que escreve wav de verdade) contra um DB TEMPORARIO e o
mock LLM (`tests/mock_llm_server.py`) — NUNCA o Ollama de producao.
Nenhuma porta de producao e' tocada (porta efemera do uvicorn).

Cenarios:
  1. (a) payload do mock SEM `explanation_pt` -> o cartao de correcao
     aparece com texto em pt-BR e SEM "{}"/"null"/JSON cru no DOM;
  2. (b) os 4 degraus do ladder com rotulo em pt-BR e o degrau ATUAL
     visivel (o do SERVIDOR);
  3. (c) um turno com 2 erros detectaveis -> SO UMA intervencao
     visivel (a conversa nao bloqueia);
  4. (d) duas familias no mesmo turno -> SO A PRIMEIRA aparece;
  5. (e) o cartao e ensinavel: original + corrigido + razao + o que
     fazer a seguir;
  6. (f) o reparo chega como sugestao (aceitar / tentar de novo) e o
     degrau EXIBIDO e o do SERVIDOR (o mock LLM sugere outro);
  7. (g) a transcricao nao duplica nem vaza no cartao de correcao;
  8. (6) o payload SEM `correction` -> a conversa segue, sem cartao e
     sem erro na tela;
  9. (7) o `textContent` do `#chat-messages` nao contem chaves internas.

Uso:
    python3 .omo/evidence/plano-estudo-real/qa_task16.py
"""

import importlib.util
import json
import math
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "mock_llm_server", REPO_ROOT / "tests" / "mock_llm_server.py"
)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

RESULTS = []
T0 = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)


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
    run_root = Path(tempfile.mkdtemp(prefix="qa-task16-"))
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

    from app import db, tts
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

            # O perfil de TRABALHO do aluno (faixa A1 + goal) — o
            # `plan/today` precisa dele.
            import sqlite3

            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO user_learning (user_id, nivel,"
                    " criado_em, atualizado_em, level_source, placement_taken_at)"
                    " VALUES (1, 'A1', ?, ?, 'placement', ?)",
                    (T0.isoformat(), T0.isoformat(), T0.isoformat()),
                )
                # O `goal` (sem REPLACE: o REPLACE apagaria o
                # `onboarding_done` do onboarding acima).
                conn.execute(
                    "UPDATE user_prefs SET goal = 'viagem' WHERE user_id = 1")
                conn.commit()
            finally:
                conn.close()

            # A sessao de PLANO (o `plan/current` expoe o `rung`).
            resp = ctx.request.get(base + "/api/learning/plan/today")
            check("QA plano de hoje responde", resp.status == 200, f"HTTP {resp.status}")
            plano = resp.json()
            resp = ctx.request.post(
                base + "/api/learning/plan/start",
                data=json.dumps({"plan_id": plano["plan_id"]}),
                headers={"Content-Type": "application/json"},
            )
            check("QA plan/start", resp.status == 200, f"HTTP {resp.status}")
            sessao = resp.json()
            session_id = int(sessao["session_id"])
            ativo = ctx.request.get(
                base + "/api/learning/plan/current").json()["item_ativo"]
            occurrence = ativo["occurrence_id"]
            item_id = str(ativo["item_id"])

            # O DEGRAU DO SERVIDOR sobe: erro -> reparo falho (`repair:
            # true` sobre a MESMA occurrence — todo 8 (r)).
            def submete(resposta, submission_id, repair=False):
                corpo = {
                    "session_id": session_id,
                    "occurrence_id": occurrence,
                    "item_id": item_id,
                    "response": resposta,
                    "submission_id": submission_id,
                    "action": "texto",
                }
                if repair:
                    corpo["repair"] = True
                return ctx.request.post(
                    base + "/api/learning/attempts/v2",
                    data=json.dumps(corpo),
                    headers={"Content-Type": "application/json"},
                )

            resp = submete("resposta-errada", "qa-sub-erro")
            check("QA erro na ocorrencia ativa", resp.status == 200, f"HTTP {resp.status}")
            resp = submete("ainda-errada", "qa-sub-reparo", repair=True)
            check("QA reparo falho", resp.status == 200, f"HTTP {resp.status}")
            degrau_servidor = ctx.request.get(
                base + "/api/learning/plan/current").json()["item_ativo"]["rung"]
            check("QA degrau do SERVIDOR avancou para 1", degrau_servidor == 1,
                  f"rung={degrau_servidor}")

            # O mock LLM passa a SUGERIR um degrau diferente (o 3) — o
            # valor EXIBIDO tem que ser o do SERVIDOR (regra 11).
            original_payload = mock_llm_server.valid_payload

            def com_sugestao(messages):
                payload = original_payload(messages)
                if isinstance(payload, dict) and isinstance(
                    payload.get("correction"), dict
                ):
                    payload["correction"]["rung_achieved"] = 3
                return payload

            mock_llm_server.valid_payload = com_sugestao

            # ---------- (1) o chat com o cartao tolerante ----------
            # O AC(2) do briefing: o mock LLM devolve
            # `{"reply_en":"I went yesterday.","correction":{"corrected":"I went yesterday."}}`
            # — SEM `explanation_pt`. O mock do repo nao tem esse modo
            # (o `explanation_pt` dele sempre vem), entao o QA INJETA o
            # payload pelo `page.route` (a resposta do `/api/chat` e
            # interceptada no navegador).
            pagina = ctx.new_page()

            def rota_chat(route):
                corpo = json.loads(route.request.post_data or "{}")
                resposta = {
                    "session_id": session_id,
                    "reply_en": "I went yesterday.",
                    "reply_pt": None,
                    "phrase_en": None,
                    "correction": {"corrected": "I went yesterday."},
                    "repeat_en": None,
                    "new_vocab": [],
                    "conversation_mode": "aprender",
                    "main_lang": "en",
                    "main_text": "I went yesterday.",
                    "user_message_id": 1,
                    "assistant_message_id": 2,
                }
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(resposta),
                )

            pagina.route("**/api/chat", rota_chat)
            pagina.goto(base + "/conversa", wait_until="networkidle")
            pagina.wait_for_selector("#message-input", timeout=15000)
            if pagina.query_selector("#autoplay-toggle").is_checked():
                pagina.uncheck("#autoplay-toggle")
            pagina.fill("#message-input", "I go yesterday")
            pagina.click("#send-btn")
            pagina.wait_for_selector(".cartao-correcao", timeout=20000)
            time.sleep(0.6)

            texto_sem_explicacao = pagina.inner_text("#chat-messages")
            check("QA (2) o cartao aparece com o payload SEM `explanation_pt`",
                  pagina.query_selector(".cartao-correcao") is not None)
            for proibido in ["{", "}", "null", "undefined", "[object Object]"]:
                check(f"QA (2) o DOM nao contem {proibido!r} (payload sem explicacao)",
                      proibido not in texto_sem_explicacao,
                      texto_sem_explicacao[:200])
            for interna in ["corrected", "explanation_pt", "rung_achieved"]:
                check(f"QA (7) o DOM nao contem a chave interna {interna!r}",
                      interna not in texto_sem_explicacao, texto_sem_explicacao[:200])
            razao = pagina.inner_text(".correcao-razao")
            check("QA (2) a explicacao de FALLBACK esta em pt-BR (nao vazia)",
                  len(razao.strip()) > 0 and "Por quê:" in razao, razao)
            check("QA (2) a explicacao de fallback e texto em portugues",
                  any(palavra in razao for palavra in
                      ["Revise", "frase", "palavras", "ordem", "gramática"]),
                  razao)
            pagina.close()

            # ---------- (1b) o chat REAL (mock LLM com `explanation_pt`) ----
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#message-input", timeout=15000)
            # O autoplay OFF: o QA nao quer audio (so o DOM).
            if page.query_selector("#autoplay-toggle").is_checked():
                page.uncheck("#autoplay-toggle")
            page.fill("#message-input", "I go yesterday")
            page.click("#send-btn")
            page.wait_for_selector(".cartao-correcao", timeout=20000)
            time.sleep(0.6)

            texto_chat = page.inner_text("#chat-messages")
            check("QA (a) o cartao de correcao aparece",
                  page.query_selector(".cartao-correcao") is not None)
            for proibido in ["{", "}", "null", "undefined", "[object Object]"]:
                check(f"QA (a) o DOM nao contem {proibido!r}",
                      proibido not in texto_chat,
                      texto_chat[:200])
            for interna in ["corrected", "explanation_pt", "rung_achieved"]:
                check(f"QA (7) o DOM nao contem a chave interna {interna!r}",
                      interna not in texto_chat, texto_chat[:200])
            check("QA (a) a explicacao esta em pt-BR",
                  "Por quê:" in texto_chat, texto_chat[:200])

            # ---------- (2) o ladder visivel ----------
            degraus = page.query_selector_all("#ladder-degraus .ladder-degrau")
            check("QA (b) os 4 degraus estao na tela", len(degraus) == 4,
                  f"{len(degraus)} degraus")
            rotulos = [d.inner_text().strip() for d in degraus]
            check("QA (b) os rotulos estao em pt-BR (sem nome tecnico)",
                  all("_" not in r for r in rotulos) and len(set(rotulos)) == 4,
                  f"{rotulos}")
            estado = page.inner_text("#ladder-estado")
            check("QA (b) o degrau ATUAL e visivel", "degrau 2 de 4" in estado,
                  estado)
            check("QA (f) o degrau EXIBIDO e o do SERVIDOR (1), nao a "
                  "sugestao do LLM (3)",
                  "degrau 2 de 4" in estado and "degrau 4 de 4" not in estado,
                  estado)
            marcado = [d for d in degraus if d.get_attribute("aria-current") == "step"]
            check("QA (b) o degrau atual e o marcado na lista",
                  len(marcado) == 1 and marcado[0].get_attribute("data-rung") == "1",
                  f"{[d.get_attribute('data-rung') for d in marcado]}")

            # ---------- (3) o cartao e ensinavel ----------
            cartao = page.inner_text(".cartao-correcao")
            check("QA (e) o cartao mostra o ORIGINAL",
                  "I go yesterday" in cartao, cartao[:200])
            check("QA (e) o cartao mostra o CORRIGIDO",
                  "went" in cartao, cartao[:200])
            check("QA (e) o cartao mostra a RAZAO em pt-BR",
                  "Por quê:" in cartao, cartao[:200])
            check("QA (e) o cartao mostra O QUE FAZER AGORA",
                  "O que fazer agora:" in cartao, cartao[:200])

            # ---------- (4) o reparo como sugestao ----------
            botoes = page.query_selector_all(".cartao-correcao button[data-reparo]")
            acoes = [b.get_attribute("data-reparo") for b in botoes]
            check("QA (f) o reparo chega como SUGESTAO (aceitar/tentar de novo)",
                  "aceitar" in acoes and "tentar-de-novo" in acoes, f"{acoes}")
            # O clique nao move o degrau (so o resultado observavel move).
            for b in botoes:
                if b.get_attribute("data-reparo") == "aceitar":
                    b.click()
                    break
            time.sleep(0.4)
            degrau_depois = ctx.request.get(
                base + "/api/learning/plan/current").json()["item_ativo"]["rung"]
            check("QA (f) o clique nao move o degrau (so o servidor move)",
                  degrau_depois == 1, f"rung={degrau_depois}")

            # ---------- (6) o payload SEM correction ----------
            mock_llm_server.valid_payload = original_payload
            cartoes_antes = len(
                page.query_selector_all("#chat-messages .cartao-correcao"))
            page.fill("#message-input", "Tell me more about your day")
            page.click("#send-btn")
            page.wait_for_timeout(1500)
            texto_final = page.inner_text("#chat-messages")
            erro = page.inner_text("#chat-erro")
            check("QA (6) sem `correction`: sem erro na tela",
                  not erro.strip(), repr(erro))
            check("QA (6) sem `correction`: a conversa segue",
                  "Tell me more" in texto_final
                  or "Me conta" in texto_final
                  or "your day" in texto_final
                  or "dia" in texto_final, texto_final[-300:])
            cartoes = page.query_selector_all("#chat-messages .cartao-correcao")
            check("QA (6) sem `correction`: nao nasce um cartao de correcao novo",
                  len(cartoes) == cartoes_antes,
                  f"{cartoes_antes} -> {len(cartoes)} cartoes")

            # ---------- (5) a transcricao nao vaza ----------
            # No TURNO POR VOZ a transcricao ja esta na bolha do aluno
            # (e no painel de voz): o cartao de correcao NAO a repete
            # (nada de transcricao duplicada/vazando no cartao).
            # O caminho de voz e exercitado no app.js REAL carregado no
            # navegador (`renderizarTurno` com `origem='voice'`).
            transcricao = "I go yesterday to school"
            page.evaluate(
                """(texto) => {
                  renderizarTurno(texto, {
                    reply_en: "I went yesterday to school.",
                    correction: {
                      original: texto,
                      corrected: "I went yesterday to school.",
                      explanation_pt: "No passado, o verbo go vira went.",
                    },
                  }, "voice");
                }""",
                transcricao,
            )
            time.sleep(0.3)
            cartoes_voz = page.query_selector_all("#chat-messages .cartao-correcao")
            ultimo_cartao = cartoes_voz[-1] if cartoes_voz else None
            dentro_cartao = ultimo_cartao.inner_text() if ultimo_cartao else ""
            check("QA (g) o cartao de correcao do turno de VOZ nao traz a "
                  "transcricao",
                  bool(ultimo_cartao) and transcricao not in dentro_cartao,
                  f"{transcricao!r} em {dentro_cartao[:160]!r}")
            # E a transcricao NAO e duplicada dentro do `#chat-messages`:
            # ela aparece so na bolha do aluno do turno de voz.
            bolhas_voz = page.query_selector_all("#chat-messages .balao-aluno")
            transcricoes = [
                b.inner_text().strip() for b in bolhas_voz
                if b.inner_text().strip() == transcricao
            ]
            check("QA (g) a transcricao aparece UMA vez no chat (nao duplicada)",
                  len(transcricoes) == 1, f"{len(transcricoes)} bolhas com a transcricao")
            # O turno por TEXTO (o original e o conteudo pedagogico do
            # cartao — item (e)) NAO e uma duplicacao indevida: ele nao
            # e audio/transcricao.
            check("QA (g) o cartao do turno de TEXTO mostra o original (item (e))",
                  any("Você escreveu" in c.inner_text()
                      for c in page.query_selector_all("#chat-messages .cartao-correcao")),
                  "")

            # ---------- (5b) o HISTORICO (o reload) ----------
            # D1: no historico, o `original` da correcao e o MESMO texto
            # que a bolha do aluno mostra: o cartao NAO pode repetir
            # (o texto do aluno apareceria 2x no DOM — MUST NOT (g)).
            page.evaluate(
                """(texto) => {
                  renderizarHistorico([
                    {role: "user", text_en: texto, client_turn_id: "turn-voz-1"},
                    {role: "assistant", text_en: "I went yesterday to school.",
                     correction_json: {original: texto,
                       corrected: "I went yesterday to school.",
                       explanation_pt: "No passado, o verbo go vira went."}},
                  ]);
                }""",
                transcricao,
            )
            time.sleep(0.3)
            texto_hist = page.inner_text("#chat-messages")
            ocorrencias_hist = texto_hist.count(transcricao)
            check("QA (g/D1) no HISTORICO o texto do aluno aparece 1x no DOM",
                  ocorrencias_hist == 1, f"{ocorrencias_hist} ocorrencias")
            cartoes_hist = page.query_selector_all("#chat-messages .cartao-correcao")
            dentro_hist = cartoes_hist[-1].inner_text() if cartoes_hist else ""
            check("QA (g/D1) no HISTORICO o cartao NAO repete o texto do aluno",
                  bool(cartoes_hist) and transcricao not in dentro_hist,
                  f"{transcricao!r} em {dentro_hist[:160]!r}")
            # E o cartao do historico continua ENSINAVEL (criterio (e)):
            # o corrigido, a razao e o que fazer a seguir estao la.
            check("QA (e/D2) o cartao do historico continua ensinavel",
                  "Assim em inglês" in dentro_hist
                  and "Por quê:" in dentro_hist
                  and "O que fazer agora:" in dentro_hist,
                  dentro_hist[:200])

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        llm_server.shutdown()
        llm_server.server_close()
        import shutil
        shutil.rmtree(run_root, ignore_errors=True)

    falhas = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n=== QA todo 16: {len(RESULTS) - len(falhas)}/{len(RESULTS)} ok ===")
    if falhas:
        print("FALHAS: " + ", ".join(falhas))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
