"""Regressoes de fidelidade da fala e de travamento da conversa por voz."""

from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
APP_JS = RAIZ / "app" / "static" / "app.js"
BRIDGE = RAIZ / "app" / "static" / "avatar3d" / "mia-bridge.mjs"
STT = RAIZ / "app" / "stt.py"
WORKER = RAIZ / "app" / "qwen_asr_worker.py"
TUTOR = RAIZ / "app" / "tutor.py"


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


def test_transcricao_e_literal_do_aluno():
    stt = STT.read_text(encoding="utf-8")
    assert '"verbatim": True' in stt
    worker = WORKER.read_text(encoding="utf-8")
    assert 'req.get("verbatim")' in worker
    assert "gagueira" in worker


def test_espera_da_fala_nao_pode_ficar_presa_para_sempre():
    js = APP_JS.read_text(encoding="utf-8")
    espera = _corpo_funcao(js, "esperarFimDaFala")
    assert "semProgressoDesde" in espera
    assert "interromperFala();" in espera
    assert "> 30000" in espera


def test_retomar_sempre_libera_starting_mesmo_com_erro():
    js = APP_JS.read_text(encoding="utf-8")
    retomar = _corpo_funcao(js, "retomarConversaVoz")
    try_ = retomar.index("try {")
    finally_ = retomar.index("} finally {")
    assert try_ < finally_
    assert "voz.starting = false;" in retomar[finally_:]


def test_audio_2d_que_nunca_comeca_encerra_o_turno():
    js = APP_JS.read_text(encoding="utf-8")
    fallback = _corpo_funcao(js, "tocarAudioFallback")
    assert "watchdogInicio = setTimeout(" in fallback
    assert "clearTimeout(watchdogInicio)" in fallback
    assert "fim();" in fallback[fallback.index("watchdogInicio = setTimeout("):]


def test_bridge_3d_tem_rede_de_seguranca_para_o_fim_do_audio():
    bridge = BRIDGE.read_text(encoding="utf-8")
    assert "const armarWatchdogFim = (restanteMs) => {" in bridge
    assert "armarWatchdogFim((duracaoAudio - offsetPausa) * 1000)" in bridge
    assert "armarWatchdogFim((audioBuffer.duration - offsetPausa) * 1000)" in bridge


def test_microfone_preserva_o_audio_cru_do_aluno():
    js = APP_JS.read_text(encoding="utf-8")
    assert "echoCancellation: true, noiseSuppression: false, autoGainControl: false" in js
    assert "audioBitsPerSecond: 128000" in js


def test_eval_stt_aceita_gravacoes_reais():
    script = (RAIZ / "scripts" / "eval_stt.py").read_text(encoding="utf-8")
    assert "--amostras" in script
    assert "transcribe_file(audio, lang=lang)" in script
    assert "with_suffix(\".txt\")" in script


def test_stt_limpa_ruido_so_na_copia_enviada_ao_asr():
    stt = STT.read_text(encoding="utf-8")
    assert 'os.environ.get("STT_DENOISE")' in stt
    assert "highpass=f=80,afftdn=nf=-30" in stt


def test_resposta_tem_um_unico_alvo_de_repeticao():
    tutor = TUTOR.read_text(encoding="utf-8")
    assert "ONE REPEAT TARGET PER REPLY" in tutor
    assert "WITHOUT quoting the old English phrase again" in tutor


def test_legenda_rotula_o_alvo_que_deve_ser_repetido():
    js = APP_JS.read_text(encoding="utf-8")
    assert '"Repita: "' in js


def test_sessao_de_audio_devolve_microfone_antes_de_capturar():
    js = APP_JS.read_text(encoding="utf-8")
    mic = _corpo_funcao(js, "adquirirMicrofoneVoz")
    assert 'definirTipoAudioSession("play-and-record")' in mic
    assert 'definirTipoAudioSession("auto")' not in js


def test_gravador_tem_plano_b_e_erro_visivel():
    js = APP_JS.read_text(encoding="utf-8")
    gravar = _corpo_funcao(js, "iniciarGravacaoVoz")
    assert "new MediaRecorder(voz.stream, { mimeType: voz.mime })" in js
    assert "try { recorder.start(250); }" in gravar
    tick = _corpo_funcao(js, "tickVoz")
    assert "Não consegui gravar sua fala." in tick


def test_correcao_de_pronuncia_e_curta_e_nao_inventa_o_que_foi_dito():
    tutor = TUTOR.read_text(encoding="utf-8")
    assert "1.2-2.2 words/sec" in tutor
    assert "at most 4 short sentences" in tutor
    assert "NEVER start with 'Você disse'" in tutor
    assert "NEVER quote the transcript when similarity < 0.65" in tutor


def test_fala_rapida_ou_baixa_nao_e_descartada_pelo_vad():
    js = APP_JS.read_text(encoding="utf-8")
    tick = _corpo_funcao(js, "tickVoz")
    assert 'ev.type === "silence-reject" && voz.recording' in tick
    assert "recuperavel" in tick
    assert "pararGravacaoVoz(recuperavel)" in tick
    # O contrato puro do endpointing continua exigindo 400 ms e pico alto.
    endpoint = _corpo_funcao(js, "decideEndpoint")
    assert "VOZ_FALA_MINIMA_MS" in endpoint


def test_botao_de_falar_e_sempre_manual_segurar_ou_toque():
    js = APP_JS.read_text(encoding="utf-8")
    ptt = _corpo_funcao(js, "initSegurarParaFalar")
    # Nao ha mais seletor de modo: a captura automatica foi removida.
    html = (RAIZ / "app" / "static" / "conversa.html").read_text(encoding="utf-8")
    assert 'id="voz-modo-falar-select"' not in html
    assert "function modoFalaManualAtivo() { return true; }" in js
    # A conversa por voz não abre o microfone sozinha.
    conversa = _corpo_funcao(js, "iniciarConversaVoz")
    assert "var capturaManual = modoFalaManualAtivo();" in conversa
    assert "var ok = capturaManual ? true : await adquirirMicrofoneVoz();" in conversa
    assert "if (!capturaManual) iniciarLoopVoz();" in conversa
    tick = _corpo_funcao(js, "tickVoz")
    assert "if (modoFalaManualAtivo()) return;" in tick
    # Um toque curto alterna; segurar e soltar envia no solto.
    assert "var LIMITE_TOQUE_MS = 400;" in ptt
    assert 'if (pttState.ativo) { soltarPtt(); return; }' in ptt
    assert 'if (!pttState.ativo || pttState.modo === "toque") return;' in ptt
    assert 'pttState.modo = "toque";' in ptt
    assert "btnSegurar.setPointerCapture(ev.pointerId)" in ptt
    assert 'if (!pttState.recorder || pttState.recorder.state !== "recording") {' in ptt
    assert 'if (pttState.modo === "toque") btnSegurar.textContent = rotuloPtt();' in ptt
    assert "soltarPtt();" in ptt
    # O rótulo diz o que fazer em cada momento.
    assert "🎙️ Segure ou toque para falar" in ptt
    assert "🎙️ Solte para enviar" in ptt
    assert "⏹️ Toque para enviar" in ptt


def test_prompt_prioriza_conversa_antes_de_ensinar():
    tutor = TUTOR.read_text(encoding="utf-8")
    assert "CONVERSATION FIRST (CRITICAL)" in tutor
    assert "respond to WHAT they said before teaching" in tutor
    assert "ask ONE open follow-up question" in tutor
    assert "Correct at most ONE thing per turn" in tutor
