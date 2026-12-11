"use strict";

/*
 * Frontend PT-BR da tutora (Todo 9): JS puro, sem framework e sem CDN.
 * A sessao vive SO no cookie HttpOnly do servidor (Todo 3): aqui nenhum
 * token e lido, guardado ou enviado manualmente.
 *
 * Regra central do STT: a transcricao NUNCA e enviada sozinha. Ela aparece
 * numa caixa editavel, com o selo de confianca; o envio so acontece num
 * clique explicito. Com confianca < 0.75 (needs_confirmation), o clique
 * de enviar fica bloqueado ate o aluno clicar "Confirmo o texto acima".
 * As funcoes puras abaixo decidem isso e sao testaveis com node (sem DOM).
 */

var CONFIANCA_MINIMA = 0.75;

/* ---------------- funcoes puras (testaveis com node) ---------------- */

function sttNeedsConfirmation(resultado) {
  if (!resultado) return false;
  if (resultado.needs_confirmation === true) return true;
  if (resultado.confidence === null || resultado.confidence === undefined) return false;
  var confianca = Number(resultado.confidence);
  return Number.isFinite(confianca) && confianca < CONFIANCA_MINIMA;
}

function canSendTranscript(estado) {
  if (!estado) return false;
  var texto = estado.transcript !== undefined ? estado.transcript : estado.text;
  if (!texto || !String(texto).trim()) return false;
  if (sttNeedsConfirmation(estado)) return estado.confirmed === true;
  return true;
}

function textoDoEstado(estado) {
  if (!estado) return "";
  var texto = estado.transcript !== undefined ? estado.transcript : estado.text;
  return texto ? String(texto) : "";
}

function confidencePercent(confianca) {
  var valor = Number(confianca);
  if (!Number.isFinite(valor)) return null;
  return Math.round(Math.min(1, Math.max(0, valor)) * 100);
}

function shouldAutoplayTutor(origemOuOpcoes, toggleOn) {
  var origem = origemOuOpcoes;
  var ligado = toggleOn;
  if (origemOuOpcoes && typeof origemOuOpcoes === "object") {
    origem = origemOuOpcoes.source || origemOuOpcoes.turnSource || origemOuOpcoes.origem;
    if (ligado === undefined) {
      ligado = origemOuOpcoes.toggleOn !== undefined ? origemOuOpcoes.toggleOn
        : origemOuOpcoes.autoplayToggle !== undefined ? origemOuOpcoes.autoplayToggle
        : origemOuOpcoes.enabled;
    }
  }
  if (ligado === undefined) ligado = true;
  return ligado === true && (origem === "voice" || origem === "voz" || origem === "audio");
}

function autoplayDecisionText(origemOuOpcoes, toggleOn) {
  var origem = origemOuOpcoes;
  var ligado = toggleOn;
  if (origemOuOpcoes && typeof origemOuOpcoes === "object") {
    origem = origemOuOpcoes.source || origemOuOpcoes.origem;
    if (ligado === undefined) ligado = origemOuOpcoes.toggleOn;
  }
  if (ligado === undefined) ligado = true;
  if (ligado !== true) return "Ouvir tutor automaticamente: desligado pelo botão.";
  if (origem === "voice" || origem === "voz" || origem === "audio") {
    return "Ouvir tutor automaticamente: ligado (turno de voz).";
  }
  return "Ouvir tutor automaticamente: desligado após texto (decisão registrada).";
}

/* Campos reais de /api/progress (Todo 5) com aliases tolerados. */
function pickProgress(dados) {
  var d = dados || {};
  function campo(nomes, padrao) {
    for (var i = 0; i < nomes.length; i++) {
      if (d[nomes[i]] !== undefined && d[nomes[i]] !== null) return d[nomes[i]];
    }
    return padrao;
  }
  return {
    nivel: campo(["nivel"], "A1"),
    streak: campo(["streak_dias", "streak"], 0),
    correcoes: campo(["total_correcoes", "correcoes"], 0),
    dominio: campo(["vocab_dominio", "dominio"], 0),
    unidades: campo(["unidades_concluidas", "unidades"], 0),
  };
}

