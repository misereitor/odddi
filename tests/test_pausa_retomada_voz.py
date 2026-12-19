"""Testes da pausa/retomada real da fala e do modo conversa limpo."""

from pathlib import Path
import re

STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def _corpo_funcao(js: str, nome: str) -> str:
    inicio = js.index(f"function {nome}")
    abre = js.index("{", inicio)
    nivel = 0
    for i in range(abre, len(js)):
        if js[i] == "{":
            nivel += 1
        elif js[i] == "}":
            nivel -= 1
            if nivel == 0:
                return js[inicio : i + 1]
    raise AssertionError(f"função {nome} não fechou")


def test_modo_conversa_limpo_so_mia_e_controles_minimos():
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "body:has(> main.pagina-chat.foco-voz) .nav-inferior" in css
    assert "body:has(> main.pagina-chat.foco-voz) > header.topo" not in css
    assert "body:has(> main.pagina-chat.foco-voz) > header.topo { flex: 0 0 auto; }" not in css
    bloco = css[css.index("main.pagina-chat.foco-voz .chat-topbar"):]
    trecho_topbar = bloco[:bloco.index("}", bloco.index(".chat-topbar")) + 1]
    assert "order: 3;" in trecho_topbar
    assert "position: static;" in trecho_topbar
    assert "top: 10px;" not in trecho_topbar
    assert "main.pagina-chat.foco-voz .chat-topbar-identidade { display: none !important; }" in css
    assert "main.pagina-chat.foco-voz #voz-estado" in css
    assert "main.pagina-chat.foco-voz #voz-legenda-mia" in css
    assert "main.pagina-chat.foco-voz #voz-transcricao-atual" in css
    assert "main.pagina-chat.foco-voz #voz-atalhos-inicio" in css
    assert "main.pagina-chat.foco-voz #btn-voz-ver-completa" in css
    assert "main.pagina-chat.foco-voz #btn-segurar-falar" not in css, (
        "o botao de falar e' o unico controle de captura: nao pode ser escondido"
    )
    assert "main.pagina-chat.foco-voz #btn-repetir-fala" in css
    ocultar = css[css.index("main.pagina-chat.foco-voz #rascunho-aviso,"):]
    ocultar = ocultar[:ocultar.index("}") + 1]
    assert "#voz-legenda-mia" not in ocultar
    assert "#voz-transcricao-atual" not in ocultar
    assert "#rascunho-aviso" in ocultar
    assert "main.pagina-chat.foco-voz .voz-palco-centro" in css
    centro = css[css.index("main.pagina-chat.foco-voz .voz-palco-centro"):]
    centro = centro[:centro.index("}") + 1]
    assert "justify-content: flex-start;" in centro
    assert "main.pagina-chat.foco-voz .voz-avatar" in css
    assert "main.pagina-chat.foco-voz #voz-transcricao-atual {\n  order: 3;" in css
    assert "order: 4;" in css
    assert re.search(r"\.oculto\s*\{[^}]*display:\s*none\s*!important", css, re.DOTALL)


def test_botao_repetir_nasce_visivel_e_so_desabilita_sem_fala():
    html = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    botao = re.search(r'<button[^>]*id="btn-repetir-fala"[^>]*>', html)
    assert botao, "botão repetir precisa existir em conversa.html"
    assert "oculto" not in botao.group(0)
    assert "Repetir a última fala da Mia" in botao.group(0)

    corpo = _corpo_funcao(js, "atualizarBotaoRepetirFala")
    assert 'btn.classList.remove("oculto")' in corpo
    assert 'btn.classList.toggle("oculto"' not in corpo
    assert "btn.disabled = !ultimaFalaUrl;" in corpo
    assert 'btn.setAttribute("aria-disabled", ultimaFalaUrl ? "false" : "true")' in corpo


def test_htmls_atuais_apontam_para_assets_novos():
    htmls = sorted(STATIC_DIR.glob("*.html"))
    com_app = [h for h in htmls if "app.js?v=" in h.read_text(encoding="utf-8")]
    assert len(com_app) == 7
    for html in com_app:
        texto = html.read_text(encoding="utf-8")
        assert "/static/app.js?v=31" in texto, f"{html.name} está com app.js antigo"
        assert "/static/app.js?v=9" not in texto
    for html in htmls:
        texto = html.read_text(encoding="utf-8")
        assert "/static/style.css?v=7" in texto, f"{html.name} está com style.css antigo"
    conversa = (STATIC_DIR / "conversa.html").read_text(encoding="utf-8")
    assert "/static/avatar3d/mia-bridge.mjs?v=11" in conversa


