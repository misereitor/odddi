"""Contratos do mia-bridge.mjs (todo 2 do plano avatar-audio-bargein).

O bridge 3D da Mia tem que:

- aplicar o gesto JUNTO com o som (imediatamente depois de `src.start(0)`),
  com a duracao vinda do audio (`audioBuffer.duration / src.playbackRate.value`);
- limpar braco e boca quando a fala e interrompida;
- mutear o ganho de SAIDA (downstream do DelayNode de 90 ms), nao o ganho de
  fala, para matar a cauda que ainda esta dentro do delay;
- deixar o app cancelar uma operacao em voo (decode pendente) por um ponto de
  entrada explicito (`cancelarAudio`) e por um flag por operacao
  (`opts.sinalCancelado`);
- nunca deixar um handle morto parar o audio de uma operacao mais nova.

O bridge e ESM e importa o bundle do TalkingHead (que exige browser), entao a
logica e exercitada em node pelo harness `tests/avatar_bridge_harness.js`, que
le o fonte, tira os imports e injeta um `head`/`headaudio`/`fetch` falsos.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BRIDGE = REPO_ROOT / "app" / "static" / "avatar3d" / "mia-bridge.mjs"

BRIDGE_SRC = BRIDGE.read_text(encoding="utf-8")

# O harness node (embedded): le o bridge, tira os imports e injeta um
# head/headaudio/fetch falsos, expondo o escopo do modulo (inclusive o
# activeToken, que e privado do bridge).
HARNESS_JS = r"""/* Harness node para os contratos do mia-bridge.mjs (todo 2 do plano
   avatar-audio-bargein).

   O bridge e ESM e importa o bundle do TalkingHead (que precisa de browser),
   entao aqui a logica e avaliada ISOLADA: le o fonte, tira as duas linhas de
   import, injeta um `head`/`headaudio`/`fetch` falsos e expoe o escopo do
   modulo para o teste inspecionar (inclusive `activeToken`, que e privado).

   Uso: node avatar_bridge_harness.js <caminho-do-bridge.mjs>
*/

const fs = require("fs");
const vm = require("vm");
const path = require("path");

function criarHarness(caminhoBridge) {
  let src = fs.readFileSync(caminhoBridge, "utf8");

  // tira os imports do browser (o bundle nao roda em node)
  src = src.replace(/^import\s+.*$/gm, "");
  // tira o evento final (o window e fake, mas nao precisa do CustomEvent)
  src = src.replace(/^window\.dispatchEvent\(.*$/gm, "");
  // import.meta.url nao existe em script classico: vira uma URL local
  src = src.replace(
    /import\.meta\.url/g,
    JSON.stringify("file://" + path.resolve(caminhoBridge))
  );

  const estado = {
    fontes: [],
    gains: [],
    delays: [],
    connects: [],
    fetches: [],
    eventos: [],
    decodes: 0,
    decodeResolver: null,
    decodeDeferred: false,
    decodeDuration: 3,
    estadoCtx: "running",
    autoResume: true,
    resumeCalls: 0,
    moods: [],
    gestures: [],
    stopGestureCalls: 0,
    resetLipsCalls: 0,
    t0: Date.now(),
    base: 0,
    leiturasCurrentTime: 0,
    relogioManual: false,
  };

  function marca(nome, extra) {
    estado.eventos.push(Object.assign({ nome, ms: Date.now() - estado.t0 }, extra || {}));
  }

  function relogioAudio() {
    // o relogio do audio so corre com o contexto rodando (como no navegador)
    if (estado.relogioManual) return estado.base;
    const decorrido = estado.estadoCtx === "running" ? (Date.now() - estado.t0) / 1000 : 0;
    return estado.base + decorrido;
  }
  function criarGainNode() {
    const no = {
      kind: "gain",
      gain: { value: 1 },
      connectedTo: [],
      connect(dest) {
        this.connectedTo.push(dest);
        estado.connects.push({ from: this, to: dest });
        marca("connect", { from: this.kind, to: dest && dest.kind });
        return dest;
      },
      disconnect() {},
    };
    estado.gains.push(no);
    return no;
  }

  function criarDelayNode(ctx, opts) {
    const no = {
      kind: "delay",
      delayTime: opts && opts.delayTime,
      connectedTo: [],
      connect(dest) {
        this.connectedTo.push(dest);
        estado.connects.push({ from: this, to: dest });
        marca("connect", { from: this.kind, to: dest && dest.kind });
        return dest;
      },
      disconnect() {},
    };
    estado.delays.push(no);
    return no;
  }

  const audioCtx = {
    get currentTime() {
      estado.leiturasCurrentTime += 1;
      return relogioAudio();
    },
    get state() {
      return estado.estadoCtx;
    },
    destination: { kind: "destination" },
    resume() {
      estado.resumeCalls += 1;
      marca("resume");
      if (estado.autoResume) estado.estadoCtx = "running";
      return Promise.resolve();
    },
    audioWorklet: { addModule: () => Promise.resolve() },
    createBufferSource() {
      const src = {
        kind: "source",
        buffer: null,
        playbackRate: { value: 1 },
        onended: null,
        started: false,
        stopped: false,
        stopCalls: 0,
        disconnected: false,
        connectedTo: [],
        start() {
          this.started = true;
          marca("start");
        },
        stop() {
          this.stopped = true;
          this.stopCalls += 1;
          marca("stop");
        },
        disconnect() {
          this.disconnected = true;
          marca("disconnect");
        },
        connect(dest) {
          this.connectedTo.push(dest);
          estado.connects.push({ from: this, to: dest });
          return dest;
        },
      };
      estado.fontes.push(src);
      return src;
    },
    decodeAudioData() {
      estado.decodes += 1;
      marca("decode");
      if (estado.decodeDeferred) {
        return new Promise((resolve) => {
          estado.decodeResolver = resolve;
        });
      }
      return Promise.resolve({ duration: estado.decodeDuration });
    },
  };

  const speechGain = criarGainNode();
  speechGain.kind = "speechGain";

  const head = {
    audioCtx,
    audioSpeechGainNode: speechGain,
    audioReverbNode: { kind: "reverb" },
    scene: null,
    renderer: null,
    armature: null,
    mtAvatar: {},
    opt: { update: () => {} },
    start() {},
    stop() {},
    lookAtCamera() {},
    lookAt() {},
    setMood(mood) {
      estado.moods.push(mood);
      marca("mood", { mood });
    },
    playGesture(gesture, duracao, mirror, transicao) {
      estado.gestures.push({ gesture, duracao, mirror, transicao });
      marca("gesture", { gesture, duracao });
    },
    stopGesture() {
      estado.stopGestureCalls += 1;
      marca("stopGesture");
    },
    resetLips() {
      estado.resetLipsCalls += 1;
      marca("resetLips");
    },
    speakWithHands() {},
    showAvatar() {
      return Promise.resolve();
    },
  };

  const headaudio = {
    resetTimer() {},
    onvalue: null,
    onended: null,
    onstarted: null,
    loadModel() {
      return Promise.resolve();
    },
    update() {},
  };

  const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Promise,
    Math,
    Number,
    JSON,
    Object,
    Array,
    String,
    Boolean,
    Error,
    Set,
    Map,
    Date,
    Uint8Array,
    Float32Array,
    ArrayBuffer,
    URL,
    CustomEvent: class CustomEvent {
      constructor(tipo) {
        this.type = tipo;
      }
    },
    fetch(url) {
      estado.fetches.push(url);
      marca("fetch", { url });
      if (estado.fetchImpl) return estado.fetchImpl(url);
      return Promise.resolve({
        ok: true,
        arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)),
      });
    },
    document: {
      createElement: () => ({
        getContext: () => ({}),
      }),
    },
    devicePixelRatio: 1,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  sandbox.DelayNode = function DelayNode(c, opts) {
    return criarDelayNode(c, opts);
  };
  sandbox.GainNode = function GainNode(c) {
    return criarGainNode(c);
  };
  sandbox.TalkingHead = function TalkingHead() {
    return head;
  };
  sandbox.HeadAudio = function HeadAudio() {
    return headaudio;
  };

  const exposes = [
    "init",
    "playAudioUrl",
    "stopAudio",
    "cancelarAudio",
    "applyEmotion",
    "isReady",
    "getToken: () => activeToken",
    "bumpToken: () => { activeToken += 1; return activeToken; }",
    "getActiveSource: () => activeSource",
    "getGanhoSalvo: () => ganhoSalvo",
    "getGanhoMudoEm: () => ganhoMudoEm",
    "getNotificadorAtual: () => notificadorAtual",
    "getGanhoSaida: () => ganhoSaida",
    "getDelayNode: () => delayNode",
  ].join(", ");

  vm.createContext(sandbox);
  vm.runInContext(
    src + "\n;globalThis.__modulo = { " + exposes + " };",
    sandbox
  );

  return {
    sandbox,
    estado,
    head,
    headaudio,
    modulo: sandbox.__modulo,
    async iniciar() {
      await sandbox.__modulo.init({ id: "fake" }, { preset: "custom" });
      return sandbox.__modulo;
    },
  };
}