/* Perguntas do teste de nivel (placement): enunciados e opcoes, SEM as
 * respostas — quem pontua e o servidor (POST /api/learning/placement). */
var PLACEMENT_TASKS = [
  { id: "p1", kind: "choice", prompt_en: "Choose the correct word: She ___ a student.", options: ["is", "are", "am", "be"] },
  { id: "p2", kind: "choice", prompt_en: "Choose the correct word: I ___ to school yesterday.", options: ["go", "went", "goes", "going"] },
  { id: "p3", kind: "choice", prompt_en: "Choose the correct word: Where ___ you live?", options: ["do", "does", "are", "is"] },
  { id: "p4", kind: "choice", prompt_en: "Choose the correct word: He has lived here ___ 2020.", options: ["since", "for", "from", "at"] },
  { id: "p5", kind: "choice", prompt_en: "Choose the correct sentence ending: If it rains tomorrow, we ___.", options: ["will stay", "would have stayed", "stays", "stayed"] },
  { id: "p6", kind: "choice", prompt_en: "Choose the correct word: The report ___ by the secretary yesterday.", options: ["wrote", "was written", "writes", "is write"] },
  { id: "p7", kind: "written", prompt_en: "Write one sentence in English about yesterday. Use a past verb." },
  { id: "p8", kind: "written", prompt_en: "Write one sentence in English explaining why learning English is useful. Use 'although' or 'because'." },
];

/* ---------------- utilidades de DOM / rede ---------------- */

function $(id) { return document.getElementById(id); }

function mostrarErro(id, mensagem) {
  var el = $(id);
  if (el) el.textContent = mensagem || "";
}

async function apiFetch(caminho, opcoes) {
  var resp = await fetch(caminho, Object.assign({ credentials: "same-origin" }, opcoes || {}));
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    var detalhe = dados && dados.detail ? String(dados.detail)
      : dados && dados.message ? String(dados.message)
      : "HTTP " + resp.status;
    var erro = new Error(detalhe);
    erro.status = resp.status;
    throw erro;
  }
  return dados;
}

function apiJson(caminho, metodo, corpo) {
  return apiFetch(caminho, {
    method: metodo,
    headers: { "Content-Type": "application/json", "Accept": "application/json" },
    body: JSON.stringify(corpo || {}),
  });
}

async function requireLogin() {
  try {
    await apiFetch("/api/auth/me");
    return true;
  } catch (e) {
    window.location.href = "/login";
    return false;
  }
}

async function sair() {
  try { await apiFetch("/api/auth/logout", { method: "POST" }); } catch (e) { /* segue p/ login */ }
  window.location.href = "/login";
}

/* ---------------- login / registro ---------------- */

async function initLogin() {
  try {
    await apiFetch("/api/auth/me");
    window.location.href = "/";
    return;
  } catch (e) { /* sem sessao: mostra o formulario */ }

  var formLogin = $("form-login");
  if (formLogin) {
    formLogin.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("login-erro", "");
      try {
        await apiJson("/api/auth/login", "POST", {
          email: $("login-email").value.trim(),
          senha: $("login-senha").value,
        });
        window.location.href = "/";
      } catch (e) {
        mostrarErro("login-erro", "Não foi possível entrar: " + e.message);
      }
    });
  }
  var formRegistro = $("form-registro");
  if (formRegistro) {
    formRegistro.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("registro-erro", "");
      try {
        await apiJson("/api/auth/register", "POST", {
          nome: $("registro-nome").value.trim(),
          email: $("registro-email").value.trim(),
          senha: $("registro-senha").value,
        });
        window.location.href = "/";
      } catch (e) {
        mostrarErro("registro-erro", "Não foi possível criar a conta: " + e.message);
      }
    });
  }
}

/* ---------------- chat ---------------- */

var currentSessionId = null;
var transcriptState = { transcript: "", confidence: null, needs_confirmation: false, confirmed: false };
var mediaRecorder = null;
var mediaStream = null;
var recordedChunks = [];
var recordingMime = "";
var recordingCancelled = false;
var isRecording = false;

