"""Contratos do lip-sync 3D no celular, gestos/olhar e texto apos o audio.

Cobrem o fallback procedural de boca na bridge 3D (quando o audio mobile
nao passa pelo WebAudio da bridge), a correcao do olhar/gestos e o atraso
da exibicao do texto/legenda ate o primeiro audio TTS ficar pronto.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "app" / "static" / "app.js"
BRIDGE = ROOT / "app" / "static" / "avatar3d" / "mia-bridge.mjs"
CSS = ROOT / "app" / "static" / "style.css"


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
    raise AssertionError(f"funcao {nome} nao fechou")


def test_bridge_tem_fallback_de_boca_para_mobile():
    js = BRIDGE.read_text(encoding="utf-8")
    assert "function passoBocaFallback(ms)" in js
    assert "function setFallbackSpeaking(ativo)" in js
    assert "function limparBocaFallback()" in js
    assert "fallbackSpeaking = true" in js
    assert "fallbackSpeaking = false" in js
    # O loop de animacao continua o update real do HeadAudio e soma o
    # fallback (sem WebAudio) quando o audio mobile nao passa pela bridge.
    assert "head.opt.update = (ms) => {" in js
    assert "headaudio.update(ms);" in js
    assert "passoBocaFallback(ms);" in js
    assert "setFallbackSpeaking," in js
    # Interromper o audio tambem fecha a boca do fallback.
    stop_audio = _corpo_funcao(js, "stopAudio")
    assert "limparBocaFallback();" in stop_audio


def test_bridge_corrige_olhar_para_tras_e_gestos_aleatorios():
    js = BRIDGE.read_text(encoding="utf-8")
    assert "head.lookAt(0.25" not in js
    assert "speakWithHands" not in js
    assert "head.lookAhead(1200);" in js
    assert "Math.min(duracao, 2.4)" in js
    assert "head.playGesture(gestoEfetivo, duracaoGesto, false, 700);" in js
    # Sem gesto explicito, o mood vira um gesto validado (nunca null mudo).
    assert 'const GESTO_POR_MOOD = { happy: "thumbup", love: "ok", neutral: "index", sad: "shrug" };' in js
    assert 'const gestoEfetivo = gesture || GESTO_POR_MOOD[mood] || "";' in js
    # O gesto escolhido pela emocao continua sendo aplicado uma vez.
    assert "applyEmotion(opts.emotion, duracaoPose)" in js


def test_pausa_durante_geracao_nao_perde_a_fala():
    js = APP_JS.read_text(encoding="utf-8")
    assert "var falaPendenteRetomada = null;" in js
    # Pausar durante o /api/chat nao pode abortar o turno em geracao.
    pausar = _corpo_funcao(js, "pausarVoz")
    assert "&& !envioEmAndamento" in pausar
    # A resposta que chega pausada fica guardada para o Retomar.
    enviar = _corpo_funcao(js, "enviarFalaAoChat")
    assert "falaPendenteRetomada = { payload: dados, emotion: emocaoResposta };" in enviar
    abrir = _corpo_funcao(js, "abrirTurnoVoz")
    assert "falaPendenteRetomada = { payload: dados, emotion: null };" in abrir
    retomar = _corpo_funcao(js, "retomarConversaVoz")
    assert "else if (pendente)" in retomar
    assert "falarPayloadVoz(pendente.payload, { emotion: pendente.emotion })" in retomar


def test_app_js_liga_e_desliga_boca_3d_no_fallback_2d():
    js = APP_JS.read_text(encoding="utf-8")
    boca = _corpo_funcao(js, "iniciarAnimacaoBocaAudio")
    assert "MiaAvatar3D.setFallbackSpeaking(false)" in boca
    fallback = _corpo_funcao(js, "tocarAudioFallback")
    assert "MiaAvatar3D.setFallbackSpeaking(true)" in fallback
    pausar = _corpo_funcao(js, "pausarFalaAtual")
    assert "MiaAvatar3D.setFallbackSpeaking(false)" in pausar
    retomar = _corpo_funcao(js, "retomarFalaAtual")
    assert "MiaAvatar3D.setFallbackSpeaking(true)" in retomar


def test_texto_so_aparece_depois_do_audio_tts_pronto():
    js = APP_JS.read_text(encoding="utf-8")
    assert "function ocultarTextoAteAudioPronto()" in js
    assert "function revelarTextoQuandoAudioPronto()" in js
    assert 'document.body.classList.add("texto-aguardando-audio")' in js
    assert 'document.body.classList.remove("texto-aguardando-audio")' in js
    tocar = _corpo_funcao(js, "tocarTutor")
    pos_busca = tocar.index("buscarAudioDireto(pedacosPrincipal[0]")
    pos_revelar = tocar.index("revelarTextoQuandoAudioPronto();", pos_busca)
    pos_tocar = tocar.index("tocarUrlAguardandoFim(url, token, false, { emotion: emocao })")
    assert pos_busca < pos_revelar < pos_tocar
    css = CSS.read_text(encoding="utf-8")
    assert "body.texto-aguardando-audio #chat-messages" in css
    assert "body.texto-aguardando-audio #voz-legenda-mia" in css
    assert "body.texto-aguardando-audio #voz-transcricao-atual" in css
    assert "visibility: hidden;" in css