module.exports = { criarHarness };

if (require.main === module) {
  const caminho = process.argv[2];
  if (!caminho) {
    console.error("uso: node avatar_bridge_harness.js <bridge.mjs>");
    process.exit(2);
  }
  (async () => {
    const h = criarHarness(path.resolve(caminho));
    await h.iniciar();
    console.log(
      JSON.stringify(
        {
          ok: true,
          exports: Object.keys(h.modulo).sort(),
          ready: h.modulo.isReady(),
          ganhos: h.estado.gains.map((g) => g.kind),
          delays: h.estado.delays.map((d) => d.delayTime),
        },
        null,
        2
      )
    );
  })().catch((e) => {
    console.error(e && e.stack ? e.stack : String(e));
    process.exit(1);
  });
}
"""


# --------------------------------------------------------------------- utils


def _node_ok():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node nao disponivel neste ambiente")
    return node


def _rodar_node(caminho_bridge, cenario_js):
    """Roda um cenario node contra uma copia do bridge e devolve (rc, out, err)."""
    node = _node_ok()
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "mia-bridge.mjs"
        copia.write_text(Path(caminho_bridge).read_text(encoding="utf-8"), encoding="utf-8")
        harness = Path(tmp) / "harness.js"
        harness.write_text(HARNESS_JS, encoding="utf-8")
        cenario = Path(tmp) / "cenario.js"
        cenario.write_text(cenario_js, encoding="utf-8")
        run = subprocess.run(
            [node, str(cenario), str(harness), str(copia)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    return run.returncode, run.stdout, run.stderr


def _cenario_js(corpo, com_relatorio=True):
    """Monta o JS de um cenario node (usa o harness injetado)."""
    cauda = ""
    if com_relatorio:
        cauda = "\n  console.log(JSON.stringify(RELATORIO));\n"
    return (
        "const { criarHarness } = require(process.argv[2]);\n"
        "const bridge = process.argv[3];\n"
        "(async () => {\n"
        "  const h = criarHarness(bridge);\n"
        "  await h.iniciar();\n"
        "  const mod = h.modulo;\n"
        "  const estado = h.estado;\n"
        "  const RELATORIO = {};\n"
        + corpo
        + cauda
        + "})().then(() => process.exit(0)).catch((e) => {\n"
        "  console.error(e && e.stack ? e.stack : String(e));\n"
        "  process.exit(1);\n"
        "});\n"
    )


def _correr(corpo, nome="cenario"):
    """Roda o cenario contra o bridge real e devolve o relatorio (JSON)."""
    js = _cenario_js(corpo)
    rc, out, err = _rodar_node(BRIDGE, js)
    assert rc == 0, f"{nome}: node falhou rc={rc}\n{err}\n{out}"
    linhas = [l for l in out.strip().splitlines() if l.strip()]
    assert linhas, f"{nome}: o cenario nao imprimiu relatorio"
    return json.loads(linhas[-1])


def _mutado(texto):
    """Escreve uma copia mutada do bridge e devolve o caminho."""
    tmpdir = Path(tempfile.mkdtemp())
    caminho = tmpdir / "mia-bridge.mjs"
    caminho.write_text(texto, encoding="utf-8")
    return caminho


# ------------------------------------------------------- contrato estatico


def test_bridge_contrato_estatico_marcas_obrigatorias():
    """As marcas do contrato novo existem e as antigas sumiram."""
    for marca in (
        "applyEmotion",
        "stopGesture",
        "resetLips",
        "audioBuffer.duration",
        "src.playbackRate.value",
        "opts.emotion",
        "opts.onStarted",
        "onEnded",
        "cancelarAudio",
        "ganhoSaida",
        "notificarFim",
        "notificadorAtual",
    ):
        assert marca in BRIDGE_SRC, f"falta a marca do contrato: {marca}"

    for proibida in (
        "applyReplyEmotion",
        "playGesture(gesture, 2.6",
        "PRAISE_RE",
        "http://",
        "https://",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
    ):
        assert proibida not in BRIDGE_SRC, f"aparece o token proibido: {proibida}"


def test_bridge_contrato_estatico_export_publico():
    """`window.MiaAvatar3D` expoe applyEmotion e cancelarAudio, nao applyReplyEmotion."""
    inicio = BRIDGE_SRC.index("window.MiaAvatar3D = {")
    bloco = BRIDGE_SRC[inicio : BRIDGE_SRC.index("};", inicio)]
    assert "applyEmotion" in bloco
    assert "cancelarAudio" in bloco
    assert "applyReplyEmotion" not in bloco


def test_bridge_posicional_gesto_nasce_com_o_som():
    """O gesto e aplicado depois do src.start(0) e antes do return do handle."""
    corpo = _corpo_play_audio_url()
    i_start = corpo.index("src.start(0)")
    i_emotion = corpo.index("applyEmotion(")
    # o return do handle e o ULTIMO `return {` da funcao (os abortos devolvem
    # handles inertes antes do start)
    i_return = corpo.rindex("return {")
    assert i_start < i_emotion < i_return, (
        "applyEmotion tem que vir depois de src.start(0) e antes do return"
    )

    # existe exatamente UM call site de applyEmotion (a definicao nao conta)
    call_sites = [
        i
        for i in range(len(BRIDGE_SRC))
        if BRIDGE_SRC.startswith("applyEmotion(", i)
        and not BRIDGE_SRC[max(0, i - 20) : i].rstrip().endswith("function")
    ]
    assert len(call_sites) == 1, f"esperado 1 call site de applyEmotion, veio {len(call_sites)}"


def test_bridge_posicional_duracao_vem_do_audio():
    """duracaoAudio vem do audio real; duracaoPose tem o piso de 0.7; 2.6 e so o fallback."""
    corpo = _corpo_play_audio_url()
    assert "audioBuffer.duration / src.playbackRate.value" in corpo
    assert "Math.max(0.7, duracaoAudio + 0.09)" in corpo

    linhas_26 = [
        (n + 1, ln) for n, ln in enumerate(BRIDGE_SRC.splitlines()) if "2.6" in ln
    ]
    assert linhas_26, "o fallback 2.6 tem que existir"
    for numero, linha in linhas_26:
        # o 2.6 so pode ser o fallback de uma duracao nao-finita
        assert "Number.isFinite" in linha, (
            f"linha {numero}: o 2.6 fora de uma guarda de nao-finito: {linha.strip()}"
        )
        assert "2.6" in linha and ("duracaoAudio" in linha or "duracaoPose" in linha), (
            f"linha {numero}: o 2.6 nao e o fallback de uma duracao: {linha.strip()}"
        )
    # a duracao normal do audio NUNCA e 2.6: vem do buffer e da taxa efetiva
    assert "duracaoAudio = audioBuffer.duration / src.playbackRate.value" in corpo
    assert "playGesture(gesture, 2.6" not in BRIDGE_SRC


def test_bridge_posicional_ramais_de_abort_sao_inertes():
    """Os dois ramos de abort ficam nas janelas certas e devolvem handle inerte."""
    corpo = _corpo_play_audio_url()
    i_fetch = corpo.index("await fetch(url)")
    i_decode = corpo.index("decodeAudioData(arr)")
    i_start = corpo.index("src.start(0)")

    # os dois ramos de abort comecam com `if (token !== activeToken`
    ramos = [
        i for i in range(len(corpo)) if corpo.startswith("if (token !== activeToken", i)
    ]
    assert len(ramos) == 2, f"esperado 2 ramos de abort por token, veio {len(ramos)}"

    pre = ramos[0]
    pos = ramos[1]
    assert i_fetch < pre < i_decode, "o abort pre-decode tem que ficar entre o fetch e o decode"
    assert i_decode < pos < i_start, "o abort pos-decode tem que ficar entre o decode e o src.start"

    for nome, ramo in (("pre-decode", pre), ("pos-decode", pos)):
        bloco = corpo[ramo : corpo.index("\n  }\n", ramo)]
        assert "opts.onStarted" not in bloco, f"{nome}: nao pode chamar opts.onStarted"
        assert "applyEmotion(" not in bloco, f"{nome}: nao pode aplicar o emotion"
        assert "notificarFim()" in bloco, f"{nome}: tem que avisar por notificarFim"
        assert "return { stop() {} };" in bloco, f"{nome}: tem que devolver handle inerte"
        assert "stop: stopAudio" not in bloco, f"{nome}: nao pode devolver o stopAudio compartilhado"
        assert "activeSource" not in bloco, f"{nome}: nao pode mexer no activeSource"
        assert "ganhoSaida" not in bloco, f"{nome}: nao pode mexer no ganho de saida"

    # o notificador nao e token-scoped (o abort tem que avisar mesmo invalido)
    assert "token === activeToken && typeof onEnded" not in corpo
    assert "notified" in corpo


def test_bridge_contrato_flag_de_cancelamento():
    """opts.sinalCancelado e lido com guarda de typeof e usado varias vezes."""
    assert 'typeof opts.sinalCancelado === "function"' in BRIDGE_SRC
    assert BRIDGE_SRC.count("opts.sinalCancelado()") >= 2
    corpo = _corpo_play_audio_url()
    i_fetch = corpo.index("await fetch(url)")
    i_decode = corpo.index("decodeAudioData(arr)")
    i_start = corpo.index("src.start(0)")
    usos = [i for i in range(len(corpo)) if corpo.startswith("opts.sinalCancelado()", i)]
    assert len(usos) >= 3, (
        f"o flag precisa ser checado depois do fetch, do decode e da drenagem: {len(usos)}"
    )
    assert any(i_fetch < u < i_decode for u in usos), "falta a checagem depois do fetch"
    assert any(i_decode < u < i_start for u in usos), "falta a checagem depois do decode"


def test_bridge_contrato_drenagem_no_relogio_do_audio():
    """A cauda e medida no RELOGIO DO AUDIO (nunca em Date.now)."""
    corpo = BRIDGE_SRC[
        BRIDGE_SRC.index("async function esperarDrenagem(") : BRIDGE_SRC.index(
            "\nasync function playAudioUrl("
        )
    ]
    assert "ctx.currentTime - ganhoMudoEm" in corpo, (
        "a drenagem tem que usar o relogio do audio (head.audioCtx.currentTime)"
    )
    assert "Math.min(0.09" in corpo and "Math.max(0," in corpo, (
        "o resto da drenagem tem que ser limitado a [0, 0.09] SEGUNDOS"
    )
    assert "Date.now()" not in corpo, "a drenagem nao pode usar o relogio de parede"
    assert "0.09" in corpo, "a janela da cauda e de 90 ms"


def test_bridge_contrato_mute_downstream_do_delay():
    """O ganho mudo fica DEPOIS do DelayNode e nunca no tap de lipsync."""
    i_delay = BRIDGE_SRC.index("new DelayNode(")
    i_ganho = BRIDGE_SRC.index("new GainNode(")
    assert i_delay < i_ganho, "o ganho de saida tem que ser criado depois do delay"

    # o ganho de saida vai para o reverb ou para o destino (nunca para o headaudio)
    bloco = BRIDGE_SRC[i_ganho : i_ganho + 900]
    assert "ganhoSaida.connect(head.audioReverbNode)" in bloco
    assert "ganhoSaida.connect(head.audioCtx.destination)" in bloco
    assert "ganhoSaida.connect(headaudio)" not in BRIDGE_SRC

    # o upstream continua alimentando o tap de lipsync e o delay
    assert "head.audioSpeechGainNode.connect(headaudio)" in BRIDGE_SRC
    assert "delayTime: 0.09" in BRIDGE_SRC

    # o mute e no ganho de saida (nao no audioSpeechGainNode)
    corpo_stop = BRIDGE_SRC[
        BRIDGE_SRC.index("function stopAudio(") : BRIDGE_SRC.index(
            "\nfunction cancelarAudio(", BRIDGE_SRC.index("function stopAudio(")
        )
    ]
    assert "ganhoSaida.gain.value = 0" in corpo_stop
    assert "ganhoSalvo === null" in corpo_stop
    assert "audioSpeechGainNode.gain" not in corpo_stop

    # o restore acontece antes do src.start(0) e limpa o valor salvo
    corpo = _corpo_play_audio_url()
    i_restore = corpo.index("ganhoSaida.gain.value = ganhoSalvo")
    i_start = corpo.index("src.start(0)")
    assert i_restore < i_start, "o ganho tem que voltar antes do src.start(0)"
    assert "ganhoSalvo = null;" in corpo


def _corpo_play_audio_url():
    """O corpo da funcao playAudioUrl (sem a assinatura)."""
    return BRIDGE_SRC[
        BRIDGE_SRC.index("async function playAudioUrl(") : BRIDGE_SRC.index(
            "\nfunction setVoiceState("
        )
    ]


# ------------------------------------------------- cenarios de comportamento


def test_cenario_handle_inerte_nao_para_o_audio_de_outra_operacao():
    """(1) Um handle de operacao abortada NUNCA para a fonte de outra operacao.

    Mutacao que quebra: voltar a `return { stop: stopAudio }` nos ramos de abort.
    """
    relatorio = _correr(
        """
  // operacao A: aborta no decode
  estado.decodeDeferred = true;
  const promessaA = mod.playAudioUrl("/a.wav", 1.0, () => { RELATORIO.fimA = (RELATORIO.fimA || 0) + 1; });
  await new Promise((r) => setTimeout(r, 10));
  mod.cancelarAudio();
  estado.decodeResolver({ duration: 3 });
  const handleA = await promessaA;

  // operacao B: comeca a tocar
  estado.decodeDeferred = false;
  await mod.playAudioUrl("/b.wav", 1.0, () => { RELATORIO.fimB = (RELATORIO.fimB || 0) + 1; });
  const fonteB = estado.fontes[estado.fontes.length - 1];

  // o handle de A e inerte: nao para a fonte de B
  const stopsAntes = fonteB.stopCalls;
  handleA.stop();
  RELATORIO.fonteBParada = fonteB.stopCalls > stopsAntes;
  RELATORIO.fonteBIniciada = fonteB.started;
  RELATORIO.fimA = RELATORIO.fimA || 0;
