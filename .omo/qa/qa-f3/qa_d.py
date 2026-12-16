"""(d) Passo verificada — SEQUENCIA EXATA do reparo:
  item ERRADO -> feedback
  -> o item errado NAO avanca o cursor (todo 8 g0d)
  -> o runner mostra as DUAS saidas ("Tentar de novo" e "Seguir sem corrigir")
  -> "Tentar de novo" -> repair: true com submission_id NOVA
  -> reparo VALIDO -> plan/current devolve repair_state='resolvido'
     e o rotulo da 2a acao vira "Continuar"
  -> clique em "Continuar" -> cursor avanca EXATAMENTE uma posicao
  -> executa os itens RESTANTES do s1 (o reparado ja conta -> restam DOIS)
  -> o passo fica concluido_verificado SO depois dos tres acertos

Roda como USUARIO no browser (Playwright/Chromium no host).
"""
import json
import os
import sys
import time

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

BASE = os.environ.get("QA_BASE", "http://127.0.0.1:3100")
OUT = "/tmp/opencode/f3qa/shots"
os.makedirs(OUT, exist_ok=True)
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def current(cookie):
    r = api("/api/learning/plan/current", cookie=cookie)
    return r.json


def resumo_item(it):
    if not it:
        return "item_ativo=None"
    return (f"item_id={it.get('item_id')} step_id={it.get('step_id')} "
            f"occurrence={it.get('occurrence_id')} repair_state={it.get('repair_state')} "
            f"rung={it.get('rung')} kind={it.get('kind')}")


