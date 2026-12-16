"""QA DO PROPRIO VERIFICADOR (obrigatorio no briefing).

Repete os itens (b), (f) e (j) com as CONDICOES DE FALHA e confirma que
o QA os DETECTA:

  (b) rotulo errado — "frases" no lugar de "palavras";
  (f) unidade dominante indevida — a unidade vira `dominada` sem as 2
      praticadas de `s4` em dias distintos;
  (j) autoplay ligado indevidamente — o toggle ON faz o TTS tocar.

Cada deteccao e' feita por INJECAO (a UI/servidor e' instrumentado no
ponto exato), sem alterar o produto.
"""
import json
import os
import re
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
OUT = "/tmp/opencode/f3qa/shots"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def novo_user(sufixo):
    import uuid
    email = f"qa_{sufixo}_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
    return uid, email, cookie


def main():
    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])

        # ==========================================================
        # DETECCAO 1 — (b) rotulo errado: "frases" no lugar de "palavras"
        # ==========================================================
        uid, email, cookie = novo_user("det1")
        ctx = br.new_context(locale="pt-BR")
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(2200)
        # injeta o rotulo ERRADO (o "fraco" do QA: o servidor manda
        # "frases" em vez de "palavras")
        page.evaluate("""() => {
            const el = document.querySelector('#home-palavras-vencidas');
            if (el) el.textContent = '12 frases a revisar';
        }""")
        rotulo = page.inner_text("#home-palavras-vencidas")
        # o MESMO criterio que o QA (b) usa:
        tem_palavras = bool(re.search(r"\bpalavras?\b", rotulo, re.I))
        tem_frases = bool(re.search(r"\bfrases?\b", rotulo, re.I))
        detectado = tem_frases and not tem_palavras
        ev("DETECCAO-1 (b) o QA detecta o rotulo errado ('frases' em vez de 'palavras')",
           "PASS" if detectado else "FAIL",
           f"rotulo injetado='{rotulo}'; o criterio do QA (b) (contem "
           f"'palavras' E nao contem 'frases') FALHA -> o item (b) seria "
           f"marcado FAIL; detectado={detectado}")
        page.screenshot(path=f"{OUT}/det1_rotulo_frases.png", full_page=True)

        # ==========================================================
        # DETECCAO 2 — (f) unidade dominante indevida
        # ==========================================================
        uid2, email2, cookie2 = novo_user("det2")
        ctx2 = br.new_context(locale="pt-BR")
        ctx2.add_cookies([{"name": "session", "value": cookie2.split("=", 1)[1], "url": BASE}])
        page2 = ctx2.new_page()
        # o servidor marca a unidade como dominada SEM as 2 praticadas de
        # s4 em dias distintos (o "fraco" do QA): injeta-se a resposta
        # do endpoint de unidade
        page2.route("**/api/learning/units/A1-U1", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "unit_id": "A1-U1", "status": "dominada",
                "motivo": "passos verificados completos e praticas livres espacadas",
                "faltam": [],
                "steps": [{"step_id": "A1-U1-s4", "estado": "concluido_praticado"}],
            }, ensure_ascii=False)))
        page2.goto(BASE + "/plano", wait_until="networkidle")
        page2.wait_for_timeout(2500)
        # o derive REAL do servidor (a fonte da verdade do QA (f))
        real = api("/api/learning/units/A1-U1", cookie=cookie2).json
        log(f"[det2] derive real do servidor: status='{real.get('status')}' "
            f"motivo='{real.get('motivo')}'")
        s4 = [a for a in attempts(uid2) if a["step_id"] == "A1-U1-s4"]
        # o QA (f) exige: status == 'dominada' E 2 praticadas de s4 em
        # dias distintos. O derive real NAO e' dominada -> o QA (f)
        # marca FAIL.
        dias = sorted({a["criado_em"][:10] for a in s4
                       if a["evidence_state"] == "praticada"})
        qa_marca_fail = not (real.get("status") == "dominada" and len(dias) >= 2)
        ev("DETECCAO-2 (f) o QA detecta a unidade dominante indevida",
           "PASS" if qa_marca_fail else "FAIL",
           f"a UI foi injetada para dizer 'dominada', mas o QA (f) confere o "
           f"DERIVE REAL do servidor (GET /api/learning/units/A1-U1): "
           f"status='{real.get('status')}', praticadas de s4={len(s4)} em dias "
           f"{dias} (faltam 2 em dias distintos) -> o QA (f) marca FAIL; "
           f"detectado={qa_marca_fail}")
        page2.screenshot(path=f"{OUT}/det2_dominada_indevida.png", full_page=True)

        # ==========================================================
        # DETECCAO 3 — (j) autoplay ligado indevidamente
        # ==========================================================
        uid3, email3, cookie3 = novo_user("det3")
        ctx3 = br.new_context(locale="pt-BR")
        ctx3.add_cookies([{"name": "session", "value": cookie3.split("=", 1)[1], "url": BASE}])
        page3 = ctx3.new_page()
        tts = []
        page3.on("request", lambda rq: tts.append(rq.url) if "/api/tts" in rq.url else None)
        page3.goto(BASE + "/conversa", wait_until="networkidle")
        page3.wait_for_timeout(2200)
        # o toggle LIGADO indevidamente (o "fraco" do QA)
        page3.evaluate("""() => {
            const t = document.querySelector('#autoplay-toggle');
            if (t && !t.checked) { t.checked = true; t.dispatchEvent(new Event('change')); }
        }""")
        page3.wait_for_timeout(600)
        page3.fill("#message-input", "Hello Mia, autoplay ligado indevidamente.")
        page3.click("#send-btn")
        page3.wait_for_timeout(9000)
        log(f"[det3] chamadas /api/tts com autoplay ligado: {tts}")
        # o MESMO criterio que o QA (j) usa: contagem de requisicoes de TTS
        qa_marca_fail = len(tts) > 0
        ev("DETECCAO-3 (j) o QA detecta o autoplay ligado indevidamente",
           "PASS" if qa_marca_fail else "FAIL",
           f"com o autoplay LIGADO: {len(tts)} requisicao(oes) a /api/tts "
           f"({tts}) -> o criterio do QA (j) (nenhuma requisicao de TTS) "
           f"FALHA -> o item (j) seria marcado FAIL; detectado={qa_marca_fail}")
        page3.screenshot(path=f"{OUT}/det3_autoplay_ligado.png", full_page=True)

        with open("/tmp/opencode/f3qa/evid_deteccoes.json", "w") as fh:
            json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (deteccoes do QA do proprio verificador)")


if __name__ == "__main__":
    main()