function elemento(tag, classe, texto) {
  var el = document.createElement(tag);
  if (classe) el.className = classe;
  if (texto !== undefined) el.textContent = texto;
  return el;
}

async function fetchTtsReply(replyEn, explanationPt) {
  return apiJson("/api/tts/reply", "POST", {
    reply_en: replyEn || "",
    explanation_pt: explanationPt || null,
  });
}

function tocarAudio(url) {
  return new Audio(url).play();
}

async function tocarTutor(replyEn, explanationPt) {
  var dados = await fetchTtsReply(replyEn, explanationPt);
  if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
  return dados;
}

function cartaoCorrecao(correction, newVocab) {
  var temCorrecao = !!(correction && (correction.corrected || correction.explanation_pt));
  var palavras = Array.isArray(newVocab) ? newVocab : [];
  if (!temCorrecao && palavras.length === 0) return null;
  var cartao = elemento("div", "cartao-correcao");
  cartao.appendChild(elemento("h3", null, "Correção"));
  if (temCorrecao) {
    if (correction.corrected) {
      cartao.appendChild(elemento("p", null, "Em inglês: " + correction.corrected));
    }
    var acoesEn = elemento("div", "acoes");
    var btnEn = elemento("button", "secundario", "▶ Ouvir correção em inglês");
    btnEn.type = "button";
    btnEn.addEventListener("click", async function () {
      try {
        var dados = await fetchTtsReply(correction.corrected, correction.explanation_pt || null);
        if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
        else mostrarErro("chat-erro", "Áudio em inglês indisponível no momento.");
      } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
    });
    acoesEn.appendChild(btnEn);
    cartao.appendChild(acoesEn);
    if (correction.explanation_pt) {
      cartao.appendChild(elemento("p", null, "Em português: " + correction.explanation_pt));
      var acoesPt = elemento("div", "acoes");
      var btnPt = elemento("button", "secundario", "▶ Ouvir explicação em português");
      btnPt.type = "button";
      btnPt.addEventListener("click", async function () {
        try {
          var dadosPt = await fetchTtsReply(correction.corrected, correction.explanation_pt || null);
          if (dadosPt && dadosPt.pt_audio_url) await tocarAudio(dadosPt.pt_audio_url);
          else mostrarErro("chat-erro", "Áudio em português indisponível no momento.");
        } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
      });
      acoesPt.appendChild(btnPt);
      cartao.appendChild(acoesPt);
    }
  }
  if (palavras.length > 0) {
    var titulo = elemento("p", null, "Palavras novas:");
    cartao.appendChild(titulo);
    var lista = document.createElement("ul");
    palavras.forEach(function (item) {
      var texto = item.en + (item.pt ? " = " + item.pt : "");
      lista.appendChild(elemento("li", null, texto));
    });
    cartao.appendChild(lista);
  }
  return cartao;
}