""",
        "handle inerte",
    )
    assert relatorio["fonteBParada"] is False, "o handle abortado parou a fonte de B"
    assert relatorio["fonteBIniciada"] is True
    assert relatorio["fimA"] == 1, "o abort tem que avisar o fim exatamente uma vez"


def test_cenario_decode_adiado_cancelamento_impede_o_start():
    """(2) Cancelar durante o decode: src.start nunca e chamado, onStarted nunca e
    chamado, onEnded dispara exatamente uma vez e o emotion nao e aplicado.

    Mutacao que quebra: remover a re-checagem de token depois do decode.
    """
    relatorio = _correr(
        """
  estado.decodeDeferred = true;
  let iniciados = 0;
  let fims = 0;
  const promessa = mod.playAudioUrl("/a.wav", 1.0, () => { fims += 1; }, {
    onStarted: () => { iniciados += 1; },
    emotion: { mood: "happy", gesture: "thumbup" },
  });
  await new Promise((r) => setTimeout(r, 10));
  mod.cancelarAudio();
  estado.decodeResolver({ duration: 3 });
  const handle = await promessa;
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.starts = estado.fontes.filter((f) => f.started).length;
  RELATORIO.iniciados = iniciados;
  RELATORIO.fims = fims;
  RELATORIO.gestos = (estado.gestures || []).length;
  RELATORIO.moods = (estado.moods || []).length;
  RELATORIO.handleTemStop = typeof handle.stop === "function";
