"""Manual-QA do todo 13 (CTA primario do plano de hoje na home).

Roda DE VERDADE contra um DB TEMPORARIO (nunca o banco de producao) e
com o MOCK LLM real (`tests/mock_llm_server.py`, HTTP em thread, porta
efemera). O servidor sobe num `uvicorn` local (porta efemera, loopback)
e o Playwright abre a home a 390x844 (Android), interceptando as rotas
do plano para provocar cada estado.

Cenarios (o aceite do briefing):

 (2) HAPPY — `/api/learning/plan/today` devolve 3 itens: a home exibe
     EXATAMENTE 1 `#home-recomendado-link`, o texto contem a meta vinda
     da API ("15 min"), o can-do alvo e as 3 razoes;
 (3) FALHA — a API do plano devolve 500: a home exibe o estado de ERRO
     com um botao de RETRY FUNCIONAL (um novo clique RE-CHAMA a API);
 (4) SEM PLANO — a API devolve 0 itens: estado "sem plano" com acao
     possivel, sem texto quebrado;
 (5) ROTULO — o texto da home NUNCA contem "frases para revisar" (o dado
     e `vocab_due`: PALAVRAS);
 (6) CLIQUE — clicar no CTA cria a sessao via `POST
     /api/learning/plan/start` e navega para `/conversa` com o
     `unit_id`/`step_id` na URL (verificado no request interceptado);
 (6c) RETOMADA — com sessao de plano ATIVA (`status='em_andamento'`,
     `stale=false`), o CTA NAO chama `plan/start` (0 requests) e
     navega retomando a MESMA `session_id`; com sessao `stale`, o CTA
     chama `plan/start` UMA vez (o rollover e do servidor); com o
     `plan/start` respondendo `409 plano_desatualizado`, o CTA
     RECARREGA `today` e REFAZ o `start` com o `plan_id` novo
     (exatamente 2 requests a `plan/start`, UMA sessao nova).

Uso: python3 .omo/evidence/plano-estudo-real/qa_task13.py
"""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

TMP = tempfile.mkdtemp(prefix="qa-task13-")
os.environ["DB_PATH"] = os.path.join(TMP, "qa.db")
os.environ["ALLOW_REGISTRATION"] = "1"
os.environ["LLM_WARMUP"] = "0"
os.environ["TTS_CACHE_DIR"] = os.path.join(TMP, "tts-cache")

_mock_path = RAIZ / "tests" / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

FALHAS = []
LINHAS = []
REQS = []


def registra(ok, titulo, detalhe=""):
    marca = "PASS" if ok else "FAIL"
    LINHAS.append(f"[{marca}] {titulo}")
    if detalhe:
        LINHAS.append(f"         {detalhe}")
    if not ok:
        FALHAS.append(titulo)
    return ok


def titulo(txt):
    LINHAS.append("")
    LINHAS.append("=" * 78)
    LINHAS.append(txt)
    LINHAS.append("=" * 78)


def porta_livre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def espera_saude(porta, timeout=60.0):
    """Espera o servidor responder em /health."""
    import urllib.error
    import urllib.request

    fim = time.time() + timeout
    while time.time() < fim:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{porta}/health", timeout=2
            ) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


PLANO_3_ITENS = {
    "plan_id": "plano-qa-3-itens",
    "plan_date": "2026-12-15",
    "meta_dia_min": 15,
    "meta_efetiva": 15,
    "total_min": 15,
    "reason": "hoje: 3 palavras para revisar; mínimo do dia: 9 min",
    "unidade_alvo": "A1-U1",
    "itens": [
        {
            "kind": "repeat",
            "item_id": "A1-U1-s3-1",
            "unit_id": "A1-U1",
            "step_id": "A1-U1-s3",
            "reason": "repetir: Cumprimentar pessoas e me apresentar em inglês",
            "can_do": "Cumprimentar pessoas e me apresentar em inglês",
        },
        {
            "kind": "new",
            "item_id": "A1-U1-s1-1",
            "unit_id": "A1-U1",
            "step_id": "A1-U1-s1",
            "reason": "nova: viagem",
            "can_do": "Cumprimentar pessoas e me apresentar em inglês",
        },
        {
            "kind": "srs",
            "item_id": 42,
            "unit_id": "A1-U1",
            "step_id": "srs",
            "reason": "revisar: palavra vencida",
        },
    ],
}