function balaoTutor(replyEn, correction) {
  var balao = elemento("div", "balao balao-tutor", replyEn);
  var acoes = elemento("div", "acoes");
  var btn = elemento("button", "secundario", "▶ Ouvir tutora");
  btn.type = "button";
  btn.addEventListener("click", async function () {
    try {
      await tocarTutor(replyEn, correction ? correction.explanation_pt : null);
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoes.appendChild(btn);
  balao.appendChild(acoes);
  return balao;
}

function renderizarTurno(textoAluno, payload) {
  var lista = $("chat-messages");
  if (!lista) return;
  lista.appendChild(elemento("div", "balao balao-aluno", textoAluno));
  var cartao = cartaoCorrecao(payload.correction, payload.new_vocab);
  if (cartao) lista.appendChild(cartao);
  lista.appendChild(balaoTutor(payload.reply_en, payload.correction));
  lista.scrollTop = lista.scrollHeight;
}

function renderizarHistorico(mensagens) {
  var lista = $("chat-messages");
  if (!lista) return;
  lista.textContent = "";
  (mensagens || []).forEach(function (msg) {
    if (msg.role === "user") {
      lista.appendChild(elemento("div", "balao balao-aluno", msg.text_en || ""));
    } else {
      var correction = null;
      if (msg.correction_json) {
        correction = typeof msg.correction_json === "string"
          ? safeParse(msg.correction_json) : msg.correction_json;
      }
      if (!correction && msg.text_pt_explicacao) {
        correction = { original: null, corrected: "", explanation_pt: msg.text_pt_explicacao };
      }
      var cartao = cartaoCorrecao(correction, []);
      if (cartao) lista.appendChild(cartao);
      lista.appendChild(balaoTutor(msg.text_en || "", correction));
    }
  });
}

function safeParse(texto) {
  try { return JSON.parse(texto); } catch (e) { return null; }
}

function registrarDecisaoAutoplay(origem) {
  var toggle = $("autoplay-toggle");
  var ligado = toggle ? toggle.checked === true : true;
  var el = $("autoplay-decision");
  if (el) {
    el.textContent = autoplayDecisionText(origem, ligado);
    el.setAttribute("data-origem", origem);
    el.setAttribute("data-ligado", ligado ? "sim" : "nao");
  }
  return shouldAutoplayTutor(origem, ligado);
}

async function enviarParaChat(texto, origem) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  mostrarErro("chat-erro", "");
  var corpo = { message_en: limpo };
  if (currentSessionId) corpo.session_id = currentSessionId;
  var dados = await apiJson("/api/chat", "POST", corpo);
  currentSessionId = dados.session_id;
  renderizarTurno(limpo, dados);
  await carregarSessoes();
  var autoplay = registrarDecisaoAutoplay(origem);
  if (autoplay) {
    try {
      await tocarTutor(dados.reply_en, dados.correction ? dados.correction.explanation_pt : null);
    } catch (e) {
      mostrarErro("chat-erro", "Não foi possível tocar a voz automática: " + e.message);
    }
  }
  return dados;
}

/* ----- painel de transcricao: NUNCA envia sozinho ----- */

function renderTranscriptState() {
  var caixa = $("transcript-box");
  if (!caixa) return;
  if (document.activeElement !== caixa) caixa.value = textoDoEstado(transcriptState);
  var precisa = sttNeedsConfirmation(transcriptState);
  caixa.classList.toggle("needs-confirmation", precisa);
  caixa.classList.toggle("needs_confirmation", precisa);

  var selo = $("confidence-badge");
  var pct = confidencePercent(transcriptState.confidence);
  if (selo) {
    if (pct === null) {
      selo.classList.add("oculto");
    } else {
      selo.classList.remove("oculto");
      selo.classList.toggle("baixa", precisa);
      selo.textContent = "Confiança: " + pct + "%";
    }
  }
  var aviso = $("transcript-aviso-confirmacao");
  if (aviso) aviso.classList.toggle("oculto", !(precisa && !transcriptState.confirmed));

  var btnConfirmar = $("transcript-confirm-btn");
  if (btnConfirmar) btnConfirmar.classList.toggle("oculto", !(precisa && !transcriptState.confirmed));

  var btnEnviar = $("transcript-send-btn");
  if (btnEnviar) btnEnviar.disabled = !canSendTranscript(transcriptState);
}

function limparTranscricao() {
  transcriptState = { transcript: "", confidence: null, needs_confirmation: false, confirmed: false };
  var caixa = $("transcript-box");
  if (caixa) caixa.value = "";
  var lang = $("transcript-lang");
  if (lang) lang.textContent = "";
  renderTranscriptState();
}

function pararTrilhas() {
  if (mediaStream) {
    mediaStream.getTracks().forEach(function (trilha) { trilha.stop(); });
    mediaStream = null;
  }
  isRecording = false;
  var btn = $("mic-btn");
  if (btn) { btn.textContent = "🎤 Gravar"; btn.classList.remove("gravando"); }
  var cancelar = $("mic-cancel-btn");
  if (cancelar) cancelar.classList.add("oculto");
}

async function transcreverGravacao(blob) {
  var extensao = recordingMime.indexOf("ogg") >= 0 ? "ogg" : "webm";
  var form = new FormData();
  form.append("file", blob, "audio." + extensao);
  var caminho = "/api/stt?lang=en";
  var seletor = $("stt-provider-select");
  var rotulo = $("stt-provider-label");
  var mostrarSeletor = rotulo && !rotulo.classList.contains("oculto");
  if (mostrarSeletor && seletor && seletor.value === "api") caminho += "&provider=api";
  var resp = await fetch(caminho, { method: "POST", credentials: "same-origin", body: form });
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    throw new Error(dados && dados.detail ? String(dados.detail) : "HTTP " + resp.status);
  }
  return dados;
}

async function aoPararGravacao() {
  var cancelado = recordingCancelled;
  recordingCancelled = false;
  var partes = recordedChunks;
  var mime = recordingMime;
  recordedChunks = [];
  pararTrilhas();
  if (cancelado || partes.length === 0) return;
  mostrarErro("stt-erro", "");
  try {
    var blob = new Blob(partes, { type: mime || "audio/webm" });
    var dados = await transcreverGravacao(blob);
    transcriptState = {
      transcript: dados.transcript || "",
      confidence: dados.confidence !== undefined ? dados.confidence : null,
      needs_confirmation: sttNeedsConfirmation(dados),
      confirmed: false,
    };
    var lang = $("transcript-lang");
    if (lang) lang.textContent = dados.lang_detected ? ("Idioma detectado: " + dados.lang_detected) : "";
    renderTranscriptState();
    /* Sem envio automatico: o aluno confere, confirma (se preciso) e envia. */
  } catch (e) {
    mostrarErro("stt-erro", "Não foi possível transcrever o áudio: " + e.message);
  }
}

async function iniciarGravacao() {
  mostrarErro("stt-erro", "");
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    mostrarErro("stt-erro", "Este navegador não permite gravar áudio aqui. Use o campo de texto.");
    return false;
  }
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    mostrarErro("stt-erro", "Não consegui acessar o microfone: " + e.message);
    return false;
  }
  var candidatos = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
  recordingMime = "";
  for (var i = 0; i < candidatos.length; i++) {
    if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(candidatos[i])) {
      recordingMime = candidatos[i];
      break;
    }
  }
  mediaRecorder = recordingMime ? new MediaRecorder(mediaStream, { mimeType: recordingMime })
    : new MediaRecorder(mediaStream);
  if (!recordingMime && mediaRecorder.mimeType) recordingMime = mediaRecorder.mimeType;
  recordedChunks = [];
  recordingCancelled = false;
  mediaRecorder.ondataavailable = function (ev) {
    if (ev.data && ev.data.size > 0) recordedChunks.push(ev.data);
  };
  mediaRecorder.onstop = function () { aoPararGravacao(); };
  mediaRecorder.start();
  isRecording = true;
  var btn = $("mic-btn");
  if (btn) { btn.textContent = "⏹ Parar e transcrever"; btn.classList.add("gravando"); }
  var cancelar = $("mic-cancel-btn");
  if (cancelar) cancelar.classList.remove("oculto");
  return true;
}

