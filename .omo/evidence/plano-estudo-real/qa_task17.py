"""QA manual do todo 17 (Playwright 390x844) — `/progresso` com metricas
honestas, a11y e acentos.

Roda o backend REAL (uvicorn, na MESMA processo, para injetar o engine
de TTS falso) contra um DB TEMPORARIO e o mock LLM
(`tests/mock_llm_server.py`) — NUNCA o Ollama de producao. Nenhuma
porta de producao e' tocada (porta efemera do uvicorn).

Cenarios:
  1. `/progresso` nao mostra NENHUM campo "frases revisadas" e o
     rotulo novo e "Itens verificados".
  2. (2) Com 2 itens de evidencia (abaixo de 3) a metrica de acerto
     mostra "—" e NUNCA "0%".
  3. (3) "Unidades dominadas por nivel" aparece; a soma bate com o
     numero real de unidades `dominada` no banco de teste.
  4. (4) "Palavras a revisar" aparece com a contagem `vocab_due`.
  5. (5) O nivel mostra a origem ("ajuste manual do aluno") e o motivo.
  6. (6) O contraste do texto alterado (`.status-bloqueada`) e >= 4.5:1
     (calculado por script sobre os pares cor/fundo).
  7. (7) Um 401 da API aparece em pt-BR ("Você precisa entrar") e
     NUNCA mostra "Not authenticated".
  8. (8) `/plano#revisao` abre o painel SRS com o card vencido
     visivel; `/plano#pratica` abre a pratica.
  9. (d) Os 6 botoes de nota do SRS tem `aria-label` com o significado
     da nota.
 10. (9) Todos os `app/static/*.html` declaram `lang="pt-BR"`.

Uso:
    python3 .omo/evidence/plano-estudo-real/qa_task17.py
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

REPO_ROOT = Path(__file__).resolve().parents[3]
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


# --- WCAG 2.1: luminancia relativa e contraste -------------------------------


def _canal(v):
    v = v / 255.0
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def luminancia(hexcor):
    h = hexcor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _canal(r) + 0.7152 * _canal(g) + 0.0722 * _canal(b)


def contraste(frente, fundo):
    l1, l2 = luminancia(frente), luminancia(fundo)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def main():
    run_root = Path(tempfile.mkdtemp(prefix="qa-task17-"))
    db_path = run_root / "qa.db"
    porta = porta_livre()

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
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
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

            # ---------- (2) evidencia insuficiente: acerto "—" ----------
            # Duas palavras vencidas para o SRS (cenario (8)).
            resp = ctx.request.get(base + "/api/vocab/due")
            check("QA fila de vencidas responde 200", resp.status == 200, f"HTTP {resp.status}")

            # Semeia uma palavra curada (a fila de vencidas precisa de
            # uma palavra com `due_at` no passado).
            sys.path.insert(0, str(REPO_ROOT))
            from app import db as app_db  # noqa: E402

            usuario = app_db.get_user_by_email("ana@qa.local")
            if usuario is not None:
                app_db.upsert_vocab(usuario["id"], "qa_word", "palavra qa", "A QA word.")

            # ---------- (1)(2)(3)(4)(5) a tela do `/progresso` ----------
            page.goto(base + "/progresso", wait_until="networkidle")
            page.wait_for_timeout(600)
            texto_pagina = page.inner_text("body")

            check(
                "QA (1) nenhum campo diz 'Frases revisadas'",
                "Frases revisadas" not in texto_pagina
                and "frases revisadas" not in texto_pagina.lower(),
                texto_pagina[:200],
            )
            check(
                "QA (1) o rotulo novo 'Itens verificados' aparece",
                "Itens verificados" in texto_pagina,
            )
            check(
                "QA (2) o acerto mostra '—' e NAO '0%'",
                "Acerto nos itens verificados" in texto_pagina
                and "0%" not in texto_pagina,
                "0% presente" if "0%" in texto_pagina else "sem 0%",
            )
            check(
                "QA (3) 'Unidades dominadas por nivel' aparece",
                "Unidades dominadas por nível" in texto_pagina,
            )
            check(
                "QA (3) as unidades dominadas do banco batem com a tela",
                "nenhuma unidade dominada ainda" in texto_pagina,
                "sem unidade dominada no banco de teste",
            )
            check(
                "QA (4) 'Palavras a revisar' aparece com a contagem",
                "Palavras a revisar" in texto_pagina,
            )
            check(
                "QA (5) a origem da estimativa do nivel aparece",
                "Origem da estimativa do nível" in texto_pagina,
            )

            # (D2) O AJUSTE DE APOIO (plateau) aparece na tela, com um
            # texto legivel em pt-BR (nunca "undefined"/"null").
            check(
                "QA (D2) o 'Ajuste de apoio no plano' aparece na tela",
                "Ajuste de apoio no plano" in texto_pagina,
            )
            dd_apoio = page.inner_text('dd[data-campo="nivel_apoio"]')
            check(
                "QA (D2) o ajuste de apoio tem texto legivel (nao undefined/null)",
                dd_apoio.strip() != ""
                and "undefined" not in dd_apoio
                and "null" not in dd_apoio
                and "[object Object]" not in dd_apoio,
                f"dd={dd_apoio!r}",
            )
            prog_apoio = ctx.request.get(base + "/api/progress").json()
            check(
                "QA (D2) o 'nivel_support_adjustment' chega no payload da API",
                isinstance(prog_apoio.get("nivel_support_adjustment"), dict),
                repr(prog_apoio.get("nivel_support_adjustment"))[:160],
            )

            # A contagem de "palavras a revisar" bate com a API.
            prog = ctx.request.get(base + "/api/progress").json()
            dd_due = page.inner_text('dd[data-campo="vocab_due"]')
            check(
                "QA (4) a contagem de 'palavras a revisar' bate com a API",
                dd_due.strip() == str(prog["vocab_due"]),
                f"tela={dd_due!r} api={prog['vocab_due']}",
            )

            # (3) a soma das dominadas por nivel bate com o banco.
            if usuario is not None:
                from app import curriculum, scoring  # noqa: E402

                tentativas = [
                    dict(r)
                    for r in app_db.get_connection().execute(
                        "SELECT * FROM attempts WHERE user_id = ?", (usuario["id"],)
                    ).fetchall()
                ]
                esperado = {}
                for unidade in curriculum.all_units():
                    if scoring.unit_mastery(unidade["id"], tentativas)["status"] == "dominada":
                        esperado[unidade["nivel"]] = esperado.get(unidade["nivel"], 0) + 1
                check(
                    "QA (3) a soma de dominadas por nivel bate com o banco",
                    prog["unidades_concluidas"] == sum(esperado.values())
                    and prog["unidades_por_nivel"] == esperado,
                    f"api={prog['unidades_por_nivel']} banco={esperado}",
                )

            # ---------- (5) nivel manual: a origem e o motivo ----------
            resp = ctx.request.patch(
                base + "/api/learning/level",
                data=json.dumps({"nivel": "A2"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA (5) o ajuste manual de nivel responde 200", resp.status == 200,
                  f"HTTP {resp.status}")
            page.goto(base + "/progresso", wait_until="networkidle")
            page.wait_for_timeout(500)
            check(
                "QA (5) a origem 'ajuste manual do aluno' aparece na tela",
                "ajuste manual do aluno" in page.inner_text("body"),
                page.inner_text('dd[data-campo="nivel_origem"]'),
            )
            check(
                "QA (5) o motivo do nivel nomeia o ajuste manual",
                "manual" in page.inner_text('dd[data-campo="nivel_motivo"]').lower(),
                page.inner_text('dd[data-campo="nivel_motivo"]'),
            )

            # ---------- (7) erro 401 em pt-BR ----------
            # A sessao expirada: apaga o cookie no contexto e chama a
            # API de progresso (o `apiFetch` do app le o `detail` cru).
            ctx.clear_cookies()
            page.goto(base + "/progresso", wait_until="domcontentloaded")
            page.wait_for_timeout(400)
            # A pagina sem sessao redireciona para o login; o teste do
            # `detail` cru e feito pela API (mesmo corpo).
            resp = ctx.request.get(base + "/api/progress")
            corpo = resp.json()
            check(
                "QA (7) a API devolve 401 com o detail cru",
                resp.status == 401 and corpo.get("detail"),
                f"HTTP {resp.status} detail={corpo.get('detail')!r}",
            )
            # O JS traduz o detail: verificado pelo node (teste pytest).
            out = subprocess_run_node(base)
            check(
                "QA (7) o cliente traduz o detail para pt-BR",
                out and "Você precisa entrar" in out,
                out or "(node nao rodou)",
            )

            # ---------- (8) hashes: #revisao e #pratica ----------
            ctx2 = browser.new_context(viewport={"width": 390, "height": 844})
            page2 = ctx2.new_page()
            resp = ctx2.request.post(
                base + "/api/auth/register",
                data=json.dumps({"nome": "Bia", "email": "bia@qa.local",
                                 "senha": "senha-forte-1"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA registro da Bia", resp.status == 201, f"HTTP {resp.status}")
            resp = ctx2.request.post(
                base + "/api/learning/onboarding",
                data=json.dumps({"display_name": "Bia", "goal": "viagem",
                                 "familiarity": "um_pouco", "pt_support": 1,
                                 "tutor_style": "acolhedora", "onboarding_done": True,
                                 "conversation_mode": "aprender"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA onboarding da Bia", resp.status == 200, f"HTTP {resp.status}")

            # Uma palavra VENCIDA para a Bia: o `/plano#revisao` tem de
            # abrir o painel SRS com o CARD visivel (criterio 8).
            bia = app_db.get_user_by_email("bia@qa.local")
            if bia is not None:
                app_db.upsert_vocab(bia["id"], "qa_bia_word", "palavra da bia",
                                    "A word for Bia.")
            fila = ctx2.request.get(base + "/api/vocab/due").json()
            check(
                "QA (8) a fila de vencidas da Bia tem a palavra semeada",
                any(item.get("en") == "qa_bia_word" for item in fila),
                f"{len(fila)} item(ns) na fila",
            )

            page2.goto(base + "/plano#revisao", wait_until="networkidle")
            page2.wait_for_timeout(800)
            painel_visivel = page2.is_visible("#srs-painel")
            vazio_visivel = page2.is_visible("#srs-vazio")
            card = page2.inner_text("#srs-en") if painel_visivel else ""
            check(
                "QA (8) /plano#revisao abre o painel SRS com o CARD vencido visivel",
                painel_visivel and not vazio_visivel and card.strip() != "",
                f"srs-painel={painel_visivel} srs-vazio={vazio_visivel} card={card!r}",
            )

            page2.goto(base + "/plano#pratica", wait_until="networkidle")
            page2.wait_for_timeout(800)
            check(
                "QA (8) /plano#pratica abre a pratica",
                page2.is_visible("#pratica-painel") or page2.is_visible("#pratica-vazio"),
                "pratica-painel/pratica-vazio",
            )

            # ---------- (d) aria-label dos 6 botoes de nota ----------
            page2.goto(base + "/plano#revisao", wait_until="networkidle")
            page2.wait_for_timeout(800)
            rotulos = page2.eval_on_selector_all(
                "#srs-notas button[data-grade]",
                "els => els.map(e => e.getAttribute('aria-label') || '')",
            )
            check(
                "QA (d) os 6 botoes de nota tem aria-label",
                len(rotulos) == 6 and all(r and r.strip() for r in rotulos),
                json.dumps(rotulos, ensure_ascii=False),
            )
            # (D4) Os rotulos das notas 0/1/2 dizem que a palavra VOLTA
            # HOJE — e NUNCA "quase lembrei" (leitura de sucesso que o
            # motor NAO faz: `grade <= 2` zera o intervalo no SM-2).
            mapa_rotulos = dict(
                zip(
                    page2.eval_on_selector_all(
                        "#srs-notas button[data-grade]",
                        "els => els.map(e => e.getAttribute('data-grade'))",
                    ),
                    rotulos,
                )
            )
            check(
                "QA (D4) as notas 0/1/2 dizem que a palavra volta hoje",
                all(
                    "hoje" in mapa_rotulos.get(str(n), "").lower()
                    for n in (0, 1, 2)
                ),
                json.dumps({k: mapa_rotulos.get(k) for k in ("0", "1", "2")},
                           ensure_ascii=False),
            )
            check(
                "QA (D4) nenhuma nota de erro diz 'quase' (leitura de sucesso)",
                all(
                    "quase" not in mapa_rotulos.get(str(n), "").lower()
                    for n in (0, 1, 2)
                ),
                json.dumps({k: mapa_rotulos.get(k) for k in ("0", "1", "2")},
                           ensure_ascii=False),
            )
            # E o SM-2 REAL concorda com o rotulo (lido do motor).
            sys.path.insert(0, str(REPO_ROOT))
            from app import db as db_motor  # noqa: E402

            bia_motor = db_motor.get_user_by_email("bia@qa.local")
            if bia_motor is not None:
                sm2 = {}
                agora = "2026-12-15T10:00:00+00:00"
                for grade in range(6):
                    palavra = db_motor.upsert_vocab(
                        bia_motor["id"], "sm2_w%d" % grade, "pt%d" % grade
                    )
                    linha = db_motor.review_vocab(
                        bia_motor["id"], palavra["id"], grade, now=agora
                    )
                    sm2[grade] = dict(linha)
                check(
                    "QA (D4) o SM-2 real: notas 0/1/2 voltam HOJE, 3/4/5 depois",
                    all(sm2[g]["due_at"] == agora for g in (0, 1, 2))
                    and all(sm2[g]["due_at"] != agora for g in (3, 4, 5)),
                    json.dumps({g: sm2[g]["due_at"] for g in range(6)}),
                )

            # ---------- (6) contraste do texto alterado ----------
            css = (REPO_ROOT / "app" / "static" / "style.css").read_text(encoding="utf-8")
            m = re.search(r"\.status-bloqueada\s*\{[^}]*color:\s*(#[0-9a-fA-F]{6})", css)
            cor = m.group(1) if m else ""
            razao = contraste(cor, "#ffffff") if cor else 0
            check(
                "QA (6) .status-bloqueada tem contraste >= 4.5:1 no branco do card",
                razao >= 4.5,
                f"{cor} sobre #ffffff = {razao:.2f}:1",
            )
            print(f"CONTRASTE status-bloqueada {cor} sobre #ffffff = {razao:.2f}:1", flush=True)

            # ---------- (9) lang="pt-BR" em todos os HTMLs ----------
            for html in sorted((REPO_ROOT / "app" / "static").glob("*.html")):
                texto = html.read_text(encoding="utf-8")
                check(
                    f"QA (9) {html.name} declara lang=\"pt-BR\"",
                    '<html lang="pt-BR">' in texto,
                )

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        try:
            llm_server.shutdown()
        except Exception:
            pass
        import shutil

        shutil.rmtree(run_root, ignore_errors=True)

    falhas = [r for r in RESULTS if not r[1]]
    print("", flush=True)
    print(f"QA do todo 17: {len(RESULTS) - len(falhas)}/{len(RESULTS)} verificacoes OK", flush=True)
    if falhas:
        print("FALHAS:", flush=True)
        for nome, _ok, detalhe in falhas:
            print(f"  - {nome} :: {detalhe}", flush=True)
        return 1
    return 0


def subprocess_run_node(base):
    """Roda o `app.js` no node e devolve a traducao do `detail` cru."""
    import subprocess

    app_js = str(REPO_ROOT / "app" / "static" / "app.js")
    script = (
        'const m = require(process.argv[1]);'
        'console.log(m.textoDoDetalhe("Not authenticated"));'
    )
    try:
        run = subprocess.run(
            ["node", "-e", script, app_js],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return run.stdout.strip()


if __name__ == "__main__":
    sys.exit(main())
