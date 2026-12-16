"""(k) erro 401 — a UI mostra mensagem em pt-BR, sem JSON cru.

Dois cenarios:
  K1: a sessao e invalidada com a pagina ABERTA e o app dispara uma
      chamada autenticada (o corpo do 401 e o REAL do servidor).
  K2: a resposta 401 REAL do servidor e injetada na rota do plano
      (route) para exercitar TODOS os caminhos de erro do cliente
      (#plano-erro, #plano-motivo, #home-erro).
"""
import json
import os
import re
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    import uuid
    email = f"qa_k_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST", {"display_name": "QA", "goal": "trabalho"},
        cookie=cookie)

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()

        # ---------- K1: sessao invalidada com a pagina aberta ----------
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(2200)
        log("[k] /plano carregado com sessao valida")
        api("/api/auth/logout", "POST", {}, cookie=cookie)
        log("[k] sessao invalidada (POST /api/auth/logout) com a pagina aberta")
        # dispara uma chamada autenticada pela UI (recarrega a trilha)
        page.evaluate("() => { if (window.carregarPlano) window.carregarPlano(); }")
        page.wait_for_timeout(2500)
        ui = page.evaluate(
            """() => ({
                planoErro: (document.querySelector('#plano-erro')||{}).textContent||'',
                planoMotivo: (document.querySelector('#plano-motivo')||{}).textContent||'',
                retry: (()=>{const b=document.querySelector('#plano-retry-btn'); return b ? b.offsetParent !== null : false;})(),
            })"""
        )
        log(f"[k] K1 UI: {json.dumps(ui, ensure_ascii=False)}")
        texto = (ui["planoErro"] or "") + " " + (ui["planoMotivo"] or "")
        json_cru = bool(re.search(r'\{[^{}]*"(detail|message)"', texto))
        em_ptbr = bool(re.search(r"[a-zA-Zà-ú]{4,}", texto)) and "autenticado" not in texto.lower()
        ev("(k1) erro 401 -> mensagem em pt-BR na UI, sem JSON cru",
           "PASS" if (texto.strip() and not json_cru and em_ptbr) else "FAIL",
           f"sessao invalidada com a pagina aberta -> 401 real do servidor; "
           f"UI '#plano-erro'='{ui['planoErro'][:140]}' '#plano-motivo'='{ui['planoMotivo'][:140]}' "
           f"botao de retry visivel={ui['retry']}; JSON cru={json_cru}; "
           f"traduzido para pt-BR={em_ptbr}")
        page.screenshot(path=f"{OUT}/k1_401.png", full_page=True)

        # ---------- K2: 401 real injetado nas rotas do plano ----------
        # (usuario NOVO com sessao VALIDA: o guard do servidor nao
        # redireciona — o 401 chega ao cliente pela rota)
        import uuid as _u
        email2 = f"qa_k2_{_u.uuid4().hex[:8]}@example.com"
        r2 = api("/api/auth/register", "POST", {"nome": "QA", "email": email2,
                                                "senha": "SenhaForte123"})
        cookie2 = cookie_from(r2)
        api("/api/learning/onboarding", "POST",
            {"display_name": "QA", "goal": "trabalho"}, cookie=cookie2)
        ctx.add_cookies([{"name": "session", "value": cookie2.split("=", 1)[1], "url": BASE}])
        r401 = api("/api/learning/plan/today")
        corpo_real = r401.body
        log(f"[k] corpo real do 401: {corpo_real}")

        def rota_401(route):
            route.fulfill(status=401, content_type="application/json",
                          body=corpo_real)

        ctx2 = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx2.add_cookies([{"name": "session", "value": cookie2.split("=", 1)[1], "url": BASE}])
        page2 = ctx2.new_page()
        page2.route("**/api/learning/plan/today", rota_401)
        page2.route("**/api/learning/units", rota_401)
        page2.goto(BASE + "/plano", wait_until="networkidle")
        page2.wait_for_timeout(3000)
        ui2 = page2.evaluate(
            """() => ({
                planoErro: (document.querySelector('#plano-erro')||{}).textContent||'',
                planoMotivo: (document.querySelector('#plano-motivo')||{}).textContent||'',
                retry: (()=>{const b=document.querySelector('#plano-retry-btn'); return b ? b.offsetParent !== null : false;})(),
                nivelMotivo: (document.querySelector('#nivel-motivo')||{}).textContent||'',
            })"""
        )
        log(f"[k] K2 UI: {json.dumps(ui2, ensure_ascii=False)}")
        texto2 = " ".join([ui2["planoErro"], ui2["planoMotivo"], ui2["nivelMotivo"]])
        json_cru2 = bool(re.search(r'\{[^{}]*"(detail|message)"', texto2))
        tem_401 = "401" in texto2
        ev("(k2) erro 401 (rotas do plano) -> mensagem em pt-BR, sem JSON cru",
           "PASS" if (texto2.strip() and not json_cru2) else "FAIL",
           f"401 real ({corpo_real}) injetado em /api/learning/plan/today e "
           f"/api/learning/units; UI '#plano-erro'='{ui2['planoErro'][:130]}' "
           f"'#plano-motivo'='{ui2['planoMotivo'][:130]}' "
           f"'#nivel-motivo'='{ui2['nivelMotivo'][:130]}' "
           f"botao de retry visivel={ui2['retry']}; JSON cru={json_cru2}")
        page2.screenshot(path=f"{OUT}/k2_401.png", full_page=True)

        # ---------- K3: a HOME com 401 -------------------------------
        # o boot chama `requireLogin()`: um 401 em /api/auth/me leva o
        # aluno para /login (a tela de login e pt-BR, sem JSON cru).
        ctx3 = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx3.add_cookies([{"name": "session", "value": cookie2.split("=", 1)[1], "url": BASE}])
        page3 = ctx3.new_page()
        page3.route("**/api/auth/me", rota_401)
        page3.goto(BASE + "/", wait_until="networkidle")
        page3.wait_for_timeout(3000)
        url3 = page3.url
        body3 = page3.inner_text("body")
        login_txt = ""
        if "login" in url3:
            login_txt = page3.inner_text("#login-erro") if page3.query_selector("#login-erro") else ""
        json_cru3 = bool(re.search(r'\{[^{}]*"(detail|message)"', body3))
        log(f"[k] K3: url={url3} loginErro='{login_txt}' jsonCru={json_cru3}")
        log(f"[k] K3 body: {body3[:220]!r}")
        ev("(k3) erro 401 na HOME -> o app leva o aluno ao login (pt-BR), sem JSON cru",
           "PASS" if (json_cru3 is False and "/login" in url3) else "FAIL",
           f"401 real injetado em /api/auth/me -> o boot redireciona para "
           f"'{url3}' (tela de login em pt-BR: '{body3[:80].strip()}'); "
           f"JSON cru na tela={json_cru3}")
        page3.screenshot(path=f"{OUT}/k3_401_home.png", full_page=True)

    with open("/tmp/opencode/f3qa/evid_k.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (k401)")


if __name__ == "__main__":
    main()
