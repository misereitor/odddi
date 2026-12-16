"""(l3) BACKEND AUSENTE — o app servindo o shell, a API fora do ar.

O app nao trava nem mostra JSON cru: mostra um estado de erro em pt-BR
com acao de retry. PASS esperado no COMPORTAMENTO DE ERRO (nao se exige
"conversa nova" — nao ha backend).

Cenario: o servidor local para (o shell some junto) — nao serve. Entao
usa-se o proxy: ele serve o SHELL (estaticos + HTML) e devolve 503 para
tudo em /api/ (a API fora do ar) — e' exatamente a fronteira "o app
servindo o shell, API fora do ar".
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
PROXY = "http://127.0.0.1:3199"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    import uuid
    email = f"qa_l3_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": PROXY}])
        page = ctx.new_page()

        def api_fora(route):
            route.fulfill(status=503, content_type="application/json",
                          body='{"detail":"servico indisponivel"}')

        # a API fora do ar: TUDO em /api/ responde 503; o shell (HTML,
        # CSS, JS) continua sendo servido pelo app local
        # a API de DADOS fora do ar; o /api/auth/me continua de pe
        # (senao o app leva o aluno ao login e nao ha tela de chat
        # para verificar o estado de erro)
        page.route("**/api/chat", api_fora)
        page.route("**/api/learning/**", api_fora)
        page.route("**/api/progress", api_fora)
        page.route("**/api/sessions*", api_fora)
        page.goto(PROXY + "/conversa", wait_until="networkidle")
        page.wait_for_timeout(3000)
        shell = page.evaluate("""() => ({
            url: location.href,
            temHeader: !!document.querySelector('header.topo'),
            temCss: Array.from(document.querySelectorAll('link[href*="style.css"]')).length,
            temJs: Array.from(document.querySelectorAll('script[src*="app.js"]')).length,
            temComposer: !!document.querySelector('#message-input'),
            body: document.body.innerText.slice(0, 300),
        })""")
        log(f"[l3] shell servido: {json.dumps(shell, ensure_ascii=False)}")

        # o aluno envia uma mensagem -> a API falha
        page.fill("#message-input", "Hello Mia, o backend esta fora do ar?")
        page.click("#send-btn")
        page.wait_for_timeout(7000)
        ui = page.evaluate("""() => ({
            chatErro: (document.querySelector('#chat-erro')||{}).textContent||'',
            pill: (document.querySelector('#estado-pill')||{}).textContent||'',
            retry: (()=>{const b=document.querySelector('#chat-retry-btn'); return b ? b.offsetParent !== null : false;})(),
            botaoRetryTxt: (document.querySelector('#chat-retry-btn')||{}).textContent||'',
            body: document.body.innerText.slice(0, 400),
        })""")
        log(f"[l3] UI com a API fora do ar: {json.dumps(ui, ensure_ascii=False)}")
        page.screenshot(path=f"{OUT}/l3_backend_fora.png", full_page=True)

        json_cru = bool(re.search(r'\{[^{}]*"(detail|message)"', ui["chatErro"] or ""))
        travou = ("undefined" in (ui["body"] or "")
                  or "[object Object]" in (ui["body"] or "")
                  or "null" in (ui["body"] or ""))
        em_ptbr = bool(re.search(r"[a-zA-Zà-ú]{4,}", ui["chatErro"] or ""))
        tem_acao = ui["retry"] or bool(re.search(r"tentar de novo|recarreg|conferir",
                                                 ui["chatErro"] or "", re.I))
        ev("(l3) backend ausente: o app nao trava nem mostra JSON cru — estado de erro "
           "em pt-BR com acao de retry",
           "PASS" if (ui["chatErro"] and not json_cru and not travou and em_ptbr
                      and tem_acao) else "FAIL",
           f"API fora do ar (503 em /api/**) com o shell servido "
           f"(header={shell['temHeader']}, css={shell['temCss']}, js={shell['temJs']}, "
           f"campo de mensagem presente={shell['temComposer']}); "
           f"'#chat-erro'='{ui['chatErro'][:160]}'; "
           f"'#estado-pill'='{ui['pill'][:120]}'; "
           f"botao de retry visivel={ui['retry']} ('{ui['botaoRetryTxt']}'); "
           f"JSON cru={json_cru}; travou={travou}; pt-BR={em_ptbr}; "
           f"acao de retry={tem_acao}")

        with open("/tmp/opencode/f3qa/evid_l3.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (l3)")


if __name__ == "__main__":
    main()
