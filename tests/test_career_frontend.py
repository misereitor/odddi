"""Fluxo real da tela inicial no navegador, com API e SQLite temporário."""

import json
import shutil
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import career, db
from app.auth import get_current_user

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_trilha_abre_retomada_e_desbloqueia_no_navegador(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("Chrome/Chromium indisponível")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "browser.db"))
    monkeypatch.setattr(career.career_diagnosis, "contextual_feedback",
                        lambda activity, answer, reference: "A resposta correta é hello: significa olá.")
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'user@example.com','User','x','now')")
        conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('a1','A1',1)")
        conn.execute("INSERT INTO career_units(id,level_id,title,position) VALUES ('u1','a1','Primeiros passos',1)")
        content = json.dumps({"activities": [
            {"type": "choice", "prompt": "Escolha uma saudação", "options": ["Hi", "Bye"], "answers": ["Hi"],
             "explanation": "Hi significa olá e é uma saudação."},
            {"type": "type", "prompt": "Digite hello", "answers": ["hello"],
             "explanation": "Hello significa olá e é uma saudação."},
        ]})
        for number in (1, 2):
            lesson = f"l{number}"
            conn.execute("INSERT INTO career_lessons(id,unit_id,title,position) VALUES (?,?,?,?)",
                         (lesson, "u1", f"Aula {number}", number))
            revision = conn.execute(
                "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                (lesson, content, "now"),
            ).lastrowid
            conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id=?", (revision, lesson))
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    with TestClient(app) as api, playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        page = browser.new_page()

        def route_request(route):
            request = route.request
            path = urlparse(request.url).path
            if path == "/":
                route.fulfill(status=200, content_type="text/html", body=(STATIC / "index.html").read_text())
            elif path == "/static/career.js":
                route.fulfill(status=200, content_type="application/javascript", body=(STATIC / "career.js").read_text())
            elif path == "/static/career.css":
                route.fulfill(status=200, content_type="text/css", body=(STATIC / "career.css").read_text())
            elif path.startswith("/api/career"):
                parsed = urlparse(request.url)
                response = api.request(request.method, path + (("?" + parsed.query) if parsed.query else ""), content=request.post_data or None,
                                       headers={"content-type": "application/json"})
                route.fulfill(status=response.status_code, content_type="application/json", body=response.content)
            else:
                route.fulfill(status=200, body="")

        page.route("**/*", route_request)
        page.goto("http://career.test/")
        page.get_by_text("A1 · Primeiros passos").wait_for()
        assert page.locator("#carreira-contagem").inner_text() == "0 de 2 aulas"
        assert page.get_by_role("progressbar", name="Progresso da trilha").get_attribute("aria-valuenow") == "0"
        assert page.locator("#carreira-tentar").is_hidden()
        assert page.locator(".hero-home").is_hidden()
        assert page.locator("#home-ultima-sessao-cartao").is_hidden()
        assert page.locator("details.gaveta-discreta").is_hidden()
        assert page.locator("header nav a[href='/conversa']").count() == 0
        assert page.locator(".nav-inferior a[href='/conversa']").count() == 0
        assert page.get_by_role("button", name="Aula 2 Bloqueada — conclua as aulas anteriores").is_disabled()
        page.get_by_role("button", name="Aula 1 Começar aula").click()
        page.get_by_text("Escolha uma saudação").wait_for()
        assert page.locator(".carreira-cabecalho").is_hidden()
        assert page.get_by_role("progressbar", name="Progresso da aula").get_attribute("aria-valuenow") == "0"
        page.get_by_label("Bye").check()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_text("Ainda não. Tente novamente.").wait_for()
        page.get_by_role("button", name="Onde estou errando?").click()
        page.get_by_text("A resposta correta é: Hi. Hi significa olá e é uma saudação.").wait_for()
        assert page.locator("#carreira-feedback").get_attribute("data-state") == "error"
        assert page.locator(".aula-opcao-erro").count() == 1
        page.get_by_label("Hi").check()
        assert page.locator(".aula-opcao-erro").count() == 0
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_text("Digite hello").wait_for()
        assert page.get_by_role("progressbar", name="Progresso da aula").get_attribute("aria-valuenow") == "50"
        page.reload()
        page.get_by_role("button", name="Aula 1 Continuar aula").click()
        page.get_by_text("Digite hello").wait_for()
        page.get_by_label("Sua resposta").fill("helo")
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Onde estou errando?").click()
        page.get_by_text("A resposta correta é: hello. Hello significa olá e é uma saudação.").wait_for()
        assert page.get_by_text("Orientação gerada por IA; pode conter erros.").count() == 0
        assert page.get_by_role("progressbar", name="Progresso da aula").get_attribute("aria-valuenow") == "50"
        page.get_by_label("Sua resposta").fill("hello")
        assert page.get_by_text("A resposta correta é: hello. Hello significa olá e é uma saudação.").is_hidden()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_text("Aula concluída!").wait_for()
        assert page.get_by_role("progressbar", name="Progresso da aula").get_attribute("aria-valuenow") == "100"
        page.get_by_role("button", name="Finalizar aula").click()
        assert page.locator(".carreira-cabecalho").is_visible()
        assert page.locator("#carreira-contagem").inner_text() == "1 de 2 aulas"
        assert page.get_by_role("progressbar", name="Progresso da trilha").get_attribute("aria-valuenow") == "50"
        assert page.get_by_role("button", name="Aula 1 Concluída — repetir aula").is_enabled()
        assert page.get_by_role("button", name="Aula 2 Começar aula").is_enabled()
        page.get_by_role("button", name="Aula 1 Concluída — repetir aula").click()
        page.get_by_text("Escolha uma saudação").wait_for()
        page.get_by_label("Hi").check()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_text("Digite hello").wait_for()
        page.reload()
        page.get_by_role("button", name="Aula 1 Concluída — repetir aula").click()
        page.get_by_text("Digite hello").wait_for()
        browser.close()