""",
        "decode adiado",
    )
    assert relatorio["starts"] == 0, "o source comecou apesar do cancelamento"
    assert relatorio["iniciados"] == 0, "opts.onStarted foi chamado no abort"
    assert relatorio["fims"] == 1, "onEnded tem que disparar exatamente uma vez"
    assert relatorio["gestos"] == 0, "o emotion nao pode ser aplicado no abort"
    assert relatorio["moods"] == 0
    assert relatorio["handleTemStop"] is True


def test_cenario_cancelamento_na_fonte_viva_muta_e_avisa():
    """(3) cancelarAudio com a fonte tocando: para a fonte, muta a saida,
    avisa uma vez e limpa o notificador; o handle depois e inofensivo.

    Mutacao que quebra: remover o stop-and-mute do cancelarAudio.
    """
    relatorio = _correr(
        """
  let fims = 0;
  const handle = await mod.playAudioUrl("/a.wav", 1.0, () => { fims += 1; });
  const fonte = estado.fontes[estado.fontes.length - 1];
  RELATORIO.ganhoAntes = mod.getGanhoSaida().gain.value;

  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.fonteParada = fonte.stopped;
  RELATORIO.ganhoDepois = mod.getGanhoSaida().gain.value;
  RELATORIO.fims = fims;
  RELATORIO.notificadorLimpo = mod.getNotificadorAtual() === null;

  // segunda chamada do handle: inofensiva, nao lanca e nao para nada
  handle.stop();
  RELATORIO.finsDepois = fims;
  RELATORIO.fonteParadaDepois = fonte.stopped;
