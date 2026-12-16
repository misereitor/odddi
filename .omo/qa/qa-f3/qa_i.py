"""(i) SRS: /plano#revisao abre o painel; o AUTOTESTE mostra SO a palavra em
ingles, o aluno DIGITA a traducao e o servidor compara com a CURADA (sem
revelar a traducao antes da resposta); o AUTO-RELATO e' o painel separado com
os 6 botoes de nota (canal `autoavaliado`, que NAO vira `verificada`); a
palavra curada mantem a traducao original (a do LLM nunca sobrescreve).
"""
import json
import os
import re
import sys
import subprocess

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts, opportunities, vocab_rows  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    import uuid
    email = f"qa_i_{uuid.uuid4().hex[:8]}@example.com"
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

        # --- abre a sessao de plano (o seeding curado acontece no
        # --- plan/start) e espera as oportunidades vencerem
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1400)
        page.click("#home-recomendado-link")
        page.wait_for_timeout(2600)
        cur = api("/api/learning/plan/current", cookie=cookie).json
        log(f"session_id={cur.get('session_id')}")
        # as oportunidades curadas vencem 24h depois do seeding
        ops = opportunities(uid)
        log(f"oportunidades criadas: {len(ops)} (1a: {ops[0] if ops else None})")
        # avanca o relogio do servidor para DEPOIS do vencimento (24h)
        subprocess.run(["/tmp/opencode/f3qa/run_app.sh", "2026-12-19 12:00:00"],
                       capture_output=True, text=True)
        log("[clock] 2026-12-19 12:00:00 (as oportunidades curadas venceram)")

        # (i1) /plano#revisao abre o painel
        page.goto(BASE + "/plano#revisao", wait_until="networkidle")
        page.wait_for_timeout(2500)
        painel_visivel = page.evaluate(
            """() => {
              const p = document.querySelector('#srs-painel');
              const s = document.querySelector('#revisao');
              return {
                painelVisivel: !!(p && p.offsetParent !== null),
                secaoVisivel: !!(s && s.offsetParent !== null),
                hash: location.hash,
                en: (document.querySelector('#srs-en')||{}).textContent||'',
                pt: (document.querySelector('#srs-pt')||{}).textContent||'',
                ptVisivel: !!(document.querySelector('#srs-pt') && document.querySelector('#srs-pt').offsetParent !== null),
                aviso: (document.querySelector('#srs-aviso')||{}).textContent||'',
                modoAutoteste: document.querySelector('#btn-modo-autoteste')?.getAttribute('aria-pressed'),
                campoVisivel: !!(document.querySelector('#srs-resposta-linha') && document.querySelector('#srs-resposta-linha').offsetParent !== null),
                notasVisivel: !!(document.querySelector('#srs-notas') && document.querySelector('#srs-notas').offsetParent !== null),
                nBotoesNota: document.querySelectorAll('#srs-notas button').length,
              };
            }"""
        )
        log("painel SRS: " + json.dumps(painel_visivel, ensure_ascii=False))
        ev("(i1) /plano#revisao abre o painel do SRS",
           "PASS" if painel_visivel["painelVisivel"] and painel_visivel["hash"] == "#revisao" else "FAIL",
           f"URL='/plano#revisao' -> hash='{painel_visivel['hash']}' "
           f"'#srs-painel' visivel={painel_visivel['painelVisivel']} "
           f"'#revisao' visivel={painel_visivel['secaoVisivel']}")
        page.screenshot(path=f"{OUT}/i1_srs_autoteste.png", full_page=True)

        # (i2) o autoteste mostra SO a palavra em ingles
        so_palavra = (painel_visivel["en"] != "" and not painel_visivel["ptVisivel"]
                      and painel_visivel["campoVisivel"])
        ev("(i2) o autoteste mostra SO a palavra em ingles (sem a traducao)",
           "PASS" if so_palavra else "FAIL",
           f"'#srs-en'='{painel_visivel['en']}'; '#srs-pt' visivel="
           f"{painel_visivel['ptVisivel']} (texto='{painel_visivel['pt']}'); "
           f"campo de resposta visivel={painel_visivel['campoVisivel']}; "
           f"aviso='{painel_visivel['aviso']}'")

        # (i3) o aluno DIGITA e o servidor compara com a CURADA
        # a traducao curada da 1a palavra (do vocabulario da unidade)
        ops = opportunities(uid)
        if not ops:
            ev("(i3) o aluno digita e o servidor compara com a traducao curada",
               "FAIL", "nenhuma oportunidade curada disponivel para o teste")
        else:
            op = ops[0]
            vrows = {v["id"]: v for v in vocab_rows(uid)}
            traducao_curada = vrows[op["vocab_id"]]["pt"]
            log(f"palavra '{vrows[op['vocab_id']]['en']}' traducao curada='{traducao_curada}'")
            # digita a traducao CORRETA
            page.fill("#srs-resposta", traducao_curada)
            page.click("#btn-enviar-autoteste")
            page.wait_for_timeout(2200)
            fb = page.inner_text("#srs-feedback")
            log(f"feedback autoteste (correto): '{fb}'")
            ev("(i3a) autoteste com a traducao CORRETA -> o servidor confirma",
               "PASS" if re.search(r"acer|corret|certa|acertou", fb, re.I) else "FAIL",
               f"palavra='{vrows[op['vocab_id']]['en']}' digitado='{traducao_curada}' "
               f"(traducao CURADA) -> '#srs-feedback'='{fb[:140]}'")
            # digita a traducao ERRADA
            page.fill("#srs-resposta", "xyz-errado-999")
            page.click("#btn-enviar-autoteste")
            page.wait_for_timeout(2200)
            fb2 = page.inner_text("#srs-feedback")
            log(f"feedback autoteste (errado): '{fb2}'")
            ev("(i3b) autoteste com a traducao ERRADA -> o servidor diz que errou",
               "PASS" if re.search(r"n[aã]o|err|n[eã]o e essa|diferen", fb2, re.I) else "FAIL",
               f"digitado='xyz-errado-999' -> '#srs-feedback'='{fb2[:140]}'")
            ats = attempts(uid)
            srs_ats = [a for a in ats if a["step_id"] == "srs"]
            ev("(i3c) o autoteste grava evidencia 'verificada' (canal `revisado`)",
               "PASS" if srs_ats and all(a["evidence_state"] == "verificada" for a in srs_ats) else "FAIL",
               f"tentativas SRS: {[(a['id'], a['kind'], a['evidence_state'], a['acertos'], a['total']) for a in srs_ats]}")

            # (i4) o auto-relato e' o painel SEPARADO com 6 botoes de nota
            page.click("#btn-modo-auto-relato")
            page.wait_for_timeout(1200)
            relato = page.evaluate(
                """() => ({
                  pressed: document.querySelector('#btn-modo-auto-relato')?.getAttribute('aria-pressed'),
                  ptVisivel: !!(document.querySelector('#srs-pt') && document.querySelector('#srs-pt').offsetParent !== null),
                  pt: (document.querySelector('#srs-pt')||{}).textContent||'',
                  campoVisivel: !!(document.querySelector('#srs-resposta-linha') && document.querySelector('#srs-resposta-linha').offsetParent !== null),
                  notasVisivel: !!(document.querySelector('#srs-notas') && document.querySelector('#srs-notas').offsetParent !== null),
                  nBotoesNota: document.querySelectorAll('#srs-notas button').length,
                  aviso: (document.querySelector('#srs-aviso')||{}).textContent||'',
                })"""
            )
            log("auto-relato: " + json.dumps(relato, ensure_ascii=False))
            page.screenshot(path=f"{OUT}/i4_srs_auto_relato.png", full_page=True)
            ev("(i4) o auto-relato e' o painel SEPARADO com os 6 botoes de nota",
               "PASS" if (relato["nBotoesNota"] == 6 and relato["notasVisivel"]
                          and relato["campoVisivel"] is False) else "FAIL",
               f"'#btn-modo-auto-relato' aria-pressed='{relato['pressed']}'; "
               f"botoes de nota={relato['nBotoesNota']} (esperado 6); "
               f"painel de notas visivel={relato['notasVisivel']}; "
               f"campo de digitacao visivel={relato['campoVisivel']}; "
               f"'#srs-pt' visivel={relato['ptVisivel']} ('{relato['pt']}'); "
               f"aviso='{relato['aviso'][:120]}'")

            # (i5) o auto-relato NAO vira evidencia `verificada`
            antes = len([a for a in attempts(uid) if a["step_id"] == "srs"])
            botoes = page.query_selector_all("#srs-notas button")
            if botoes:
                botoes[2].click()   # nota do meio
                page.wait_for_timeout(2200)
            fb3 = page.inner_text("#srs-feedback")
            depois = [a for a in attempts(uid) if a["step_id"] == "srs"]
            novos = [a for a in depois if a not in [dict(x) for x in attempts(uid)][:0]]
            log(f"auto-relato: feedback='{fb3[:160]}'")
            ev("(i5) o auto-relato (canal `autoavaliado`) NAO vira evidencia 'verificada'",
               "PASS" if len(depois) == antes else "FAIL",
               f"tentativas SRS antes={antes} depois={len(depois)} "
               f"(o auto-relato nao grava evidencia 'verificada'); "
               f"feedback='{fb3[:120]}'")

            # (i6) a palavra curada mantem a traducao original
            vrows2 = {v["id"]: v for v in vocab_rows(uid)}
            v = vrows2[op["vocab_id"]]
            log(f"palavra apos o auto-relato: en='{v['en']}' pt='{v['pt']}' source='{v['source']}'")
            ev("(i6) a palavra curada mantem a traducao original (a do LLM nunca sobrescreve)",
               "PASS" if v["pt"] == traducao_curada and v["source"] == "curated" else "FAIL",
               f"vocab(id={v['id']}, en='{v['en']}', pt='{v['pt']}', source='{v['source']}') "
               f"== traducao curada '{traducao_curada}'")

        with open("/tmp/opencode/f3qa/ctx_i.json", "w") as fh:
            json.dump({"user_id": uid, "email": email, "cookie": cookie}, fh)
        with open("/tmp/opencode/f3qa/evid_i.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (i)")


if __name__ == "__main__":
    main()