function pararGravacaoComTranscricao() {
  if (mediaRecorder && isRecording) mediaRecorder.stop();
}

function cancelarGravacao() {
  recordingCancelled = true;
  if (mediaRecorder && isRecording) {
    mediaRecorder.stop();
  } else {
    pararTrilhas();
  }
}

async function carregarSessoes() {
  var seletor = $("lista-sessoes");
  if (!seletor) return;
  try {
    var sessoes = await apiFetch("/api/sessions");
    seletor.textContent = "";
    var nova = document.createElement("option");
    nova.value = "";
    nova.textContent = "Nova conversa";
    seletor.appendChild(nova);
    (sessoes || []).forEach(function (s) {
      var op = document.createElement("option");
      op.value = String(s.id);
      op.textContent = s.titulo || ("Conversa " + s.id);
      seletor.appendChild(op);
    });
    if (currentSessionId) seletor.value = String(currentSessionId);
  } catch (e) { /* lista e ajuda extra: o chat segue sem ela */ }
}

async function carregarConfigStt() {
  try {
    var cfg = await apiFetch("/api/stt/config");
    /* O seletor "API (teste)" SO aparece com o provider API disponivel. */
    if (cfg && cfg.provider_api_available === true) {
      var rotulo = $("stt-provider-label");
      if (rotulo) rotulo.classList.remove("oculto");
    }
  } catch (e) { /* sem config: segue com o provider local padrao */ }
}

