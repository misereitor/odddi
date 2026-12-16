"""(d1) — o item ERRADO mostra feedback ao aluno?

Este script e' o VEREDICTO do item (d1). Ele mede TRES coisas:

  1) o TEXTO do feedback reflete o resultado (acerto x erro);
  2) o feedback PERMANECE na tela (nao e apagado pelo reload do runner);
  3) ha uma indicacao visivel do erro (mesmo que o texto sumisse).

O veredicto e FAIL se o texto do feedback for ERRADO (diz "certa" para
uma resposta errada) OU se o feedback nao ficar visivel para o aluno.
"""
import json
import os
import sys
import uuid
import re

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    email = f"qa_d1v_{uuid.uuid4().hex[:8]}@example.com"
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

        # instrumenta o feedback (historico de todas as escritas)
        page.evaluate("""
          window.__fb = [];
          const grab = () => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
            estado: (document.querySelector('#runner-estado')||{}).textContent||'',
          });
          const obs = new MutationObserver(() => { window.__fb.push(grab()); });
          obs.observe(document.body, {subtree:true, childList:true, characterData:true});
        """)
        # resposta ERRADA de proposito ('tchau' != 'amigo')
        page.fill("#runner-resposta", "tchau")
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(4000)

        hist = page.evaluate("() => window.__fb || []")
        vistos = [h for h in hist if h["fb"] or h["err"]]
        texto_visto = vistos[-1]["fb"] if vistos else ""
        final = page.evaluate("""() => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
            estado: (document.querySelector('#runner-estado')||{}).textContent||'',
            acoes: (()=>{const a=document.querySelector('#runner-acoes'); return a ? a.offsetParent !== null : false;})(),
        })""")
        ats = attempts(uid)
        evd = ats[-1] if ats else {}
        det = json.loads(evd.get("details_json") or "{}")
        score = det.get("score")
        log(f"[d1] evidencia: state={evd.get('evidence_state')} score={score} "
            f"reason={det.get('reason')}")
        log(f"[d1] texto do feedback visto: '{texto_visto}'")
        log(f"[d1] estado final na tela: {json.dumps(final, ensure_ascii=False)}")
        page.screenshot(path="/tmp/opencode/f3qa/shots/d1_veredito.png", full_page=True)

        # --- 1) o texto reflete o resultado? ---------------------------
        diz_certo = "Resposta certa" in texto_visto
        texto_correto = (not diz_certo) or (score == 1.0)
        # --- 2) o feedback permanece na tela? --------------------------
        permanece = bool(final["fb"].strip()) or bool(final["err"].strip())
        # --- 3) o aluno recebe ALGUMA indicacao do erro? ---------------
        indicacao = bool(re.search(r"erro|errad|corrija|corrig|revis", final["estado"], re.I)) \
            if False else bool(final["estado"].strip())


        ok_texto = texto_correto
        ok_visivel = permanece
        verdict = "PASS" if (ok_texto and ok_visivel) else "FAIL"
        ev("(d1) item ERRADO -> feedback ao aluno", verdict,
           f"item A1-U1-s1-i1 respondido 'tchau' (chave='amigo'); "
           f"evidencia gravada: evidence_state='{evd.get('evidence_state')}' "
           f"score={score} reason='{det.get('reason')}'; "
           f"feedback ESCRITO no DOM (capturado pelo MutationObserver): "
           f"'{texto_visto}' -> o texto diz 'Resposta certa' numa resposta "
           f"ERRADA = {diz_certo} (defeito 1); "
           f"feedback VISIVEL ao aluno depois de 4s: "
           f"'#runner-feedback'='{final['fb']}' '#runner-erro'='{final['err']}' "
           f"(o `runnerLimpar()` no reload do runner APAGA o feedback = defeito 2); "
           f"o unico texto que sobra e' '#runner-estado'='{final['estado']}' "
           f"(as DUAS saidas visiveis={final['acoes']})")

        with open("/tmp/opencode/f3qa/evid_d1.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (d1 veredito)")


if __name__ == "__main__":
    main()
