"""(e) Passo praticada, (f) conclusao (a unidade NAO vira dominada com uma
sessao so — falta a 2a `praticada` de `s4` em dia distinto), (g)
'Encerrar sessao' NAO marca dominada.

Usa o ciclo do plano (plan/start -> item -> plan/finish) pelo runner da UI.
"""
import json
import os
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts, sessions  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
OUT = "/tmp/opencode/f3qa/shots"
os.makedirs(OUT, exist_ok=True)
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def resumo_item(it):
    if not it:
        return "item_ativo=None"
    return (f"item_id={it.get('item_id')} step_id={it.get('step_id')} "
            f"repair_state={it.get('repair_state')}")


def novo_usuario(sufixo):
    import uuid
    email = f"qa_{sufixo}_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho", "conversation_mode": "aprender"},
        cookie=cookie)
    api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)
    return uid, email, cookie


def main():
    uid, email, cookie = novo_usuario("efg")
    log(f"user_id={uid}")

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.click("#home-recomendado-link")
        page.wait_for_timeout(2500)

        cur = api("/api/learning/plan/current", cookie=cookie).json
        log("plan: " + json.dumps([i["item_id"] for i in cur.get("itens", [])], ensure_ascii=False))

        # ---- percorre o s1 (3 acertos), o s2 (2 acertos) e o s3 (praticada)
        RESPOSTAS = {
            "A1-U1-s1-i1": "amigo", "A1-U1-s1-i2": "bom dia", "A1-U1-s1-i3": "boa noite",
            "A1-U1-s2-i1": "hello my name is ana",
            "A1-U1-s2-i2": "nice to meet you",
            "A1-U1-s3-i1": "good morning friend",
        }
        ordem = ["A1-U1-s1-i1", "A1-U1-s1-i2", "A1-U1-s1-i3",
                 "A1-U1-s2-i1", "A1-U1-s2-i2", "A1-U1-s3-i1"]
        for item_id in ordem:
            page.wait_for_timeout(800)
            cur = api("/api/learning/plan/current", cookie=cookie).json
            it = cur.get("item_ativo")
            if not it or it.get("item_id") != item_id:
                log(f"!! esperado {item_id}, ativo={resumo_item(it)}")
                continue
            page.fill("#runner-resposta", RESPOSTAS[item_id])
            page.click("#btn-enviar-passo")
            page.wait_for_timeout(1800)
            log(f"feito {item_id}")

        ats = attempts(uid)
        log("evidencias: " + json.dumps(
            [{"item": a["item_id"], "step": a["step_id"], "kind": a["kind"],
              "state": a["evidence_state"], "acertos": a["acertos"], "total": a["total"]}
             for a in ats], ensure_ascii=False, indent=1))

        # ---- (e) a pratica guiada do s3 = 'praticada' (sem nota) --------
        s3 = [a for a in ats if a["step_id"] == "A1-U1-s3"]
        ev("(e1) passo praticada: a evidencia do s3 e 'praticada' (sem nota)",
           "PASS" if s3 and s3[0]["evidence_state"] == "praticada" else "FAIL",
           f"tentativa s3: {[(a['id'], a['kind'], a['evidence_state'], 'acertos=' + str(a['acertos']), 'total=' + str(a['total'])) for a in s3]} "
           f"(sem nota numerica: acertos/total = 0/0)")

        # ---- (e2) o s4 (producao livre) pelo CICLO DO PLANO -----------
        # o s4 entra na fila de repeticao no dia SEGUINTE; no mesmo dia
        # o plano pode oferecer o s4 como fallback. Forca o s4 no ciclo
        # do plano: monta um plano com a unidade e responde o s4.
        cur = api("/api/learning/plan/current", cookie=cookie).json
        log("item ativo depois do s3: " + resumo_item(cur.get("item_ativo")))
        if cur.get("item_ativo") and cur["item_ativo"].get("step_id") == "A1-U1-s3-i1":
            # o s3 ja foi respondido; o cursor deve ter avancado
            pass
        # o s4 NAO esta no plano de hoje (o `_montar_tarefa_new` so poe
        # o s3 enquanto nao praticado). O s4 entra como 'repeat' no dia
        # seguinte. Encerra a sessao de hoje e verifica.
        page.screenshot(path=f"{OUT}/efg_antes_encerrar.png", full_page=True)

        # ---- (g) "Encerrar sessao" NAO marca dominada -------------------
        r = api("/api/learning/plan/finish", "POST", {"session_id": cur["session_id"]},
                cookie=cookie)
        log(f"plan/finish HTTP {r.status} -> {r.body[:200]}")
        unit = api("/api/learning/units/A1-U1", cookie=cookie).json
        log("unit status depois do finish: " + str(unit.get("status")) + " | motivo=" + str(unit.get("motivo")))
        log("faltam: " + json.dumps(unit.get("faltam"), ensure_ascii=False))
        ev("(g) 'Encerrar sessao' NAO marca a unidade como dominada",
           "PASS" if unit.get("status") != "dominada" else "FAIL",
           f"POST /api/learning/plan/finish HTTP {r.status}; "
           f"GET /api/learning/units/A1-U1 -> status='{unit.get('status')}' "
           f"motivo='{unit.get('motivo')}'")
        ev("(f1) a unidade NAO vira 'dominada' com uma sessao so",
           "PASS" if unit.get("status") != "dominada" else "FAIL",
           f"apos 1 sessao (s1 3/3, s2 2/2, s3 praticada): status='{unit.get('status')}' "
           f"motivo='{unit.get('motivo')}' faltam={unit.get('faltam')}")

        # ---- (f2) a UI diz O QUE FALTA --------------------------------
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(2000)
        motivo_ui = ""
        passos_ui = ""
        for sel in ("#escada-motivo", "#escada-status", "#unidade-atual-status"):
            if page.query_selector(sel):
                t = page.inner_text(sel).strip()
                if t:
                    motivo_ui += f"[{sel}] {t} | "
        # o runner tambem mostra "O que falta"
        page.goto(BASE + "/conversa", wait_until="networkidle")
        page.wait_for_timeout(2000)
        if page.query_selector("#runner-derivado-motivo"):
            motivo_ui += "[#runner-derivado-motivo] " + page.inner_text("#runner-derivado-motivo").strip() + " | "
        if page.query_selector("#runner-derivado-status"):
            motivo_ui += "[#runner-derivado-status] " + page.inner_text("#runner-derivado-status").strip() + " | "
        page.screenshot(path=f"{OUT}/efg_o_que_falta.png", full_page=True)
        log("UI 'o que falta': " + motivo_ui)
        fala_falta = bool(re.search(r"pratic|falta|s4|produ|distint|dia", motivo_ui, re.I))
        ev("(f2) a UI diz O QUE FALTA (2a praticada de s4 em dia distinto)",
           "PASS" if fala_falta else "FAIL",
           f"texto da UI: {motivo_ui[:400]}")

        # ---- (e3) o s4 (producao livre) e o que conta para o dominio --
        # (o ciclo do plano do dia seguinte — ve qa_f2.py)

        with open("/tmp/opencode/f3qa/ctx_efg.json", "w") as fh:
            json.dump({"user_id": uid, "email": email, "cookie": cookie}, fh)

    with open("/tmp/opencode/f3qa/evid_efg.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (e/f/g)")


if __name__ == "__main__":
    import re
    main()
