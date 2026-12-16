"""(h) FAIXA DE TRABALHO — o cenario POSITIVO: a faixa SOBE.

Condicoes (regra 9 + 14 + 15):
  (i)   >= 2 sessoes elegiveis ENCERRADAS com accuracy >= 0.80
  (ii)  retencao 7d >= 0.80 (coorte curada, n >= 3)
  (iii) bateria fechada (>= 3 itens `verificada` avaliados na faixa atual)
  (iv)  1 item de SONDAGEM da faixa seguinte ACERTADO (verificada,
        score >= 0.80), na 3a sessao ou posterior

A faixa vem do PLACEMENT (origem 'placement') — o motor adaptativo fica
ATIVO (com origem 'manual' ele fica PAUSADO por regra 9, e o roteiro
(h) de "ajuste manual" cobre esse caso a parte).
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts, opportunities, vocab_rows  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []

sys.path.insert(0, "/opt/odddi-wt/fv-F3")
from app import curriculum  # noqa: E402
import app.plan as _plan  # noqa: E402


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def set_clock(ts):
    r = subprocess.run(["/tmp/opencode/f3qa/run_app.sh", ts], capture_output=True, text=True)
    if "app no ar" not in r.stdout:
        raise RuntimeError(f"app nao subiu: {r.stdout} {r.stderr}")


def chave(item_id, variante="normal"):
    it = curriculum.get_item(item_id)
    if not it:
        return None
    if variante == "curta":
        return _plan._variante_curta(it, it.get("unit_id")).get("answer_key")
    if it.get("item_type") == "multiple_choice":
        return it.get("answer_key")
    if it.get("item_type") == "keyword_set":
        return " ".join(it.get("keywords") or [])
    return None


def main():
    import uuid
    email = f"qa_hpos_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
    # PLACEMENT com 0 acertos -> faixa A1 com origem 'placement' (motor ATIVO)
    r = api("/api/learning/placement", "POST",
            {"answers": [{"id": "p1", "value": "are"}, {"id": "p2", "value": "go"},
                         {"id": "p3", "value": "does"}, {"id": "p4", "value": "for"},
                         {"id": "p5", "value": "stays"}, {"id": "p6", "value": "writes"},
                         {"id": "p7", "value": "nada"}, {"id": "p8", "value": "nada"}]},
            cookie=cookie)
    log(f"placement -> {r.body[:120]}")
    perfil = db_q("SELECT nivel, level_source FROM user_learning WHERE user_id=?", (uid,))[0]
    log(f"perfil inicial: {perfil}")

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()

        dias = ["2026-12-16 09:00:00", "2026-12-17 09:00:00", "2026-12-18 09:00:00",
                "2026-12-19 09:00:00", "2026-12-20 09:00:00", "2026-12-21 09:00:00",
                "2026-12-22 09:00:00", "2026-12-23 09:00:00"]
        subiu = False
        for dia, ts in enumerate(dias, start=1):
            set_clock(ts)
            log(f"=== H+ dia {dia} ({ts}) ===")
            page.goto(BASE + "/", wait_until="networkidle")
            page.wait_for_timeout(1500)
            link = page.query_selector("#home-recomendado-link")
            if link and link.is_enabled():
                link.click()
            else:
                page.goto(BASE + "/conversa", wait_until="networkidle")
            page.wait_for_timeout(2600)
            cur = api("/api/learning/plan/current", cookie=cookie).json
            topo = [(i["kind"], i["item_id"], i["step_id"], i.get("reason"))
                    for i in cur.get("itens", [])]
            log(f"itens dia {dia}: " + json.dumps(topo, ensure_ascii=False))

            for _ in range(25):
                cur = api("/api/learning/plan/current", cookie=cookie).json
                item = cur.get("item_ativo")
                if not item:
                    break
                item_id = item["item_id"]
                if item.get("kind") == "srs":
                    resp = ""
                    for v in vocab_rows(uid):
                        if v["id"] == item.get("vocab_id"):
                            resp = v["pt"]
                            break
                    r = api(f"/api/vocab/{item['vocab_id']}/review", "POST",
                            {"response": resp, "opportunity_id": item.get("opportunity_id"),
                             "session_id": cur["session_id"]}, cookie=cookie)
                    log(f"  SRS {item_id} op={item.get('opportunity_id')} "
                        f"resp='{resp}' -> HTTP {r.status}")
                    page.wait_for_timeout(300)
                    continue
                resp = chave(item_id, item.get("variante", "normal"))
                if resp is None:
                    resp = "Hello, my name is Ana. I am fine, thank you."
                page.fill("#runner-resposta", resp)
                page.click("#btn-enviar-passo")
                page.wait_for_timeout(1400)
                log(f"  {item_id} -> '{resp[:40]}'")

            cur = api("/api/learning/plan/current", cookie=cookie).json
            if cur.get("session_id"):
                fin = api("/api/learning/plan/finish", "POST",
                          {"session_id": cur["session_id"]}, cookie=cookie)
                log(f"  finish -> HTTP {fin.status} status={fin.json.get('status') if fin.json else ''}")

            # drena o RESTO da coorte curada vencida (canal EXTRA: sem
            # session_id) para a retenção 7d ter o denominador certo
            agora = ts
            drenados = 0
            for op in opportunities(uid):
                if op["status"] != "pendente" or op["source"] != "curated":
                    continue
                if op["review_due_at"][:10] > agora[:10]:
                    continue
                trad = ""
                for v in vocab_rows(uid):
                    if v["id"] == op["vocab_id"]:
                        trad = v["pt"]
                        break
                rr = api(f"/api/vocab/{op['vocab_id']}/review", "POST",
                         {"response": trad, "opportunity_id": op["id"]}, cookie=cookie)
                if rr.status == 200:
                    drenados += 1
            log(f"  drenados (canal extra) = {drenados}")

            ins = api("/api/learning/level/insights", cookie=cookie).json
            evd = ins.get("evidence") or {}
            log(f"  nivel={ins.get('nivel')} source={ins.get('source')} "
                f"confidence={ins.get('confidence')}")
            log(f"  condicoes={json.dumps(evd.get('condicoes'), ensure_ascii=False)}")
            log(f"  retencao={json.dumps(evd.get('retencao_7d'), ensure_ascii=False)}")
            log(f"  sondagem={json.dumps(evd.get('sondagem'), ensure_ascii=False)}")
            log(f"  reason={ins.get('reason')}")
            if ins.get("nivel") != "A1":
                subiu = True
                log(f"  >>> A FAIXA SUBIU para {ins.get('nivel')} no dia {dia}")
                break

        # ---- a UI mostra a faixa e a razao --------------------------------
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(2500)
        nivel_ui = page.inner_text("#nivel-atual")
        motivo_ui = page.inner_text("#nivel-motivo")
        log(f"[h+] UI '#nivel-atual'='{nivel_ui}'")
        log(f"[h+] UI '#nivel-motivo'='{motivo_ui}'")
        page.screenshot(path=f"{OUT}/h_pos_promovido.png", full_page=True)

        perfil = db_q("SELECT nivel, level_source, level_reason, level_confidence,"
                      " level_history_json FROM user_learning WHERE user_id=?", (uid,))[0]
        hist = json.loads(perfil.get("level_history_json") or "[]")
        log(f"[h+] perfil: {json.dumps({k: v for k, v in perfil.items() if k != 'level_history_json'}, ensure_ascii=False)}")
        log(f"[h+] historico: {json.dumps(hist, ensure_ascii=False)[:500]}")

        nomeia = bool(re.search(r"accuracy|reten|sondagem|bateria|sess[õo]es",
                                motivo_ui, re.I))
        ev("(h+) com as 4 condicoes a faixa SOBE e a razao aparece",
           "PASS" if (subiu and perfil["level_source"] == "adaptive") else "FAIL",
           f"user_learning.nivel='{perfil['nivel']}' (era A1) "
           f"level_source='{perfil['level_source']}' "
           f"level_confidence={perfil['level_confidence']}; "
           f"level_reason='{(perfil.get('level_reason') or '')[:300]}'; "
           f"historico={json.dumps(hist, ensure_ascii=False)[:400]}; "
           f"UI '#nivel-atual'='{nivel_ui}'")
        ev("(h+2) a UI NOMEIA as condicoes que sustentaram a promocao",
           "PASS" if nomeia else "FAIL",
           f"UI '#nivel-motivo'='{motivo_ui[:400]}' "
           f"(nomeia accuracy/retencao/bateria/sondagem={nomeia})")
        ev("(h+3) a UI NUNCA diz 'nivel CEFR comprovado'",
           "PASS" if "CEFR" not in page.inner_text("body").upper() else "FAIL",
           "a pagina /plano nao contem 'CEFR' (o rotulo e 'faixa de trabalho')")

        with open("/tmp/opencode/f3qa/evid_hpos.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (h+)")


if __name__ == "__main__":
    main()
