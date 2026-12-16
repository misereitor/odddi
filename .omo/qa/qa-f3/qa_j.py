"""(j) autoplay OFF na voz continua -> NENHUMA fala automatica.

Conta as requisicoes a /api/tts (o criterio do roteiro) e faz o
CONTRASTE (autoplay ligado) para o QA do proprio verificador.
"""
import json
import os
import sys
import uuid

sys.path.insert(0, "/tmp/opencode/f3qa2")
from qa_common import api, cookie_from, log, db_q  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    email = f"qa_j_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        tts = []
        page.on("request", lambda rq: tts.append(f"{rq.method} {rq.url}")
                if "/api/tts" in rq.url else None)

        page.goto(BASE + "/conversa", wait_until="networkidle")
        page.wait_for_timeout(2000)
        inicial = page.evaluate(
            """() => {
              const t = document.querySelector('#autoplay-toggle');
              return {checked: t ? t.checked : null,
                      texto: (document.querySelector('#autoplay-decision')||{}).textContent||'',
                      ls: (function(){try{return localStorage.getItem('tutora.autoplay.v1');}catch(e){return null;}})()};
            }""")
        log(f"[j] autoplay inicial: {inicial}")

        # desliga o autoplay (o controle do aluno)
        page.evaluate("""() => {
            const t = document.querySelector('#autoplay-toggle');
            if (t && t.checked) { t.checked = false; t.dispatchEvent(new Event('change')); }
            try { localStorage.setItem('tutora.autoplay.v1', 'nao'); } catch(e) {}
        }""")
        page.wait_for_timeout(800)
        off = page.evaluate(
            """() => {
              const t = document.querySelector('#autoplay-toggle');
              return {checked: t ? t.checked : null,
                      texto: (document.querySelector('#autoplay-decision')||{}).textContent||'',
                      ls: (function(){try{return localStorage.getItem('tutora.autoplay.v1');}catch(e){return null;}})()};
            }""")
        log(f"[j] autoplay OFF: {off}")

        tts.clear()
        page.fill("#message-input", "Hello Mia, how are you today?")
        page.click("#send-btn")
        page.wait_for_timeout(7000)
        txt = list(tts)
        ev("(j) autoplay OFF na voz continua -> NENHUMA fala automatica",
           "PASS" if not txt else "FAIL",
           f"toggle OFF (localStorage='{off['ls']}'; "
           f"'#autoplay-decision'='{off['texto']}'); 1 turno de TEXTO -> "
           f"{len(txt)} requisicao(oes) a /api/tts (detalhe: {txt})")

        # o CONTRASTE (o QA do proprio verificador)
        page.evaluate("""() => {
            const t = document.querySelector('#autoplay-toggle');
            if (t && !t.checked) { t.checked = true; t.dispatchEvent(new Event('change')); }
            try { localStorage.setItem('tutora.autoplay.v1', 'sim'); } catch(e) {}
        }""")
        page.wait_for_timeout(800)
        tts.clear()
        page.fill("#message-input", "Hello Mia, another turn please.")
        page.click("#send-btn")
        page.wait_for_timeout(9000)
        on = list(tts)
        ev("(j-contraste) o QA DETECTA o autoplay ligado indevidamente",
           "PASS" if on else "FAIL",
           f"com o autoplay LIGADO: {len(on)} requisicao(oes) a /api/tts "
           f"({on}) -> o QA distingue os dois estados ({txt} OFF vs {on} ON)")

    with open("/tmp/opencode/f3qa2/evid_j.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (j)")


if __name__ == "__main__":
    main()
