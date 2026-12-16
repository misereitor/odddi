"""Investiga (d1): o feedback do item ERRADO aparece? (timing + payload)"""
import json
import os
import sys
import time

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"

import uuid
email = f"qa_d1_{uuid.uuid4().hex[:8]}@example.com"
r = api("/api/auth/register", "POST", {"nome": "QA D1", "email": email, "senha": "SenhaForte123"})
cookie = cookie_from(r)
user_id = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
api("/api/learning/onboarding", "POST", {"display_name": "QA", "goal": "trabalho"},
    cookie=cookie)
api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)

with sync_playwright() as p:
    br = p.chromium.launch(args=["--no-sandbox"])
    ctx = br.new_context(locale="pt-BR")
    ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
    page = ctx.new_page()
    resp_bodies = []
    page.on("response", lambda rq: resp_bodies.append((rq.url, rq.status)))
    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_timeout(1500)
    page.click("#home-recomendado-link")
    page.wait_for_timeout(2500)
    page.fill("#runner-resposta", "tchau")
    # instrumenta: captura o feedback em intervals
    page.evaluate("""
      window.__fb = [];
      const obs = new MutationObserver(() => {
        window.__fb.push({t: Date.now(), fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
                          err: (document.querySelector('#runner-erro')||{}).textContent||''});
      });
      obs.observe(document.body, {subtree:true, childList:true, characterData:true});
    """)
    page.click("#btn-enviar-passo")
    samples = []
    for i in range(24):
        page.wait_for_timeout(120)
        samples.append(page.evaluate("""() => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
            estado: (document.querySelector('#runner-estado')||{}).textContent||'',
            acoes: (document.querySelector('#runner-acoes')||{}).offsetParent !== null
        })"""))
    for i, s in enumerate(samples):
        if s["fb"] or s["err"]:
            log(f"t={i*120}ms fb={s['fb']!r} err={s['err']!r} estado={s['estado']!r}")
    log("--- amostras nao vazias acima (vazio = nunca apareceu) ---")
    log("amostra final: " + json.dumps(samples[-1], ensure_ascii=False))
    log("mutations com feedback: " + json.dumps(
        page.evaluate("() => (window.__fb||[]).filter(x=>x.fb||x.err).slice(0,12)"), ensure_ascii=False))
    # payload cru do POST
    body = page.evaluate("""async () => {
        const r = await fetch('/api/learning/plan/current');
        return await r.json();
    }""")
    log("plan/current item_ativo: " + json.dumps(body.get("item_ativo"), ensure_ascii=False)[:400])
    log("attempts: " + json.dumps(attempts(user_id), ensure_ascii=False, indent=1)[:1500])
    page.screenshot(path="/tmp/opencode/f3qa/shots/d1_investiga.png", full_page=True)
