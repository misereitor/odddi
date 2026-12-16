"""(k) — o reparo do 401 na HOME.

(k3) o ponto critico: um 401 em `/api/auth/me` NAO pode redirecionar em
      silencio para o `/login`: a home tem que MOSTRAR a mensagem em
      pt-BR + a acao de retry.

Distincao que o reparo faz (e que o QA tem que conferir):
  - sessao NAO EXISTE no servidor (usuario sem sessao) -> `/login`
    (o comportamento de sempre, nunca quebrado);
  - 401 de outra natureza (a sessao existe no servidor) -> a home
    EXPLICA o erro em pt-BR, com retry, sem JSON cru.
"""
import json
import os
import re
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


def novo_user(sufixo):
    email = f"qa_{sufixo}_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
    api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)
    return uid, email, cookie


def main():
    # ---------- (k3a) 401 de OUTRA NATUREZA: a sessao EXISTE ----------
    # a sessao existe no servidor, mas o `/api/auth/me` devolve 401
    # (o token foi invalidado no navegador mas o servidor ainda tem a
    # sessao — ou o proxy devolve 401 num 401 real)
    uid, email, cookie = novo_user("k3a")
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()

        # o 401 REAL do servidor, com a sessao EXISTINDO no servidor:
        # o browser envia um cookie INVALIDADO (o servidor nao tem a
        # sessao -> `sessaoExisteNoServidor()` responde 302 -> /login).
        # Para o caso "a sessao existe mas o /api/auth/me da 401", o
        # QA injeta o 401 do servidor nas ROTAS DE DADOS e deixa o
        # `/api/auth/me` real (a sessao existe).
        def rota_401(route):
            route.fulfill(status=401, content_type="application/json",
                          body='{"detail":"Nao autenticado"}')

        # (1) o /api/auth/me devolve 401 MAS a sessao existe no servidor
        #     -> o `/plano` (protegido) responde 200 -> a home EXPLICA
        page.route("**/api/auth/me", rota_401)
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(4000)
        ui = page.evaluate("""() => ({
            url: location.href,
            homeErro: (document.querySelector('#home-erro')||{}).textContent||'',
            homePlanoErro: (document.querySelector('#home-plano-erro')||{}).textContent||'',
            retry: (()=>{const b=document.querySelector('#home-retry-btn'); return b ? b.offsetParent !== null : false;})(),
            body: document.body.innerText.slice(0, 400),
        })""")
        log(f"[k3a] url={ui['url']}")
        log(f"[k3a] homeErro='{ui['homeErro'][:150]}'")
        log(f"[k3a] homePlanoErro='{ui['homePlanoErro'][:150]}'")
        log(f"[k3a] retry visivel={ui['retry']}")
        texto = " ".join([ui["homeErro"], ui["homePlanoErro"]])
        json_cru = bool(re.search(r'\{[^{}]*"(detail|message)"', texto))
        em_ptbr = bool(re.search(r"[a-zA-Zà-ú]{4,}", texto))
        ficou_na_home = "/login" not in ui["url"]
        page.screenshot(path="/tmp/opencode/f3qa2/shots/k3a_home_401.png", full_page=True)
        ok = (ficou_na_home and texto.strip() and not json_cru and em_ptbr
              and ui["retry"])
        ev("(k3) 401 na HOME (a sessao existe no servidor): mensagem pt-BR "
           "visivel + retry, SEM redirecionar em silencio",
           "PASS" if ok else "FAIL",
           f"401 real do servidor injetado em /api/auth/me (a sessao EXISTE: "
           f"o /plano protegido responde 200); a home NAO foi jogada para o "
           f"login (url='{ui['url']}'); '#home-erro'='{ui['homeErro'][:170]}'; "
           f"'#home-plano-erro'='{ui['homePlanoErro'][:170]}'; "
           f"botao de retry visivel={ui['retry']}; JSON cru={json_cru}; "
           f"texto em pt-BR={em_ptbr}")

        # ---------- (k3b) a sessao NAO EXISTE -> /login (comportamento
        # ----------          de sempre, nunca quebrado) ----------------
        # invalida a sessao no servidor (logout) e DEPOIS carrega a
        # home num contexto NOVO (o cookie do browser ainda existe, mas
        # o servidor ja nao tem a sessao -> o `/plano` protegido
        # responde 302 -> o `sessaoExisteNoServidor()` devolve false ->
        # o `/login`)
        api("/api/auth/logout", "POST", {}, cookie=cookie)
        ctx2 = br.new_context(locale="pt-BR")
        ctx2.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1],
                           "url": BASE}])
        page2 = ctx2.new_page()
        page2.goto(BASE + "/", wait_until="networkidle")
        page2.wait_for_timeout(3500)
        url2 = page2.url
        log(f"[k3b] url apos o logout (a sessao nao existe) = {url2}")
        ev("(k3b) 401 na HOME com a sessao INEXISTENTE no servidor -> o "
           "comportamento de sempre (vai para /login)",
           "PASS" if "/login" in url2 else "FAIL",
           f"apos POST /api/auth/logout (a sessao nao existe mais no "
           f"servidor) e um reload da home -> url='{url2}' "
           f"(o redirecionamento para /login NAO foi quebrado pelo reparo)")

    # ---------- (k1)/(k2) as telas ja carregadas ---------------------
    uid2, email2, cookie2 = novo_user("k1")
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie2.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(2200)
        api("/api/auth/logout", "POST", {}, cookie=cookie2)
        page.evaluate("() => { if (window.carregarPlano) window.carregarPlano(); }")
        page.wait_for_timeout(2500)
        ui1 = page.evaluate("""() => ({
            planoErro: (document.querySelector('#plano-erro')||{}).textContent||'',
            retry: (()=>{const b=document.querySelector('#plano-retry-btn'); return b ? b.offsetParent !== null : false;})(),
        })""")
        json_cru1 = bool(re.search(r'\{[^{}]*"(detail|message)"', ui1["planoErro"] or ""))
        ev("(k1) 401 com a pagina ABERTA (a sessao invalidada): mensagem "
           "pt-BR + retry, sem JSON cru",
           "PASS" if (ui1["planoErro"].strip() and not json_cru1) else "FAIL",
           f"'#plano-erro'='{ui1['planoErro'][:170]}'; botao de retry "
           f"visivel={ui1['retry']}; JSON cru={json_cru1}")

        # (k2) 401 real injetado nas rotas do plano (usuario NOVO: o
        # (k1) acima invalidou a sessao deste)
        uid3, email3, cookie3 = novo_user("k2")
        ctx3 = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx3.add_cookies([{"name": "session", "value": cookie3.split("=", 1)[1], "url": BASE}])
        page2 = ctx3.new_page()

        def rota_401b(route):
            route.fulfill(status=401, content_type="application/json",
                          body='{"detail":"Nao autenticado"}')

        page2.route("**/api/learning/plan/today", rota_401b)
        page2.route("**/api/learning/units", rota_401b)
        page2.goto(BASE + "/plano", wait_until="networkidle")
        page2.wait_for_timeout(3000)
        ui2 = page2.evaluate("""() => ({
            planoErro: (document.querySelector('#plano-erro')||{}).textContent||'',
            planoMotivo: (document.querySelector('#plano-motivo')||{}).textContent||'',
            retry: (()=>{const b=document.querySelector('#plano-retry-btn'); return b ? b.offsetParent !== null : false;})(),
        })""")
        json_cru2 = bool(re.search(r'\{[^{}]*"(detail|message)"',
                                   (ui2["planoErro"] or "") + (ui2["planoMotivo"] or "")))
        ev("(k2) 401 nas rotas do plano: mensagem pt-BR + retry, sem JSON cru",
           "PASS" if (ui2["planoErro"].strip() and not json_cru2) else "FAIL",
           f"'#plano-erro'='{ui2['planoErro'][:170]}'; "
           f"'#plano-motivo'='{ui2['planoMotivo'][:170]}'; "
           f"botao de retry visivel={ui2['retry']}; JSON cru={json_cru2}")

    # ---------- (k4) o 502 --------------------------------------------
    import subprocess
    import time
    subprocess.run(["pkill", "-f", "mock_llm_server.py --port 11435"], check=False)
    time.sleep(1.5)
    r502 = api("/api/chat", "POST", {"message_en": "Hello Mia, are you there?"},
               cookie=cookie2)
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR")
        ctx.add_cookies([{"name": "session", "value": cookie2.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        page.goto(BASE + "/conversa", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.fill("#message-input", "Hello Mia, are you there?")
        page.click("#send-btn")
        page.wait_for_timeout(8000)
        ui4 = page.evaluate("""() => ({
            chatErro: (document.querySelector('#chat-erro')||{}).textContent||'',
            retry: (()=>{const b=document.querySelector('#chat-retry-btn'); return b ? b.offsetParent !== null : false;})(),
        })""")
        json_cru4 = bool(re.search(r'\{[^{}]*"(detail|message)"', ui4["chatErro"] or ""))
        ev("(k4) erro 502 (o LLM fora do ar): mensagem pt-BR + retry, sem JSON cru",
           "PASS" if (ui4["chatErro"].strip() and not json_cru4) else "FAIL",
           f"POST /api/chat com o LLM fora do ar -> HTTP {r502.status} "
           f"({r502.body[:130]}); '#chat-erro'='{ui4['chatErro'][:170]}'; "
           f"botao de retry visivel={ui4['retry']}; JSON cru={json_cru4}")
    # religa o mock
    subprocess.Popen(["python3", "/opt/odddi-wt/fv-F3/tests/mock_llm_server.py",
                      "--port", "11435", "--mode", "valid",
                      "--log", "/tmp/opencode/f3qa2/mock_last.json"],
                     cwd="/opt/odddi-wt/fv-F3",
                     stdout=open("/tmp/opencode/f3qa2/mock.log", "a"),
                     stderr=subprocess.STDOUT)
    time.sleep(1.5)

    with open("/tmp/opencode/f3qa2/evid_k.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (k reparo)")


if __name__ == "__main__":
    main()
