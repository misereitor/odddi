"""Cenario MULTI-DIA completo (faketime) para (b), (c), (e), (f), (g), (h).

Dias:
  D1: s1 (3 acertos) + s2 (2 acertos) + s3 (praticada guiada) -> bateria 3/3
      + s4 (producao livre)  [via ciclo do plano]
  D2: s4 de novo (2a producao livre) -> a unidade deve ficar DOMINADA
  D3+: sessoes para a faixa (2 elegiveis encerradas + retencao + sondagem)
"""
import json
import re
import os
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
    r = subprocess.run(["/tmp/opencode/f3qa/run_app.sh", ts],
                       capture_output=True, text=True)
    if "app no ar" not in r.stdout:
        raise RuntimeError(f"app nao subiu com faketime={ts}: {r.stdout} {r.stderr}")
    log(f"[clock {ts}] app no ar")


def item_resposta(item_id):
    """A resposta CORRETA (curada) de um item fechado — lida do curriculo
    do SERVIDOR (o QA nao inventa gabarito)."""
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


def rodar(page, cookie, alvos=None, max_itens=30, log_prefix="  "):
    """Executa os itens do plano (curriculum-correct) via runner da UI."""
    feitos = []
    for _ in range(max_itens):
        cur = api("/api/learning/plan/current", cookie=cookie).json
        it = cur.get("item_ativo")
        if not it:
            break
        item_id = it["item_id"]
        if alvos and item_id not in alvos:
            log(f"{log_prefix}parando antes de {item_id} (fora da lista)")
            break
        resp = item_resposta(item_id)
        if resp is None:
            # item de producao (s3/s4): resposta em ingles livre
            resp = ("Hello, my name is Ana. I am fine, thank you. "
                    "I go to school every day and I like my job.")
        page.fill("#runner-resposta", resp)
        page.click("#btn-enviar-passo")
        page.wait_for_timeout(1600)
        feitos.append(item_id)
        log(f"{log_prefix}{item_id} -> '{resp[:40]}'")
    return feitos