""",
        "cancelamento na fonte viva",
    )
    assert relatorio["ganhoAntes"] == 1
    assert relatorio["fonteParada"] is True, "cancelarAudio nao parou a fonte"
    assert relatorio["ganhoDepois"] == 0, "o ganho de saida nao foi mutado"
    assert relatorio["fims"] == 1, "o notificador tem que rodar uma vez"
    assert relatorio["notificadorLimpo"] is True, "notificadorAtual nao foi limpo"
    assert relatorio["finsDepois"] == 1


def test_cenario_handle_apos_mudanca_de_token_para_a_propria_fonte():
    """(4) Com o token invalidado SEM parar a fonte, o handle ainda para a
    PROPRIA fonte e nunca a de uma operacao mais nova.

    Mutacao que quebra: voltar ao handle token-scoped (`if (token === activeToken)`).
    """
    relatorio = _correr(
        """
  const handle = await mod.playAudioUrl("/a.wav", 1.0, () => {});
  const fonteA = estado.fontes[estado.fontes.length - 1];

  // invalida a operacao SEM parar a fonte (bump do token do proprio bridge)
  mod.bumpToken();

  // operacao nova: fonte nova tocando
  await mod.playAudioUrl("/b.wav", 1.0, () => {});
  const fonteB = estado.fontes[estado.fontes.length - 1];

  // o handle velho para a PROPRIA fonte (nao a nova)
  const stopsAntes = fonteA.stopCalls;
  const stopsBAntes = fonteB.stopCalls;
  handle.stop();
  RELATORIO.fonteAParada = fonteA.stopCalls > stopsAntes;
  RELATORIO.fonteBParada = fonteB.stopCalls > stopsBAntes;
