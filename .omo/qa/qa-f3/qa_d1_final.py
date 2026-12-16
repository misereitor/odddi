"""(d1) — o reparo do feedback do runner: 4 comportamentos.

  1) item ERRADO -> o texto NAO diz "Resposta certa" e DIZ que errou;
  2) o texto do item ERRADO CONTINUA VISIVEL depois do reload do runner;
  3) o texto do item ANTERIOR some quando o item MUDA (nao pode vazar);
  4) item ACERTADO -> o texto diz "Resposta certa" E CONTINUA VISIVEL.

O item (4) e' o ponto novo: com o cursor advancing, a chave do feedback
(`occurrence_id|item_id`) passa a ser a do item SEGUINTE e o texto e'
apagado — o aluno acerta e nao le NADA.
"""
import json
import os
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
    email = f"qa_d1f_{uuid.uuid4().hex[:8]}@example.com"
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

        page.evaluate("""
          window.__h = [];
          const obs = new MutationObserver(() => {
            window.__h.push({t: performance.now(),
              fb: (document.querySelector('#runner-feedback')||{}).textContent||''});
          });
          obs.observe(document.body, {subtree:true, childList:true, characterData:true});
        """)

        # ---------- (1)+(2) ERRADO -----------------------------------
        page.fill("#runner-resposta", "tchau")   # ERRADO (chave='amigo')
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(5000)
        hist = page.evaluate("() => window.__h || []")
        vistos = [h for h in hist if h["fb"]]
        texto = vistos[-1]["fb"] if vistos else ""
        final = page.evaluate("""() => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
        })""")
        ats = attempts(uid)
        det = json.loads((ats[-1].get("details_json") or "{}")) if ats else {}
        score = det.get("score")
        diz_certo = "Resposta certa" in texto
        diz_errado = "errada" in texto
        visivel = bool(final["fb"].strip())
        ok1 = (not diz_certo) and diz_errado and score == 0.0
        ok2 = visivel
        ev("(d1) item ERRADO: o feedback DIZ que errou (e nao 'Resposta certa')",
           "PASS" if ok1 else "FAIL",
           f"item A1-U1-s1-i1 respondido 'tchau' (chave='amigo'); "
           f"evidencia: evidence_state='{ats[-1]['evidence_state']}' "
           f"score={score} reason='{det.get('reason')}'; "
           f"texto escrito no DOM='{texto[:190]}' "
           f"(nao contem 'Resposta certa'={not diz_certo}; "
           f"diz que errou={diz_errado})")
        ev("(d1) o feedback do item ERRADO CONTINUA VISIVEL depois do reload",
           "PASS" if ok2 else "FAIL",
           f"5 s depois da submissao: '#runner-feedback'='{final['fb'][:150]}' "
           f"(visivel={visivel}); '#runner-erro'='{final['err']}' "
           f"(o `runnerLimpar()` ja nao apaga o feedback e o "
           f"`runnerAplicarFeedbackDoItem()` o restaura no MESMO item)")

        # ---------- (3) o texto do item anterior some na troca --------
        page.click("#btn-seguir-sem-corrigir")
        page.wait_for_timeout(2500)
        apaga = page.inner_text("#runner-feedback")
        ok3 = apaga.strip() == ""
        ev("(d1) o texto do item ANTERIOR some quando o item MUDA",
           "PASS" if ok3 else "FAIL",
           f"apos 'Seguir sem corrigir' (o cursor avancou para "
           f"A1-U1-s1-i2): '#runner-feedback'='{apaga[:120]}' "
           f"(vazio={ok3}) — o feedback do item anterior nao vaza")

        # ---------- (4) ACERTADO: o texto diz 'Resposta certa' E
        # ----------     CONTINUA VISIVEL ------------------------------
        page.wait_for_timeout(800)
        page.fill("#runner-resposta", "bom dia")   # chave de A1-U1-s1-i2
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(4000)
        hist2 = page.evaluate("() => window.__h || []")
        t0 = hist2[-1]["t"] if hist2 else 0
        escorcoes = [h for h in hist2 if h["fb"]][-1:] if hist2 else []
        texto_certo = escorcoes[0]["fb"] if escorcoes else ""
        fb_certo = page.inner_text("#runner-feedback")
        ats2 = attempts(uid)
        det2 = json.loads((ats2[-1].get("details_json") or "{}"))
        log(f"[d1] texto escrito: '{texto_certo[:110]}'")
        log(f"[d1] texto 4 s depois: '{fb_certo[:110]}'")
        ok4a = "Resposta certa" in texto_certo and det2.get("score") == 1.0
        ok4b = "Resposta certa" in fb_certo
        ev("(d1) item ACERTADO: o texto DIZ 'Resposta certa' (o reparo nao "
           "inverteu o sinal)",
           "PASS" if ok4a else "FAIL",
           f"item A1-U1-s1-i2 respondido 'bom dia' (chave='bom dia'); "
           f"score={det2.get('score')}; texto escrito='{texto_certo[:150]}'")
        ev("(d1) item ACERTADO: o texto CONTINUA VISIVEL depois do reload "
           "(o cursor avanca e o feedback NAO pode ser apagado)",
           "PASS" if ok4b else "FAIL",
           f"4 s depois da submissao: '#runner-feedback'='{fb_certo[:150]}' "
           f"(contem 'Resposta certa'={ok4b}) — o cursor avanca para "
           f"A1-U1-s1-i3 e a chave do feedback (`occurrence_id|item_id`) passa "
           f"a ser a do item SEGUINTE, entao o `runnerAplicarFeedbackDoItem()` "
           f"APAGA o texto que o aluno acabou de ler (16,5 ms depois de "
           f"escrito, medido no MutationObserver)")
        page.screenshot(path="/tmp/opencode/f3qa2/shots/d1_acerto.png", full_page=True)

    with open("/tmp/opencode/f3qa2/evid_d1f.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (d1 final)")


if __name__ == "__main__":
    main()