def test_aviso_de_rascunho_restaurado_nao_aparece():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "Rascunho restaurado" not in js
    assert 'mostrarAvisoRascunho("")' in js
    assert "restaurouRascunho" not in js


def test_pausar_voz_pausa_audio_e_nao_interrompe_a_fala():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    pausar = _corpo_funcao(js, "pausarVoz")
    assert "pausarFalaAtual()" in pausar
    assert "interromperFala()" not in pausar
    assert "teardownMicrofoneVoz()" in pausar
    assert "voz.paused = true;" in pausar


def test_retomar_voz_retoma_audio_e_espera_fim_antes_do_microfone():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    retomar = _corpo_funcao(js, "retomarConversaVoz")
    assert "retomarFalaAtual()" in retomar
    assert "await esperarFimDaFala();" in retomar
    assert retomar.index("await esperarFimDaFala();") < retomar.index("adquirirMicrofoneVoz()")
    assert "voz.paused = false;" in retomar
    assert "voz.suspended = true;" in retomar

    espera = _corpo_funcao(js, "esperarFimDaFala")
    assert "avatar3dPlaybackAtual" in espera

    pausar = _corpo_funcao(js, "pausarFalaAtual")
    assert 'avatar3dPlaybackAtual.pause()' in pausar
    assert "audioAtual.pause()" in pausar
    assert 'falaPausadaAtual = "3d"' in pausar
    assert 'falaPausadaAtual = "2d"' in pausar

    retomar_fala = _corpo_funcao(js, "retomarFalaAtual")
    assert "avatar3dPlaybackAtual.resume()" in retomar_fala
    assert "audioAtual.play()" in retomar_fala


def test_audio_2d_nasce_pausado_quando_voz_esta_pausada():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    fallback = _corpo_funcao(js, "tocarAudioFallback")
    guarda = fallback.index("if (voz.active && voz.paused && !forcarTocarAgora)")
    play = fallback.index("var reproducao = audio.play();")
    assert guarda < play
    trecho = fallback[guarda:play]
    assert 'falaPausadaAtual = "2d"' in trecho
    assert "Promise.resolve()" in trecho


def test_bridge_3d_expoe_pause_e_resume_com_offset():
    bridge = (STATIC_DIR / "avatar3d" / "mia-bridge.mjs").read_text(encoding="utf-8")
    assert "let pausado = !!opts.iniciarPausado;" in bridge
    assert "let offsetPausa = 0;" in bridge
    assert "let inicioFonte = head.audioCtx.currentTime;" in bridge
    assert "src.start(0, offsetPausa)" in bridge
    assert "pause() {" in bridge
    assert "resume() {" in bridge
    assert "activeToken !== token" in bridge
    assert bridge.count("if (token !== activeToken") == 3
    assert "src.playbackRate.value = 1.0;" in bridge
    assert "src.playbackRate.value = 1.0;" in bridge.split("resume() {", 1)[1]


def test_iniciar_conversa_libera_starting_antes_da_abertura():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    corpo = _corpo_funcao(js, "iniciarConversaVoz")
    ativo = corpo.index("voz.active = true;")
    libera = corpo.index("voz.starting = false;", ativo)
    assert libera < corpo.index("abrirTurnoVoz("), (
        "voz.starting precisa ser liberado ao ativar a conversa, antes "
        "da abertura/TTS, para o Retomar funcionar durante a primeira fala"
    )


def test_repetir_funciona_mesmo_com_escuta_pausada():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    repetir = _corpo_funcao(js, "repetirUltimaFala")
    assert "opts.forcarTocarAgora = true;" in repetir

    tocar = _corpo_funcao(js, "tocarAudio")
    assert "optsEmocao.forcarTocarAgora" in tocar
    assert "var iniciarPausadoAgora = !!(voz.active && voz.paused) && !forcarTocarAgora;" in tocar
    assert "voz.active && voz.paused && !forcarTocarAgora" in tocar
    assert "tocarAudioFallback(url, meuToken, manterEstadoNoFim, onFimExtra, forcarTocarAgora)" in tocar

    fallback = _corpo_funcao(js, "tocarAudioFallback")
    assert "if (voz.active && voz.paused && !forcarTocarAgora)" in fallback


def test_bridge_resume_retoma_contexto_suspenso():
    bridge = (STATIC_DIR / "avatar3d" / "mia-bridge.mjs").read_text(encoding="utf-8")
    resume = bridge.split("resume() {", 1)[1]
    assert 'ctx.state === "suspended"' in resume
    assert "ctx.resume()" in resume