""",
        "handle apos mudanca de token",
    )
    assert relatorio["fonteAParada"] is True, "o handle nao parou a propria fonte"
    assert relatorio["fonteBParada"] is False, "o handle velho parou a fonte nova"


def test_cenario_drenagem_e_fim_audivel():
    """(5) A substituicao espera a cauda antes de comecar e do gain restore; e o
    aviso de fim natural so sai 90 ms depois do fim da fonte.

    Mutacoes que quebram: restaurar o ganho na hora, ou avisar no src.onended sem
    o atraso de 90 ms.
    """
    relatorio = _correr(
        """
  // relogio do audio MANUAL: o teste controla o avanco do delay
  estado.relogioManual = true;
  estado.base = 0;

  // primeira tocada
  await mod.playAudioUrl("/a.wav", 1.0, () => { RELATORIO.fim = (RELATORIO.fim || 0) + 1; });

  // cancela: mute + inicio do relogio de drenagem
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.mutado = mod.getGanhoSaida().gain.value === 0;
  // zera o contador: o cancelamento tambem avisa o fim (corte = fim de audio)
  RELATORIO.fim = 0;

  // substituicao: precisa ESPERAR a cauda (90 ms do relogio do audio) antes
  // do start e do restore
  const promessa = mod.playAudioUrl("/b.wav", 1.0, () => { RELATORIO.fim = (RELATORIO.fim || 0) + 1; });
  await new Promise((r) => setTimeout(r, 30));
  RELATORIO.ganhoRestauradoTarde = mod.getGanhoSaida().gain.value === 1;
  RELATORIO.iniciadasAntes = estado.fontes.filter((f) => f.started).length;

  // avanca o relogio do audio: a cauda drenou
  estado.base = 0.2;
  await promessa;
  RELATORIO.iniciadasDepois = estado.fontes.filter((f) => f.started).length;
  RELATORIO.ganhoRestauradoDepois = mod.getGanhoSaida().gain.value === 1;

  // fim natural: o aviso espera os 90 ms do delay de saida
  const fonteFinal = estado.fontes[estado.fontes.length - 1];
  RELATORIO.fimAntes = RELATORIO.fim || 0;
  fonteFinal.onended();
  await new Promise((r) => setTimeout(r, 40));
  RELATORIO.fimDepois40ms = RELATORIO.fim || 0;
  await new Promise((r) => setTimeout(r, 90));
  RELATORIO.fimDepois130ms = RELATORIO.fim || 0;
""",
        "drenagem e fim audivel",
    )
    assert relatorio["mutado"] is True, "o ganho nao foi mutado no cancelamento"
    assert relatorio["ganhoRestauradoTarde"] is False, (
        "o ganho voltou antes da cauda drenar"
    )
    assert relatorio["iniciadasAntes"] == 1, (
        "a fonte nova comecou antes da cauda drenar"
    )
    assert relatorio["iniciadasDepois"] == 2, "a fonte nova nunca comecou"
    assert relatorio["ganhoRestauradoDepois"] is True, "o ganho nao voltou depois da drenagem"
    assert relatorio["fimAntes"] == 0
    assert relatorio["fimDepois40ms"] == 0, (
        "o aviso de fim saiu antes da borda audivel de 90 ms"
    )
    assert relatorio["fimDepois130ms"] == 1, "o aviso de fim nao saiu depois dos 90 ms"


def test_cenario_cancelamento_durante_a_drenagem():
    """(6) Cancelar durante a drenagem: a fonte nunca comeca, o ganho nao volta,
    o emotion nao e aplicado e o aviso sai uma vez.

    Mutacao que quebra: remover a checagem de cancelamento depois da drenagem.
    """
    relatorio = _correr(
        """
  // relogio do audio MANUAL: a drenagem so acaba quando o teste avanca o clock
  estado.relogioManual = true;
  estado.base = 0;

  // primeira tocada + cancelamento (abre a janela de drenagem)
  await mod.playAudioUrl("/a.wav", 1.0, () => {});
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.mutado = mod.getGanhoSaida().gain.value === 0;

  // substituicao: cancelada DURANTE a espera da drenagem
  let fims = 0;
  let iniciados = 0;
  const promessa = mod.playAudioUrl("/b.wav", 1.0, () => { fims += 1; }, {
    onStarted: () => { iniciados += 1; },
    emotion: { mood: "love", gesture: "ok" },
  });
  await new Promise((r) => setTimeout(r, 15));
  mod.cancelarAudio();
  // o clock avanca: a janela da drenagem fecha, mas a operacao ja foi cancelada
  estado.base = 0.2;
  const handle = await promessa;
  await new Promise((r) => setTimeout(r, 30));
  RELATORIO.iniciadas = estado.fontes.filter((f) => f.started).length;
  RELATORIO.ganhoRestaurado = mod.getGanhoSaida().gain.value === 1;
  RELATORIO.gestos = (estado.gestures || []).length;
  RELATORIO.iniciados = iniciados;
  RELATORIO.fims = fims;
  RELATORIO.handleTemStop = typeof handle.stop === "function";
""",
        "cancelamento durante a drenagem",
    )
    assert relatorio["mutado"] is True
    assert relatorio["iniciadas"] == 1, "a fonte comecou apesar do cancelamento"
    assert relatorio["ganhoRestaurado"] is False, "o ganho voltou apesar do cancelamento"
    assert relatorio["gestos"] == 0, "o emotion foi aplicado apesar do cancelamento"
    assert relatorio["iniciados"] == 0
    assert relatorio["fims"] == 1, "o aviso de fim tem que sair uma vez"
    assert relatorio["handleTemStop"] is True


def test_cenario_drenagem_no_relogio_do_audio():
    """(7) Com o contexto SUSPENSO a operacao nao restaura o ganho nem comeca a
    fonte: a cauda so drena com o relogio do audio correndo.

    Mutacao que quebra: medir a drenagem com Date.now().
    """
    relatorio = _correr(
        """
  // relogio do audio MANUAL: com o contexto suspenso o clock nao avanca
  estado.relogioManual = true;
  estado.base = 0;

  await mod.playAudioUrl("/a.wav", 1.0, () => {});
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.mutado = mod.getGanhoSaida().gain.value === 0;

  // contexto suspenso: o delay nao avanca, a cauda nao drena
  estado.estadoCtx = "suspended";
  estado.autoResume = false;
  const promessa = mod.playAudioUrl("/b.wav", 1.0, () => {});
  await new Promise((r) => setTimeout(r, 80));
  RELATORIO.iniciadas = estado.fontes.filter((f) => f.started).length;
  RELATORIO.ganhoRestaurado = mod.getGanhoSaida().gain.value === 1;
  RELATORIO.ctxAindaSuspenso = estado.estadoCtx === "suspended";