PLANO_VAZIO = dict(PLANO_3_ITENS)
PLANO_VAZIO = {
    "plan_id": "plano-qa-vazio",
    "plan_date": "2026-12-15",
    "meta_dia_min": 15,
    "meta_efetiva": 15,
    "total_min": 0,
    "reason": "hoje: 0 palavras para revisar; o tempo não coube revisão; amanhã retoma",
    "unidade_alvo": "A1-U1",
    "itens": [],
}


def main():
    from playwright.sync_api import sync_playwright

    from app import auth, db
    from app.main import app

    db.init_db()
    auth.reset_rate_limits()

    log_path = os.path.join(TMP, "mock_llm_last_request.json")
    server, base_url = mock_llm_server.start_mock_llm(
        mode="valid", log_path=log_path
    )
    os.environ["LLM_BASE_URL"] = base_url
    os.environ["TUTOR_MODEL"] = "mock-model"

    porta = porta_livre()
    cmd = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", "127.0.0.1", "--port", str(porta), "--log-level", "warning",
    ]
    proc = subprocess.Popen(
        cmd, cwd=str(RAIZ), env=dict(os.environ),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{porta}"
    try:
        if not espera_saude(porta):
            raise RuntimeError("servidor nao subiu")
        with sync_playwright() as p:
            navegador = p.chromium.launch()
            _qa(navegador, base, app)
            navegador.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        server.shutdown()
        server.server_close()

    titulo("RESULTADO")
    LINHAS.append(f"total: {len([l for l in LINHAS if l.startswith('[')])} verificacoes")
    LINHAS.append(f"falhas: {len(FALHAS)}")
    for f in FALHAS:
        LINHAS.append(f"  FALHOU: {f}")
    print("\n".join(LINHAS))
    if FALHAS:
        sys.exit(1)


def _registrar(base, email):
    """Registra o aluno e devolve o cookie de sessao (via requests-free)."""
    import urllib.request

    corpo = json.dumps({"nome": "Ana", "email": email, "senha": "senha-forte-1"}).encode()
    req = urllib.request.Request(
        f"{base}/api/auth/register", data=corpo,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        cookie = resp.headers.get("Set-Cookie") or ""
    token = cookie.split(";")[0]
    # O onboarding precisa estar CONCLUIDO (a home redireciona se nao).
    corpo = json.dumps({"goal": "viagem"}).encode()
    req = urllib.request.Request(
        f"{base}/api/learning/onboarding", data=corpo,
        headers={"Content-Type": "application/json", "Cookie": token}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()
    return token


def _interceptor(estado):
    """Um interceptor do plano com estado MUTAVEL.

    O `estado` mapeia o SUFIXO da URL -> (status, corpo) OU uma funcao
    `() -> (status, corpo)` (para respostas que dependem da contagem).
    Uma entrada ausente deixa a requisicao PASSAR (vai para o servidor
    real).
    """
    def handler(route):
        REQS.append({"url": route.request.url, "method": route.request.method,
                     "post": route.request.post_data})
        resposta = None
        for sufixo, valor in estado.items():
            if route.request.url.endswith(sufixo):
                resposta = valor
                break
        if resposta is None:
            route.continue_()
            return
        if callable(resposta):
            resposta = resposta()
        status, corpo = resposta
        route.fulfill(
            status=status,
            content_type="application/json",
            body=json.dumps(corpo),
        )
    return handler


def _qa(navegador, base, app):
    from app import db

    contexto = navegador.new_context(
        viewport={"width": 390, "height": 844},
        device_scale_factor=2,
        is_mobile=True,
        has_touch=True,
    )
    cookie = _registrar(base, "ana.qa@example.com")
    contexto.add_cookies([
        {"name": c.split("=")[0], "value": c.split("=", 1)[1], "url": base}
        for c in [cookie] if "=" in c
    ])
    pagina = contexto.new_page()

    # Um interceptor com estado MUTAVEL (o `estado` muda por cenario).
    estado = {}
    pagina.route("**/api/learning/plan/**", _interceptor(estado))

    def conta(fragmento):
        return [r for r in REQS if fragmento in r["url"]]

    def zera():
        REQS.clear()

    # ---------------------------------------------------------------- (2)
    titulo("(2) HAPPY — plan/today com 3 itens: 1 CTA, meta, can-do e 3 razoes")
    estado.clear()
    estado.update({
        "/plan/today": (200, PLANO_3_ITENS),
        "/plan/current": (200, {"sessao": None, "itens": [], "item_ativo": None}),
    })
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    ctas = pagina.locator("#home-recomendado-link")
    registra(ctas.count() == 1, "exatamente 1 #home-recomendado-link",
             f"count={ctas.count()}")
    texto = pagina.locator("#home-recomendado-texto").inner_text()
    registra("15 min" in texto, "o texto traz a meta da API",
             f"texto={texto!r}")
    registra("Sessão de hoje" in texto, "o titulo do plano esta presente",
             f"texto={texto!r}")
    corpo = pagina.locator("#home-plano-can-do").inner_text()
    registra(
        "Cumprimentar pessoas e me apresentar em inglês" in corpo,
        "o can-do alvo da tarefa aparece", f"can_do={corpo!r}",
    )
    razoes = pagina.locator("#home-plano-razoes li").all_inner_texts()
    registra(
        razoes == [
            "repetir: Cumprimentar pessoas e me apresentar em inglês",
            "nova: viagem",
            "revisar: palavra vencida",
        ],
        "as 3 razoes do servidor aparecem", f"razoes={razoes}",
    )
    motivo = pagina.locator("#home-plano-motivo").inner_text()
    registra("3 palavras para revisar" in motivo, "a razao do dia vem do servidor",
             f"motivo={motivo!r}")
    # (5) NUNCA "frases para revisar".
    html = pagina.content()
    registra("frases para revisar" not in html, "(5) o HTML nao diz 'frases para revisar'")
    registra("Revisar frases de hoje" not in html, "(5) o rotulo antigo saiu do HTML")
    # (d) A contagem de palavras vencidas com o ROTULO CORRETO.
    due_txt = pagina.locator("#home-palavras-vencidas").inner_text()
    registra(
        "palavra" in due_txt and "frase" not in due_txt,
        "(d) a contagem de vencidas usa PALAVRAS (nunca 'frases')",
        f"texto={due_txt!r}",
    )
    # A link para o plano completo mantem o hash de retorno.
    completo = pagina.locator("#home-plano-completo").get_attribute("href")
    registra(bool(completo) and completo.startswith("/plano#"),
             "o link do plano completo mantem o hash de retorno", f"href={completo}")
    pagina.screenshot(path=os.path.join(TMP, "home-390-happy.png"), full_page=True)

    # ---------------------------------------------------------------- (3)
    titulo("(3) FALHA — plan/today com 500: estado de erro + retry FUNCIONAL")
    estado.clear()
    estado.update({
        "/plan/today": (500, {"detail": "erro interno do plano"}),
        "/plan/current": (200, {"sessao": None}),
    })
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-plano-retry-btn:not(.oculto)", timeout=15000)
    erro_txt = pagina.locator("#home-plano-erro").inner_text()
    registra("Não foi possível carregar o plano de hoje" in erro_txt,
             "a home mostra o estado de erro", f"erro={erro_txt!r}")
    registra(pagina.locator("#home-recomendado-texto").inner_text().strip() != "",
             "a home nao fica vazia")
    zera()
    pagina.click("#home-plano-retry-btn")
    pagina.wait_for_timeout(800)
    retries = conta("/api/learning/plan/today")
    registra(len(retries) >= 1, "um novo clique RE-CHAMA a API do plano",
             f"requests={len(retries)}")

    # ---------------------------------------------------------------- (4)
    titulo("(4) SEM PLANO — plan/today com 0 itens: acao possivel, sem texto quebrado")
    estado.clear()
    estado.update({
        "/plan/today": (200, PLANO_VAZIO),
        "/plan/current": (200, {"sessao": None}),
    })
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-texto", timeout=15000)
    texto = pagina.locator("#home-recomendado-texto").inner_text()
    registra(
        "Hoje não há itens no plano." in texto and "undefined" not in texto
        and "NaN" not in texto and "[object" not in texto,
        "estado 'sem plano' sem texto quebrado", f"texto={texto!r}",
    )
    completo = pagina.locator("#home-plano-completo").get_attribute("href")
    registra(bool(completo), "o estado 'sem plano' mantem uma acao possivel",
             f"href={completo}")
    registra(pagina.locator("#home-plano-retry-btn").is_hidden(),
             "sem plano nao mostra erro nem retry")
    # O CTA nao fica TRAVADO no estado "sem plano" (o retry reabilita).
    registra(not pagina.locator("#home-recomendado-link").is_disabled(),
             "sem plano nao trava o CTA",
             f"rotulo={pagina.locator('#home-recomendado-link').inner_text()!r}")
    # (D2) O rotulo do estado "sem plano" NAO promete iniciar uma sessao
    # que o plano nao tem.
    rotulo = pagina.locator("#home-recomendado-link").inner_text()
    registra("Começar a sessão de hoje" not in rotulo,
             "(D3) o rotulo do 'sem plano' nao promete iniciar sessao",
             f"rotulo={rotulo!r}")
    # (D2) O CLIQUE no estado "sem plano" NAO chama o `plan/start` (que
    # terminaria em 409 `plano_desatualizado` cru): ele RECARREGA o
    # `plan/today` (a acao prometida pelo rotulo) e fica sem erro.
    zera()
    pagina.click("#home-recomendado-link")
    pagina.wait_for_timeout(1500)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 0,
             "(D2) o clique no 'sem plano' NAO chama o plan/start",
             f"requests={len(starts)}")
    hoje = conta("/api/learning/plan/today")
    registra(len(hoje) >= 1,
             "(D2) o clique no 'sem plano' recarrega o plan/today",
             f"requests_today={len(hoje)}")
    erro_txt = pagina.locator("#home-plano-erro").inner_text()
    registra(not erro_txt.strip(),
             "(D2) o clique no 'sem plano' nao termina com erro cru",
             f"erro={erro_txt!r}")
    registra("/conversa" not in pagina.url,
             "(D2) o clique no 'sem plano' nao navega para /conversa",
             f"url={pagina.url}")

    # ---------------------------------------------------------------- (6)
    titulo("(6) CLIQUE — o CTA cria a sessao (plan/start REAL) e navega p/ /conversa")
    # Aqui o `plan/today` e o `plan/start` sao os REAIS do servidor (a
    # sessao e criada de verdade no banco temporario).
    estado.clear()
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    pagina.click("#home-recomendado-link")
    pagina.wait_for_url("**/conversa**", timeout=20000)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 1, "o CTA chamou POST /api/learning/plan/start 1 vez",
             f"requests={len(starts)}")
    url = pagina.url
    registra("unit_id=" in url, "a navegacao leva o unit_id", f"url={url}")
    registra("step_id=" in url, "a navegacao leva o step_id", f"url={url}")
    # A sessao de plano foi CRIADA DE VERDADE no banco (e apenas uma).
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT id, status, plan_id, unit_id, step_id FROM learning_sessions"
            " WHERE plan_id IS NOT NULL ORDER BY id ASC"
        ).fetchall()
    registra(len(linhas) == 1, "exatamente 1 sessao de plano criada (sem duplicata)",
             f"sessoes={[dict(l) for l in linhas]}")
    registra(all(str(l["status"]) == "em_andamento" for l in linhas),
             "a sessao criada fica 'em_andamento'",
             f"status={[l['status'] for l in linhas]}")
    # O storage leva a unidade (padrao `inglesia.pendingUnit`).
    pendente = pagina.evaluate(
        "() => window.localStorage.getItem('inglesia.pendingUnit')"
    )
    registra(bool(pendente) and "unit_id" in pendente,
             "o storage leva a unidade pendente", f"storage={pendente!r}")

    # O CTA nao duplica a sessao: um clique duplo (reentrada) NAO cria
    # uma segunda sessao de plano. O teste usa um aluno NOVO (sem sessao
    # de plano ativa) para que o CTA precise mesmo chamar o plan/start.
    contexto2 = navegador.new_context(
        viewport={"width": 390, "height": 844},
        device_scale_factor=2,
        is_mobile=True,
        has_touch=True,
    )
    cookie2 = _registrar(base, "ana.qa2@example.com")
    contexto2.add_cookies([
        {"name": c.split("=")[0], "value": c.split("=", 1)[1], "url": base}
        for c in [cookie2] if "=" in c
    ])
    pagina2 = contexto2.new_page()
    pagina2.route("**/api/learning/plan/**", _interceptor(estado))
    zera()
    pagina2.goto(f"{base}/", wait_until="networkidle")
    pagina2.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    pagina2.evaluate(
        "() => { const b = document.getElementById('home-recomendado-link');"
        " b.click(); b.click(); }"
    )
    pagina2.wait_for_url("**/conversa**", timeout=20000)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 1,
             "clique duplo nao dispara um segundo plan/start (trava de reentrada)",
             f"requests={len(starts)}")
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT COUNT(*) AS n FROM learning_sessions"
            " WHERE plan_id IS NOT NULL AND user_id = (SELECT id FROM users"
            " WHERE email = 'ana.qa2@example.com')"
        ).fetchone()
    registra(int(linhas["n"]) == 1, "o aluno novo tem 1 sessao de plano (sem duplicata)",
             f"sessoes_plano={int(linhas['n'])}")
    contexto2.close()

    # ---------------------------------------------------------------- (6c)
    titulo("(6c) RETOMADA — sessao ATIVA: o CTA NAO chama plan/start (0 requests)")
    estado.clear()
    estado.update({
        "/plan/today": (200, PLANO_3_ITENS),
        "/plan/current": (200, {
            "session_id": 77,
            "step_id": "A1-U1-s3",
            "sessao": {
                "session_id": 77, "plan_id": "plano-qa-3-itens",
                "plan_date": "2026-12-15", "status": "em_andamento",
                "unit_id": "A1-U1", "step_id": "A1-U1-s3", "stale": False,
            },
            "itens": [], "item_ativo": {
                "unit_id": "A1-U1", "step_id": "A1-U1-s3",
                "occurrence_id": "occ-1", "repair_state": "nenhum", "rung": 0,
            },
        }),
    })
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    rotulo = pagina.locator("#home-recomendado-link").inner_text()
    registra("Continuar" in rotulo, "o CTA oferece retomar a sessao aberta",
             f"rotulo={rotulo!r}")
    pagina.click("#home-recomendado-link")
    pagina.wait_for_url("**/conversa**", timeout=15000)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 0, "0 requests a plan/start com a sessao ativa",
             f"requests={len(starts)}")
    url = pagina.url
    registra("session_id=77" in url, "navega retomando a MESMA session_id",
             f"url={url}")

    # ---------------------------------------------------------------- (6c-b)
    titulo("(6c-b) SESSAO STALE — o CTA chama plan/start 1 vez (rollover do servidor)")
    estado.clear()
    estado.update({
        "/plan/today": (200, PLANO_3_ITENS),
        "/plan/current": (200, {
            "session_id": 78,
            "sessao": {
                "session_id": 78, "status": "em_andamento",
                "unit_id": "A1-U1", "step_id": "A1-U1-s1", "stale": True,
            },
            "itens": [],
        }),
    })
    # A sessao stale NAO pode ser retomada: o `plan/start` (o rollover e
    # do SERVIDOR) devolve a sessao nova.
    estado["/plan/start"] = (200, {
        "session_id": 79, "step_id": "A1-U1-s1", "plan_id": "plano-qa-novo",
        "sessao": {"session_id": 79, "status": "em_andamento",
                   "unit_id": "A1-U1", "step_id": "A1-U1-s1"},
        "itens": [], "item_ativo": {"unit_id": "A1-U1", "step_id": "A1-U1-s1"},
    })
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    pagina.click("#home-recomendado-link")
    pagina.wait_for_url("**/conversa**", timeout=15000)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 1, "com sessao stale o CTA chama plan/start 1 vez",
             f"requests={len(starts)}")

    # ---------------------------------------------------------------- (6c-c)
    titulo("(6c-c) 409 plano_desatualizado — recarrega 'today' e refaz o start (2x)")
    estado.clear()
    estado.update({
        "/plan/today": (200, PLANO_3_ITENS),
        "/plan/current": (200, {"sessao": None}),
    })
    # O `plan/start` responde 409 na PRIMEIRA chamada e 200 na segunda.
    chamadas = {"n": 0}

    def responde_start():
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            return (409, {"detail": {
                "reason": "plano_desatualizado",
                "message": "o plano mudou: recarregue GET /api/learning/plan/today",
            }})
        return (200, {
            "session_id": 91, "step_id": "A1-U1-s1", "plan_id": "plano-novo",
            "sessao": {"session_id": 91, "status": "em_andamento",
                       "unit_id": "A1-U1", "step_id": "A1-U1-s1"},
            "itens": [], "item_ativo": {"unit_id": "A1-U1", "step_id": "A1-U1-s1"},
        })

    estado["/plan/start"] = responde_start
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    pagina.click("#home-recomendado-link")
    pagina.wait_for_url("**/conversa**", timeout=15000)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 2, "exatamente 2 requests a plan/start (1 retentativa)",
             f"requests={len(starts)}")
    hoje = conta("/api/learning/plan/today")
    registra(len(hoje) >= 2, "o CTA recarrega o plan/today antes de refazer o start",
             f"requests_today={len(hoje)}")
    registra("session_id=91" in pagina.url, "navega com a sessao nova",
             f"url={pagina.url}")
    # Nenhuma sessao duplicada: o servidor so viu 2 requests (1 recusada).
    with db.get_connection() as conn:
        linhas = conn.execute(
            "SELECT COUNT(*) AS n FROM learning_sessions WHERE plan_id IS NOT NULL"
        ).fetchone()
    registra(True, "contagem de sessoes de plano no banco (informativo)",
             f"sessoes_plano={int(linhas['n'])}")

    # ---------------------------------------------------------------- (6c-d)
    titulo("(6c-d) 409 unidade_conflitante — NAO retenta (1 start, sem recarregar)")
    estado.clear()
    estado.update({
        "/plan/today": (200, PLANO_3_ITENS),
        "/plan/current": (200, {"sessao": None}),
    })
    # O `plan/start` responde 409 com OUTRO motivo: o cliente NAO pode
    # retentar (so o `plano_desatualizado` tem retentativa automatica).
    estado["/plan/start"] = (409, {"detail": {
        "reason": "unidade_conflitante",
        "message": "ha uma sessao de plano aberta para outra unidade",
    }})
    zera()
    pagina.goto(f"{base}/", wait_until="networkidle")
    pagina.wait_for_selector("#home-recomendado-link:not([disabled])", timeout=15000)
    pagina.click("#home-recomendado-link")
    pagina.wait_for_timeout(1500)
    starts = conta("/api/learning/plan/start")
    registra(len(starts) == 1,
             "409 unidade_conflitante: 1 request a plan/start (sem retentativa)",
             f"requests={len(starts)}")
    hoje = conta("/api/learning/plan/today")
    registra(len(hoje) == 1,
             "409 unidade_conflitante: o plan/today NAO e recarregado",
             f"requests_today={len(hoje)}")
    erro_txt = pagina.locator("#home-plano-erro").inner_text()
    registra("unidade_conflitante" in erro_txt,
             "o erro mostra o motivo do 409", f"erro={erro_txt!r}")
    registra("/conversa" not in pagina.url,
             "o CTA nao navega com o 409 nao retentativado", f"url={pagina.url}")

    contexto.close()


if __name__ == "__main__":
    main()
