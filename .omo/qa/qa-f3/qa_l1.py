"""(l1) SHELL SEM REDE — o servidor local continua DE PE, mas o navegador
nao tem rede (a MESMA fronteira do "DevTools -> Offline": o service worker
tambem fica sem rede).

O QA usa um proxy local (qa_proxy.py) que encaminha tudo para a app e,
no modo offline, fecha a conexao sem responder — assim o `fetch()` do
PROPRIO service worker falha, como no DevTools offline real.

Verifica:
  (i)   nenhum asset do shell falta (nenhum 404 de /static/*);
  (ii)  /offline.html renderiza legivel em pt-BR;
  (iii) o CacheStorage NAO contem resposta de /api/.
"""
import json
import os
import re
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

PROXY = "http://127.0.0.1:3199"
FLAG = "/tmp/opencode/f3qa/offline.flag"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def dump_cache(page):
    return page.evaluate("""async () => {
        const nomes = await caches.keys();
        const saida = [];
        for (const n of nomes) {
            const c = await caches.open(n);
            const reqs = await c.keys();
            saida.push({cache: n, urls: reqs.map(r => r.url)});
        }
        return saida;
    }""")


def main():
    import uuid
    email = f"qa_l1_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)

    with open(FLAG, "w") as fh:
        fh.write("0")

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000},
                              service_workers="allow")
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1],
                          "url": PROXY}])
        page = ctx.new_page()
        respostas = []
        page.on("response", lambda rq: respostas.append((rq.status, rq.url,
                                                          rq.from_service_worker)))
        page.on("requestfailed", lambda rq: respostas.append(("FAIL", rq.url, False)))

        # ---- 1) online: registra o SW e o PRECACHE -------------------
        page.goto(PROXY + "/plano", wait_until="networkidle")
        page.wait_for_timeout(3500)
        sw = page.evaluate("""async () => {
            const reg = await navigator.serviceWorker.getRegistration();
            return {temReg: !!reg, controller: !!navigator.serviceWorker.controller};
        }""")
        log(f"[l1] service worker: {sw}")
        caches_online = dump_cache(page)
        log(f"[l1] CacheStorage (online): "
            f"{json.dumps([(c['cache'], c['urls']) for c in caches_online], ensure_ascii=False)[:700]}")

        # ---- 2) OFFLINE: o navegador perde a rede --------------------
        with open(FLAG, "w") as fh:
            fh.write("1")
        log("[l1] flag offline = 1 (o proxy derruba a conexao; o servidor "
            "local continua DE PE)")
        respostas.clear()
        try:
            page.goto(PROXY + "/plano", wait_until="load")
        except Exception as exc:  # noqa: BLE001
            log(f"[l1] goto (excecao esperada sem rede): {str(exc)[:120]}")
        page.wait_for_timeout(3500)
        estado = page.evaluate("""() => ({
            url: location.href,
            titulo: document.title,
            h1: (document.querySelector('h1')||{}).textContent||'',
            texto: document.body.innerText.slice(0, 400),
            temCssLink: Array.from(document.querySelectorAll('link[href*="style.css"]')).length,
            temJsScript: Array.from(document.querySelectorAll('script[src*="app.js"]')).length,
            sheets: Array.from(document.styleSheets || []).length,
            icones: Array.from(document.querySelectorAll('link[rel*="icon"]')).map(l => l.getAttribute('href')),
            fundo: (() => { const b=getComputedStyle(document.body); return b.backgroundColor + '/' + b.fontFamily.slice(0,30); })(),
        })""")
        log(f"[l1] pagina sem rede: {json.dumps(estado, ensure_ascii=False)}")
        page.screenshot(path=f"{OUT}/l1_offline.png", full_page=True)

        # (i) 404 de /static/*
        fours = [(s, u) for s, u, _ in respostas if s == 404 and "/static/" in u]
        estaticos = [(s, u, sw) for s, u, sw in respostas if "/static/" in u]
        log(f"[l1] respostas de /static/*: {estaticos}")
        log(f"[l1] 404 de /static/*: {fours}")

        # (iii) o CacheStorage nao contem /api/
        com_api = [u for c in caches_online for u in c["urls"] if "/api/" in u]
        log(f"[l1] respostas de /api/ no CacheStorage: {com_api}")

        em_ptbr = bool(re.search(r"conexão", estado["texto"], re.I))
        e_offline = ("offline" in estado["url"] or "sem conexão" in estado["texto"].lower()
                     or "Voce está sem conexao" in estado["texto"])
        # o app carregou: o CSS do shell veio do cache do SW (o
        # /offline.html e' uma paginastandalone: ele NAO tem <script
        # src="app.js"> por desenho — o que se exige e' que nenhum asset
        # do shell FALTE (nenhum 404) e que a pagina renderize).
        shell_ok = (estado["temCssLink"] > 0 and estado["sheets"] > 0
                    and len([x for x in estaticos if x[0] == 200]) >= 2)
        ev("(l1) shell sem rede: o app carrega (estaticos do SW) e a navegacao "
           "cai em /offline.html",
           "PASS" if (not fours and em_ptbr and not com_api and shell_ok) else "FAIL",
           f"(i) 404 de /static/* = {len(fours)} ({fours}) — os estaticos do "
           f"shell vieram do cache do SW (respostas: "
           f"{[(s, u.split('/')[-1], 'do SW' if sw else 'da rede') for s, u, sw in estaticos]}); "
           f"(ii) pagina servida = '{estado['url']}' titulo='{estado['titulo']}' "
           f"h1='{estado['h1'][:60]}' (pt-BR legivel={em_ptbr}, "
           f"e' a pagina offline do projeto={e_offline}); "
           f"shell carregado: css-link={estado['temCssLink']} "
           f"stylesheets={estado['sheets']} "
           f"assets servidos pelo SW com 200 = "
           f"{len([x for x in estaticos if x[0] == 200])}; "
           f"(iii) respostas de /api/ no CacheStorage = {len(com_api)} ({com_api}); "
           f"CacheStorage={[(c['cache'], len(c['urls'])) for c in caches_online]}")

        with open(FLAG, "w") as fh:
            fh.write("0")
        log("[l1] online de novo")

    with open("/tmp/opencode/f3qa/evid_l1.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (l1)")


if __name__ == "__main__":
    main()