async function initChat() {
  await carregarSessoes();
  await carregarConfigStt();
  registrarDecisaoAutoplay("text");

  var seletor = $("lista-sessoes");
  if (seletor) {
    seletor.addEventListener("change", async function () {
      currentSessionId = seletor.value ? Number(seletor.value) : null;
      if (!currentSessionId) {
        var lista = $("chat-messages");
        if (lista) lista.textContent = "";
        return;
      }
      try {
        var msgs = await apiFetch("/api/sessions/" + currentSessionId + "/messages");
        renderizarHistorico(msgs);
      } catch (e) { mostrarErro("chat-erro", "Não foi possível carregar a conversa: " + e.message); }
    });
  }

  var btnNova = $("btn-nova-conversa");
  if (btnNova) {
    btnNova.addEventListener("click", function () {
      currentSessionId = null;
      if (seletor) seletor.value = "";
      var lista = $("chat-messages");
      if (lista) lista.textContent = "";
      limparTranscricao();
    });
  }

  var btnEnviar = $("send-btn");
  if (btnEnviar) {
    btnEnviar.addEventListener("click", async function () {
      btnEnviar.disabled = true;
      try {
        await enviarParaChat($("message-input").value, "text");
        $("message-input").value = "";
      } catch (e) {
        mostrarErro("chat-erro", "Não foi possível enviar: " + e.message);
      } finally { btnEnviar.disabled = false; }
    });
  }

  var micBtn = $("mic-btn");
  if (micBtn) {
    micBtn.addEventListener("click", function () {
      if (isRecording) pararGravacaoComTranscricao();
      else iniciarGravacao();
    });
  }
  var micCancelar = $("mic-cancel-btn");
  if (micCancelar) micCancelar.addEventListener("click", cancelarGravacao);

  var caixa = $("transcript-box");
  if (caixa) {
    caixa.addEventListener("input", function () {
      transcriptState.transcript = caixa.value;
      /* Editar nao confirma sozinho: baixa confianca ainda exige o clique. */
      renderTranscriptState();
    });
  }
  var btnConfirmar = $("transcript-confirm-btn");
  if (btnConfirmar) {
    btnConfirmar.addEventListener("click", function () {
      transcriptState.confirmed = true;
      renderTranscriptState();
    });
  }
  var btnEnviarTranscricao = $("transcript-send-btn");
  if (btnEnviarTranscricao) {
    btnEnviarTranscricao.addEventListener("click", async function () {
      if (!canSendTranscript(transcriptState)) return;
      var texto = textoDoEstado(transcriptState).trim();
      btnEnviarTranscricao.disabled = true;
      try {
        await enviarParaChat(texto, "voice");
        limparTranscricao();
      } catch (e) {
        mostrarErro("chat-erro", "Não foi possível enviar: " + e.message);
      } finally { renderTranscriptState(); }
    });
  }
  var btnCancelarTranscricao = $("transcript-cancel-btn");
  if (btnCancelarTranscricao) {
    btnCancelarTranscricao.addEventListener("click", function () {
      var estavaGravando = isRecording;
      cancelarGravacao();
      limparTranscricao();
      if (!estavaGravando) iniciarGravacao();
    });
  }
}

/* ---------------- progresso (compartilhado) ---------------- */

function renderProgresso(dados) {
  var p = pickProgress(dados);
  var lista = $("progresso-lista");
  if (!lista) return;
  var valores = { nivel: p.nivel, streak: p.streak, correcoes: p.correcoes, dominio: p.dominio, unidades: p.unidades };
  lista.querySelectorAll("[data-campo]").forEach(function (dd) {
    var campo = dd.getAttribute("data-campo");
    if (Object.prototype.hasOwnProperty.call(valores, campo)) dd.textContent = String(valores[campo]);
  });
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = String(p.nivel);
  var sel = $("select-nivel");
  if (sel && Array.prototype.indexOf.call(sel.options, p.nivel) >= 0) sel.value = p.nivel;
  else if (sel && ["A1", "A2", "B1", "B2", "C1"].indexOf(p.nivel) >= 0) sel.value = p.nivel;
}

