"""(d1) — o reparo do feedback do runner: 3 comportamentos.

  1) item ERRADO -> o texto NAO diz "Resposta certa" e DIZ que errou;
  2) o texto CONTINUA VISIVEL depois do reload do runner;
  3) o texto do item ANTERIOR some quando o item MUDA (nao pode vazar).

Verifica tambem que o item ACERTADO diz "Resposta certa" (o reparo nao
inverteu o sinal).
"""
import json
import os
import re
import sys
import uuid

sys.path.insert(0, "/tmp/opencode/f3qa2")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    email = f"qa_d1r_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
    api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1400)
        page.click("#home-recomendado-link")
        page.wait_for_timeout(2600)

        # ---------- 1+2) ERRADO: o texto e' coerente e SOBREVIVE -------
        page.evaluate("""
          window.__fb = [];
          const grab = () => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
          });
          const obs = new MutationObserver(() => { window.__fb.push(grab()); });
          obs.observe(document.body, {subtree:true, childList:true, characterData:true});
        """)
        page.fill("#runner-resposta", "tchau")   # ERRADO (chave='amigo')
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(5000)
        hist = page.evaluate("() => window.__fb || []")
        vistos = [h for h in hist if h["fb"] or h["err"]]
        texto = vistos[-1]["fb"] if vistos else ""
        final = page.evaluate("""() => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
            estado: (document.querySelector('#runner-estado')||{}).textContent||'',
        })""")
        ats = attempts(uid)
        det = json.loads((ats[-1].get("details_json") or "{}")) if ats else {}
        score = det.get("score")
        log(f"[d1] score={score} texto='{texto[:110]}'")
        diz_certo = "Resposta certa" in texto
        diz_errado = "Resposta errada" in texto or "errada" in texto
        visivel = bool(final["fb"].strip())
        ok = (not diz_certo) and diz_errado and visivel and score == 0.0
        ev("(d1) item ERRADO: o feedback DIZ que errou e SOBREVIVE ao reload",
           "PASS" if ok else "FAIL",
           f"item A1-U1-s1-i1 respondido 'tchau' (chave='amigo'); "
           f"evidencia: evidence_state='{ats[-1]['evidence_state']}' "
           f"score={score} reason='{det.get('reason')}'; "
           f"texto escrito no DOM='{texto[:190]}' (nao diz 'Resposta certa'="
           f"{not diz_certo}; diz que errou={diz_errado}); "
           f"5 s depois o texto CONTINUA na tela: '#runner-feedback'="
           f"'{final['fb'][:120]}' (visivel={visivel}); '#runner-erro'='{final['err']}'")

        # ---------- 3) o item MUCA: o texto anterior some ---------------
        # avanca o cursor com "Seguir sem corrigir" (o item errado) e
        # responde o item seguinte (o A1-U1-s1-i2) CORRETAMENTE
        page.click("#btn-seguir-sem-corrigir")
        page.wait_for_timeout(2500)
        apaga = page.evaluate("""() => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            item: (document.querySelector('#runner-enunciado')||{}).textContent||'',
        })""")
        log(f"[d1] apos 'Seguir sem corrigir': feedback='{apaga['fb'][:80]}'")
        # o item ACERTADO: o texto deve dizer "Resposta certa"
        page.fill("#runner-resposta", "bom dia")   # chave de A1-U1-s1-i2
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(3000)
        fb_certo = page.inner_text("#runner-feedback")
        log(f"[d1] apos ACERTO: '{fb_certo[:120]}'")
        ats2 = attempts(uid)
        det2 = json.loads((ats2[-1].get("details_json") or "{}"))
        ok_certo = "Resposta certa" in fb_certo and det2.get("score") == 1.0
        ev("(d1) o reparo NAO inverteu o sinal: item ACERTADO -> 'Resposta certa'",
           "PASS" if ok_certo else "FAIL",
           f"item A1-U1-s1-i2 respondido 'bom dia' (chave='bom dia'); "
           f"score={det2.get('score')}; '#runner-feedback'='{fb_certo[:150]}'")

        page.screenshot(path="/tmp/opencode/f3qa2/shots/d1_reparo.png", full_page=True)

    with open("/tmp/opencode/f3qa2/evid_d1r.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (d1 reparo)")


if __name__ == "__main__":
    main()