""",
        "drenagem no relogio do audio",
    )
    assert relatorio["mutado"] is True
    assert relatorio["iniciadas"] == 1, (
        "a fonte comecou com o contexto suspenso (a cauda nao drenou)"
    )
    assert relatorio["ganhoRestaurado"] is False, "o ganho voltou com o contexto suspenso"
    assert relatorio["ctxAindaSuspenso"] is True


# ------------------------------------------------------------- mutacoes


# (nome, mutador do bridge, cenario, chave observada, valor esperado no real)
_MUTACOES = [
    (
        "handle inerte",
        lambda t: t.replace(
            "    notificarFim();\n    return { stop() {} };",
            "    notificarFim();\n    return { stop: stopAudio };",
        ),
        """
  estado.decodeDeferred = true;
  const promessaA = mod.playAudioUrl("/a.wav", 1.0, () => {});
  await new Promise((r) => setTimeout(r, 10));
  mod.cancelarAudio();
  estado.decodeResolver({ duration: 3 });
  const handleA = await promessaA;
  estado.decodeDeferred = false;
  await mod.playAudioUrl("/b.wav", 1.0, () => {});
  const fonteB = estado.fontes[estado.fontes.length - 1];
  const stopsAntes = fonteB.stopCalls;
  handleA.stop();
  RELATORIO.fonteBParada = fonteB.stopCalls > stopsAntes;
""",
        "fonteBParada",
        False,
    ),
    (
        # remove a re-checagem de token depois do decode E o abort da drenagem:
        # a operacao cancelada passa a tocar (a variante "comeca incondicional")
        "post-decode sem re-checagem (fonte comeca incondicional)",
        lambda t: t.replace(
            "  const audioBuffer = await head.audioCtx.decodeAudioData(arr);\n"
            "  // abort depois do decode: nada tocou, o handle e inerte\n"
            "  if (token !== activeToken || (typeof opts.sinalCancelado === \"function\" && !!opts.sinalCancelado())) {\n"
            "    notificarFim();\n"
            "    return { stop() {} };\n"
            "  }\n",
            "  const audioBuffer = await head.audioCtx.decodeAudioData(arr);\n",
        ).replace(
            "  if (drenou === false || token !== activeToken || (typeof opts.sinalCancelado === \"function\" && !!opts.sinalCancelado())) {",
            "  if (false) {",
        ),
        """
  // o cancelamento so chega DEPOIS do decode (o fetch ja terminou)
  estado.decodeDeferred = true;
  let iniciados = 0;
  let fims = 0;
  const promessa = mod.playAudioUrl("/a.wav", 1.0, () => { fims += 1; }, {
    onStarted: () => { iniciados += 1; },
    emotion: { mood: "happy", gesture: "thumbup" },
  });
  await new Promise((r) => setTimeout(r, 30));
  // o cancelamento invalida o token enquanto o decode esta pendente
  mod.cancelarAudio();
  estado.decodeResolver({ duration: 3 });
  await promessa;
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.starts = estado.fontes.filter((f) => f.started).length;
  RELATORIO.iniciados = iniciados;
  RELATORIO.fims = fims;
  RELATORIO.gestos = (estado.gestures || []).length;
""",
        "starts",
        0,
    ),
    (
        "cancelarAudio sem stop-and-mute",
        lambda t: t.replace(
            "function cancelarAudio() {\n  stopAudio();\n}",
            "function cancelarAudio() {\n  activeToken += 1;\n}",
        ),
        """
  let fims = 0;
  await mod.playAudioUrl("/a.wav", 1.0, () => { fims += 1; });
  const fonte = estado.fontes[estado.fontes.length - 1];
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  RELATORIO.fonteParada = fonte.stopped;
  RELATORIO.ganhoDepois = mod.getGanhoSaida().gain.value;
  RELATORIO.fims = fims;
""",
        "fonteParada",
        True,
    ),
    (
        "handle token-scoped",
        lambda t: t.replace(
            "      // o handle para A PROPRIA fonte: nunca a de uma operacao mais nova\n"
            "      if (activeSource === src) {\n"
            "        stopAudio();\n"
            "        return;\n"
            "      }\n"
            "      try { src.onended = null; } catch (e) { /* segue */ }\n"
            "      try { src.stop(); } catch (e) { /* segue */ }\n"
            "      try { src.disconnect(); } catch (e) { /* segue */ }",
            "      // handle token-scoped (o antigo): so para se o token ainda vale\n"
            "      if (token === activeToken) stopAudio();",
        ),
        """
  const handle = await mod.playAudioUrl("/a.wav", 1.0, () => {});
  const fonteA = estado.fontes[estado.fontes.length - 1];
  mod.bumpToken();
  await mod.playAudioUrl("/b.wav", 1.0, () => {});
  const fonteB = estado.fontes[estado.fontes.length - 1];
  // o handle e chamado AGORA: mede o delta de stop da propria fonte
  const stopsAntes = fonteA.stopCalls;
  const stopsBAntes = fonteB.stopCalls;
  handle.stop();
  RELATORIO.fonteAParada = fonteA.stopCalls > stopsAntes;
  RELATORIO.fonteBParada = fonteB.stopCalls > stopsBAntes;