def test_piloto_fala_e_escrita_no_navegador(tmp_path, monkeypatch):
    from fastapi.responses import JSONResponse, Response
    from app import career_pilot

    playwright = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("Chrome/Chromium indisponível")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "pilot-browser.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'user@example.com','User','x','now')")
    career_pilot.seed_empty_catalog()
    monkeypatch.setattr(career.stt, "stt_endpoint", lambda **kw: JSONResponse({"transcript": "Hello, I'm Ana"}))
    monkeypatch.setattr(career.career_practice_feedback, "feedback",
                        lambda prompt, answer, speech=False: "Orientação de teste sobre a resposta.")
    monkeypatch.setattr(career.career_practice_feedback, "example", lambda prompt: "Hello, I'm Ana.")
    example_audio = tmp_path / "example.wav"
    example_audio.write_bytes(b"audio-de-exemplo")
    from fastapi.responses import FileResponse
    monkeypatch.setattr(career.career_audio, "audio", lambda *args: FileResponse(example_audio, media_type="audio/wav"))
    monkeypatch.setattr(career.tts, "tts_endpoint", lambda *args: Response(b"audio", media_type="audio/wav"))
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    with TestClient(app) as api, playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        page = browser.new_page()
        page.add_init_script("""
          Object.defineProperty(navigator, 'mediaDevices', {value: {
            getUserMedia: async () => ({getTracks: () => [{stop: () => {}}]})
          }});
          window.MediaRecorder = class {
            static isTypeSupported() { return true; }
            constructor() { this.state = 'inactive'; this.mimeType = 'audio/webm'; }
            start() { this.state = 'recording'; }
            stop() {
              this.state = 'inactive';
              this.ondataavailable({data: new Blob(['fake audio'], {type: 'audio/webm'})});
              this.onstop();
            }
          };
          window.audioRates = [];
          window.Audio = class {
            constructor() { this.playbackRate = 1; }
            play() { window.audioRates.push(this.playbackRate); return Promise.resolve(); }
            pause() {}
          };
        """)
        def route_request(route):
            request = route.request
            path = urlparse(request.url).path
            if path == "/":
                route.fulfill(status=200, content_type="text/html", body=(STATIC / "index.html").read_text())
            elif path in ("/static/career.js", "/static/career.css"):
                route.fulfill(status=200, body=(STATIC / path.rsplit("/", 1)[-1]).read_text())
            elif path.startswith("/api/career"):
                parsed = urlparse(request.url)
                response = api.request(request.method, path + (("?" + parsed.query) if parsed.query else ""), content=request.post_data_buffer,
                                       headers={"content-type": request.headers.get("content-type", "application/json")})
                route.fulfill(status=response.status_code, content_type="application/json", body=response.content)
            else:
                route.fulfill(status=200, body="")
        page.route("**/*", route_request)
        page.goto("http://career.test/")
        page.get_by_role("button", name="Cumprimentar e se apresentar Começar aula").click()
        page.get_by_label("Hello", exact=True).check()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_label("Sua resposta").fill("Hi")
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_role("button", name="Começar gravação").click()
        page.get_by_role("button", name="Parar e enviar gravação").click()
        page.get_by_text("Vamos conferir sua fala").wait_for()
        assert page.get_by_text("Orientação de teste sobre a resposta.").is_visible()
        assert page.get_by_text("Pronúncia não avaliada", exact=False).is_visible()
        page.get_by_role("button", name="Ver exemplo de resposta").click()
        page.get_by_text("Exemplo: Hello, I'm Ana.").wait_for()
        page.get_by_role("button", name="Ouvir exemplo").click()
        page.wait_for_function("window.audioRates.length === 1")
        page.get_by_role("button", name="Tentar novamente").click()
        page.get_by_role("button", name="Começar gravação").click()
        page.get_by_role("button", name="Parar e enviar gravação").click()
        page.get_by_text("Vamos conferir sua fala").wait_for()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_label("Sua resposta").fill("My name is Ana.")
        page.get_by_role("button", name="Salvar prática").click()
        page.get_by_text("Vamos conferir sua escrita").wait_for()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_text("Aula concluída!").wait_for()
        page.get_by_role("button", name="← Voltar à trilha").click()
        assert page.get_by_role("button", name="Conhecer alguém Começar aula").is_enabled()
        page.get_by_role("button", name="Conhecer alguém Começar aula").click()
        page.get_by_role("button", name="Ouvir mais devagar").click()
        page.wait_for_function("window.audioRates.length === 2")
        assert page.evaluate("window.audioRates") == [1, 0.75]
        page.get_by_label("Sua resposta").fill("nice to mit you")
        page.get_by_role("button", name="Verificar").click()
        page.get_by_text("Confira a escrita da palavra 3 de 4.", exact=False).wait_for()
        page.get_by_role("button", name="Ver resposta e explicação").click()
        page.get_by_text("Resposta: Nice to meet you").wait_for()
        page.get_by_label("Sua resposta").fill("nice to meet you")
        page.get_by_role("button", name="Verificar").click()
        page.get_by_text("“Nice to meet you” significa", exact=False).wait_for()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_text("Qual frase pergunta o nome de alguém?").wait_for()
        page.get_by_label("Where is the book?", exact=True).check()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_text("“Where is the book?” significa “Onde está o livro?”.", exact=False).wait_for()
        assert page.locator(".aula-opcao-erro .aula-opcao-check").inner_text() == "×"
        page.get_by_label("Good night.", exact=True).check()
        assert page.locator(".aula-ajuda-erro").is_hidden()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_text("“Good night” significa “Boa noite”", exact=False).wait_for()
        page.get_by_label("What's your name?", exact=True).check()
        assert page.locator(".aula-ajuda-erro").is_hidden()
        page.get_by_role("button", name="← Voltar à trilha").click()
        page.get_by_role("button", name="Cumprimentar e se apresentar Concluída — repetir aula").click()
        page.get_by_label("Hello", exact=True).check()
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_label("Sua resposta").fill("Hi")
        page.get_by_role("button", name="Verificar").click()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_role("button", name="Começar gravação").click()
        page.get_by_role("button", name="Parar e enviar gravação").click()
        page.get_by_text("Vamos conferir sua fala").wait_for()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_label("Sua resposta").fill("Hello again.")
        page.get_by_role("button", name="Salvar prática").click()
        page.get_by_text("Vamos conferir sua escrita").wait_for()
        page.get_by_role("button", name="Continuar", exact=True).click()
        page.get_by_text("Aula concluída!").wait_for()
        with db.get_connection() as conn:
            assert [row[0] for row in conn.execute("SELECT kind FROM career_replay_attempts ORDER BY id")] == ["choice", "type", "speak", "write"]
        browser.close()