async function carregarProgresso() {
  try {
    var dados = await apiFetch("/api/progress");
    renderProgresso(dados);
    return dados;
  } catch (e) {
    mostrarErro("progresso-erro", "Não foi possível carregar o progresso: " + e.message);
    mostrarErro("plano-erro", "Não foi possível carregar o progresso: " + e.message);
    return null;
  }
}

/* ---------------- plano, trilha, placement e SRS ---------------- */

var srsFila = [];
var srsIndice = 0;

function renderTrilha(dados) {
  var ul = $("trilha-unidades");
  if (!ul) return;
  ul.textContent = "";
  var rotulos = { concluida: "Concluída", em_andamento: "Em andamento", bloqueada: "Bloqueada" };
  ((dados && dados.units) || []).forEach(function (u) {
    var li = document.createElement("li");
    var titulo = elemento("span", null, (u.titulo || u.id) + " — " + (u.can_do || ""));
    var status = elemento("span", "status status-" + (u.status || ""),
      rotulos[u.status] || u.status || "");
    li.appendChild(titulo);
    li.appendChild(status);
    ul.appendChild(li);
  });
  if (dados && dados.nivel) {
    var nivelEl = $("nivel-atual");
    if (nivelEl) nivelEl.textContent = dados.nivel;
  }
}

async function carregarPlano() {
  try {
    var dados = await apiFetch("/api/learning/path");
    renderTrilha(dados);
    return dados;
  } catch (e) {
    mostrarErro("plano-erro", "Não foi possível carregar o plano: " + e.message);
    return null;
  }
}

function montarPlacement() {
  var form = $("form-placement");
  if (!form || form.childNodes.length > 0) return;
  PLACEMENT_TASKS.forEach(function (task) {
    var rotulo = document.createElement("label");
    rotulo.textContent = task.prompt_en;
    rotulo.setAttribute("for", "placement-" + task.id);
    form.appendChild(rotulo);
    var campo;
    if (task.kind === "choice") {
      campo = document.createElement("select");
      task.options.forEach(function (op) {
        var opt = document.createElement("option");
        opt.value = op;
        opt.textContent = op;
        campo.appendChild(opt);
      });
    } else {
      campo = document.createElement("input");
      campo.type = "text";
    }
    campo.id = "placement-" + task.id;
    campo.setAttribute("data-task-id", task.id);
    form.appendChild(campo);
  });
}

async function enviarPlacement() {
  var respostas = [];
  PLACEMENT_TASKS.forEach(function (task) {
    var campo = $("placement-" + task.id);
    if (campo) respostas.push({ id: task.id, value: campo.value });
  });
  try {
    var dados = await apiJson("/api/learning/placement", "POST", { answers: respostas });
    var el = $("placement-resultado");
    if (el) el.textContent = "Novo nível: " + dados.nivel + " (pontuação " + dados.score + ").";
    await carregarPlano();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("plano-erro", "Não foi possível salvar o teste de nível: " + e.message);
  }
}

function renderSrsAtual() {
  var item = srsFila[srsIndice];
  var painel = $("srs-painel");
  var vazio = $("srs-vazio");
  if (!item) {
    if (painel) painel.classList.add("oculto");
    if (vazio) {
      vazio.textContent = "Revisão concluída por hoje. Volte depois de conversar — palavras novas entram aqui.";
      vazio.classList.remove("oculto");
    }
    return;
  }
  if (painel) painel.classList.remove("oculto");
  if (vazio) vazio.classList.add("oculto");
  var en = $("srs-en");
  if (en) en.textContent = item.en || "";
  var pt = $("srs-pt");
  if (pt) { pt.textContent = item.pt || "—"; pt.classList.add("oculto"); }
  var exemplo = $("srs-exemplo");
  if (exemplo) { exemplo.textContent = item.example_en || ""; exemplo.classList.add("oculto"); }
  var virar = $("btn-virar-carta");
  if (virar) virar.classList.remove("oculto");
  var contador = $("srs-contador");
  if (contador) contador.textContent = "Palavra " + (srsIndice + 1) + " de " + srsFila.length;
}