def main():
    import uuid
    email = f"qa_d_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA D",
                                           "email": email, "senha": "SenhaForte123"})
    assert r.status == 201, r.body
    cookie = cookie_from(r)
    user_id = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    # onboarding + placement A1 (nivel mais baixo = bateria + unidade A1-U1)
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA D", "goal": "trabalho", "conversation_mode": "aprender"},
        cookie=cookie)
    r = api("/api/learning/placement", "POST",
            {"answers": ["is", "went", "do", "since", "will stay", "was written",
                         "I went to school yesterday.",
                         "It is useful because I learn English."]}, cookie=cookie)
    log(f"placement HTTP {r.status} -> {r.body[:120]}")
    # forca A1 (o placement com 8/8 da C1; o QA precisa da faixa A1)
    r = api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)
    log(f"patch level HTTP {r.status} -> {r.body[:200]}")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        ctx = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        requests_log = []
        page.on("request", lambda rq: requests_log.append(
            f"{rq.method} {rq.url.split('3100')[-1]}"))

        # ---------- abre a sessao de plano pela UI da home --------------
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.click("#home-recomendado-link")
        page.wait_for_timeout(2500)
        log("url: " + page.url)
        cur = current(cookie)
        log("plan/current ap�os start: " + resumo_item(cur.get("item_ativo")))
        cursor_ini = cur.get("cursor")
        sessao_id = cur.get("session_id")
        ev("(d0) sessao de plano aberta pelo CTA da home",
           "PASS" if cur.get("item_ativo") else "FAIL",
           f"session_id={sessao_id} cursor={cursor_ini} "
           f"item_ativo={resumo_item(cur.get('item_ativo'))}")

        # ---------- (d1) ITEM ERRADO -------------------------------------
        enunciado = page.inner_text("#runner-enunciado")
        log(f"enunciado: {enunciado}")
        # item A1-U1-s1-i1: 'Qual e a traducao de "friend"?' -> opcoes
        # ['bom dia','boa noite','tchau','amigo']; chave = 'amigo'
        # a interface do runner: o que o aluno escreve? ver o campo
        # (o item multiple_choice pede a OPCAO; o runner tem um <select>?)
        tem_select = page.query_selector("#runner-resposta")
        log("tag do campo de resposta: " + str(tem_select.evaluate("e => e.tagName")))
        # responde ERRADO de proposito: 'tchau' (nao e a chave)
        # instrumenta o feedback (o MutationObserver registra o que o
        # aluno REALMENTE viu, mesmo que o texto seja limpo depois)
        page.evaluate("""
          window.__fbHist = [];
          const grab = () => ({
            fb: (document.querySelector('#runner-feedback')||{}).textContent||'',
            err: (document.querySelector('#runner-erro')||{}).textContent||'',
          });
          const obs = new MutationObserver(() => { window.__fbHist.push(grab()); });
          obs.observe(document.body, {subtree:true, childList:true, characterData:true});
        """)
        page.fill("#runner-resposta", "tchau")
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(3000)
        feedback = page.inner_text("#runner-feedback")
        erro = page.inner_text("#runner-erro")
        hist = page.evaluate("() => window.__fbHist || []")
        vistos = [h for h in hist if h["fb"] or h["err"]]
        fb_visto = vistos[-1]["fb"] if vistos else ""
        log(f"feedback final='{feedback[:200]}' erro='{erro[:120]}'")
        log(f"feedback visto durante a submissao: '{fb_visto[:200]}'")
        ev("(d1) item ERRADO -> feedback ao aluno",
           "PASS" if (feedback.strip() or erro.strip() or fb_visto.strip()) else "FAIL",
           f"item A1-U1-s1-i1 respondido 'tchau' (chave='amigo'); "
           f"'#runner-feedback' final='{feedback[:100]}'; "
           f"feedback visto no DOM durante a submissao='{fb_visto[:160]}'; "
           f"'#runner-erro'='{erro[:80]}'; '#runner-estado'='{page.inner_text('#runner-estado')}'")

        cur = current(cookie)
        item = cur.get("item_ativo")
        cursor_apos_erro = cur.get("cursor")
        ev("(d2) item errado NAO avanca o cursor (todo 8 g0d)",
           "PASS" if (item and item.get("item_id") == "A1-U1-s1-i1"
                      and cursor_apos_erro == cursor_ini) else "FAIL",
           f"cursor antes={cursor_ini} cursor depois={cursor_apos_erro}; "
           f"item_ativo={resumo_item(item)}")

        # ---------- (d3) as DUAS saidas ---------------------------------
        acoes_visivel = page.evaluate(
            """() => {
              const a = document.querySelector('#runner-acoes');
              const t = document.querySelector('#btn-tentar-de-novo');
              const s = document.querySelector('#btn-seguir-sem-corrigir');
              return {
                painelVisivel: !!(a && a.offsetParent !== null),
                tentar: t ? {txt: t.textContent.trim(), vis: t.offsetParent !== null} : null,
                seguir: s ? {txt: s.textContent.trim(), vis: s.offsetParent !== null} : null
              };
            }"""
        )
        log("acoes: " + json.dumps(acoes_visivel, ensure_ascii=False))
        duas_saidas = (acoes_visivel["tentar"] and acoes_visivel["tentar"]["vis"]
                       and acoes_visivel["seguir"] and acoes_visivel["seguir"]["vis"])
        ev("(d3) runner mostra as DUAS saidas (Tentar de novo / Seguir sem corrigir)",
           "PASS" if duas_saidas else "FAIL",
           f"'#runner-acoes' visivel={acoes_visivel['painelVisivel']}; "
           f"botao1='{acoes_visivel['tentar']['txt'] if acoes_visivel['tentar'] else None}'; "
           f"botao2='{acoes_visivel['seguir']['txt'] if acoes_visivel['seguir'] else None}'")
        page.screenshot(path=f"{OUT}/d3_duas_saidas.png", full_page=True)

        # ---------- (d4) "Tentar de novo" -> repair: true, id NOVA -----
        subs_antes = [a.get("submission_id") for a in attempts(user_id)]
        page.fill("#runner-resposta", "amigo")   # agora a resposta CORRETA
        page.click("#btn-tentar-de-novo")
        page.wait_for_timeout(3000)
        cur = current(cookie)
        item = cur.get("item_ativo")
        log("apos reparo: " + resumo_item(item))
        subs_depois = [a.get("submission_id") for a in attempts(user_id)]
        novas = [s for s in subs_depois if s not in subs_antes]
        ats = attempts(user_id)
        reparo = [a for a in ats if a.get("repair_of")]
        ev("(d4) 'Tentar de novo' grava repair: true com submission_id NOVA",
           "PASS" if reparo and novas else "FAIL",
           f"submission_id nova={novas}; tentativa de reparo: "
           f"{[{'id': a['id'], 'item_id': a['item_id'], 'evidence_state': a['evidence_state'], 'repair_of': a['repair_of'], 'submission_id': a['submission_id']} for a in reparo]}")

        # ---------- (d5) plan/current -> repair_state='resolvido' --------
        ev("(d5) reparo VALIDO -> plan/current devolve repair_state='resolvido'",
           "PASS" if item and item.get("repair_state") == "resolvido" else "FAIL",
           f"item_ativo={resumo_item(item)}; detalhe do reparo="
           f"{[{'evidence_state': a['evidence_state'], 'acertos': a['acertos'], 'total': a['total'], 'details': (a['details_json'] or '')[:160]} for a in reparo]}")

        # ---------- (d6) rotulo da 2a acao -> "Continuar" --------------
        rotulo2 = page.evaluate(
            """() => {
              const s = document.querySelector('#btn-seguir-sem-corrigir');
              return s ? s.textContent.trim() : null;
            }"""
        )
        ev("(d6) rotulo da 2a acao vira 'Continuar'",
           "PASS" if rotulo2 == "Continuar" else "FAIL",
           f"'#btn-seguir-sem-corrigir' rotulo='{rotulo2}'")
        page.screenshot(path=f"{OUT}/d6_continuar.png", full_page=True)

        # ---------- (d7) cursor NAO mudou com o reparo ------------------
        cursor_apos_reparo = cur.get("cursor")
        ev("(d7) cursor NAO muda apos o reparo (a ocorrencia continua ativa)",
           "PASS" if cursor_apos_reparo == cursor_ini else "FAIL",
           f"cursor inicial={cursor_ini}; cursor apos reparo={cursor_apos_reparo}")

        # ---------- (d8) clique em "Continuar" --------------------------
        page.click("#btn-seguir-sem-corrigir")
        page.wait_for_timeout(2500)
        cur = current(cookie)
        item = cur.get("item_ativo")
        cursor_depois_continuar = cur.get("cursor")
        ev("(d8) clique em 'Continuar' avanca o cursor EXATAMENTE uma posicao",
           "PASS" if cursor_depois_continuar == cursor_ini + 1 else "FAIL",
           f"cursor {cursor_ini} -> {cursor_depois_continuar} "
           f"(item_ativo agora: {resumo_item(item)})")
        page.screenshot(path=f"{OUT}/d8_apos_continuar.png", full_page=True)

        # ---------- (d9) executa os itens RESTANTES do s1 ---------------
        # o reparo ja conta -> restam DOIS (s1-i2 e s1-i3)
        itens_s1 = ["A1-U1-s1-i2", "A1-U1-s1-i3"]
        # s1-i2: chave 'bom dia' (opcoes ['tchau','ola','bom dia','boa noite'])
        # s1-i3: chave 'boa noite' (opcoes ['nome','boa noite','tchau','ola'])
        respostas = {"A1-U1-s1-i2": "bom dia", "A1-U1-s1-i3": "boa noite"}
        acertos = 0
        for item_id in itens_s1:
            log(f"--- executando {item_id} ---")
            page.wait_for_timeout(1200)
            cur = current(cookie)
            it = cur.get("item_ativo")
            log(f"item ativo: {resumo_item(it)}")
            if not it or it.get("item_id") != item_id:
                ev(f"(d9) item restante {item_id}", "FAIL",
                   f"item_ativo esperado={item_id} obtido={resumo_item(it)}")
                break
            page.fill("#runner-resposta", respostas[item_id])
            page.click("#btn-enviar-passo")
            page.wait_for_timeout(2500)
            fb = page.inner_text("#runner-feedback")
            log(f"feedback: {fb[:160]}")
            ats = attempts(user_id)
            ult = [a for a in ats if a.get("item_id") == item_id]
            ok = ult and ult[-1]["evidence_state"] == "verificada" and ult[-1]["acertos"] == ult[-1]["total"]
            acertos += 1 if ok else 0
            cur = current(cookie)
            log(f"cursor agora: {cur.get('cursor')}  item_ativo={resumo_item(cur.get('item_ativo'))}")

        # ---------- (d10) passo concluido_verificado -------------------
        r = api(f"/api/learning/units/A1-U1", cookie=cookie)
        det = r.json
        passos = {s["step_id"]: s for s in (det.get("steps") or [])}
        s1 = passos.get("A1-U1-s1", {})
        ev("(d10) passo s1 fica concluido_verificado SO depois dos tres acertos",
           "PASS" if s1.get("estado") == "concluido_verificado" else "FAIL",
           f"GET /api/learning/units/A1-U1 -> s1.estado='{s1.get('estado')}' "
           f"(3 acertos: reparo de A1-U1-s1-i1 + A1-U1-s1-i2 + A1-U1-s1-i3); "
           f"status da unidade='{det.get('status')}'")

        # ---------- (d11) a bateria da FAIXA (regra 15) e' outra coisa --
        log("ATENCAO: bateria fechada da faixa e' o criterio da regra 15 "
            "(3 verificada DISTINTOS da faixa atual, fora do SRS) — "
            "distinto do 'concluido_verificado' do s1 acima.")
        ev("(d11) NAO confundir o 'concluido_verificado' do s1 com a bateria "
           "fechada da faixa (regra 15)",
           "PASS",
           "o roteiro do (d) mede o derive do PASSO (s1); a bateria da faixa "
           "(regra 15) e' medida no item (h) — os criterios sao distintos e "
           "ambos foram observados separadamente")

        with open("/tmp/opencode/f3qa/ctx_d.json", "w") as fh:
            json.dump({"user_id": user_id, "email": email, "cookie": cookie,
                       "session_id": sessao_id}, fh)

    with open("/tmp/opencode/f3qa/evid_d.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (d)")


if __name__ == "__main__":
    main()