""",
        "fonteAParada",
        True,
    ),
    (
        "ganho restaurado na hora",
        lambda t: t.replace(
            "  const drenou = await esperarDrenagem(token);",
            "  if (ganhoSaida && ganhoSalvo !== null) { ganhoSaida.gain.value = ganhoSalvo; ganhoSalvo = null; }\n"
            "  const drenou = await esperarDrenagem(token);",
        ),
        """
  estado.relogioManual = true;
  estado.base = 0;
  await mod.playAudioUrl("/a.wav", 1.0, () => {});
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  const promessa = mod.playAudioUrl("/b.wav", 1.0, () => {});
  await new Promise((r) => setTimeout(r, 30));
  RELATORIO.ganhoRestauradoTarde = mod.getGanhoSaida().gain.value === 1;
  estado.base = 0.2;
  await promessa;
""",
        "ganhoRestauradoTarde",
        False,
    ),
    (
        "aviso no src.onended sem os 90 ms",
        lambda t: t.replace(
            "    setTimeout(notificarFim, 90);",
            "    notificarFim();",
        ),
        """
  await mod.playAudioUrl("/a.wav", 1.0, () => { RELATORIO.fim = (RELATORIO.fim || 0) + 1; });
  const fonte = estado.fontes[estado.fontes.length - 1];
  fonte.onended();
  await new Promise((r) => setTimeout(r, 40));
  RELATORIO.fimDepois40ms = RELATORIO.fim || 0;
""",
        "fimDepois40ms",
        0,
    ),
    (
        "sem re-checagem pos-drenagem",
        lambda t: t.replace(
            "  const drenou = await esperarDrenagem(token);\n"
            "  // abort depois da drenagem: o ganho nao volta e a fonte nao comeca\n"
            "  if (drenou === false || token !== activeToken || (typeof opts.sinalCancelado === \"function\" && !!opts.sinalCancelado())) {\n"
            "    notificarFim();\n"
            "    return { stop() {} };\n"
            "  }\n",
            "  const drenou = await esperarDrenagem(token);\n",
        ),
        """
  estado.relogioManual = true;
  estado.base = 0;
  await mod.playAudioUrl("/a.wav", 1.0, () => {});
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  let fims = 0;
  let iniciados = 0;
  const promessa = mod.playAudioUrl("/b.wav", 1.0, () => { fims += 1; }, {
    onStarted: () => { iniciados += 1; },
    emotion: { mood: "love", gesture: "ok" },
  });
  await new Promise((r) => setTimeout(r, 15));
  mod.cancelarAudio();
  estado.base = 0.2;
  await promessa;
  await new Promise((r) => setTimeout(r, 30));
  const fonteB = estado.fontes[estado.fontes.length - 1];
  RELATORIO.fonteBIniciada = fonteB.started;
  RELATORIO.ganhoRestaurado = mod.getGanhoSaida().gain.value === 1;
  RELATORIO.gestos = (estado.gestures || []).length;
  RELATORIO.iniciados = iniciados;
  RELATORIO.fims = fims;
""",
        "fonteBIniciada",
        False,
    ),
    (
        "drenagem sem o relogio do audio",
        lambda t: t.replace(
            "    const decorrido = Math.min(0.09, Math.max(0, ctx.currentTime - ganhoMudoEm));",
            "    const decorrido = 0.09;",
        ),
        """
  estado.relogioManual = true;
  estado.base = 0;
  await mod.playAudioUrl("/a.wav", 1.0, () => {});
  mod.cancelarAudio();
  await new Promise((r) => setTimeout(r, 20));
  estado.estadoCtx = "suspended";
  estado.autoResume = false;
  const promessa = mod.playAudioUrl("/b.wav", 1.0, () => {});
  await new Promise((r) => setTimeout(r, 80));
  const fonteB = estado.fontes[estado.fontes.length - 1];
  RELATORIO.fonteBIniciada = fonteB.started;
  RELATORIO.ganhoRestaurado = mod.getGanhoSaida().gain.value === 1;
""",
        "fonteBIniciada",
        False,
    ),
]


@pytest.mark.parametrize(
    "nome,mutador,cenario,chave,esperado",
    _MUTACOES,
    ids=[m[0] for m in _MUTACOES],
)
def test_mutacao_quebra_o_contrato(nome, mutador, cenario, chave, esperado):
    """Cada mutacao tem que mudar o resultado do cenario (o cenario real falha)."""
    caminho = _mutado(mutador(BRIDGE_SRC))
    texto = caminho.read_text(encoding="utf-8")
    assert texto != BRIDGE_SRC, f"a mutacao {nome} nao mudou o fonte (mutador sem efeito)"

    js = _cenario_js(cenario)
    rc, out, err = _rodar_node(caminho, js)
    assert rc == 0, f"{nome}: o cenario mutado nem rodou\n{err}"
    linhas = [l for l in out.strip().splitlines() if l.strip()]
    relatorio = json.loads(linhas[-1])
    assert relatorio.get(chave) != esperado, (
        f"a mutacao {nome} NAO quebrou o contrato: {chave} continua {esperado!r}\n"
        f"relatorio={json.dumps(relatorio, ensure_ascii=False)}"
    )


def test_mutacao_mute_no_ganho_upstream_quebra_o_contrato_estatico():
    """Se o mute for no ganho de fala (upstream), o contrato do downstream falha."""
    caminho = _mutado(
        BRIDGE_SRC.replace(
            "    ganhoSaida.gain.value = 0;",
            "    head.audioSpeechGainNode.gain.value = 0;",
        )
    )
    texto = caminho.read_text(encoding="utf-8")
    assert texto != BRIDGE_SRC

    i_stop = texto.index("function stopAudio(")
    corpo = texto[i_stop : texto.index("\nfunction cancelarAudio(", i_stop)]
    assert "ganhoSaida.gain.value = 0" not in corpo, (
        "a mutacao do mute upstream nao foi aplicada"
    )
    assert "head.audioSpeechGainNode.gain.value = 0" in corpo