def main():
    import uuid
    email = f"qa_bcfh_{uuid.uuid4().hex[:8]}@example.com"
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

        # ============ DIA 1: s1 + s2 + s3 ==============================
        set_clock("2026-12-16 09:00:00")
        log("=== DIA 1 ===")
        cur = abrir_sessao(page, cookie)
        itens_d1 = [(i["kind"], i["item_id"], i["step_id"], i.get("reason"))
                    for i in cur.get("itens", [])]
        log("itens dia 1: " + json.dumps(itens_d1, ensure_ascii=False))
        rodados = rodar(page, cookie)
        log("rodados dia 1: " + json.dumps(rodados, ensure_ascii=False))
        cur = api("/api/learning/plan/current", cookie=cookie).json
        log("item ativo no fim do dia 1: " + json.dumps(
            {"cursor": cur.get("cursor"),
             "item_ativo": (cur.get("item_ativo") or {}).get("item_id")}, ensure_ascii=False))
        # o s4 NAO esta no dia 1 (o `_montar_tarefa_new` so poe o s3
        # enquanto nao praticado); ele aparece como 'repeat' no dia 2.
        fin = api("/api/learning/plan/finish", "POST", {"session_id": cur["session_id"]},
                  cookie=cookie)
        log(f"finish dia1 HTTP {fin.status}")
        ats = attempts(uid)
        log("evidencias dia 1: " + json.dumps(
            [{"item": a["item_id"], "step": a["step_id"], "kind": a["kind"],
              "state": a["evidence_state"], "acertos": a["acertos"], "total": a["total"]}
             for a in ats], ensure_ascii=False))
        unit = api("/api/learning/units/A1-U1", cookie=cookie).json
        log(f"unidade apos dia1: status={unit.get('status')} motivo={unit.get('motivo')}")
        ev("(f3) a praticada do s3 (pratica guiada) NAO conta para o dominio",
           "PASS" if unit.get("status") != "dominada" else "FAIL",
           f"apos o dia 1 (s3 praticada, sem s4): status='{unit.get('status')}' "
           f"motivo='{unit.get('motivo')}' faltam={unit.get('faltam')}")

        # ============ DIA 2: s4 (producao livre, 1a) ==================
        set_clock("2026-12-17 09:00:00")
        log("=== DIA 2 ===")
        cur = abrir_sessao(page, cookie)
        topo = [(i["kind"], i["item_id"], i["step_id"], i.get("can_do"), i.get("reason"))
                for i in cur.get("itens", [])]
        log("itens dia 2: " + json.dumps(topo, ensure_ascii=False))
        rep = [i for i in cur.get("itens", []) if i["kind"] == "repeat"]
        ev("(c) o item de repeticao e a MESMA tarefa comunicativa ja praticada",
           "PASS" if rep and rep[0]["step_id"] == "A1-U1-s4" else "FAIL",
           f"item 'repeat' do dia 2: {[(i['item_id'], i['step_id'], i.get('can_do'), i.get('reason')) for i in rep]}; "
           f"fila_repeticao={cur.get('fila_repeticao')}")
        # executa SO o repeat (o s4) — e o item que conta para o dominio
        rodados2 = rodar(page, cookie, alvos={"A1-U1-s4-i1"})
        log("rodados dia 2: " + json.dumps(rodados2, ensure_ascii=False))
        cur = api("/api/learning/plan/current", cookie=cookie).json
        api("/api/learning/plan/finish", "POST", {"session_id": cur["session_id"]},
            cookie=cookie)
        unit = api("/api/learning/units/A1-U1", cookie=cookie).json
        s4_1 = [a for a in attempts(uid) if a["step_id"] == "A1-U1-s4"]
        log(f"unidade apos dia2: status={unit.get('status')} motivo={unit.get('motivo')} "
            f"s4_praticadas={len(s4_1)}")
        ev("(f4) 1a praticada de s4 (producao livre) nao domina a unidade",
           "PASS" if unit.get("status") != "dominada" else "FAIL",
           f"apos o dia 2: status='{unit.get('status')}' motivo='{unit.get('motivo')}' "
           f"(praticadas de s4={len(s4_1)})")
        ev("(e2) a producao livre do s4 gravada pelo CICLO DO PLANO e 'praticada'",
           "PASS" if s4_1 and s4_1[0]["evidence_state"] == "praticada"
                and s4_1[0]["kind"] == "free_production" else "FAIL",
           f"tentativa s4: {[(a['id'], a['kind'], a['evidence_state'], a['step_id'], 'acertos=' + str(a['acertos'])) for a in s4_1]}")

        # ============ DIA 3: s4 de novo (2a, dia distinto) =============
        # >24h depois da 1a producao livre (o s4 do dia 2 foi as 09:00:05)
        set_clock("2026-12-18 10:00:00")
        log("=== DIA 3 ===")
        # (b) a home diz "N palavras a revisar" (nunca "frases")
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1600)
        vencidas = page.inner_text("#home-palavras-vencidas")
        log(f"[b] '#home-palavras-vencidas' = '{vencidas}'")
        tem_frases = bool(re.search(r"\bfrases?\b", vencidas, re.I))
        tem_palavras = bool(re.search(r"\bpalavras?\b", vencidas, re.I))
        ev("(b) a home diz 'N palavras a revisar' (nunca 'frases')",
           "PASS" if (tem_palavras and not tem_frases) else "FAIL",
           f"'#home-palavras-vencidas' = '{vencidas}' "
           f"(contem 'palavras'={tem_palavras}; contem 'frases'={tem_frases})")
        page.screenshot(path=f"{OUT}/b_home_palavras.png", full_page=True)
        cur = abrir_sessao(page, cookie)
        topo = [(i["kind"], i["item_id"], i["step_id"], i.get("reason"))
                for i in cur.get("itens", [])]
        log("itens dia 3: " + json.dumps(topo, ensure_ascii=False))
        rodados3 = rodar(page, cookie, alvos={"A1-U1-s4-i1"})
        log("rodados dia 3: " + json.dumps(rodados3, ensure_ascii=False))
        cur = api("/api/learning/plan/current", cookie=cookie).json
        api("/api/learning/plan/finish", "POST", {"session_id": cur["session_id"]},
            cookie=cookie)
        unit = api("/api/learning/units/A1-U1", cookie=cookie).json
        s4_todas = [a for a in attempts(uid) if a["step_id"] == "A1-U1-s4"
                    and a["evidence_state"] == "praticada"]
        dias = sorted({a["criado_em"][:10] for a in s4_todas})
        log(f"unidade apos dia3: status={unit.get('status')} motivo={unit.get('motivo')} "
            f"s4={len(s4_todas)} dias={dias}")
        ev("(f5) com 2 praticadas de s4 em dias DISTINTOS a unidade vira 'dominada'",
           "PASS" if unit.get("status") == "dominada" else "FAIL",
           f"praticadas de s4={len(s4_todas)} em dias distintos {dias}; "
           f"GET /api/learning/units/A1-U1 -> status='{unit.get('status')}' "
           f"motivo='{unit.get('motivo')}'")

        with open("/tmp/opencode/f3qa/ctx_bcfh.json", "w") as fh:
            json.dump({"user_id": uid, "email": email, "cookie": cookie}, fh)
        with open("/tmp/opencode/f3qa/evid_bcfh.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (b/c/f/g multi-dia)")


if __name__ == "__main__":
    main()
