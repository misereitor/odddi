"""Contagem de TELAS por pagina visitada no roteiro (F3).

Roda um passeio pelo app inteiro, contando uma "tela" por navegacao
de pagina (uma navegacao = uma tela visitada). O roteiro de QA acima
ja percorreu as mesmas paginas; aqui a contagem e' explicita e
reproduzivel.
"""
import json
import os
import sys

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:3100"
CONTAGEM = {}


def main():
    import uuid
    email = f"qa_telas_{uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
    api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)

    with sync_playwright() as p:
        br = p.chromium.launch(args=["--no-sandbox"])
        ctx = br.new_context(locale="pt-BR", viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": "session", "value": cookie.split("=", 1)[1], "url": BASE}])
        page = ctx.new_page()

        def visita(url, nome=None):
            page.goto(BASE + url, wait_until="networkidle")
            page.wait_for_timeout(1800)
            nome = nome or url
            CONTAGEM[nome] = CONTAGEM.get(nome, 0) + 1
            log(f"[telas] {nome} (visita #{CONTAGEM[nome]}) "
                f"title='{page.title()}'")

        # o passeio do roteiro (a)-(l)
        visita("/")
        visita("/onboarding")
        visita("/plano")
        visita("/plano#placement")
        visita("/plano#revisao")
        visita("/plano#pratica")
        visita("/conversa")
        visita("/progresso")
        visita("/privacidade")
        visita("/login")
        # a home de novo (o CTA leva para a /conversa com o runner)
        visita("/")
        visita("/conversa")

    with open("/tmp/opencode/f3qa/telas.json", "w") as fh:
        json.dump(CONTAGEM, fh, ensure_ascii=False, indent=1)
    log(json.dumps(CONTAGEM, ensure_ascii=False, indent=1))
    log(f"TOTAL de telas visitadas: {sum(CONTAGEM.values())}")


if __name__ == "__main__":
    main()
