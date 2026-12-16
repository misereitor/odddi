"""(l2) SERVIDOR LOCAL ALCANCAVEL, INTERNET AUSENTE.

So o EGRESS externo e' bloqueado (o host local 127.0.0.1 continua de
pe): o chat de texto livre tem que FUNCIONAR e uma sessao nova tem que
ser criada. PASS esperado.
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
    email = f"qa_l2_{uuid.uuid4().hex[:8]}@example.com"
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

        # o EGRESS externo bloqueado: tudo que NAO for o host local
        # aborta (o "internet ausente")
        bloqueados = []

        def rota(route):
            url = route.request.url
            if "127.0.0.1" in url or "localhost" in url:
                route.continue_()
            else:
                bloqueados.append(url)
                route.abort("internetdisconnected")

        page.route("**/*", rota)
        antes = len(api("/api/sessions", cookie=cookie).json or [])
        page.goto(BASE + "/conversa", wait_until="networkidle")
        page.wait_for_timeout(2200)
        page.fill("#message-input", "Hello Mia, this is a local-only message.")
        page.click("#send-btn")
        page.wait_for_timeout(9000)
        ui = page.evaluate("""() => ({
            chatErro: (document.querySelector('#chat-erro')||{}).textContent||'',
            baloes: document.querySelectorAll('#chat-messages .balao-tutor').length,
            pill: (document.querySelector('#estado-pill')||{}).textContent||'',
        })""")
        depois = len(api("/api/sessions", cookie=cookie).json or [])
        log(f"[l2] UI: {json.dumps(ui, ensure_ascii=False)}")
        log(f"[l2] sessoes {antes} -> {depois}; egress bloqueado: {len(bloqueados)}")
        page.screenshot(path="/tmp/opencode/f3qa2/shots/l2_sem_internet.png", full_page=True)
        page.unroute("**/*")

        ok = (depois > antes and ui["baloes"] >= 1 and not ui["chatErro"].strip())
        ev("(l2) servidor local alcancavel + internet ausente: o chat de texto "
           "livre funciona e uma sessao nova e criada",
           "PASS" if ok else "FAIL",
           f"o egress externo foi bloqueado no navegador ({len(bloqueados)} "
           f"requisicao(oes) externa(s) abortada(s) — o host local continuou "
           f"alcancavel); envio de texto -> baloes de tutor na tela="
           f"{ui['baloes']}; '#chat-erro'='{ui['chatErro'][:80]}'; "
           f"sessoes antes={antes} depois={depois} (nova sessao criada="
           f"{depois > antes})")

    with open("/tmp/opencode/f3qa2/evid_l2.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (l2)")


if __name__ == "__main__":
    main()