async function carregarSrs() {
  mostrarErro("srs-erro", "");
  try {
    var fila = await apiFetch("/api/vocab/due");
    srsFila = Array.isArray(fila) ? fila : [];
    srsIndice = 0;
    if (srsFila.length === 0) {
      var painel = $("srs-painel");
      if (painel) painel.classList.add("oculto");
      var vazio = $("srs-vazio");
      if (vazio) {
        vazio.textContent = "Nada vencido por hoje. Volte depois de conversar — palavras novas entram aqui.";
        vazio.classList.remove("oculto");
      }
      return;
    }
    renderSrsAtual();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível carregar o vocabulário de hoje: " + e.message);
  }
}

async function avaliarSrs(botao) {
  var item = srsFila[srsIndice];
  if (!item) return;
  var grade = Number(botao.getAttribute("data-grade"));
  try {
    await apiJson("/api/vocab/" + item.id + "/review", "POST", { grade: grade });
    srsIndice += 1;
    renderSrsAtual();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível salvar a nota: " + e.message);
  }
}

async function initPlano() {
  await carregarPlano();
  await carregarProgresso();

  var btnPlacement = $("btn-refazer-placement");
  if (btnPlacement) {
    btnPlacement.addEventListener("click", function () {
      montarPlacement();
      var secao = $("secao-placement");
      if (secao) secao.classList.remove("oculto");
    });
  }
  var btnEnviarPlacement = $("btn-enviar-placement");
  if (btnEnviarPlacement) btnEnviarPlacement.addEventListener("click", enviarPlacement);

  var btnSalvarNivel = $("btn-salvar-nivel");
  if (btnSalvarNivel) {
    btnSalvarNivel.addEventListener("click", async function () {
      var sel = $("select-nivel");
      if (!sel) return;
      try {
        await apiJson("/api/learning/level", "PATCH", { nivel: sel.value });
        await carregarPlano();
        await carregarProgresso();
      } catch (e) {
        mostrarErro("plano-erro", "Não foi possível mudar o nível: " + e.message);
      }
    });
  }

  var btnEstudar = $("btn-estudar-vocab");
  if (btnEstudar) btnEstudar.addEventListener("click", carregarSrs);

  var btnVirar = $("btn-virar-carta");
  if (btnVirar) {
    btnVirar.addEventListener("click", function () {
      var pt = $("srs-pt");
      if (pt) pt.classList.remove("oculto");
      var exemplo = $("srs-exemplo");
      if (exemplo) exemplo.classList.remove("oculto");
      btnVirar.classList.add("oculto");
    });
  }
  document.querySelectorAll("#srs-notas button[data-grade]").forEach(function (botao) {
    botao.addEventListener("click", function () { avaliarSrs(botao); });
  });
}

/* ---------------- inicializacao por pagina ---------------- */

async function init() {
  var btnSair = $("btn-sair");
  if (btnSair) btnSair.addEventListener("click", sair);

  if ($("form-login") || $("form-registro")) {
    await initLogin();
    return;
  }
  if (!(await requireLogin())) return;

  if ($("chat-messages")) await initChat();
  if ($("trilha-unidades")) await initPlano();
  else if ($("progresso-lista")) await carregarProgresso();
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    CONFIANCA_MINIMA: CONFIANCA_MINIMA,
    sttNeedsConfirmation: sttNeedsConfirmation,
    canSendTranscript: canSendTranscript,
    shouldAutoplayTutor: shouldAutoplayTutor,
    autoplayDecisionText: autoplayDecisionText,
    confidencePercent: confidencePercent,
    pickProgress: pickProgress,
    PLACEMENT_TASKS: PLACEMENT_TASKS,
  };
}
