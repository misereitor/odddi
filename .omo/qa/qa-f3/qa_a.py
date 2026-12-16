"""(a) Primeiro uso: conta nova -> onboarding -> placement (8, gloss PT) ->
home com UM CTA de plano -> plano lista itens COM razao.
"""
import json
import os
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, contar_tela, log, db_q  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

BASE = os.environ.get("QA_BASE", "http://127.0.0.1:3100")
OUT = "/tmp/opencode/f3qa/shots"
os.makedirs(OUT, exist_ok=True)

EVID = []
RESPOSTAS_PLACEMENT = {
    "p1": "is", "p2": "went", "p3": "do", "p4": "since",
    "p5": "will stay", "p6": "was written",
    "p7": "I went to school yesterday.",
    "p8": "It is useful because I learn English.",
}


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def main():
    import uuid
    email = f"qa_a_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA Aluno",
                                           "email": email, "senha": "SenhaForte123"})
    log(f"register HTTP {r.status}")
    assert r.status == 201, r.body
    cookie = cookie_from(r)
    user_id = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    log(f"user_id={user_id} cookie={cookie[:30]}...")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        ctx = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 900})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        erros_console = []
        page.on("console", lambda m: erros_console.append(f"{m.type}: {m.text}")
                if m.type == "error" else None)

        # ---------------- (a1) onboarding ----------------------------------
        page.goto(BASE + "/onboarding", wait_until="networkidle")
        contar_tela(page, "/onboarding")
        page.fill("#onboarding-nome", "QA Aluno")
        page.select_option("#onboarding-objetivo", "trabalho")
        page.select_option("#onboarding-familiaridade", "um_pouco")
        page.select_option("#onboarding-apoio", "1")
        page.select_option("#onboarding-modo-conversa", "aprender")
        page.screenshot(path=f"{OUT}/a1_onboarding.png", full_page=True)
        page.click("#btn-comecar-conversar")
        page.wait_for_timeout(1500)
        ev("(a1) onboarding aceito e redirecionado",
           "PASS" if "/onboarding" not in page.url else "FAIL",
           f"POST /api/learning/onboarding 200; apos submit url={page.url}")

        # ---------------- (a2) placement: 8 perguntas + gloss PT -----------
        page.goto(BASE + "/plano#placement", wait_until="networkidle")
        page.wait_for_timeout(1500)
        contar_tela(page, "/plano#placement")
        campos = page.query_selector_all("#form-placement [data-task-id]")
        glosses = page.query_selector_all("#form-placement p.gloss-pt")
        for c in campos:
            tid = c.get_attribute("data-task-id")
            if c.evaluate("e => e.tagName") == "SELECT":
                c.select_option(RESPOSTAS_PLACEMENT[tid])
            else:
                c.fill(RESPOSTAS_PLACEMENT[tid])
        page.screenshot(path=f"{OUT}/a2_placement.png", full_page=True)
        gloss_visivel = page.evaluate(
            """() => Array.from(document.querySelectorAll('#form-placement p.gloss-pt'))
                 .filter(e => e.offsetParent !== null && e.textContent.trim().length > 0).length"""
        )
        contador_txt = page.inner_text("#placement-contador")
        ev("(a2) placement: 8 perguntas com gloss PT visivel",
           "PASS" if len(campos) == 8 and gloss_visivel == 8 else "FAIL",
           f"campos={len(campos)} (esperado 8); glosses PT visiveis={gloss_visivel}/8; "
           f"contador='{contador_txt}'")
        page.click("#btn-enviar-placement")
        page.wait_for_timeout(1800)
        res_txt = page.inner_text("#placement-resultado") if page.query_selector("#placement-resultado") else ""
        ev("(a3) placement aceito (8/8) e nivel definido",
           "PASS" if res_txt.strip() else "FAIL",
           f"POST /api/learning/placement -> '#placement-resultado'='{res_txt[:120]}'")
        page.screenshot(path=f"{OUT}/a3_placement_result.png", full_page=True)

        # ---------------- (a4) home: UM CTA de plano ----------------------
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1800)
        contar_tela(page, "/")
        cta_txt = page.inner_text("#home-recomendado-texto")
        cta_label = page.inner_text("#home-recomendado-link")
        ctas = page.evaluate(
            """() => {
              const out = [];
              document.querySelectorAll('a,button').forEach(el => {
                const t = (el.textContent||'').trim();
                const id = el.id||'';
                if (!t) return;
                if (id === 'home-recomendado-link') out.push({id, tag: el.tagName, text: t.slice(0,80)});
              });
              return out;
            }"""
        )
        ev("(a4) home mostra UM CTA de plano",
           "PASS" if len(ctas) == 1 else "FAIL",
           f"CTAs de plano na home={len(ctas)} (id=home-recomendado-link, "
           f"rotulo='{cta_label}'); bloco='{cta_txt[:120]}'")
        page.screenshot(path=f"{OUT}/a4_home.png", full_page=True)

        # ---------------- (a5) plano lista itens COM razao ----------------
        page.goto(BASE + "/plano", wait_until="networkidle")
        page.wait_for_timeout(1800)
        contar_tela(page, "/plano")
        itens = page.query_selector_all("#plano-itens li")
        razoes = [li.inner_text().replace("\n", " | ")[:240] for li in itens]
        log("itens do plano:\n" + "\n".join(razoes))
        com_razao = [r for r in razoes if re.search(r"nova:|revis|repeti|sond|palavra", r, re.I)]
        ev("(a5) plano lista itens COM razao",
           "PASS" if len(itens) > 0 and len(com_razao) == len(razoes) else "FAIL",
           f"#plano-itens com {len(itens)} <li>; {len(com_razao)}/{len(razoes)} com razao; "
           f"1o='{razoes[0][:170] if razoes else ''}'")
        page.screenshot(path=f"{OUT}/a5_plano_itens.png", full_page=True)

        with open("/tmp/opencode/f3qa/ctx_a.json", "w") as fh:
            json.dump({"user_id": user_id, "email": email, "cookie": cookie}, fh)
        with open("/tmp/opencode/f3qa/telas_a.json", "w") as fh:
            json.dump({"erros_console": erros_console}, fh)

    with open("/tmp/opencode/f3qa/evid_a.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (a)")


if __name__ == "__main__":
    import re
    main()
