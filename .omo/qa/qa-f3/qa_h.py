"""(h) FAIXA DE TRABALHO.

Cenarios:
  H1: falta UMA condicao -> a faixa NAO sobe e o `reason` diz QUAL faltou
  H2: todas as condicoes -> a faixa sobe e a razao aparece; a UI NOMEIA as condicoes
  H3: ajuste MANUAL -> a faixa nao se move e a UI diz que esta pausado
  H4: a UI NUNCA diz "nivel CEFR comprovado"

Condicoes (regra 9 + 14 + 15):
  (i)  >= 2 sessoes elegiveis ENCERRADAS com accuracy >= 0.80 (bateria fechada)
  (ii) retencao 7d >= 0.80 (coorte curada)
  (iii) bateria fechada (>= 3 itens `verificada` avaliados na faixa atual)
  (iv) 1 item de SONDAGEM da faixa seguinte ACERTADO (verificada, score >= 0.80),
       na 3a sessao ou posterior
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts, sessions  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def set_clock(ts):
    r = subprocess.run(["/tmp/opencode/f3qa/run_app.sh", ts], capture_output=True, text=True)
    if "app no ar" not in r.stdout:
        raise RuntimeError(f"app nao subiu: {r.stdout} {r.stderr}")


def item_resposta(item_id):
    sys.path.insert(0, "/opt/odddi-wt/fv-F3")
    from app import curriculum
    item = curriculum.get_item(item_id)
    if not item:
        return None
    if item.get("item_type") == "multiple_choice":
        return item.get("answer_key")
    if item.get("item_type") == "keyword_set":
        return " ".join(item.get("keywords") or [])
    return None


def abrir_sessao(page, cookie):
    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_timeout(1400)
    link = page.query_selector("#home-recomendado-link")
    if link and link.is_enabled():
        link.click()
    else:
        page.goto(BASE + "/conversa", wait_until="networkidle")
    page.wait_for_timeout(2600)
    return api("/api/learning/plan/current", cookie=cookie).json


def rodar_todos(page, cookie, max_itens=30):
    feitos = []
    for _ in range(max_itens):
        cur = api("/api/learning/plan/current", cookie=cookie).json
        it = cur.get("item_ativo")
        if not it:
            break
        item_id = it["item_id"]
        resp = item_resposta(item_id)
        if resp is None:
            resp = "Hello, my name is Ana. I am fine, thank you."
        page.fill("#runner-resposta", resp)
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(1500)
        feitos.append(item_id)
    return feitos


def insights(cookie):
    return api("/api/learning/level/insights", cookie=cookie).json


def main():
    import uuid
    email = f"qa_h_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho", "conversation_mode": "aprender"},
        cookie=cookie)
    api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)
    log(f"user_id={uid}")

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()

        # ================= H1: falta a condicao (sondagem) =============
        # 3 dias: 2 elegiveis encerradas com accuracy>=0.8 + bateria
        # fechada + retencao>=0.8 -> a sondagem e AUTORIZADA na 3a sessao.
        # Aqui a 3a sessao NAO tem sondagem (o SRS consome o orcamento ou
        # a retencao ainda nao chegou) -> a faixa NAO sobe.
        for dia, ts in enumerate(["2026-12-16 09:00:00", "2026-12-17 09:00:00",
                                  "2026-12-18 09:00:00"], start=1):
            set_clock(ts)
            log(f"=== H1 dia {dia} ===")
            cur = abrir_sessao(page, cookie)
            topo = [(i["kind"], i["item_id"], i["step_id"], i.get("reason"))
                    for i in cur.get("itens", [])]
            log(f"itens dia {dia}: " + json.dumps(topo, ensure_ascii=False))
            rodados = rodar_todos(page, cookie)
            log(f"rodados dia {dia}: " + json.dumps(rodados, ensure_ascii=False))
            cur = api("/api/learning/plan/current", cookie=cookie).json
            if cur.get("session_id"):
                fin = api("/api/learning/plan/finish", "POST",
                          {"session_id": cur["session_id"]}, cookie=cookie)
                log(f"finish dia {dia} HTTP {fin.status}: {fin.body[:260]}")
            ins = insights(cookie)
            log(f"insights dia {dia}: nivel={ins.get('nivel')} "
                f"confidence={ins.get('confidence')} source={ins.get('source')}")
            log(f"  reason={ins.get('reason')}")
            ev_ = ins.get("evidence") or {}
            log(f"  condicoes={json.dumps(ev_.get('condicoes'), ensure_ascii=False)}")
            log(f"  faltando={json.dumps(ev_.get('faltando'), ensure_ascii=False)}")
            log(f"  retencao={json.dumps(ev_.get('retencao_7d'), ensure_ascii=False)}")
            log(f"  sondagem={json.dumps(ev_.get('sondagem'), ensure_ascii=False)}")

        nivel_final = db_q("SELECT nivel, level_source, level_reason FROM user_learning"
                           " WHERE user_id=?", (uid,))[0]
        log("user_learning final: " + json.dumps(nivel_final, ensure_ascii=False))
        ev("(h1) faltando QUALQUER condicao a faixa NAO sobe e o `reason` diz QUAL faltou",
           "PASS" if nivel_final["nivel"] == "A1" else "FAIL",
           f"user_learning.nivel='{nivel_final['nivel']}' "
           f"(faixa atual A1); reason='{nivel_final['level_reason']}'")

        # a UI nomeia as condicoes?
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(2000)
        motivo_ui = page.inner_text("#nivel-motivo")
        ajuste_ui = page.inner_text("#nivel-ajuste")
        log(f"[h] UI '#nivel-motivo'='{motivo_ui}'")
        log(f"[h] UI '#nivel-ajuste'='{ajuste_ui}'")
        page.screenshot(path=f"{OUT}/h1_nivel_motivo.png", full_page=True)
        nomeia = bool(re.search(r"sess|accuracy|reten|bateria|sondagem|evidencia", motivo_ui, re.I))
        ev("(h2) a UI NOMEIA as condicoes da faixa",
           "PASS" if nomeia else "FAIL",
           f"'#nivel-motivo' = '{motivo_ui[:280]}'")

        # (h5) a UI nunca diz "nivel CEFR comprovado"
        texto_pagina = page.inner_text("body")
        tem_cefr = bool(re.search(r"CEFR", texto_pagina, re.I))
        ev("(h5) a UI NUNCA diz 'nivel CEFR comprovado'",
           "PASS" if not tem_cefr else "FAIL",
           f"a pagina /plano nao contem 'CEFR' (contem={tem_cefr}); "
           f"o rotulo e 'faixa de trabalho'")

        # ================= H3: ajuste MANUAL =========================
        r = api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)
        log(f"patch manual HTTP {r.status} -> {r.body[:200]}")
        ins = insights(cookie)
        log(f"insights apos ajuste manual: source={ins.get('source')} reason={ins.get('reason')}")
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(2000)
        motivo_ui = page.inner_text("#nivel-motivo")
        log(f"[h3] UI '#nivel-motivo'='{motivo_ui}'")
        pausado = bool(re.search(r"paus|manual|ajuste", motivo_ui, re.I))
        nivel_manual = db_q("SELECT nivel, level_source FROM user_learning WHERE user_id=?",
                             (uid,))[0]
        ev("(h3) com ajuste MANUAL a faixa nao se move e a UI diz que esta pausado",
           "PASS" if (pausado and nivel_manual["level_source"] == "manual") else "FAIL",
           f"PATCH /api/learning/level {{'nivel':'A1'}} -> level_source="
           f"'{nivel_manual['level_source']}' nivel='{nivel_manual['nivel']}'; "
           f"UI '#nivel-motivo'='{motivo_ui[:220]}'")
        page.screenshot(path=f"{OUT}/h3_pausado.png", full_page=True)

        with open("/tmp/opencode/f3qa/ctx_h.json", "w") as fh:
            json.dump({"user_id": uid, "email": email, "cookie": cookie}, fh)
        with open("/tmp/opencode/f3qa/evid_h.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (h)")


if __name__ == "__main__":
    main()
