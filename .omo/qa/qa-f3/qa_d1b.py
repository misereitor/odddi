"""(d1) —探：A resposta ERRADA mostra feedback ao aluno?
Duas sub-questoes:
  (i)  o feedbacksome (o runnerLimpar limpa #runner-feedback no reload)?
  (ii) o texto exibido diz a coisa CERTA ('Resposta certa' num item ERRADO)?
"""
import json
import os
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
import uuid

email = f"qa_d1b_{uuid.uuid4().hex[:8]}@example.com"
r = api("/api/auth/register", "POST", {"nome": "QA", "email": email, "senha": "SenhaForte123"})
cookie = cookie_from(r)
user_id = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
api("/api/learning/onboarding", "POST", {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)

with sync_playwright() as p:
    br = p.chromium.launch(args=["--no-sandbox"])
    ctx = br.new_context(locale="pt-BR")
    ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
    page = ctx.new_page()

    # instrumenta a FUNCAO que escreve o feedback
    page.add_init_script("""
      window.__hist = [];
      window.__instrumentado = false;
    """)

    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_timeout(1200)
    page.click("#home-recomendado-link")
    page.wait_for_timeout(2500)

    # hook do runnerMostrarResultado: captura o payload REAL devolvido
    page.evaluate("""
      const alvo = window.runnerMostrarResultado;
      if (alvo) {
        window.__payloads = [];
        window.runnerMostrarResultado = function(dados) {
          window.__payloads.push(JSON.parse(JSON.stringify(dados)));
          return alvo.call(this, dados);
        };
      } else { window.__semRunner = true; }
    """)
    log("runnerMostrarResultado exposto no window? " +
        str(not page.evaluate("() => !!window.__semRunner")))

    # MutationObserver com historico completo
    page.evaluate("""
      window.__hist = [];
      const grab = () => ({
        fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
        err: (document.querySelector('#runner-erro')||{}).textContent||'',
      });
      const obs = new MutationObserver(() => { window.__hist.push(grab()); });
      obs.observe(document.body, {subtree:true, childList:true, characterData:true});
    """)

    page.fill("#runner-resposta", "tchau")   # ERRADO
    page.click("#btn-enviar-passo")
    page.wait_for_timeout(3500)

    hist = page.evaluate("() => window.__hist")
    payloads = page.evaluate("() => window.__payloads || []")
    log("payload devolvido pelo attempts/v2: " + json.dumps(payloads, ensure_ascii=False)[:600])
    nao_vazios = [h for h in hist if h["fb"] or h["err"]]
    log(f"mutacoes totais={len(hist)}; com texto de feedback={len(nao_vazios)}")
    for h in nao_vazios:
        log("  feedback visto: " + json.dumps(h, ensure_ascii=False))
    final = page.evaluate("""() => ({
        fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
        err: (document.querySelector('#runner-erro')||{}).textContent||'',
        estado: (document.querySelector('#runner-estado')||{}).textContent||'',
    })""")
    log("ESTADO FINAL visivel ao aluno: " + json.dumps(final, ensure_ascii=False))

    ats = attempts(user_id)
    log("evidencia gravada: " + json.dumps(
        [{"item": a["item_id"], "state": a["evidence_state"], "acertos": a["acertos"],
          "total": a["total"], "score": json.loads(a["details_json"] or "{}").get("score"),
          "reason": json.loads(a["details_json"] or "{}").get("reason")} for a in ats],
        ensure_ascii=False))
    page.screenshot(path="/tmp/opencode/f3qa/shots/d1b_feedback_errado.png", full_page=True)
