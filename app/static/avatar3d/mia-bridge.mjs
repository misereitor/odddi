import { TalkingHead } from "./talkinghead.bundle.mjs";
import { HeadAudio } from "./headaudio.min.mjs";

const MOODS = new Set(["happy", "neutral", "love", "sad"]);
const GESTURES = new Set(["thumbup", "ok", "handup", "shrug", "index", "side"]);
// Sem gesto explicito da IA, o mood vira um gesto intencional (nunca o IK
// aleatorio que existia antes).
const GESTO_POR_MOOD = { happy: "thumbup", love: "ok", neutral: "index", sad: "shrug" };

const VROID_HAIR_BONES = [
  { bone: "J_Sec_Hair2_01", type: "mix2", stiffness: 100, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair3_01", type: "mix2", stiffness: 150, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair2_02", type: "mix2", stiffness: 100, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair3_02", type: "mix2", stiffness: 150, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair2_03", type: "mix2", stiffness: 100, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair3_03", type: "mix2", stiffness: 150, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair2_04", type: "mix2", stiffness: 100, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair3_04", type: "mix2", stiffness: 150, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair2_05", type: "mix2", stiffness: 100, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair3_05", type: "mix2", stiffness: 150, damping: 4, limits: [null, null, [null, 0.01], null] },
  { bone: "J_Sec_Hair2_06", type: "mix2", stiffness: 100, damping: 4 },
  { bone: "J_Sec_Hair3_06", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair3_06_end", type: "mix2", stiffness: 200, damping: 4 },
  { bone: "J_Sec_Hair2_07", type: "mix2", stiffness: 100, damping: 4 },
  { bone: "J_Sec_Hair3_07", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair3_07_end", type: "mix2", stiffness: 200, damping: 4 },
  { bone: "J_Sec_Hair2_08", type: "mix2", stiffness: 100, damping: 4 },
  { bone: "J_Sec_Hair3_08", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair4_08", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair4_08_end", type: "mix2", stiffness: 200, damping: 4 },
  { bone: "J_Sec_Hair2_09", type: "mix2", stiffness: 100, damping: 4 },
  { bone: "J_Sec_Hair3_09", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair4_09", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair4_09_end", type: "mix2", stiffness: 200, damping: 4 },
  { bone: "J_Sec_Hair2_10", type: "mix2", stiffness: 100, damping: 4 },
  { bone: "J_Sec_Hair3_10", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair3_10_end", type: "mix2", stiffness: 200, damping: 4 },
  { bone: "J_Sec_Hair2_11", type: "mix2", stiffness: 100, damping: 4 },
  { bone: "J_Sec_Hair3_11", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair3_11_end", type: "mix2", stiffness: 200, damping: 4 },
  { bone: "J_Sec_Hair2_12", type: "mix2", stiffness: 100, damping: 4, pivot: true },
  { bone: "J_Sec_Hair3_12", type: "mix2", stiffness: 150, damping: 4 },
  { bone: "J_Sec_Hair2_13", type: "mix2", stiffness: 100, damping: 4, pivot: true },
  { bone: "J_Sec_Hair3_13", type: "mix2", stiffness: 150, damping: 4 },
];

/* mia-custom.glb só tem Hair2_01..11 e Hair3_01..04: um osso ausente
 * faz o setup de dynamic bones falhar por inteiro (cabelo sem física). */
const OSSOS_CABELO_CUSTOM = new Set([
  ...Array.from({ length: 11 }, (_, i) => `J_Sec_Hair2_${String(i + 1).padStart(2, "0")}`),
  ...Array.from({ length: 4 }, (_, i) => `J_Sec_Hair3_${String(i + 1).padStart(2, "0")}`),
]);
const CUSTOM_HAIR_BONES = VROID_HAIR_BONES.filter((b) => OSSOS_CABELO_CUSTOM.has(b.bone));

const AVATAR_PRESETS = {
  custom: {
    url: new URL("./mia-custom.glb?v=3", import.meta.url).href,
    body: "F",
    avatarMood: "happy",
    lipsyncLang: "en",
    baseline: {
      headRotateX: -0.1,
      eyeBlinkLeft: 0.05,
      eyeBlinkRight: 0.05,
    },
    modelDynamicBones: CUSTOM_HAIR_BONES,
  },
  vroid: {
    url: new URL("./vroid.glb", import.meta.url).href,
    body: "F",
    avatarMood: "happy",
    lipsyncLang: "en",
    baseline: {
      headRotateX: -0.1,
      eyeBlinkLeft: 0.05,
      eyeBlinkRight: 0.05,
    },
    modelDynamicBones: VROID_HAIR_BONES,
  },
  julia: {
    url: new URL("./julia.glb", import.meta.url).href,
    body: "F",
    avatarMood: "happy",
    lipsyncLang: "en",
  },
};

function normalizarPreset(nome) {
  const key = typeof nome === "string" ? nome.trim().toLowerCase() : "";
  return Object.prototype.hasOwnProperty.call(AVATAR_PRESETS, key) ? key : "custom";
}

function buildPresetConfig(nome) {
  const key = normalizarPreset(nome);
  const src = AVATAR_PRESETS[key];
  const cfg = {
    url: src.url,
    body: src.body,
    avatarMood: src.avatarMood,
    lipsyncLang: src.lipsyncLang,
  };
  if (src.baseline) cfg.baseline = { ...src.baseline };
  if (src.modelDynamicBones) {
    cfg.modelDynamicBones = src.modelDynamicBones.map((b) => ({
      ...b,
      limits: b.limits ? b.limits.map((l) => (Array.isArray(l) ? [...l] : l)) : undefined,
    }));
  }
  return cfg;
}

let head = null;
let headaudio = null;
let initPromise = null;
let ready = false;
let failed = false;
let enabled = true;
let visible = true;
let currentPreset = "custom";
let activeSource = null;
let activeToken = 0;
var delayNode = null;
var ganhoSaida = null;
var ganhoSalvo = null;
var ganhoMudoEm = 0;
var caudaAguardando = false;
var notificadorAtual = null;
var fallbackSpeaking = false;
var fallbackFase = 0;
const VISEMES_FALLBACK = [
  "viseme_aa", "viseme_E", "viseme_I", "viseme_O", "viseme_U",
  "viseme_PP", "viseme_SS", "viseme_TH", "viseme_DD", "viseme_FF",
  "viseme_kk", "viseme_nn", "viseme_RR", "viseme_CH",
];

function hasWebGLSupport() {
  try {
    const canvas = document.createElement("canvas");
    return !!(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch (e) {
    return false;
  }
}

function withTimeout(promise, ms) {
  return new Promise((resolve, reject) => {
    const id = setTimeout(() => reject(new Error("AudioContext timeout")), ms);
    promise.then(
      (val) => {
        clearTimeout(id);
        resolve(val);
      },
      (err) => {
        clearTimeout(id);
        reject(err);
      }
    );
  });
}

async function ensureAudioRunning() {
  if (!head || !head.audioCtx) return;
  if (typeof head.start === "function" && visible && enabled) {
    try { head.start(); } catch (e) { /* segue */ }
  }
  if (head.audioCtx.state === "suspended") {
    await withTimeout(head.audioCtx.resume(), 2000);
  }
}

function calibrarMateriaisAvatar(presetKey) {
  const root = head && (head.armature || head.scene);
  if (!root || typeof root.traverse !== "function") return;
  const ehEstilizado = presetKey === "custom" || presetKey === "vroid";
  root.traverse((obj) => {
    if (!obj || !obj.isMesh || !obj.material) return;
    const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
    for (const mat of mats) {
      if (!mat) continue;
      if (ehEstilizado) {
        if ("metalness" in mat) mat.metalness = 0;
        if (typeof mat.roughness === "number") mat.roughness = Math.max(mat.roughness, 0.95);
        if (typeof mat.envMapIntensity === "number") mat.envMapIntensity = 0.75;
        if (typeof mat.specularIntensity === "number") mat.specularIntensity = 0;
        if (typeof mat.emissiveIntensity === "number") mat.emissiveIntensity = 0;
      } else {
        if (typeof mat.envMapIntensity === "number") mat.envMapIntensity = 0.9;
      }
      mat.needsUpdate = true;
    }
  });
}

function limparBocaFallback() {
  fallbackSpeaking = false;
  fallbackFase = 0;
  if (!head || !head.mtAvatar) return;
  for (const nome of VISEMES_FALLBACK) {
    const alvo = head.mtAvatar[nome];
    if (alvo) Object.assign(alvo, { newvalue: 0, needsUpdate: true });
  }
}

function passoBocaFallback(ms) {
  if (!fallbackSpeaking || !head || !head.mtAvatar) return;
  const delta = Number.isFinite(ms) && ms > 0 ? Math.min(ms, 80) : 16;
  fallbackFase += delta;
  const abertura = 0.08 + 0.72 * Math.abs(Math.sin(fallbackFase / 92)) * (0.55 + 0.45 * Math.abs(Math.sin(fallbackFase / 41)));
  const ciclo = Math.floor(fallbackFase / 105) % 4;
  const ativo = ["viseme_aa", "viseme_E", "viseme_O", "viseme_I"][ciclo];
  for (const nome of VISEMES_FALLBACK) {
    const alvo = head.mtAvatar[nome];
    if (!alvo) continue;
    const valor = nome === ativo ? abertura : 0;
    Object.assign(alvo, { newvalue: valor, needsUpdate: true });
  }
}

function setFallbackSpeaking(ativo) {
  if (!ativo) {
    limparBocaFallback();
    return;
  }
  fallbackSpeaking = true;
}

function stopAudio() {
  activeToken += 1;
  let parou = false;
  if (activeSource) {
    const src = activeSource;
    activeSource = null;
    parou = true;
    try { src.onended = null; } catch (e) { /* segue */ }
    try { src.stop(); } catch (e) { /* segue */ }
    try { src.disconnect(); } catch (e) { /* segue */ }
  }
  // a interrupcao nao pode deixar braco congelado nem boca aberta
  try {
    if (head && typeof head.stopGesture === "function") head.stopGesture();
    if (head && typeof head.resetLips === "function") head.resetLips();
  } catch (e) { /* segue */ }
  limparBocaFallback();
  // o mute e NO downstream do delay: o que ja esta dentro dele nao sai
  if (ganhoSaida && parou) {
    if (ganhoSalvo === null) {
      ganhoSalvo = ganhoSaida.gain.value;
      if (head && head.audioCtx) ganhoMudoEm = head.audioCtx.currentTime;
      caudaAguardando = true;
    }
    ganhoSaida.gain.value = 0;
  }
  // o corte e um fim de audio: o app precisa saber (notificador de uma vez)
  if (typeof notificadorAtual === "function") {
    const avisar = notificadorAtual;
    notificadorAtual = null;
    try { avisar(); } catch (e) { /* segue */ }
  }
}

// cancelamento explicito: invalida o decode em voo E corta o que esta tocando
function cancelarAudio() {
  stopAudio();
}

async function init(containerEl, opts = {}) {
  if (initPromise) return initPromise;
  if (!containerEl) {
    failed = true;
    if (typeof opts.onError === "function") opts.onError("container");
    return null;
  }
  if (!hasWebGLSupport()) {
    failed = true;
    if (typeof opts.onError === "function") opts.onError("webgl");
    return null;
  }

  initPromise = (async () => {
    try {
      head = new TalkingHead(containerEl, {
        ttsEndpoint: "N/A",
        lipsyncModules: [],
        cameraView: "upper",
        cameraDistance: -0.45,
        cameraY: 0.08,
        cameraRotateEnable: false,
        cameraPanEnable: false,
        cameraZoomEnable: false,
        mixerGainSpeech: 2.5,
        modelFPS: 30,
        modelPixelRatio: Math.min(window.devicePixelRatio || 1, 2),
        lightAmbientColor: 0xfff6f0,
        lightAmbientIntensity: 0,
        lightDirectColor: 0xffffff,
        lightDirectIntensity: 0,
        lightSpotIntensity: 0,
      });

      if (head.scene) head.scene.environmentIntensity = 0.72;
      if (head.renderer) head.renderer.toneMappingExposure = 0.88;

      await head.audioCtx.audioWorklet.addModule(new URL("./headworklet.min.mjs", import.meta.url).href);

      headaudio = new HeadAudio(head.audioCtx, {
        visemeMinMs: 95,
        visemeRampMs: 80,
        parameterData: {
          vadGateActiveDb: -42,
          vadGateInactiveDb: -60,
        },
      });
      await headaudio.loadModel(new URL("./model-en-mixed.bin", import.meta.url).href);

      head.audioSpeechGainNode.connect(headaudio);
      delayNode = new DelayNode(head.audioCtx, { delayTime: 0.09 });
      ganhoSaida = new GainNode(head.audioCtx);
      ganhoSaida.gain.value = 1;
      if (head.audioReverbNode) {
        try {
          head.audioSpeechGainNode.disconnect(head.audioReverbNode);
        } catch (e) { /* caso nao conectado ainda */ }
        head.audioSpeechGainNode.connect(delayNode);
        delayNode.connect(ganhoSaida);
        ganhoSaida.connect(head.audioReverbNode);
      } else {
        head.audioSpeechGainNode.connect(delayNode);
        delayNode.connect(ganhoSaida);
        ganhoSaida.connect(head.audioCtx.destination);
      }

      headaudio.onvalue = (key, value) => {
        if (head && head.mtAvatar && head.mtAvatar[key]) {
          Object.assign(head.mtAvatar[key], { newvalue: value, needsUpdate: true });
        }
      };

      head.opt.update = (ms) => {
        if (headaudio && typeof headaudio.update === "function") headaudio.update(ms);
        passoBocaFallback(ms);
      };

      let lastEnded = 0;
      headaudio.onended = () => {
        lastEnded = Date.now();
      };
      headaudio.onstarted = () => {
        if (!head || !ready) return;
        const duration = Date.now() - lastEnded;
        if (duration > 180) {
          try { head.lookAtCamera(600); } catch (e) { /* segue */ }
        }
      };

      currentPreset = normalizarPreset(opts.preset);
      await head.showAvatar(
        buildPresetConfig(currentPreset),
        typeof opts.onProgress === "function" ? opts.onProgress : undefined
      );
      calibrarMateriaisAvatar(currentPreset);

      ready = true;
      failed = false;
      try { head.lookAtCamera(800); } catch (e) { /* segue */ }
      if (!visible || !enabled) {
        try { head.stop(); } catch (e) { /* segue */ }
      }
      if (typeof opts.onReady === "function") opts.onReady();
      return head;
    } catch (err) {
      failed = true;
      ready = false;
      if (typeof opts.onError === "function") opts.onError("init");
      return null;
    }
  })();

  return initPromise;
}

function isReady() {
  return Boolean(enabled && ready && !failed && head && headaudio);
}

function unlockAudio() {
  if (!head || failed) return;
  try {
    if (visible && enabled && typeof head.start === "function") head.start();
    if (head.audioCtx && head.audioCtx.state === "suspended") {
      head.audioCtx.resume().catch(() => {});
    }
  } catch (e) { /* segue */ }
}

// Espera a cauda de 90 ms que ainda esta dentro do DelayNode.
// O tempo e medido no RELOGIO DO AUDIO (nunca em Date.now): com o contexto
// suspenso o delay nao avanca, entao o som so sai depois que ele rodar.
// Devolve: null (nao havia cauda), true (a cauda drenou), false (cancelado
// ou o contexto nunca rodou).
async function esperarDrenagem(token) {
  if (!ganhoSaida || ganhoSalvo === null || !caudaAguardando) return null;
  const ctx = head && head.audioCtx;
  if (!ctx) return null;
  let tentativa = 0;
  // a cauda termina 90 ms depois do mute, medidos no RELOGIO DO AUDIO
  while (tentativa < 200) {
    const decorrido = Math.min(0.09, Math.max(0, ctx.currentTime - ganhoMudoEm));
    if (decorrido >= 0.09) return true;
    if (token !== activeToken) return false;
    if (ctx.state === "suspended") {
      // com o contexto suspenso o delay nao corre: a cauda nao drena sozinha
      try { await ctx.resume(); } catch (e) { /* segue */ }
      if (ctx.state === "suspended") {
        await new Promise((resolve) => { setTimeout(resolve, 10); });
        tentativa += 1;
        continue;
      }
    }
    await new Promise((resolve) => { setTimeout(resolve, 5); });
    tentativa += 1;
  }
  const decorrido = Math.min(0.09, Math.max(0, ctx.currentTime - ganhoMudoEm));
  return decorrido >= 0.09;
}

async function playAudioUrl(url, playbackRate, onEnded, opts = {}) {
  if (!isReady()) throw new Error("Avatar 3D indisponivel");
  stopAudio();
  const token = activeToken;

  // um unico aviso de fim por operacao, com quatro saidas:
  // fim natural (90 ms depois do fim da fonte), abort antes do decode,
  // abort depois do decode e cancelamento durante a drenagem.
  var notified = false;
  function notificarFim() {
    if (notified) return;
    notified = true;
    if (notificadorAtual === notificarFim) notificadorAtual = null;
    if (typeof onEnded === "function") onEnded();
  }
  notificadorAtual = notificarFim;

  await ensureAudioRunning();
  let res;
  try {
    res = await fetch(url);
  } catch (err) {
    if (notificadorAtual === notificarFim) notificadorAtual = null;
    throw err;
  }
  if (!res.ok) {
    if (notificadorAtual === notificarFim) notificadorAtual = null;
    throw new Error("Falha ao carregar áudio");
  }
  const arr = await res.arrayBuffer();
  // abort antes do decode: nada tocou, o handle e inerte
  if (token !== activeToken || (typeof opts.sinalCancelado === "function" && !!opts.sinalCancelado())) {
    notificarFim();
    return { stop() {} };
  }

  const audioBuffer = await head.audioCtx.decodeAudioData(arr);
  // abort depois do decode: nada tocou, o handle e inerte
  if (token !== activeToken || (typeof opts.sinalCancelado === "function" && !!opts.sinalCancelado())) {
    notificarFim();
    return { stop() {} };
  }

  const drenou = await esperarDrenagem(token);
  // abort depois da drenagem: o ganho nao volta e a fonte nao comeca
  if (drenou === false || token !== activeToken || (typeof opts.sinalCancelado === "function" && !!opts.sinalCancelado())) {
    notificarFim();
    return { stop() {} };
  }

  let src = head.audioCtx.createBufferSource();
  src.buffer = audioBuffer;
  // A velocidade e' nativa do TTS; a bridge nunca altera o playbackRate.
  src.playbackRate.value = 1.0;

  // Pausa/retomada reais: guarda a posicao pelo relogio do AudioContext e
  // recria a fonte no offset exato — sem chamar o notificador de fim.
  let pausado = !!opts.iniciarPausado;
  let offsetPausa = 0;
  let inicioFonte = head.audioCtx.currentTime;
  let encerradoAudio = false;
  // Rede de seguranca: se o evento `ended` da fonte se perder, este timer
  // avisa o fim mesmo assim e o turno nunca fica pendurado.
  let watchdogFim = null;

  if (headaudio && typeof headaudio.resetTimer === "function") {
    try { headaudio.resetTimer(); } catch (e) { /* segue */ }
  }

  const finalize = () => {
    encerradoAudio = true;
    if (watchdogFim) { clearTimeout(watchdogFim); watchdogFim = null; }
    if (activeSource === src) activeSource = null;
    try { src.disconnect(); } catch (e) { /* segue */ }
  };

  const armarWatchdogFim = (restanteMs) => {
    if (watchdogFim) clearTimeout(watchdogFim);
    watchdogFim = setTimeout(() => {
      watchdogFim = null;
      if (encerradoAudio) return;
      try { src.onended = null; } catch (e) { /* segue */ }
      try { src.stop(); } catch (e) { /* segue */ }
      finalize();
      setTimeout(notificarFim, 90);
    }, Math.max(1000, restanteMs + 1500));
    if (watchdogFim && typeof watchdogFim.unref === "function") watchdogFim.unref();
  };

  activeSource = src;
  src.onended = () => {
    finalize();
    // o som sai 90 ms depois do fim da fonte: o aviso espera a borda audivel
    setTimeout(notificarFim, 90);
  };
  src.connect(head.audioSpeechGainNode);

  // a cauda ja drenou: devolve o ganho de saida antes de comecar a tocar
  if (ganhoSaida && ganhoSalvo !== null) {
    ganhoSaida.gain.value = ganhoSalvo;
    ganhoSalvo = null;
    caudaAguardando = false;
  }

  if (!pausado) {
    src.start(0);
  }

  // a pose nasce com o som e dura enquanto o som dura
  let duracaoAudio = audioBuffer.duration / src.playbackRate.value;
  if (!Number.isFinite(duracaoAudio) || duracaoAudio <= 0) duracaoAudio = 2.6;
  const duracaoPose = Math.max(0.7, duracaoAudio + 0.09);
  if (!pausado) armarWatchdogFim((duracaoAudio - offsetPausa) * 1000);
  applyEmotion(opts.emotion, duracaoPose);

  if (typeof opts.onStarted === "function") opts.onStarted();

  return {
    stop() {
      // o handle para A PROPRIA fonte: nunca a de uma operacao mais nova
      if (activeSource === src) {
        stopAudio();
        return;
      }
      try { src.onended = null; } catch (e) { /* segue */ }
      try { src.stop(); } catch (e) { /* segue */ }
      try { src.disconnect(); } catch (e) { /* segue */ }
    },
    pause() {
      if (pausado || encerradoAudio || activeToken !== token) return false;
      const ctx = head && head.audioCtx;
      const agora = ctx ? ctx.currentTime : inicioFonte;
      offsetPausa = Math.min(
        audioBuffer.duration,
        offsetPausa + Math.max(0, agora - inicioFonte)
      );
      pausado = true;
      if (watchdogFim) { clearTimeout(watchdogFim); watchdogFim = null; }
      try { src.onended = null; } catch (e) { /* segue */ }
      try { src.stop(); } catch (e) { /* segue */ }
      try { src.disconnect(); } catch (e) { /* segue */ }
      try {
        if (head && typeof head.stopGesture === "function") head.stopGesture();
        if (head && typeof head.resetLips === "function") head.resetLips();
      } catch (e) { /* segue */ }
      return true;
    },
    resume() {
      if (!pausado || encerradoAudio || activeToken !== token) return false;
      const ctx = head && head.audioCtx;
      if (!ctx) return false;
      if (ctx.state === "suspended" && typeof ctx.resume === "function") {
        try { ctx.resume(); } catch (e) { /* segue */ }
      }
      pausado = false;
      src = ctx.createBufferSource();
      src.buffer = audioBuffer;
      // A velocidade e' nativa do TTS; a bridge nunca altera o playbackRate.
      src.playbackRate.value = 1.0;
      activeSource = src;
      src.onended = () => {
        finalize();
        // o som sai 90 ms depois do fim da fonte: o aviso espera a borda audivel
        setTimeout(notificarFim, 90);
      };
      src.connect(head.audioSpeechGainNode);
      inicioFonte = ctx.currentTime;
      if (offsetPausa > 0) {
        src.start(0, offsetPausa);
      } else {
        src.start(0);
      }
      armarWatchdogFim((audioBuffer.duration - offsetPausa) * 1000);
      return true;
    },
  };
}

function setVoiceState(estado) {
  if (!isReady()) return;
  try {
    if (estado === "vozOuvindo" || estado === "vozPodeFalar") {
      head.setMood("happy");
      head.lookAtCamera(700);
    } else if (estado === "vozEntendendo" || estado === "vozPensando") {
      head.setMood("neutral");
      if (typeof head.lookAhead === "function") {
        head.lookAhead(1200);
      } else if (typeof head.lookAtCamera === "function") {
        head.lookAtCamera(1200);
      }
    } else if (estado === "vozFalando") {
      head.lookAtCamera(500);
    } else if (estado === "vozErro" || estado === "vozNaoOuvi") {
      head.setMood("sad");
      head.playGesture("shrug", 2.0, false, 600);
    } else {
      head.setMood("happy");
      head.lookAtCamera(900);
    }
  } catch (e) { /* segue */ }
}

const GESTOS_DO_MAPA = ["thumbup", "ok", "handup", "shrug", "index", "side"];

/* Gesto pontual pedido pelo mapa da LLM durante a fala: NAO mexe no
 * humor atual (o applyEmotion cuida do inicio do audio). */
function tocarGesto(nome) {
  var gesto = String(nome || "").trim().toLowerCase();
  if (!ready || !head || GESTOS_DO_MAPA.indexOf(gesto) < 0) return false;
  try {
    head.playGesture(gesto, 2.2, false, 700);
    return true;
  } catch (e) {
    return false;
  }
}

function applyEmotion(emotion, duracaoPose) {
  if (!isReady() || !emotion) return;
  try {
    const rawMood = typeof emotion.mood === "string" ? emotion.mood.trim().toLowerCase() : "";
    const rawGesture = typeof emotion.gesture === "string" ? emotion.gesture.trim().toLowerCase() : "";
    const mood = MOODS.has(rawMood) ? rawMood : "";
    const gesture = GESTURES.has(rawGesture) ? rawGesture : "";
    // sem mood e sem gesture validos nao ha o que aplicar
    if (!mood && !gesture) return;
    const duracao = Number.isFinite(duracaoPose) && duracaoPose > 0 ? duracaoPose : 2.6;
    const gestoEfetivo = gesture || GESTO_POR_MOOD[mood] || "";
    if (mood && typeof head.setMood === "function") head.setMood(mood);
    if (gestoEfetivo && typeof head.playGesture === "function") {
      const duracaoGesto = Math.min(duracao, 2.4);
      head.playGesture(gestoEfetivo, duracaoGesto, false, 700);
    }
  } catch (e) { /* segue */ }
}

function setEnabled(flag) {
  enabled = Boolean(flag);
  if (!head || !ready || failed) return;
  try {
    if (enabled && visible) head.start();
    else {
      stopAudio();
      head.stop();
    }
  } catch (e) { /* segue */ }
}

function setVisible(flag) {
  visible = Boolean(flag);
  if (!head || !ready || failed) return;
  try {
    if (visible && enabled) head.start();
    else head.stop();
  } catch (e) { /* segue */ }
}

async function setPreset(presetName, opts = {}) {
  const key = normalizarPreset(presetName);
  if (!head || failed) {
    currentPreset = key;
    return false;
  }
  if (initPromise) {
    await initPromise;
  }
  if (!head || failed) return false;
  if (key === currentPreset && ready) {
    if (typeof opts.onReady === "function") opts.onReady(key);
    return true;
  }
  try {
    ready = false;
    currentPreset = key;
    await head.showAvatar(
      buildPresetConfig(key),
      typeof opts.onProgress === "function" ? opts.onProgress : undefined
    );
    calibrarMateriaisAvatar(key);
    ready = true;
    try { head.lookAtCamera(800); } catch (e) { /* segue */ }
    if (!visible || !enabled) {
      try { head.stop(); } catch (e) { /* segue */ }
    } else {
      try { head.start(); } catch (e) { /* segue */ }
    }
    if (typeof opts.onReady === "function") opts.onReady(key);
    return true;
  } catch (e) {
    ready = false;
    if (typeof opts.onError === "function") opts.onError("preset");
    return false;
  }
}

function getPreset() {
  return currentPreset;
}

window.MiaAvatar3D = {
  tocarGesto: tocarGesto,
  init,
  isReady,
  setPreset,
  getPreset,
  unlockAudio,
  playAudioUrl,
  stopAudio,
  cancelarAudio,
  setVoiceState,
  applyEmotion,
  setFallbackSpeaking,
  setVisible,
  setEnabled,
};

window.dispatchEvent(new CustomEvent("mia-avatar3d-disponivel"));
