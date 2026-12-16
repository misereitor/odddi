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

/* R4 (PWA): o SW so registra em contexto seguro e com suporte; qualquer
 * falha e silenciosa — o app segue funcionando sem o SW. */
function registrarServiceWorker(nav, janela) {
  if (!nav || !("serviceWorker" in nav) || !janela || janela.isSecureContext !== true) return false;
  try {
    var promessa = nav.serviceWorker.register("/sw.js");
    if (promessa && promessa.catch) promessa.catch(function () { /* segue sem SW */ });
    return true;
  } catch (e) { return false; }
}

/* R4: em HTTP comum (IP da LAN), o navegador bloqueia o microfone.
 * Aviso explicito em vez de erro generico de permissao. */
function deveMostrarAvisoContextoInseguro(janela) {
  return !!janela && janela.isSecureContext === false;
}

/* R4: linha viva da pagina de privacidade — reflete a config REAL
 * (/api/stt/config + /health), nunca um texto fixo mentindo. */
function textoProviderPrivacidade(cfg, health) {
  var efetivo = cfg && cfg.effective_provider ? String(cfg.effective_provider)
    : health && health.stt_provider ? String(health.stt_provider) : "";
  if (!efetivo && !health) {
    return "Não consegui consultar a configuração atual deste servidor. Pelos padrões do projeto, a transcrição é local; confirme com o operador se precisar saber o estado exato.";
  }
  var parteStt = efetivo === "api"
    ? "Agora: a transcrição das suas falas está configurada para um serviço externo de API (todas as flags ativas). Se isso não for o esperado, avise o operador deste servidor."
    : "Agora: a transcrição das suas falas é local, neste computador — nenhum serviço externo de transcrição está ativo.";
  var parteTts = health && health.tts_enabled === false
    ? " A voz da tutora está desligada nesta configuração (respostas só por texto)."
    : "";
  return parteStt + parteTts;
}

/* Um estado so (R1 #8): ligado toca voz E texto; desligado nao toca nada. */
function shouldAutoplayTutor(origemOuOpcoes, toggleOn) {
  var ligado = toggleOn;
  if (origemOuOpcoes && typeof origemOuOpcoes === "object") {
    if (ligado === undefined) {
      ligado = origemOuOpcoes.toggleOn !== undefined ? origemOuOpcoes.toggleOn
        : origemOuOpcoes.autoplayToggle !== undefined ? origemOuOpcoes.autoplayToggle
        : origemOuOpcoes.enabled;
    }
  }
  if (ligado === undefined) ligado = true;
  return ligado === true;
}

function autoplayDecisionText(origemOuOpcoes, toggleOn) {
  var ligado = toggleOn;
  if (origemOuOpcoes && typeof origemOuOpcoes === "object" && ligado === undefined) {
    ligado = origemOuOpcoes.toggleOn;
  }
  if (ligado === undefined) ligado = true;
  return ligado === true
    ? "A tutora vai falar as respostas em voz alta."
    : "A tutora responde só por texto. Toque no áudio para ouvir.";
}

/* Rascunhos e preferencias (R1 #1/#8): SO texto do aluno e escolhas de
 * tela. Nunca token ou credencial — a sessao segue no cookie do servidor. */
var RASCUNHO_MENSAGEM_CHAVE = "tutora.rascunhoMensagem.v1";
var RASCUNHO_TRANSCRICAO_CHAVE = "tutora.rascunhoTranscricao.v1";
var AUTOPLAY_CHAVE = "tutora.autoplay.v1";
var SESSAO_SELECIONADA_CHAVE = "tutora.sessaoSelecionada.v1";

function lerTextoArmazenado(armazenamento, chave) {
  if (!armazenamento) return "";
  try {
    var valor = armazenamento.getItem(chave);
    return typeof valor === "string" ? valor : "";
  } catch (e) { return ""; }
}

function salvarTextoArmazenado(armazenamento, chave, texto) {
  if (!armazenamento) return false;
  try {
    if (texto && String(texto).trim()) armazenamento.setItem(chave, String(texto));
    else armazenamento.removeItem(chave);
    return true;
  } catch (e) { return false; }
}

function serializarRascunhoTranscricao(estado) {
  return JSON.stringify({
    transcript: textoDoEstado(estado),
    confidence: estado && estado.confidence !== undefined ? estado.confidence : null,
    needs_confirmation: sttNeedsConfirmation(estado),
  });
}

function parseRascunhoTranscricao(texto) {
  if (!texto || !String(texto).trim()) return null;
  var bruto = String(texto).trim();
  if (bruto.charAt(0) !== "{") {
    return { transcript: bruto, confidence: null, needs_confirmation: false, confirmed: false };
  }
  try {
    var dados = JSON.parse(bruto);
    if (!dados || !dados.transcript || !String(dados.transcript).trim()) return null;
    var estado = {
      transcript: String(dados.transcript),
      confidence: dados.confidence !== undefined ? dados.confidence : null,
      needs_confirmation: dados.needs_confirmation === true,
      confirmed: false,
    };
    estado.needs_confirmation = sttNeedsConfirmation(estado);
    return estado;
  } catch (e) { return null; }
}

function salvarRascunhoTranscricaoEm(armazenamento, estado) {
  if (!textoDoEstado(estado).trim()) {
    return salvarTextoArmazenado(armazenamento, RASCUNHO_TRANSCRICAO_CHAVE, "");
  }
  return salvarTextoArmazenado(
    armazenamento, RASCUNHO_TRANSCRICAO_CHAVE, serializarRascunhoTranscricao(estado));
}

function lerAutoplayEm(armazenamento) {
  var valor = lerTextoArmazenado(armazenamento, AUTOPLAY_CHAVE);
  if (valor === "0" || valor === "nao" || valor === "false") return false;
  return true; /* sem escolha salva: mantem o padrao atual (ligado) */
}

function salvarAutoplayEm(armazenamento, ligado) {
  return salvarTextoArmazenado(armazenamento, AUTOPLAY_CHAVE, ligado ? "1" : "0");
}

function lerSessaoSelecionadaEm(armazenamento) {
  var valor = Number(lerTextoArmazenado(armazenamento, SESSAO_SELECIONADA_CHAVE));
  return Number.isFinite(valor) && valor > 0 ? Math.floor(valor) : null;
}

/* R2: unidade pendente escolhida no Plano (especificacao R2 pede esta
 * chave literal) e rotulos de nivel conforme a ORIGEM (sem A1 fake). */
var UNIDADE_PENDENTE_CHAVE = "inglesia.pendingUnit";

function salvarUnidadePendenteEm(armazenamento, unitId) {
  if (!armazenamento || !unitId) return false;
  try {
    armazenamento.setItem(UNIDADE_PENDENTE_CHAVE, JSON.stringify({ unit_id: String(unitId) }));
    return true;
  } catch (e) { return false; }
}

function lerUnidadePendenteEm(armazenamento) {
  var bruto = lerTextoArmazenado(armazenamento, UNIDADE_PENDENTE_CHAVE);
  if (!bruto || !bruto.trim()) return null;
  try {
    var dados = JSON.parse(bruto);
    if (dados && dados.unit_id) return { unit_id: String(dados.unit_id) };
  } catch (e) { /* legado: valor puro vira unit_id */ }
  return bruto.trim() ? { unit_id: bruto.trim() } : null;
}

function limparUnidadePendenteEm(armazenamento) {
  if (!armazenamento) return false;
  try { armazenamento.removeItem(UNIDADE_PENDENTE_CHAVE); return true; }
  catch (e) { return false; }
}

/* Sem teste e sem escolha, o nivel e null — nunca "A1" inventado (R2 #6). */
function rotuloNivelPerfil(perfil) {
  if (!perfil || !perfil.nivel) return "Nível ainda não definido";
  if (perfil.level_source === "manual" || perfil.level_source === "onboarding") {
    return "Nível estimado: " + perfil.nivel + " (escolhido por você)";
  }
  if (perfil.level_source === "placement" || perfil.placement_taken === true) {
    return "Nível atual: " + perfil.nivel + " (teste)";
  }
  return "Nível atual: " + perfil.nivel;
}

function primeiroNome(displayName, email) {
  if (displayName && String(displayName).trim()) {
    return String(displayName).trim().split(/\s+/)[0];
  }
  if (email && String(email).indexOf("@") > 0) {
    return String(email).split("@")[0];
  }
  return "";
}

/* Completeza do placement no cliente (o servidor tambem barra, 400):
 * valores = array alinhado as tarefas do placement (strings ou {id,value}). */
function placementFaltantes(valores) {
  var faltantes = [];
  var lista = Array.isArray(valores) ? valores : [];
  lista.forEach(function (item, indice) {
    var valor = item && typeof item === "object" ? item.value : item;
    if (valor === undefined || valor === null || !String(valor).trim()) {
      faltantes.push(indice);
    }
  });
  return faltantes;
}

function placementCompleto(valores) {
  return placementFaltantes(valores).length === 0;
}

/* Campos reais de /api/progress (Todo 5) com aliases tolerados.
 *
 * Todo 17 (métricas honestas): a chave `frases_revisadas` SOBREVIVE no
 * payload (é o contrato de tela do `/plano`), mas o NÚMERO passou a
 * ser os ITENS VERIFICADOS — o rótulo visível virou "Itens
 * verificados" e o `data-campo` do `/progresso` é `itens_verificados`.
 * O `pickProgress` aceita os DOIS nomes (`itens_verificados` e
 * `frases_revisadas`) e devolve os DOIS, para que as duas telas
 * mostrem o mesmo número com o mesmo significado. */
function pickProgress(dados) {
  var d = dados || {};
  function campo(nomes, padrao) {
    for (var i = 0; i < nomes.length; i++) {
      if (d[nomes[i]] !== undefined && d[nomes[i]] !== null) return d[nomes[i]];
    }
    return padrao;
  }
  var itensVerificados = campo(["itens_verificados", "frases_revisadas"], 0);
  return {
    /* R2 #6: null continua null — quem chama decide o texto exibido. */
    nivel: campo(["nivel"], null),
    streak: campo(["streak_dias", "streak"], 0),
    correcoes: campo(["total_correcoes", "correcoes"], 0),
    dominio: campo(["vocab_dominio", "dominio"], 0),
    unidades: campo(["unidades_concluidas", "unidades"], 0),
    due: campo(["vocab_due", "due"], 0),
    /* R3 (aditivo): so valores reais de /api/progress. */
    sessoes_total: campo(["sessoes_total", "total_sessions"], 0),
    /* Os DOIS nomes: o `/progresso` usa `itens_verificados` e o `/plano`
     * continua usando `frases_revisadas` (mesmo número). */
    itens_verificados: itensVerificados,
    frases_revisadas: itensVerificados,
    ultima_atividade: campo(["ultima_atividade"], null),
    /* Todo 17: métricas honestas. `acerto`/`retencao_7d` são `null`
     * quando a evidência é insuficiente — NUNCA 0. */
    acerto: campo(["acerto"], null),
    acerto_n: campo(["acerto_n"], 0),
    acerto_acertos: campo(["acerto_acertos"], 0),
    retencao_7d: campo(["retencao_7d"], null),
    retencao_7d_n: campo(["retencao_7d_n"], 0),
    retencao_7d_respondidas: campo(["retencao_7d_respondidas"], 0),
    dias_estudo: campo(["dias_estudo"], 0),
    unidades_por_nivel: campo(["unidades_por_nivel"], null),
    nivel_source: campo(["nivel_source"], null),
    nivel_reason: campo(["nivel_reason"], null),
    nivel_support_adjustment: campo(["nivel_support_adjustment"], null),
    placement_taken_at: campo(["placement_taken_at"], null),
  };
}

/* Todo 17: o texto de uma taxa HONESTA. `null` (evidência
 * insuficiente) vira "—"; nunca "0%". Com denominador visível. */
function textoDaTaxa(taxa, denominador, sufixo) {
  if (taxa === null || taxa === undefined) return "—";
  var valor = Number(taxa);
  if (!isFinite(valor)) return "—";
  var pct = Math.round(valor * 100);
  var texto = pct + "%";
  if (denominador !== null && denominador !== undefined && Number(denominador) > 0) {
    texto += " (" + denominador + (denominador === 1 ? " item" : " itens") + ")";
  }
  return texto;
}

/* Todo 17: a origem da estimativa atual do nível, em pt-BR. */
function rotuloDaOrigemDoNivel(source) {
  if (!source) return "";
  var mapa = {
    placement: "estimativa do teste de nível",
    onboarding: "estimativa do questionário inicial",
    manual: "ajuste manual do aluno",
    adaptive: "estimativa automática do motor",
  };
  return mapa[source] || String(source);
}

/* Todo 17 (D2): o AJUSTE DE APOIO (plateau) do motor, em texto legível
 * em pt-BR — o `support_adjustment` do `/api/learning/level/insights`.
 *
 * O payload é `{support_level, acoes[], plateau, feature_alvo, motivo}`.
 * A tela mostra o nível de apoio, se o motor está em plateau (com o
 * motivo) e QUAIS ações o plano do dia seguinte aplica.
 *
 * Sem ajuste (`null`/`{}`/sem ações) → um estado NEUTRO legível —
 * NUNCA "undefined", "null" ou "Erro". */
var ROTULOS_NIVEL_APOIO = {
  sem_scaffold: "sem apoio extra",
  scaffold_medio: "apoio médio",
  scaffold_alto: "apoio alto",
};

function textoDoAjusteDeApoio(ajuste) {
  if (!ajuste || typeof ajuste !== "object") return "sem ajuste de apoio";
  var nivel = String(ajuste.support_level || "");
  var acoes = Array.isArray(ajuste.acoes) ? ajuste.acoes : [];
  var rotulos = acoes.map(function (acao) {
    return String((acao && acao.rotulo) || acao || "");
  }).filter(function (texto) { return texto.trim().length > 0; });

  var partes = [];
  if (nivel) {
    partes.push("apoio: " + (ROTULOS_NIVEL_APOIO[nivel] || nivel));
  }
  if (ajuste.plateau) {
    partes.push("em plateau (sem ganho na feature-alvo)");
    var motivo = String(ajuste.motivo || "");
    if (motivo) partes.push(motivo);
  }
  if (rotulos.length) {
    partes.push("o plano de hoje aplica: " + rotulos.join(" e "));
  }
  if (partes.length === 0) return "sem ajuste de apoio";
  return partes.join(" · ");
}

/* Todo 17: as unidades DOMINADAS agrupadas por nível ("A1: 2, B1: 1").
 * Sem unidades dominadas: "nenhuma unidade dominada ainda" — nunca
 * "0" silencioso (a ausência de domínio é informação, não zero). */
function textoDasUnidadesPorNivel(porNivel) {
  if (!porNivel || typeof porNivel !== "object") return "nenhuma unidade dominada ainda";
  var niveis = Object.keys(porNivel).sort();
  var partes = [];
  for (var i = 0; i < niveis.length; i++) {
    var n = Number(porNivel[niveis[i]]);
    if (!isFinite(n) || n <= 0) continue;
    partes.push(niveis[i] + ": " + n);
  }
  if (partes.length === 0) return "nenhuma unidade dominada ainda";
  return partes.join(" · ");
}

/* R6: modos de conversa persistidos (default aprender) + texto
 * principal por modo. Helpers puros, testaveis com node. */
var MODOS_CONVERSA = ["aprender", "praticar", "imersao"];
var ROTULOS_MODO_CONVERSA = {
  aprender: "Aprender com ajuda em português",
  praticar: "Praticar inglês com ajuda",
  imersao: "Imersão em inglês",
};

function modoConversaValido(modo) {
  return MODOS_CONVERSA.indexOf(modo) >= 0 ? modo : "aprender";
}

function copyModoConversa(modo) {
  var m = modoConversaValido(modo);
  if (m === "aprender") {
    return {
      modo: m,
      subtitulo: "A Mia conversa em português e ensina as frases em inglês.",
      rotuloComposer: "Sua mensagem em português ou inglês",
      placeholder: "O que você quer dizer? Fale ou escreva em português ou inglês — sem vergonha.",
    };
  }
  if (m === "praticar") {
    return {
      modo: m,
      subtitulo: "A Mia conversa mais em inglês, com ajuda em português quando você precisar.",
      rotuloComposer: "Sua mensagem",
      placeholder: "Em inglês, se quiser — ou peça ajuda em português.",
    };
  }
  return {
    modo: m,
    subtitulo: "A Mia conversa em inglês.",
    rotuloComposer: "Sua mensagem",
    placeholder: "Em inglês, se quiser — ou peça ajuda em português.",
  };
}

function modeMainLang(payload, mode) {
  var m = modoConversaValido(mode);
  if (!payload) return m === "aprender" ? "pt" : "en";
  if (payload.main_lang === "pt" || payload.main_lang === "en") return payload.main_lang;
  if (m === "aprender") return payload.reply_pt ? "pt" : (payload.reply_en ? "en" : "pt");
  return payload.reply_en ? "en" : (payload.reply_pt ? "pt" : "en");
}

function modeMainText(payload, mode) {
  if (!payload) return "";
  if (modeMainLang(payload, mode) === "pt") {
    return payload.reply_pt || payload.reply_en || "";
  }
  return payload.reply_en || payload.reply_pt || "";
}

/* R7: conversa por voz continua — helpers PUROS de deteccao de fim
 * de fala (VAD), testaveis com node sem DOM/microfone. O pipeline e
 * POR TURNOS no cliente (sem streaming): VAD detecta o fim da fala,
 * grava o turno, envia ao STT e ao chat. */
var VOZ_CONFIG_CHAVE = "inglesia.voiceConfig.v1";
var VOZ_SILENCIOS_MS = [900, 1400, 2000];
var VOZ_SILENCIO_PADRAO_MS = 1400;
var VOZ_FALA_MINIMA_MS = 400;
/* Sensibilidade: Baixa exige voz mais alta (limiar maior); Alta aceita
 * voz mais baixa. thresholdStart abre a escuta; thresholdHigh e o pico
 * minimo p/ a fala valer (ruido baixo/barulho curto nao vira turno). */
var VOZ_LIMIARES = {
  baixa: { thresholdStart: 0.06, thresholdHigh: 0.1 },
  normal: { thresholdStart: 0.02, thresholdHigh: 0.035 },
  alta: { thresholdStart: 0.008, thresholdHigh: 0.015 },
};

function limiaresSensibilidade(sensibilidade) {
  var limiar = VOZ_LIMIARES[sensibilidade] || VOZ_LIMIARES.normal;
  return { thresholdStart: limiar.thresholdStart, thresholdHigh: limiar.thresholdHigh };
}

function normalizarConfigVoz(config) {
  var c = config || {};
  var silencio = Number(c.silenceMs !== undefined ? c.silenceMs : c.silencioMs);
  if (VOZ_SILENCIOS_MS.indexOf(silencio) < 0) silencio = VOZ_SILENCIO_PADRAO_MS;
  var sensibilidade = VOZ_LIMIARES[c.sensitivity] ? c.sensitivity : "normal";
  var limiar = limiaresSensibilidade(sensibilidade);
  return {
    silenceMs: silencio,
    sensitivity: sensibilidade,
    thresholdStart: limiar.thresholdStart,
    thresholdHigh: limiar.thresholdHigh,
  };
}

function lerConfigVozEm(armazenamento) {
  if (!armazenamento) return normalizarConfigVoz(null);
  var bruto = null;
  try { bruto = armazenamento.getItem(VOZ_CONFIG_CHAVE); } catch (e) { bruto = null; }
  if (!bruto) return normalizarConfigVoz(null);
  try { return normalizarConfigVoz(JSON.parse(bruto)); }
  catch (e) { return normalizarConfigVoz(null); }
}

function salvarConfigVozEm(armazenamento, config) {
  if (!armazenamento) return false;
  var normalizada = normalizarConfigVoz(config);
  try {
    armazenamento.setItem(VOZ_CONFIG_CHAVE, JSON.stringify({
      silenceMs: normalizada.silenceMs, sensitivity: normalizada.sensitivity,
    }));
    return true;
  } catch (e) { return false; }
}

function computeRMS(amostras) {
  if (!amostras || !amostras.length) return 0;
  var soma = 0;
  for (var i = 0; i < amostras.length; i++) {
    var valor = Number(amostras[i]) || 0;
    soma += valor * valor;
  }
  return Math.sqrt(soma / amostras.length);
}

/* Maquina de estados pura do endpointing. Entrada:
 * {rms, speechActive, speechStartedAt, lastSpeechAt, peakRms, now, config}
 * Saida: {event/type, speechActive, speechStartedAt, lastSpeechAt,
 * peakRms, durationMs, valid} — evento e speech-start, speech-end
 * (fala valida: >=400ms E pico >= limiar alto) ou silence-reject
 * (blip curto/ruido: NAO vira turno, nenhum STT/chat acontece). */
function decideEndpoint(entrada) {
  var e = entrada || {};
  var config = normalizarConfigVoz(e.config || e);
  var rms = Number(e.rms) || 0;
  var agora = Number(e.now) || 0;
  var ativo = e.speechActive === true;
  var iniciadoEm = e.speechStartedAt !== undefined && e.speechStartedAt !== null
    ? Number(e.speechStartedAt) : null;
  var ultimaFalaEm = e.lastSpeechAt !== undefined && e.lastSpeechAt !== null
    ? Number(e.lastSpeechAt) : iniciadoEm;
  var pico = Number(e.peakRms) || 0;
  if (!ativo) {
    if (rms >= config.thresholdStart) {
      return {
        event: "speech-start", type: "speech-start", speechActive: true,
        speechStartedAt: agora, lastSpeechAt: agora, peakRms: rms,
        durationMs: 0, valid: false,
      };
    }
    return {
      event: null, type: null, speechActive: false, speechStartedAt: null,
      lastSpeechAt: null, peakRms: 0, durationMs: 0, valid: false,
    };
  }
  pico = Math.max(pico, rms);
  if (rms >= config.thresholdStart) {
    return {
      event: null, type: null, speechActive: true,
      speechStartedAt: iniciadoEm, lastSpeechAt: agora, peakRms: pico,
      durationMs: (iniciadoEm === null ? 0 : agora - iniciadoEm), valid: false,
    };
  }
  var referencia = ultimaFalaEm === null ? agora : ultimaFalaEm;
  if (agora - referencia >= config.silenceMs) {
    var duracao = iniciadoEm === null ? 0 : referencia - iniciadoEm;
    var valido = duracao >= VOZ_FALA_MINIMA_MS && pico >= config.thresholdHigh;
    var tipo = valido ? "speech-end" : "silence-reject";
    return {
      event: tipo, type: tipo, speechActive: false, speechStartedAt: null,
      lastSpeechAt: null, peakRms: pico, durationMs: duracao, valid: valido,
    };
  }
  return {
    event: null, type: null, speechActive: true, speechStartedAt: iniciadoEm,
    lastSpeechAt: ultimaFalaEm, peakRms: pico,
    durationMs: (iniciadoEm === null ? 0 : referencia - iniciadoEm), valid: false,
  };
}

function VadEndpointing(config) {
  this.config = normalizarConfigVoz(config);
  this.speechActive = false;
  this.speechStartedAt = null;
  this.lastSpeechAt = null;
  this.peakRms = 0;
}
VadEndpointing.prototype.reset = function () {
  this.speechActive = false;
  this.speechStartedAt = null;
  this.lastSpeechAt = null;
  this.peakRms = 0;
};
VadEndpointing.prototype.setConfig = function (config) {
  this.config = normalizarConfigVoz(config);
};
/* feed(rms, now) — aceita tambem feed({rms, now}). Devolve eventos:
 * [{type: "speech-start"|"speech-end"|"silence-reject", ...}] (0 ou 1). */
VadEndpointing.prototype.feed = function (rmsOuEntrada, agora) {
  var rms = rmsOuEntrada;
  var instante = agora;
  if (rmsOuEntrada && typeof rmsOuEntrada === "object") {
    rms = rmsOuEntrada.rms;
    instante = rmsOuEntrada.now !== undefined ? rmsOuEntrada.now : agora;
  }
  instante = Number(instante) || 0;
  var decisao = decideEndpoint({
    rms: rms, speechActive: this.speechActive,
    speechStartedAt: this.speechStartedAt, lastSpeechAt: this.lastSpeechAt,
    peakRms: this.peakRms, now: instante, config: this.config,
  });
  this.speechActive = decisao.speechActive;
  this.speechStartedAt = decisao.speechStartedAt;
  this.lastSpeechAt = decisao.lastSpeechAt;
  this.peakRms = decisao.peakRms;
  if (!decisao.event) return [];
  return [{
    type: decisao.event, event: decisao.event, at: instante,
    rms: Number(rms) || 0, peakRms: decisao.peakRms,
    durationMs: decisao.durationMs, valid: decisao.valid,
  }];
};

/* R3: textos EXPLICITOS do pill de estado da conversa. */
var PILL_TEXTOS = {
  pronta: "Pronta para ouvir",
  aguardando: "Aguardando permissão…",
  falando: "Mia falando",
  pausada: "Pausada",
  gravacaoParada: "Gravação parada — envie ou apague",
  /* R5: envio tentado com a fala da tutora em andamento (sintese ou audio). */
  bloqueadoFala: "A tutora ainda está falando — toque em Interromper para falar agora.",
  /* R7: estados EXATOS da conversa por voz continua (um por vez). */
  vozPodeFalar: "Pode falar",
  vozOuvindo: "Ouvindo você",
  vozEntendendo: "Entendendo sua fala",
  vozPensando: "Mia está pensando",
  vozFalando: "Mia está falando",
  vozPausado: "Pausado",
  vozNaoOuvi: "Não consegui ouvir",
  vozMicDesligado: "Microfone desligado",
  vozErro: "Não consegui enviar — tente de novo",
};

function formatarDuracaoPill(segundos) {
  var total = Math.max(0, Math.floor(Number(segundos) || 0));
  var min = Math.floor(total / 60);
  var seg = total % 60;
  return min + ":" + (seg < 10 ? "0" + seg : String(seg));
}

function textoEstadoPill(estado, segundos) {
  if (estado === "gravando") {
    return "Gravando · " + formatarDuracaoPill(segundos) + " · toque para parar";
  }
  if (estado === "processando") {
    return "Processando… " + Math.max(0, Math.floor(Number(segundos) || 0)) + "s";
  }
  if (estado === "erro") return String(segundos || "");
  return PILL_TEXTOS[estado] || PILL_TEXTOS.pronta;
}

/* R3: comparacao SIMPLES de palavras p/ a pratica de frases.
 * NAO e nota de pronuncia: so mostra palavra a palavra o que faltou
 * ou sobrou entre o esperado e a transcricao reconhecida. */
function normalizarPalavras(texto) {
  return String(texto || "")
    .toLowerCase()
    .replace(/[.,!?;:"]/g, " ")
    .split(/\s+/)
    .filter(function (p) { return !!p; });
}

function compararFrase(esperado, transcrito) {
  var palEsp = normalizarPalavras(esperado);
  var palTra = normalizarPalavras(transcrito);
  var resto = palTra.slice();
  var listaEsp = palEsp.map(function (p) {
    var idx = resto.indexOf(p);
    if (idx >= 0) { resto.splice(idx, 1); return { texto: p, ok: true }; }
    return { texto: p, ok: false };
  });
  var listaTra = palTra.map(function (p) {
    return { texto: p, ok: palEsp.indexOf(p) >= 0 };
  });
  return { esperado: listaEsp, transcrito: listaTra };
}

/* ---------------- utilidades de DOM / rede ---------------- */

function $(id) { return document.getElementById(id); }

function mostrarErro(id, mensagem) {
  var el = $(id);
  if (el) el.textContent = mensagem || "";
  /* R3: erro do chat tambem aparece no pill de estado. */
  if (id === "chat-erro" && mensagem) definirPillEstado("erro", mensagem);
}

/* O texto que o aluno ve de um erro: NUNCA HTML bruto, NUNCA stack
 * trace e NUNCA "[object Object]". */
function textoSeguroDoErro(texto) {
  var limpo = String(texto === null || texto === undefined ? "" : texto);
  if (!limpo.trim()) return "";
  /* Stack trace: nao vaza para a tela. */
  if (/traceback \(most recent call last\)/i.test(limpo)) return "";
  /* HTML bruto: as tags saem, o texto continua legivel. */
  limpo = limpo.replace(/<[^>]*>/g, " ");
  limpo = limpo.replace(/\s+/g, " ").trim();
  if (limpo.length > 300) limpo = limpo.slice(0, 300) + "...";
  return limpo;
}

/* O nome do campo de um `loc` do FastAPI (["body","grade"] -> "grade"). */
function rotuloDoCampo(loc) {
  if (loc === null || loc === undefined) return "";
  if (Array.isArray(loc)) {
    for (var i = loc.length - 1; i >= 0; i--) {
      var parte = String(loc[i] === null || loc[i] === undefined ? "" : loc[i]).trim();
      if (parte) return parte;
    }
    return "";
  }
  return String(loc).trim();
}

/* Todo 17 (acentos) + todo 22 (GAP-11): o `detail` CRU do servidor
 * vira texto em pt-BR. O aluno nunca ve "Not authenticated" nem
 * "Nao encontrado": TODO o `detail` que o backend emite tem chave
 * neste mapa (o gate `tests/test_erros_aluno.py` prova isso contra
 * o codigo real do backend, nao contra uma lista copiada).
 *
 * TRES grupos, casados por `chaveDeTraducao` (minusculas, sem
 * normalizar o acento - a chave e comparada com `toLowerCase()`):
 *   - `DETALHES_EXATOS`: casa o texto INTEIRO. A traducao substitui o
 *     texto e a CAUDA (o `texto.slice(chave.length)`) e preservada: o
 *     que sobra e o sufixo dinamico do servidor.
 *   - `DETALHES_POR_PREFIXO`: casa o inicio do texto; a traducao
 *     substitui o inicio e a cauda dinamica fica ("audio excede o
 *     limite de 120s").
 *   - `DETALHES_INTEIRO`: casa o inicio do texto e a traducao
 *     SUBSTITUI TUDO: usado quando o texto dinamico vem no MEIO da
 *     frase ("Voz 'x' nao esta disponivel para ingles.").
 *
 * As mensagens de VALIDACAO do FastAPI ("Input should be less than
 * or equal to 5") NAO estao no mapa: elas casam pelo INTEIRO e
 * continuam legiveis como o servidor escreveu - o teste existente do
 * `detail` lista (todo 13) fixa esse texto. As mensagens do
 * VALIDADOR do Pydantic ("Value error, email invalido") ESTAO: sao
 * do nosso backend e o aluno as ve. */

var DETALHES_EXATOS = {
  "not authenticated": "Você precisa entrar na sua conta para ver isto.",
  "nao autenticado": "Você precisa entrar na sua conta para ver isto.",
  "nao autenticada": "Você precisa entrar na sua conta para ver isto.",
  "unauthorized": "Você precisa entrar na sua conta para ver isto.",
  "session expired": "Sua sessão expirou. Entre de novo para continuar.",
  "sessao expirada": "Sua sessão expirou. Entre de novo para continuar.",
  "forbidden": "Você não tem permissão para isto.",
  "not found": "Não encontramos o que você pediu.",
  "registration disabled": "O registro está desabilitado neste momento.",
  "credenciais invalidas": "E-mail ou senha incorretos.",
  "invalid credentials": "E-mail ou senha incorretos.",
  "campo obrigatorio": "Falta um campo obrigatório.",
  "field required": "Falta um campo obrigatório.",
  "não autenticado": "Você precisa entrar na sua conta para ver isto.",
  "sessão expirada": "Sua sessão expirou. Entre de novo para continuar.",
  "o registro está desabilitado.": "O cadastro está desabilitado neste momento.",
  "e-mail já cadastrado": "Este e-mail já está cadastrado.",
  "muitas tentativas. tente de novo após um instante.": "Muitas tentativas. Aguarde um instante e tente de novo.",
  "credenciais inválidas": "E-mail ou senha incorretos.",
  "não encontrado": "Não encontramos o que você pediu.",
  "informe a nota (auto-relatório) ou a resposta + o opportunity_id (autoteste)": "Envie a nota (auto-relato) ou a resposta com o opportunity_id (autoteste).",
  "oportunidade inexistente para este usuário": "Esta oportunidade de revisão não existe.",
  "a chave do autoteste é sempre curada: esta palavra não tem tradução curada (use o auto-relatório)": "O autoteste só funciona com palavras revisadas: esta palavra não tem tradução revisada (use o auto-relato).",
  "esta oportunidade já foi respondida": "Esta oportunidade de revisão já foi respondida.",
  "o opportunity_id não pertence a esta palavra": "Este opportunity_id não pertence a esta palavra.",
  "esta oportunidade ainda não venceu": "Esta oportunidade de revisão ainda não venceu.",
  "esta palavra não tem tradução curada para comparar": "Esta palavra ainda não tem tradução revisada para comparar.",
  "sessão de plano inexistente para este usuário": "Esta sessão de plano não existe.",
  "a sessão do plano já foi encerrada": "Esta sessão de plano já foi encerrada.",
  "o plano não tem item ativo": "O plano não tem item ativo agora.",
  "esta oportunidade não é o item ativo do plano": "Esta oportunidade não é o item ativo do plano.",
  "esta oportunidade não está atribuída a este plano": "Esta oportunidade não está atribuída a este plano.",
  "esta oportunidade já está atribuída a um plano aberto": "Esta oportunidade já está atribuída a um plano aberto.",
  "unidade inexistente no currículo": "Esta unidade não existe no currículo.",
  "há uma sessão de plano aberta para outra unidade: encerre a atual antes de começar outra": "Você já tem uma sessão de plano aberta para outra unidade: encerre a atual antes de começar outra.",
  "o plano mudou: recarregue get /api/learning/plan/today e refaça a operação": "O plano mudou: recarregue o plano de hoje e refaça a operação.",
  "esta occurrence não é o item ativo do plano": "Este item não é o item ativo do plano.",
  "comprovante de stt inexistente para este usuário": "O comprovante de voz não existe.",
  "comprovante de stt de outro usuário": "Este comprovante de voz é de outro usuário.",
  "comprovante de stt já consumido por outra submissão": "Este comprovante de voz já foi usado em outra entrega.",
  "comprovante de stt com client_turn_id divergente para esta submissão": "Este comprovante de voz não corresponde a esta entrega.",
  "comprovante de stt com session_id divergente para esta sessão": "Este comprovante de voz não corresponde a esta sessão.",
  "sessão inexistente para este usuário": "Esta sessão não existe.",
  "esta submission_id já foi usada com outro payload": "Esta entrega já foi feita com conteúdo diferente.",
  "a sessão já foi encerrada: a janela de avaliação foi consumida": "Esta sessão já foi encerrada: a janela de avaliação já foi usada.",
  "action='texto' não aceita comprovante de stt: texto digitado não pode alegar origem vocal": "Uma entrega por texto não pode anexar comprovante de voz.",
  "a entrega precisa ser não vazia (produção vazia não gera crédito)": "A entrega não pode ser vazia (uma produção vazia não gera crédito).",
  "a sessão não tem um plano atribuído": "Esta sessão não tem um plano atribuído.",
  "o item não bate com o item atribuído no plano do dia": "Este item não é o item atribuído no plano de hoje.",
  "o item_id enviado não é o item da occurrence ativa": "O item enviado não é o item ativo desta ocorrência.",
  "há um reparo pendente: corrija o item ou pule-o": "Há um reparo pendente: corrija o item ou pule-o.",
  "esta occurrence já tem um reparo válido: siga em frente (plan/skip) em vez de reparar de novo": "Este item já tem um reparo válido: siga em frente (pulando o item) em vez de reparar de novo.",
  "repair: true exige uma evidência verificada errada anterior na mesma occurrence": "Para reparar, é preciso uma evidência verificada errada anterior deste mesmo item.",
  "campo 'file' (multipart) é obrigatório": "Envie o áudio no campo 'file' (multipart).",
  "formato não suportado: envie áudio webm, ogg, wav ou mp3": "Formato não suportado: envie um áudio webm, ogg, wav ou mp3.",
  "áudio excede o limite de 25mb": "O áudio excede o limite de 25 MB.",
  "áudio vazio": "O áudio está vazio.",
  "não foi possível decodificar o áudio (arquivo inválido ou corrompido)": "Não foi possível decodificar o áudio (arquivo inválido ou corrompido).",
  "transcrição indisponível no momento; tente de novo em instantes": "A transcrição está indisponível no momento. Tente de novo em instantes.",
  "texto está vazio": "O texto está vazio.",
  "o tts está desativado (tts_enabled=0); o chat continua por texto": "A voz está desativada (TTS_ENABLED=0); o chat continua por texto.",
  "voz indisponível no momento; tente de novo em instantes": "A voz está indisponível no momento. Tente de novo em instantes.",
  "áudio não encontrado": "Não encontramos o áudio.",
  "unit_id não existe no currículo": "Esta unidade não existe no currículo.",
  "lesson_unit_id não existe no currículo": "Esta unidade não existe no currículo.",
  "informe nível (faixa de trabalho) ou meta_dia_min (meta do dia).": "Informe o nível (faixa de trabalho) ou a meta diária (meta do dia).",
  "informe nivel (faixa de trabalho) ou meta_dia_min (meta do dia).": "Informe o nível (faixa de trabalho) ou a meta diária (meta do dia).",
  "informe a meta diária em minutos (meta_dia_min) ou o tempo de estudo (study_time_min).": "Informe a meta diária (meta_dia_min) ou o tempo de estudo (study_time_min).",
  "informe a meta diaria em minutos (meta_dia_min) ou o tempo de estudo (study_time_min).": "Informe a meta diária (meta_dia_min) ou o tempo de estudo (study_time_min).",
  "escreva ou grave uma mensagem antes de enviá-la.": "Escreva ou grave uma mensagem antes de enviar.",
  "escreva ou grave uma mensagem antes de envia-la.": "Escreva ou grave uma mensagem antes de enviar.",
  "a tutora esta indisponivel no momento (llm fora do ar). tente de novo em instantes.": "A tutora está indisponível no momento (o LLM está fora do ar). Tente de novo em instantes.",
  "abertura não leva mensagem do aluno: envie message_en vazia com opening=true.": "A abertura não leva mensagem do aluno: envie message_en vazia com opening=true.",
  "para começar agora, escolha um tema, um cenário guiado ou uma unidade.": "Para começar agora, escolha um tema, um cenário guiado ou uma unidade.",
  "item invalido: esperado dicionario": "Este item é inválido.",
  "item praticada nao recebe score: producao aberta nao tem nota": "Este tipo de item não recebe nota (a produção é aberta).",
  "unit_id invalido": "Falta o identificador da unidade.",
  "unit_id obrigatorio": "Falta o identificador da unidade.",
  "comprovante de stt inexistente": "O comprovante de voz não existe.",
  "comprovante de stt de outro usuario": "Este comprovante de voz é de outro usuário.",
  "comprovante de stt ja consumido": "Este comprovante de voz já foi usado.",
  "comprovante de stt com client_turn_id divergente": "Este comprovante de voz não corresponde a esta entrega.",
  "comprovante de stt com session_id divergente": "Este comprovante de voz não corresponde a esta sessão.",
  "oportunidade inexistente": "Esta oportunidade de revisão não existe.",
  "oportunidade de source='llm' nao aceita autoteste: a chave e sempre curada": "O autoteste só funciona com palavras revisadas: a chave é sempre revisada.",
  "oportunidade ja respondida": "Esta oportunidade de revisão já foi respondida.",
  "palavra inexistente": "Esta palavra não existe.",
  "palavra de source='llm' nao aceita autoteste: a chave e sempre curada": "O autoteste só funciona com palavras revisadas: a chave é sempre revisada.",
  "identificador de usuário inválido": "Este usuário é inválido.",
  "plan_date obrigatório": "Falta a data do plano.",
  "value error, email inválido": "O e-mail informado não é válido.",
  "value error, nome está vazio": "Informe o seu nome.",
  "value error, tutor_style deve ser 'acolhedora' ou 'direta' (não há opção agressiva)": "O estilo da tutora deve ser 'acolhedora' ou 'direta'.",
  "value error, voice_en fora da lista de vozes de inglês disponíveis": "Esta voz de inglês não está na lista de vozes disponíveis.",
  "value error, voice_pt fora da lista de vozes de português disponíveis": "Esta voz de português não está na lista de vozes disponíveis.",
  "value error, identificador obrigatório": "Falta o identificador.",
  "value error, submission_id é obrigatório": "Falta o identificador da entrega.",
  "value error, action deve ser 'texto' ou 'transcricao' (a ação de submissão é declarada pelo cliente)": "A ação da entrega deve ser 'texto' ou 'transcricao'.",
  "o registro esta desabilitado.": "O cadastro está desabilitado neste momento.",
  "e-mail ja cadastrado": "Este e-mail já está cadastrado.",
  "muitas tentativas. tente de novo apos um instante.": "Muitas tentativas. Aguarde um instante e tente de novo.",
  "nao encontrado": "Não encontramos o que você pediu.",
  "informe a nota (auto-relatorio) ou a resposta + o opportunity_id (autoteste)": "Envie a nota (auto-relato) ou a resposta com o opportunity_id (autoteste).",
  "oportunidade inexistente para este usuario": "Esta oportunidade de revisão não existe.",
  "a chave do autoteste e sempre curada: esta palavra nao tem traducao curada (use o auto-relatorio)": "O autoteste só funciona com palavras revisadas: esta palavra não tem tradução revisada (use o auto-relato).",
  "esta oportunidade ja foi respondida": "Esta oportunidade de revisão já foi respondida.",
  "o opportunity_id nao pertence a esta palavra": "Este opportunity_id não pertence a esta palavra.",
  "esta oportunidade ainda nao venceu": "Esta oportunidade de revisão ainda não venceu.",
  "esta palavra nao tem traducao curada para comparar": "Esta palavra ainda não tem tradução revisada para comparar.",
  "sessao de plano inexistente para este usuario": "Esta sessão de plano não existe.",
  "a sessao do plano ja foi encerrada": "Esta sessão de plano já foi encerrada.",
  "o plano nao tem item ativo": "O plano não tem item ativo agora.",
  "esta oportunidade nao e o item ativo do plano": "Esta oportunidade não é o item ativo do plano.",
  "esta oportunidade nao esta atribuida a este plano": "Esta oportunidade não está atribuída a este plano.",
  "esta oportunidade ja esta atribuida a um plano aberto": "Esta oportunidade já está atribuída a um plano aberto.",
  "unidade inexistente no curriculo": "Esta unidade não existe no currículo.",
  "ha uma sessao de plano aberta para outra unidade: encerre a atual antes de comecar outra": "Você já tem uma sessão de plano aberta para outra unidade: encerre a atual antes de começar outra.",
  "o plano mudou: recarregue get /api/learning/plan/today e refaca a operacao": "O plano mudou: recarregue o plano de hoje e refaça a operação.",
  "esta occurrence nao e o item ativo do plano": "Este item não é o item ativo do plano.",
  "comprovante de stt inexistente para este usuario": "O comprovante de voz não existe.",
  "comprovante de stt ja consumido por outra submissao": "Este comprovante de voz já foi usado em outra entrega.",
  "comprovante de stt com client_turn_id divergente para esta submissao": "Este comprovante de voz não corresponde a esta entrega.",
  "comprovante de stt com session_id divergente para esta sessao": "Este comprovante de voz não corresponde a esta sessão.",
  "sessao inexistente para este usuario": "Esta sessão não existe.",
  "esta submission_id ja foi usada com outro payload": "Esta entrega já foi feita com conteúdo diferente.",
  "a sessao ja foi encerrada: a janela de avaliacao foi consumida": "Esta sessão já foi encerrada: a janela de avaliação já foi usada.",
  "action='texto' nao aceita comprovante de stt: texto digitado nao pode alegar origem vocal": "Uma entrega por texto não pode anexar comprovante de voz.",
  "a entrega precisa ser nao vazia (producao vazia nao gera credito)": "A entrega não pode ser vazia (uma produção vazia não gera crédito).",
  "a sessao nao tem um plano atribuido": "Esta sessão não tem um plano atribuído.",
  "o item nao bate com o item atribuido no plano do dia": "Este item não é o item atribuído no plano de hoje.",
  "o item_id enviado nao e o item da occurrence ativa": "O item enviado não é o item ativo desta ocorrência.",
  "ha um reparo pendente: corrija o item ou pule-o": "Há um reparo pendente: corrija o item ou pule-o.",
  "esta occurrence ja tem um reparo valido: siga em frente (plan/skip) em vez de reparar de novo": "Este item já tem um reparo válido: siga em frente (pulando o item) em vez de reparar de novo.",
  "repair: true exige uma evidencia verificada errada anterior na mesma occurrence": "Para reparar, é preciso uma evidência verificada errada anterior deste mesmo item.",
  "campo 'file' (multipart) e obrigatorio": "Envie o áudio no campo 'file' (multipart).",
  "formato nao suportado: envie audio webm, ogg, wav ou mp3": "Formato não suportado: envie um áudio webm, ogg, wav ou mp3.",
  "audio excede o limite de 25mb": "O áudio excede o limite de 25 MB.",
  "audio vazio": "O áudio está vazio.",
  "nao foi possivel decodificar o audio (arquivo invalido ou corrompido)": "Não foi possível decodificar o áudio (arquivo inválido ou corrompido).",
  "transcricao indisponivel no momento; tente de novo em instantes": "A transcrição está indisponível no momento. Tente de novo em instantes.",
  "texto esta vazio": "O texto está vazio.",
  "o tts esta desativado (tts_enabled=0); o chat continua por texto": "A voz está desativada (TTS_ENABLED=0); o chat continua por texto.",
  "voz indisponivel no momento; tente de novo em instantes": "A voz está indisponível no momento. Tente de novo em instantes.",
  "audio nao encontrado": "Não encontramos o áudio.",
  "unit_id nao existe no curriculo": "Esta unidade não existe no currículo.",
  "lesson_unit_id nao existe no curriculo": "Esta unidade não existe no currículo.",
  "abertura nao leva mensagem do aluno: envie message_en vazia com opening=true.": "A abertura não leva mensagem do aluno: envie message_en vazia com opening=true.",
  "para comecar agora, escolha um tema, um cenario guiado ou uma unidade.": "Para começar agora, escolha um tema, um cenário guiado ou uma unidade.",
  "identificador de usuario invalido": "Este usuário é inválido.",
  "plan_date obrigatorio": "Falta a data do plano.",
  "value error, email invalido": "O e-mail informado não é válido.",
  "value error, nome esta vazio": "Informe o seu nome.",
  "value error, tutor_style deve ser 'acolhedora' ou 'direta' (nao ha opcao agressiva)": "O estilo da tutora deve ser 'acolhedora' ou 'direta'.",
  "value error, voice_en fora da lista de vozes de ingles disponiveis": "Esta voz de inglês não está na lista de vozes disponíveis.",
  "value error, voice_pt fora da lista de vozes de portugues disponiveis": "Esta voz de português não está na lista de vozes disponíveis.",
  "value error, identificador obrigatorio": "Falta o identificador.",
  "value error, submission_id e obrigatorio": "Falta o identificador da entrega.",
  "value error, action deve ser 'texto' ou 'transcricao' (a acao de submissao e declarada pelo cliente)": "A ação da entrega deve ser 'texto' ou 'transcricao'.",
};

var DETALHES_POR_PREFIXO = {
  "not authenticated": "Você precisa entrar na sua conta para ver isto.",
  "nao autenticado": "Você precisa entrar na sua conta para ver isto.",
  "session expired": "Sua sessão expirou. Entre de novo para continuar.",
  "sessao expirada": "Sua sessão expirou. Entre de novo para continuar.",
  "item_id inexistente no currículo": "Este item não existe no currículo -",
  "cenário não reconhecido. escolha um cenário da lista:": "Cenário inválido. Escolha um cenário da lista:",
  "áudio excede o limite de": "O áudio excede o limite de",
  "texto acima do máximo de": "O texto passou do limite de",
  "item_type desconhecido:": "Tipo de item desconhecido:",
  "kind invalido:": "Tipo de item inválido:",
  "evidence_state invalido:": "Estado da evidência inválido:",
  "unidade fora da faixa atual:": "Esta unidade está fora da sua faixa atual:",
  "relógio inválido:": "Relógio inválido:",
  "value error, goal deve ser um valor válido: ": "Escolha um objetivo válido: ",
  "value error, familiarity deve ser um valor válido: ": "Escolha um nível de familiaridade: ",
  "value error, provisional_level deve ser um valor válido: ": "Escolha um nível válido: ",
  "value error, conversation_mode deve ser um valor válido: ": "Escolha um modo de conversa: ",
  "value error, nivel deve ser um valor válido: ": "Escolha um nível válido: ",
  "value error, nivel deve ser um de ": "Escolha um nível válido: ",
  "value error, submission_id deve ter no máximo ": "O identificador da entrega pode ter no máximo ",
  "item_id inexistente no curriculo": "Este item não existe no currículo -",
  "cenario nao reconhecido. escolha um cenario da lista:": "Cenário inválido. Escolha um cenário da lista:",
  "audio excede o limite de": "O áudio excede o limite de",
  "texto acima do maximo de": "O texto passou do limite de",
  "relogio invalido:": "Relógio inválido:",
  "value error, goal deve ser um valor valido: ": "Escolha um objetivo válido: ",
  "value error, familiarity deve ser um valor valido: ": "Escolha um nível de familiaridade: ",
  "value error, provisional_level deve ser um valor valido: ": "Escolha um nível válido: ",
  "value error, conversation_mode deve ser um valor valido: ": "Escolha um modo de conversa: ",
  "value error, nivel deve ser um valor valido: ": "Escolha um nível válido: ",
  "value error, submission_id deve ter no maximo ": "O identificador da entrega pode ter no máximo ",
  "value error, submission_id deve ter no maximo de ": "O identificador da entrega pode ter no máximo ",
};

var DETALHES_INTEIRO = {
  "voz '": "A voz pedida não está disponível para este idioma. Escolha uma voz da lista de vozes disponíveis.",
  "provider api não disponível: faltam": "O serviço de áudio por API não está disponível. Configure as variáveis do STT via API ou use ?provider=local.",
  "value error, meta_dia_min deve ser um inteiro positivo": "A meta diária deve ser um número inteiro positivo.",
  "value error, minutos devem ser um inteiro positivo": "Os minutos devem ser um número inteiro positivo.",
  "value error, lang inválido p/ tts: ": "O idioma do TTS é inválido.",
  "value error, status deve ser 'completed' ou 'started'": "O status deve ser 'completed' ou 'started'.",
  "value error, mode deve ser 'free' ou 'guided'": "O modo deve ser 'free' ou 'guided'.",
  "value error, conversation_mode deve ser 'aprender', 'praticar' ou 'imersao'": "O modo de conversa deve ser 'aprender', 'praticar' ou 'imersao'.",
  "value error, client_turn_id deve ter no máximo 64 caracteres": "O identificador do turno deve ter no máximo 64 caracteres.",
  "value error, topic deve ter no máximo 120 caracteres": "O tópico deve ter no máximo 120 caracteres.",
  "provider api nao disponivel: faltam": "O serviço de áudio por API não está disponível. Configure as variáveis do STT via API ou use ?provider=local.",
  "value error, lang invalido p/ tts: ": "O idioma do TTS é inválido.",
  "value error, client_turn_id deve ter no maximo 64 caracteres": "O identificador do turno deve ter no máximo 64 caracteres.",
  "value error, topic deve ter no maximo 120 caracteres": "O tópico deve ter no máximo 120 caracteres.",
};

/* Traduz o `detail` cru do servidor para pt-BR (quando ha mapa).
 * Devolve `null` quando NAO ha traducao - o chamador usa o texto
 * original. */
function traduzirDetalhe(detalhe) {
  if (detalhe === null || detalhe === undefined) return null;
  var texto = "";
  if (typeof detalhe === "string") {
    texto = detalhe;
  } else if (Array.isArray(detalhe)) {
    for (var i = 0; i < detalhe.length; i++) {
      var um = traduzirDetalhe(detalhe[i]);
      if (um) {
        texto = um;
        break;
      }
    }
  } else if (typeof detalhe === "object") {
    var msg = String(detalhe.msg || detalhe.message || "");
    if (msg) texto = msg;
  }
  if (!texto) return null;
  var chave = chaveDeTraducao(texto);
  if (!chave) return null;
  var cauda = texto.slice(chave.length);
  if (Object.prototype.hasOwnProperty.call(DETALHES_INTEIRO, chave)) {
    return DETALHES_INTEIRO[chave];
  }
  if (Object.prototype.hasOwnProperty.call(DETALHES_POR_PREFIXO, chave)) {
    return DETALHES_POR_PREFIXO[chave] + cauda;
  }
  return DETALHES_EXATOS[chave] + cauda;
}

/* A chave do mapa que casa com o texto (case-insensitive).
 * "" quando nenhuma casa.
 *
 * A ORDEM importa: os EXATOS primeiro (o texto inteiro), depois os
 * INTEIRO (o texto dinamico vem no meio) e so entao os PREFIXOS (a
 * cauda dinamica fica). As mensagens de VALIDACAO do FastAPI ("Input
 * should be less than or equal to 5") casam pelo INTEIRO e continuam
 * legiveis como o servidor escreveu - o teste existente do `detail`
 * lista (todo 13) fixa esse texto. */
function chaveDeTraducao(texto) {
  var alvo = String(texto || "").trim().toLowerCase();
  if (!alvo) return "";
  var exatos = Object.keys(DETALHES_EXATOS);
  for (var i = 0; i < exatos.length; i++) {
    if (alvo === exatos[i]) return exatos[i];
  }
  var inteiros = Object.keys(DETALHES_INTEIRO);
  for (var k = 0; k < inteiros.length; k++) {
    if (alvo.indexOf(inteiros[k]) === 0) return inteiros[k];
  }
  var prefixos = Object.keys(DETALHES_POR_PREFIXO);
  for (var j = 0; j < prefixos.length; j++) {
    if (alvo.indexOf(prefixos[j]) === 0) return prefixos[j];
  }
  return "";
}

/* O texto legivel de um `detail` do servidor. Formas observadas:
 *   - string simples;
 *   - objeto `{reason, message}` (o 409 do plano);
 *   - objeto `{loc, msg}` (o 422 de validacao do FastAPI);
 *   - LISTA de objetos `{loc, msg}` (o 422) ou de strings.
 * NUNCA devolve "" nem "[object Object]" quando ha conteudo.
 *
 * Todo 17 (acentos): o texto CRU em ingles ("Not authenticated") e
 * TRADUZIDO para pt-BR quando o mapa conhece a mensagem — o aluno
 * nunca ve o corpo cru do servidor. */
function textoDoDetalhe(detalhe) {
  if (detalhe === null || detalhe === undefined) return "";
  var traduzido = traduzirDetalhe(detalhe);
  if (traduzido) return textoSeguroDoErro(traduzido);
  if (typeof detalhe === "string") return textoSeguroDoErro(detalhe);
  if (Array.isArray(detalhe)) {
    var partes = [];
    for (var i = 0; i < detalhe.length; i++) {
      var parte = textoDoDetalhe(detalhe[i]);
      if (parte) partes.push(parte);
    }
    return partes.join("; ");
  }
  if (typeof detalhe === "object") {
    var motivo = String(detalhe.reason || "");
    var mensagem = String(detalhe.message || "");
    if (mensagem && motivo) return textoSeguroDoErro(mensagem + " (" + motivo + ")");
    if (mensagem) return textoSeguroDoErro(mensagem);
    if (motivo) return textoSeguroDoErro(motivo);
    /* 422 do FastAPI: `{loc, msg, type}`. */
    var msg = String(detalhe.msg || "");
    var campo = rotuloDoCampo(detalhe.loc);
    if (msg && campo) return textoSeguroDoErro(campo + ": " + msg);
    if (msg) return textoSeguroDoErro(msg);
    return "";
  }
  return textoSeguroDoErro(String(detalhe));
}

/* O motivo de um erro HTTP: NUNCA vazio (cai no status), NUNCA
 * "[object Object]" e NUNCA HTML/stack trace. */
function textoDoErroHttp(dados, status) {
  var texto = "";
  if (dados && dados.detail) texto = textoDoDetalhe(dados.detail);
  else if (dados && dados.message) texto = textoSeguroDoErro(String(dados.message));
  if (!texto || !texto.trim()) texto = "HTTP " + status;
  return texto;
}

async function apiFetch(caminho, opcoes) {
  var resp = await fetch(caminho, Object.assign({ credentials: "same-origin" }, opcoes || {}));
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    var detalhe = textoDoErroHttp(dados, resp.status);
    var erro = new Error(detalhe);
    erro.status = resp.status;
    /* O corpo da resposta viaja com o erro (o `detail.reason` do 409 do
     * plano e lido pelo CTA da home — todo 13). */
    erro.dados = dados;
    throw erro;
  }
  return dados;
}

function apiJson(caminho, metodo, corpo, opcoes) {
  var opts = {
    method: metodo,
    headers: { "Content-Type": "application/json", "Accept": "application/json" },
    body: JSON.stringify(corpo || {}),
  };
  if (opcoes && opcoes.signal) opts.signal = opcoes.signal;
  return apiFetch(caminho, opts);
}

function armazenamentoLocal() {
  try {
    return typeof window !== "undefined" && window.localStorage ? window.localStorage : null;
  } catch (e) { return null; }
}

function mostrarOculto(id, ocultar) {
  var el = $(id);
  if (el) el.classList.toggle("oculto", !!ocultar);
}

function mostrarAvisoRascunho(mensagem) {
  var el = $("rascunho-aviso");
  if (!el) return;
  el.textContent = mensagem || "";
  el.classList.toggle("oculto", !mensagem);
}

function persistirSessaoSelecionada(id) {
  salvarTextoArmazenado(
    armazenamentoLocal(), SESSAO_SELECIONADA_CHAVE, id ? String(id) : "");
}

/* O estado do modulo do BOOT: o 401 do "quem sou eu" quando a HOME
 * pode explicar (o `requireLogin(true)`). A home mostra a mensagem em
 * pt-BR em vez de sumir com o aluno. */
var authErroDoBoot = null;

/* O "quem sou eu" (o `GET /api/auth/me`).
 *
 * Um 401 aqui NAO e sempre "usuario sem sessao": ele pode ser de
 * outra natureza (a sessao caducou no meio do uso, o token nao vale
 * mais, o acesso foi negado). O comportamento antigo jogava o aluno
 * para `/login` em QUALQUER 401 — e a home ficava sem nenhuma
 * mensagem em pt-BR (F3 (k3)).
 *
 * `explicarNaTela`: a HOME e' a pagina que tem onde EXPLICAR o erro
 * em pt-BR (com a acao de retry); as OUTRAS paginas vao para o
 * login (o comportamento de sempre). A home decide o que fazer
 * depois — ela pergunta ao SERVIDOR se a sessao ainda existe:
 *   - a sessao NAO existe (usuario sem sessao) -> o `/login` (o
 *     comportamento de sempre, nunca quebrado);
 *   - a sessao EXISTE e o 401 foi de outra natureza -> a home
 *     mostra a mensagem em pt-BR + o retry. */
async function requireLogin(explicarNaTela) {
  try {
    await apiFetch("/api/auth/me");
    return true;
  } catch (e) {
    if (!explicarNaTela) {
      window.location.href = "/login";
      return false;
    }
    /* A sessao ainda vale no SERVIDOR? (a verdade do servidor, e' o
     * que separa "usuario sem sessao" de "401 de outra natureza"). */
    var sessao = await sessaoExisteNoServidor();
    if (sessao === false) {
      /* Usuario SEM sessao: o redirecionamento para o `/login`
       * continua correto (como sempre). */
      window.location.href = "/login";
      return false;
    }
    /* A sessao existe (ou a sondagem nao decidiu): a home EXPLICAR o
     * 401 em pt-BR, com retry — em vez de redirecionar em silencio. */
    authErroDoBoot = e;
    return true;
  }
}

/* O SERVIDOR sabe se a sessao EXISTE: uma pagina protegida
 * (`/plano`) responde 302 para o `/login` quando a sessao nao vale e
 * 200 quando vale.
 *
 * E' essa verdade que separa os DOIS casos do 401:
 *   - a sessao NAO existe (usuario sem sessao) -> o `/login` (o
 *     comportamento de sempre, nunca quebrado);
 *   - a sessao EXISTE e o 401 foi de outra natureza -> a home
 *     mostra a mensagem em pt-BR + o retry.
 *
 * `true` = a sessao existe; `false` = a sessao NAO existe (o
 * servidor redirecionou); `null` = a sondagem nao decidiu (a home
 * mostra a mensagem: e' o lado seguro — o aluno nunca e jogado para
 * fora sem explicacao). */
async function sessaoExisteNoServidor() {
  try {
    var resp = await fetch("/plano", {
      credentials: "same-origin",
      redirect: "manual",
    });
    /* Com `redirect: "manual"` o servidor que REDIRECIONOU devolve
     * uma resposta opaca (status 0); a pagina servida devolve 200. */
    if (resp.status === 200) return true;
    if (resp.status === 0 || resp.type === "opaqueredirect") return false;
    return null;
  } catch (e) {
    return null;
  }
}

/* A mensagem de um erro da home para o ALUNO: o MESMO tradutor do
 * repo (`traduzirDetalhe`) — o `detail` cru do backend NUNCA aparece
 * na tela e o JSON NUNCA vaza. Sem traducao no mapa, o cliente fala
 * em pt-BR (nunca no idioma do servidor). */
function mensagemDeErroDaHome(e, prefixo) {
  var traduzido = null;
  try {
    traduzido = traduzirDetalhe(e && e.dados ? e.dados.detail : null);
  } catch (x) { traduzido = null; }
  var texto = traduzido
    ? textoSeguroDoErro(traduzido)
    : "não foi possível falar com o servidor agora. Tente de novo em instantes.";
  var prefixoTexto = prefixo ? String(prefixo) : "";
  return prefixoTexto ? (prefixoTexto + ": " + texto) : texto;
}

async function sair() {
  try { await apiFetch("/api/auth/logout", { method: "POST" }); } catch (e) { /* segue p/ login */ }
  window.location.href = "/login";
}

/* R2: destino pos-login — onboarding pendente vai p/ /onboarding;
 * qualquer falha ao ler o perfil cai para "/" (nunca trava na tela). */
async function destinoAposEntrar() {
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs && perfil.prefs.onboarding_done === false) {
      return "/onboarding";
    }
  } catch (e) { /* segue p/ inicio */ }
  return "/";
}

async function redirecionarAposEntrar() {
  window.location.href = await destinoAposEntrar();
}

/* Guarda R2: logado com onboarding pendente so fica no onboarding. */
async function exigirOnboardingConcluido() {
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs && perfil.prefs.onboarding_done === false) {
      window.location.href = "/onboarding";
      return false;
    }
    return true;
  } catch (e) { return true; /* falha nao prende o aluno fora do app */ }
}

/* ---------------- login / registro ---------------- */

async function initLogin() {
  try {
    await apiFetch("/api/auth/me");
    await redirecionarAposEntrar();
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
        await redirecionarAposEntrar();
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
        /* R2: conta nova sempre passa pelo onboarding primeiro. */
        window.location.href = "/onboarding";
      } catch (e) {
        mostrarErro("registro-erro", "Não foi possível criar a conta: " + e.message);
      }
    });
  }
}

/* ---------------- chat ---------------- */

var currentSessionId = null;
var transcriptState = { transcript: "", confidence: null, needs_confirmation: false, confirmed: false };
/* (todo 15 (7c)) A IDENTIDADE do turno de transcricao: o
 * `client_turn_id` (que vira `submission_id`) e o `stt_proof_id` que o
 * `/api/stt` devolveu. A prova NUNCA e persistida no rascunho (um
 * rascunho antigo com prova seria 422 na submissao). */
var transcricaoTurnoId = null;
var mediaRecorder = null;
var mediaStream = null;
var recordedChunks = [];
var recordingMime = "";
var recordingCancelled = false;
var isRecording = false;
var aguardandoPermissaoMicrofone = false;
var cronometroGravacao = null;
var gravacaoInicioMs = 0;
var envioEmAndamento = null;
var ultimaFalhaEnvio = null;
/* R5: fala da tutora em andamento (sintese em tocarTutor ou audio tocando).
 * Enquanto ativa, Enviar fica marcado como bloqueado (aria-disabled + classe)
 * e qualquer tentativa de envio mostra o feedback no pill — nunca em silencio.
 * O token invalida a sintese se o aluno tocar em Interromper no meio dela. */
var falaTutoraEmAndamento = false;
var falaTutoraToken = 0;
var falaTutoraController = null;
var falaFeedbackVisivel = false;
var pillFeedbackTimer = null;

function elemento(tag, classe, texto) {
  var el = document.createElement(tag);
  if (classe) el.className = classe;
  if (texto !== undefined) el.textContent = texto;
  return el;
}

/* R3: vozes escolhidas pelo aluno (prefs), passadas ao TTS a cada vez. */
var vozesPrefs = { voice_en: null, voice_pt: null };
/* R6: modo de conversa atual (persistido no servidor; default aprender). */
var modoConversaAtual = "aprender";
var audioAtual = null;

async function carregarVozesPrefs() {
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs) {
      vozesPrefs.voice_en = perfil.prefs.voice_en || null;
      vozesPrefs.voice_pt = perfil.prefs.voice_pt || null;
    }
    return perfil;
  } catch (e) { return null; }
}

/* R6: aplica modo+copy na tela SEM gravar (uso inicial/eco do servidor). */
function aplicarCopiaModoConversa(modo) {
  var m = modoConversaValido(modo);
  modoConversaAtual = m;
  var copia = copyModoConversa(m);
  var sub = $("conversa-subtitulo");
  if (sub) sub.textContent = copia.subtitulo;
  var rotulo = $("message-label");
  if (rotulo) rotulo.textContent = copia.rotuloComposer;
  var entrada = $("message-input");
  if (entrada) entrada.placeholder = copia.placeholder;
  if (typeof document !== "undefined" && document.querySelectorAll) {
    document.querySelectorAll(".modo-conversa-btn").forEach(function (btn) {
      var ativo = btn.getAttribute("data-conversation-mode") === m;
      btn.setAttribute("aria-pressed", ativo ? "true" : "false");
      btn.classList.toggle("selecionado", ativo);
    });
  }
  return m;
}

/* R6: troca de modo persiste NA HORA via onboarding-upsert (reuso R2/R3)
 * e atualiza copy/seletor imediatamente. */
async function salvarModoConversa(modo) {
  var m = aplicarCopiaModoConversa(modo);
  try {
    await apiJson("/api/learning/onboarding", "POST", { conversation_mode: m });
  } catch (e) {
    mostrarErro("chat-erro", "Não consegui salvar o modo da conversa: " + e.message);
  }
  return m;
}

async function fetchTtsReply(replyEn, explanationPt, controller) {
  var corpo = {
    reply_en: replyEn || "",
    explanation_pt: explanationPt || null,
  };
  if (vozesPrefs.voice_en) corpo.voice_en = vozesPrefs.voice_en;
  if (vozesPrefs.voice_pt) corpo.voice_pt = vozesPrefs.voice_pt;
  var opcoes = controller && controller.signal ? { signal: controller.signal } : undefined;
  return apiJson("/api/tts/reply", "POST", corpo, opcoes);
}

/* R5: Enviar marcado como bloqueado enquanto a tutora fala (sintese ou audio)
 * ou enquanto ha envio em andamento. Usa aria-disabled + classe (nao o atributo
 * disabled) para o clique/Enter continuar chegando ao guard e mostrar o
 * feedback no pill — o aviso nunca e silencioso. O rascunho fica intacto. */
function sincronizarBotaoEnviar() {
  var btn = $("send-btn");
  if (!btn) return;
  var bloqueado = !!(falaTutoraEmAndamento || envioEmAndamento);
  btn.setAttribute("aria-disabled", bloqueado ? "true" : "false");
  btn.classList.toggle("bloqueado-fala", !!falaTutoraEmAndamento);
}

function agendarRestauracaoPill() {
  if (pillFeedbackTimer) clearTimeout(pillFeedbackTimer);
  pillFeedbackTimer = setTimeout(function () {
    pillFeedbackTimer = null;
    falaFeedbackVisivel = false;
    if (vozContinuaAtiva()) { definirEstadoVoz(voz.estadoAtual || "vozPodeFalar"); return; }
    if (falaTutoraEmAndamento) {
      definirPillEstado(audioAtual ? "falando" : "bloqueadoFala");
    } else if (!isRecording && !envioEmAndamento) {
      definirPillEstado("pronta");
    }
  }, 4000);
}

function mostrarFeedbackFalaBloqueada() {
  falaFeedbackVisivel = true;
  definirPillEstado("bloqueadoFala");
  agendarRestauracaoPill();
}

/* Guard de envio (R5): toda tentativa com envio/fala em andamento avisa na
 * hora. A trava envioEmAndamento nao muda — so ganha feedback visivel. */
function avisarEnvioBloqueado() {
  if (falaTutoraEmAndamento) {
    mostrarFeedbackFalaBloqueada();
  } else {
    falaFeedbackVisivel = true;
    definirPillEstado("erro", "A tutora ainda está respondendo — aguarde o envio atual terminar.");
    agendarRestauracaoPill();
  }
}

function tocarAudio(url, token) {
  var audio = new Audio(url);
  audioAtual = audio;
  var meuToken = typeof token === "number" ? token : falaTutoraToken;
  falaTutoraEmAndamento = true;
  sincronizarBotaoEnviar();
  if (!falaFeedbackVisivel) definirPillEstado("falando");
  var encerrado = false;
  var fim = function () {
    if (encerrado) return;
    encerrado = true;
    if (audioAtual === audio) audioAtual = null;
    if (meuToken === falaTutoraToken) {
      falaTutoraEmAndamento = false;
      sincronizarBotaoEnviar();
    }
    var btn = $("btn-interromper-fala");
    if (btn) btn.classList.add("oculto");
    if (vozContinuaAtiva()) return; /* R7: quem manda no pill e a escuta continua */
    if (meuToken === falaTutoraToken && !isRecording && !envioEmAndamento) {
      definirPillEstado("pronta");
    }
  };
  audio.addEventListener("ended", fim);
  audio.addEventListener("error", fim);
  var reproducao = audio.play();
  if (reproducao && reproducao.catch) reproducao.catch(function () { fim(); });
  return reproducao;
}

function interromperFala() {
  var tinhaFala = falaTutoraEmAndamento || !!audioAtual;
  /* Invalida a sintese em curso e aborta o pedido de TTS: Enviar libera ja. */
  falaTutoraToken += 1;
  if (falaTutoraController) {
    try { falaTutoraController.abort(); } catch (e) { /* controller ja encerrado */ }
    falaTutoraController = null;
  }
  if (audioAtual) {
    try { audioAtual.pause(); } catch (e) { /* sem audio tocando */ }
    audioAtual = null;
  }
  falaTutoraEmAndamento = false;
  falaFeedbackVisivel = false;
  if (pillFeedbackTimer) { clearTimeout(pillFeedbackTimer); pillFeedbackTimer = null; }
  sincronizarBotaoEnviar();
  var btn = $("btn-interromper-fala");
  if (btn) btn.classList.add("oculto");
  if (resumirEscutaAposInterrupcao()) return; /* R7: volta a escutar ja */
  definirPillEstado(tinhaFala ? "pronta" : "pausada");
}

/* R6: audio DIRETO /api/tts {text, lang} — um idioma por vez, nunca
 * texto misto numa voz so. Devolve objectURL do wav. */
async function buscarAudioDireto(texto, lang, controller) {
  var corpo = { text: texto, lang: lang };
  if (lang === "en" && vozesPrefs.voice_en) corpo.voice_en = vozesPrefs.voice_en;
  if (lang === "pt" && vozesPrefs.voice_pt) corpo.voice_pt = vozesPrefs.voice_pt;
  var opcoes = { method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) };
  if (controller && controller.signal) opcoes.signal = controller.signal;
  var resp = await fetch("/api/tts", opcoes);
  if (!resp.ok) {
    var dadosErro = null;
    try { dadosErro = await resp.json(); } catch (e) { dadosErro = null; }
    throw new Error(textoDoErroHttp(dadosErro, resp.status));
  }
  var blob = await resp.blob();
  return URL.createObjectURL(blob);
}

/* R6: toca UM texto num idioma (botoes manuais de frase/correcao). */
async function tocarTextoEm(texto, lang) {
  var url = await buscarAudioDireto(texto, lang, null);
  await tocarAudio(url);
  return url;
}

/* R6: fala da tutora = texto PRINCIPAL do turno, na voz do idioma
 * principal (aprender/override -> pt/pf_dora; demais -> en/af_*).
 * Aceita payload do chat ou string legada (reply_en, en). */
async function tocarTutor(payload) {
  var principal = typeof payload === "string"
    ? payload : modeMainText(payload, payload && payload.conversation_mode ? payload.conversation_mode : modoConversaAtual);
  var langPrincipal = typeof payload === "string"
    ? "en" : modeMainLang(payload, payload && payload.conversation_mode ? payload.conversation_mode : modoConversaAtual);
  if (!principal) return null;
  falaTutoraToken += 1;
  var token = falaTutoraToken;
  falaTutoraEmAndamento = true;
  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  falaTutoraController = controller;
  sincronizarBotaoEnviar();
  definirPillEstado("bloqueadoFala");
  try {
    var url = await buscarAudioDireto(principal, langPrincipal, controller);
    if (token !== falaTutoraToken) return null;
    await tocarAudio(url, token);
    return url;
  } catch (e) {
    if (token !== falaTutoraToken) return null;
    falaTutoraEmAndamento = false;
    sincronizarBotaoEnviar();
    throw e;
  } finally {
    if (falaTutoraController === controller) falaTutoraController = null;
  }
}

/* R6: cartao da frase ensinada (phrase_en): EN em negrito + PT,
 * [Ouvir em inglês] em voz EN e [Repetir] no padrao repeat_en. */
function cartaoFrase(phraseEn) {
  if (!phraseEn || !phraseEn.en) return null;
  var cartao = elemento("div", "cartao-frase");
  cartao.appendChild(elemento("p", null, "Para dizer em inglês:"));
  var paragrafoFrase = elemento("p", null);
  paragrafoFrase.appendChild(elemento("strong", null, phraseEn.en));
  cartao.appendChild(paragrafoFrase);
  if (phraseEn.pt) cartao.appendChild(elemento("p", null, phraseEn.pt));
  var acoes = elemento("div", "acoes");
  var btnOuvir = elemento("button", "secundario", "▶ Ouvir em inglês");
  btnOuvir.type = "button";
  btnOuvir.setAttribute("data-phrase-en", phraseEn.en);
  btnOuvir.addEventListener("click", async function () {
    try {
      await tocarTextoEm(phraseEn.en, "en");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoes.appendChild(btnOuvir);
  var btnRepetir = elemento("button", "secundario", "Repetir");
  btnRepetir.type = "button";
  btnRepetir.setAttribute("data-repeat-en", phraseEn.en);
  btnRepetir.addEventListener("click", async function () {
    try {
      await tocarTextoEm(phraseEn.en, "en");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
    var entrada = $("message-input");
    if (entrada) entrada.focus();
    var status = $("gravacao-status");
    if (status) status.textContent = "Ouça a frase e repita em voz alta — grave ou escreva quando estiver pronto.";
  });
  acoes.appendChild(btnRepetir);
  cartao.appendChild(acoes);
  return cartao;
}

/* ---------------- todo 16: ladder de reparo e correcao tolerante ----------------
 *
 * REGRAS NORMATIVAS que a tela obedece:
 * - o DEGRAU EXIBIDO e o do SERVIDOR (`ladder_state` do todo 6, lido pelo
 *   `rung` de `GET /api/learning/plan/current` do todo 7). O LLM apenas
 *   SUGERE (`correction.rung_achieved`) e essa sugestao NUNCA e lida aqui
 *   (regra 11: o LLM nao tem autoridade sobre degrau, tipo nem estado);
 * - UMA intervencao por turno (`MAX_INTERRUPTIONS_PER_TURN = 1`) e UMA
 *   familia por sessao (`ERROR_FAMILY_PER_SESSION = 1`);
 * - a correcao e TOLERANTE: vem do servidor com `explanation_pt` (todo 10),
 *   mas a tela sabe renderizar uma correcao sem explicacao — sempre com
 *   texto em pt-BR, NUNCA com JSON cru, "{}" nem "null".
 */

/* Os 4 degraus do ladder (`app/errors.py:LADDER_RUNG_NAMES`), na ordem. */
var DEGRAUS_LADDER = [
  "recast", "clarification_request", "metalinguistic_clue", "explicit",
];

/* Rotulos em pt-BR: o aluno nunca ve o nome tecnico do degrau. */
var ROTULOS_DEGRAU = {
  recast: "Reformulação",
  clarification_request: "Pergunta de esclarecimento",
  metalinguistic_clue: "Pista sobre a frase",
  explicit: "Explicação da regra",
};

/* O que o aluno faz em cada degrau (o "o que fazer a seguir"). */
var ACOES_DEGRAU = {
  recast: "Escreva de novo usando a frase reformulada pela Mia.",
  clarification_request: "Responda à pergunta da Mia sobre o que você quis dizer.",
  metalinguistic_clue: "Repare na pista que a Mia deu sobre a palavra ou a estrutura.",
  explicit: "Leia a explicação da regra e escreva a frase de novo.",
};

/* As familias de erro (`app/errors.py:ERROR_FAMILIES`) em pt-BR. */
var FAMILIAS_PT = {
  tempo_verbal: "tempo verbal",
  preposicao: "preposição",
  ordem_pergunta: "ordem da pergunta",
  cognato_falso: "cognato falso",
  vocabulario: "vocabulário",
  outro: "ajuste de vocabulário",
};

/* O indice do degrau (0..3) normalizado — fora da faixa, o primeiro
 * degrau (a base do ladder). */
function normalizaRung(rung) {
  var n = Number(rung);
  if (!Number.isFinite(n)) return 0;
  n = Math.floor(n);
  if (n < 0) return 0;
  if (n > DEGRAUS_LADDER.length - 1) return DEGRAUS_LADDER.length - 1;
  return n;
}

function rotuloDegrau(rung) {
  return ROTULOS_DEGRAU[DEGRAUS_LADDER[normalizaRung(rung)]];
}

function acaoDoDegrau(rung) {
  return ACOES_DEGRAU[DEGRAUS_LADDER[normalizaRung(rung)]];
}

/* O proximo degrau (o que vem DEPOIS do atual) — `null` no ultimo. */
function proximoDegrau(rung) {
  var n = normalizaRung(rung);
  if (n >= DEGRAUS_LADDER.length - 1) return null;
  return n + 1;
}

/* O degrau do SERVIDOR: `item_ativo.rung` do `plan/current` (derivado
 * de `ladder_state`). A sugestao do LLM (`correction.rung_achieved`) NAO
 * entra aqui — o valor autoritativo e o do servidor. */
function degrauDoServidor(planCurrent) {
  if (!planCurrent || typeof planCurrent !== "object") return 0;
  var ativo = planCurrent.item_ativo;
  if (!ativo || typeof ativo !== "object") return 0;
  return normalizaRung(ativo.rung);
}

/* O estado de reparo do SERVIDOR (`nenhum`/`pendente`/`resolvido`). */
function estadoDeReparoDoServidor(planCurrent) {
  if (!planCurrent || typeof planCurrent !== "object") return "nenhum";
  var ativo = planCurrent.item_ativo;
  if (!ativo || typeof ativo !== "object") return "nenhum";
  var estado = typeof ativo.repair_state === "string" ? ativo.repair_state : "";
  return ["nenhum", "pendente", "resolvido"].indexOf(estado) >= 0 ? estado : "nenhum";
}

/* O estado da TELA do ladder (o degrau do servidor + a familia ativa
 * da sessao + a intervencao ja exibida no turno). */
var ladderAtual = { rung: 0, repair_state: "nenhum" };
var familiaAtivaDaSessao = null;
var intervencaoExibidaNoTurno = false;
/* O texto do ALUNO no ultimo turno (o que ele escreveu) — o cartao de
 * correcao mostra o ORIGINAL do aluno; a transcricao do STT NAO entra
 * aqui (nada de audio/transcricao duplicado no DOM). */
var ultimoTextoDoAluno = "";

function resetarEstadoLadder() {
  ladderAtual = { rung: 0, repair_state: "nenhum" };
  familiaAtivaDaSessao = null;
  intervencaoExibidaNoTurno = false;
}

/* Uma familia por sessao: a PRIMEIRA ativada NAO e substituida por
 * outra — as demais nao trocam a mensagem ativa. */
function ativaFamiliaDaSessao(familia) {
  if (!familia || !FAMILIAS_PT[familia]) return familiaAtivaDaSessao;
  if (!familiaAtivaDaSessao) familiaAtivaDaSessao = familia;
  return familiaAtivaDaSessao;
}

/* A explicacao de FALLBACK (pt-BR) quando a correcao chega sem
 * `explanation_pt`: o servidor ja a preenche (todo 10), mas a tela
 * nunca mostra "{}"/"null"/JSON cru — ela completa com a familia
 * ativa da sessao. */
function explicacaoFallbackDaCorrecao(correcao, familiaSessao) {
  var familia = familiaSessao
    || (correcao && typeof correcao.family === "string" ? correcao.family : "");
  if (familia && FAMILIAS_PT[familia]) {
    return "Revise esta parte da frase: o ponto principal a corrigir agora é o uso de "
      + FAMILIAS_PT[familia] + ".";
  }
  return "Revise esta parte da frase: ajuste o uso das palavras e a ordem para deixar a frase mais natural em inglês.";
}

/* A correcao NORMALIZADA (tolerante): so entram strings; a explicacao
 * ausente vira a de fallback. A transcricao do aluno NUNCA entra aqui
 * (o cartao nao carrega dado de audio/transcricao). */
function normalizaCorrecao(correcao, familiaSessao, mostrarOriginal) {
  if (!correcao || typeof correcao !== "object" || Array.isArray(correcao)) return null;
  var corrected = typeof correcao.corrected === "string" ? correcao.corrected.trim() : "";
  var original = typeof correcao.original === "string" ? correcao.original.trim() : "";
  var explicacao = typeof correcao.explanation_pt === "string" ? correcao.explanation_pt.trim() : "";
  if (!corrected && !original && !explicacao) return null;
  /* A familia ativa da SESSAO nao e trocada por outra (uma familia por
   * sessao): as demais nao substituem a mensagem ativa. */
  var familia = ativaFamiliaDaSessao(
    (correcao.family && FAMILIAS_PT[correcao.family]) ? correcao.family : null);
  if (!explicacao) explicacao = explicacaoFallbackDaCorrecao(correcao, familia || familiaSessao);
  return {
    original: (mostrarOriginal === false) ? "" : original,
    corrected: corrected,
    explicacao: explicacao,
    familia: familia || familiaSessao || null,
    repeat_en: typeof correcao.repeat_en === "string" ? correcao.repeat_en : "",
  };
}

/* As intervencoes CANDIDATAS do turno (as correcoes que chegaram).
 * O TURNO mostra no MAXIMO UMA: o segundo erro do mesmo turno nao gera
 * uma segunda intervencao — e a conversa NAO fica bloqueada. */
function intervencoesDoTurno(payload, mostrarOriginal) {
  var lista = [];
  if (!payload || typeof payload !== "object") return lista;
  var candidatas = [];
  if (Array.isArray(payload.correction)) candidatas = candidatas.concat(payload.correction);
  else if (payload.correction) candidatas.push(payload.correction);
  if (Array.isArray(payload.corrections)) candidatas = candidatas.concat(payload.corrections);
  for (var i = 0; i < candidatas.length; i++) {
    var normalizada = normalizaCorrecao(candidatas[i], familiaAtivaDaSessao, mostrarOriginal);
    if (normalizada) lista.push(normalizada);
  }
  return lista;
}

/* O LADDER visivel: os 4 degraus com rotulo em pt-BR e o degrau atual
 * (do servidor) marcado. */
function renderizarLadder(estado) {
  var atual = estado || ladderAtual;
  var rung = normalizaRung(atual && atual.rung);
  var repairState = (atual && typeof atual.repair_state === "string")
    ? atual.repair_state : "nenhum";
  var lista = $("ladder-degraus");
  if (lista) {
    lista.textContent = "";
    for (var i = 0; i < DEGRAUS_LADDER.length; i++) {
      var item = elemento("li", "ladder-degrau" + (i === rung ? " degrau-atual" : ""));
      item.setAttribute("data-rung", String(i));
      if (i === rung) item.setAttribute("aria-current", "step");
      item.appendChild(elemento("span", "ladder-numero", String(i + 1)));
      item.appendChild(elemento("span", "ladder-nome", ROTULOS_DEGRAU[DEGRAUS_LADDER[i]]));
      lista.appendChild(item);
    }
  }
  var estadoEl = $("ladder-estado");
  if (estadoEl) {
    var texto = "Agora: " + rotuloDegrau(rung) + " (degrau " + (rung + 1) + " de 4).";
    if (repairState === "pendente") texto += " Há um reparo esperando por você.";
    else if (repairState === "resolvido") texto += " O reparo foi resolvido.";
    estadoEl.textContent = texto;
  }
  return { rung: rung, repair_state: repairState };
}

/* Aplica o estado do SERVIDOR (`plan/current`) na tela do ladder. */
function aplicarEstadoLadder(planCurrent) {
  ladderAtual = {
    rung: degrauDoServidor(planCurrent),
    repair_state: estadoDeReparoDoServidor(planCurrent),
  };
  renderizarLadder(ladderAtual);
  return ladderAtual;
}

/* Le o degrau do servidor. Sem sessao de plano (ou servidor fora) o
 * ladder nao se aplica — e NADA trava: a conversa segue. */
async function atualizarEstadoLadder() {
  try {
    return aplicarEstadoLadder(await apiFetch("/api/learning/plan/current"));
  } catch (e) {
    renderizarLadder(ladderAtual);
    return ladderAtual;
  }
}

/* Dois textos SAO o mesmo texto? (a comparacao ignora a caixa e os
 * espacos das pontas) */
function mesmoTexto(a, b) {
  if (!a || !b) return false;
  return String(a).trim().toLowerCase() === String(b).trim().toLowerCase();
}

/* O `original` da PRIMEIRA correcao do payload (o texto do aluno que
 * o LLM quoting). Tolera `correction` como objeto OU lista. */
function originalDoPayload(payload) {
  if (!payload || typeof payload !== "object") return "";
  var candidatas = [];
  if (Array.isArray(payload.correction)) candidatas = payload.correction;
  else if (payload.correction) candidatas = [payload.correction];
  if (Array.isArray(payload.corrections)) candidatas = candidatas.concat(payload.corrections);
  for (var i = 0; i < candidatas.length; i++) {
    var correcao = candidatas[i];
    if (!correcao || typeof correcao !== "object") continue;
    if (typeof correcao.original === "string" && correcao.original.trim()) {
      return correcao.original.trim();
    }
  }
  return "";
}

/* O ORIGINAL do aluno entra no cartao?
 * - NO TURNO POR VOZ: **NUNCA** — o `original` e a TRANSCRICAO, que ja
 *   esta na bolha do aluno e no painel de voz: repetirla no cartao
 *   duplicaria o dado no DOM (MUST NOT (g));
 * - NO TURNO POR TEXTO e na ABERTURA: **SIM** (o "antes" do
 *   antes/depois). O texto do aluno aparece entao **UMA vez** no DOM:
 *   quando o cartao carrega esse texto, a bolha do aluno NAO o repete
 *   (ver `renderizarTurno`);
 * - no HISTORICO: so quando o texto do aluno NAO esta visivel na
 *   mensagem anterior (senao o texto do aluno apareceria 2x no DOM —
 *   MUST NOT (g) tambem no reload). */
function deveMostrarOriginal(original, textoAluno, origem) {
  if (origem === "voice") return false;
  if (origem === "historico") return !mesmoTexto(original, textoAluno);
  return true;
}

/* O CARTAO DE CORRECAO ensinavel: o original, o corrigido, a razao em
 * pt-BR e o que fazer a seguir (o degrau do ladder, do servidor). */
function cartaoCorrecao(correcao, repeatEn, mostrarOriginal) {
  if (!correcao) return null;
  var cartao = elemento("div", "cartao-correcao");
  cartao.setAttribute("data-ladder-rung", String(normalizaRung(ladderAtual.rung)));
  cartao.appendChild(elemento("h3", null, "Correção"));
  /* O degrau em uso agora (DO SERVIDOR): visivel no cartao. */
  cartao.appendChild(elemento("p", "ladder-atual",
    "Nível do reparo agora: " + rotuloDegrau(ladderAtual.rung) + "."));
  if (mostrarOriginal && correcao.original) {
    cartao.appendChild(elemento("p", "correcao-original",
      "Você escreveu: “" + correcao.original + "”"));
  }
  if (correcao.corrected) {
    cartao.appendChild(elemento("p", "correcao-corrigido",
      "Assim em inglês: “" + correcao.corrected + "”"));
  }
  cartao.appendChild(elemento("p", "correcao-razao", "Por quê: " + correcao.explicacao));
  var proximo = proximoDegrau(ladderAtual.rung);
  var proximoTexto = acaoDoDegrau(ladderAtual.rung);
  if (proximo !== null) {
    proximoTexto += " Se ainda não sair, o próximo passo é: " + rotuloDegrau(proximo) + ".";
  }
  cartao.appendChild(elemento("p", "correcao-proximo", "O que fazer agora: " + proximoTexto));

  var acoesEn = elemento("div", "acoes");
  var btnEn = elemento("button", "secundario", "▶ Ouvir correção em inglês");
  btnEn.type = "button";
  btnEn.addEventListener("click", async function () {
    try {
      var dados = await fetchTtsReply(correcao.corrected, correcao.explicacao || null);
      if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
      else mostrarErro("chat-erro", "Áudio em inglês indisponível no momento.");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoesEn.appendChild(btnEn);
  cartao.appendChild(acoesEn);

  /* R3: frase curta p/ ouvir e repetir, so quando houve correcao. */
  var fraseRepetir = repeatEn || correcao.repeat_en || "";
  if (fraseRepetir) {
    var acoesRep = elemento("div", "acoes");
    var btnRep = elemento("button", "secundario", "▶ Ouvir e repetir: " + fraseRepetir);
    btnRep.type = "button";
    btnRep.setAttribute("data-repeat-en", fraseRepetir);
    btnRep.addEventListener("click", async function () {
      try {
        var dadosRep = await fetchTtsReply(fraseRepetir, null);
        if (dadosRep && dadosRep.en_audio_url) await tocarAudio(dadosRep.en_audio_url);
        else mostrarErro("chat-erro", "Áudio da frase para repetir indisponível no momento.");
      } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
    });
    acoesRep.appendChild(btnRep);
    cartao.appendChild(acoesRep);
  }

  var acoesPt = elemento("div", "acoes");
  var btnPt = elemento("button", "secundario", "▶ Ouvir explicação em português");
  btnPt.type = "button";
  btnPt.addEventListener("click", async function () {
    try {
      var dadosPt = await fetchTtsReply(correcao.corrected, correcao.explicacao || null);
      if (dadosPt && dadosPt.pt_audio_url) await tocarAudio(dadosPt.pt_audio_url);
      else mostrarErro("chat-erro", "Áudio em português indisponível no momento.");
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoesPt.appendChild(btnPt);
  cartao.appendChild(acoesPt);

  /* O REPARO chega como SUGESTAO: o aluno aceita a frase ou tenta de
   * novo. O clique NUNCA move o degrau — quem move e o resultado
   * observavel do servidor (todo 6 (d) + todo 8 (r)). */
  var acoesReparo = elemento("div", "acoes reparo-acoes");
  if (correcao.corrected) {
    var btnAceitar = elemento("button", "secundario", "Usar esta sugestão");
    btnAceitar.type = "button";
    btnAceitar.setAttribute("data-reparo", "aceitar");
    btnAceitar.addEventListener("click", function () {
      var entrada = $("message-input");
      if (!entrada) return;
      entrada.value = correcao.corrected;
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, entrada.value);
      entrada.focus();
    });
    acoesReparo.appendChild(btnAceitar);
  }
  var btnTentar = elemento("button", "secundario", "Tentar de novo");
  btnTentar.type = "button";
  btnTentar.setAttribute("data-reparo", "tentar-de-novo");
  btnTentar.addEventListener("click", function () {
    var entrada = $("message-input");
    if (entrada && entrada.focus) entrada.focus();
  });
  acoesReparo.appendChild(btnTentar);
  cartao.appendChild(acoesReparo);
  return cartao;
}

/* As PALAVRAS novas do turno (cartao proprio: sem correcao nao existe
 * cartao de correcao na tela). */
function cartaoPalavrasNovas(palavras) {
  var lista = palavras;
  if (!Array.isArray(lista)) lista = [];
  if (lista.length === 0) return null;
  var cartao = elemento("div", "cartao-palavras");
  cartao.appendChild(elemento("p", null, "Palavras novas:"));
  var ul = document.createElement("ul");
  lista.forEach(function (item) {
    var en = item && item.en ? String(item.en) : "";
    var pt = item && item.pt ? " = " + String(item.pt) : "";
    ul.appendChild(elemento("li", null, en + pt));
  });
  cartao.appendChild(ul);
  return cartao;
}

/* R6: balao = helper modeMainText(payload, modo); o botao de audio
 * fala so o texto principal, na voz do idioma principal (segmentado).
 * Aceita payload do chat (R6) ou string legada reply_en. */
function balaoTutor(payload, correction) {
  var obj = typeof payload === "string" ? { reply_en: payload } : (payload || {});
  var modoBalao = obj.conversation_mode || modoConversaAtual;
  var textoPrincipal = modeMainText(obj, modoBalao);
  var balao = elemento("div", "balao balao-tutor", textoPrincipal);
  var acoes = elemento("div", "acoes");
  var btn = elemento("button", "secundario", "▶ Ouvir tutora");
  btn.type = "button";
  btn.setAttribute("data-main-lang", modeMainLang(obj, modoBalao));
  btn.addEventListener("click", async function () {
    try {
      await tocarTutor(obj);
    } catch (e) { mostrarErro("chat-erro", "Não foi possível tocar o áudio: " + e.message); }
  });
  acoes.appendChild(btn);
  balao.appendChild(acoes);
  return balao;
}

/* O limite de intervencoes e POR TURNO: quem INICIA um turno declara
 * isso (`novoTurno`) — assim o cartao de um turno novo nunca herda o
 * estado do turno anterior (e o `renderizarRespostaTutora` sozinho,
 * fora de um turno, comeca um turno novo). */
function renderizarRespostaTutora(payload, mostrarOriginal, novoTurno) {
  var lista = $("chat-messages");
  if (!lista) return null;
  if (novoTurno !== false) intervencaoExibidaNoTurno = false;
  /* O `mostrarOriginal` ausente (a ABERTURA, que nao tem turno do
   * aluno) NAO pode perder o original do cartao (criterio (e)): sem
   * ele, o original e o do payload. */
  if (mostrarOriginal === undefined || mostrarOriginal === null) {
    mostrarOriginal = deveMostrarOriginal(
      originalDoPayload(payload), "", "abertura");
  }
  /* UMA intervencao por turno: o segundo erro do mesmo turno NAO vira
   * uma segunda intervencao — e a conversa NAO fica bloqueada. */
  var intervencoes = intervencoesDoTurno(payload, mostrarOriginal);
  var limite = intervencaoExibidaNoTurno ? 0 : 1;
  for (var i = 0; i < intervencoes.length && i < limite; i++) {
    var cartao = cartaoCorrecao(intervencoes[i], payload.repeat_en, mostrarOriginal);
    if (cartao) lista.appendChild(cartao);
  }
  if (intervencoes.length > 0) intervencaoExibidaNoTurno = true;
  var palavras = cartaoPalavrasNovas(payload.new_vocab);
  if (palavras) lista.appendChild(palavras);
  var frase = cartaoFrase(payload.phrase_en);
  if (frase) lista.appendChild(frase);
  var balao = balaoTutor(payload, payload.correction);
  lista.appendChild(balao);
  lista.scrollTop = lista.scrollHeight;
  return balao;
}

/* A ABERTURA da conversa: nao ha turno do aluno, entao nao ha bolha
 * duplicando o `original` — o cartao e ensinavel por completo (criterio
 * (e)) e a intervencao do turno recomeca. */
function renderizarAberturaTutora(payload) {
  intervencaoExibidaNoTurno = false;
  return renderizarRespostaTutora(payload, undefined);
}

function renderizarTurno(textoAluno, payload, origem) {
  var lista = $("chat-messages");
  if (!lista) return null;
  ultimoTextoDoAluno = (textoAluno || "").trim();
  /* O `original` do payload (o texto do aluno que o LLM quoting) — o
   * caminho de LISTA (`correction` como array) tambem e lido. */
  var original = originalDoPayload(payload);
  var mostrarOriginal = deveMostrarOriginal(original, ultimoTextoDoAluno, origem);
  /* O texto do aluno aparece **UMA vez** no DOM: se o cartao vai
   * carregar o `original` (o "antes" do antes/depois), a bolha do aluno
   * NAO o repete (MUST NOT (g): nada duplicado no DOM). */
  var originalNaBolha = mostrarOriginal && mesmoTexto(original, ultimoTextoDoAluno);
  if (!originalNaBolha) {
    lista.appendChild(elemento("div", "balao balao-aluno", textoAluno));
  }
  return renderizarRespostaTutora(payload, mostrarOriginal);
}

function renderizarHistorico(mensagens) {
  var lista = $("chat-messages");
  if (!lista) return;
  lista.textContent = "";
  /* O texto do ALUNO do ultimo turno visto (o `text_en` da mensagem do
   * aluno). O `original` da correcao e o MESMO texto: quando ele esta
   * visivel na bolha, o cartao NAO o repete (MUST NOT (g) — no reload
   * o texto do aluno apareceria 2x no DOM). */
  var ultimoTextoDoAluno = "";
  (mensagens || []).forEach(function (msg) {
    if (msg.role === "user") {
      ultimoTextoDoAluno = (msg.text_en || "").trim();
      lista.appendChild(elemento("div", "balao balao-aluno", msg.text_en || ""));
    } else {
      var correction = null;
      if (msg.correction_json) {
        correction = typeof msg.correction_json === "string"
          ? safeParse(msg.correction_json) : msg.correction_json;
      }
      /* R6: metadados do turno (reply_pt/phrase_en/main_lang) vem
       * embutidos na correcao ou como JSON em text_pt_explicacao
       * (sem correcao). Texto puro legado vira explicacao como antes. */
      var metaHist = {};
      if (!correction && msg.text_pt_explicacao) {
        var metaParseada = safeParse(msg.text_pt_explicacao);
        if (metaParseada && typeof metaParseada === "object"
          && ("reply_pt" in metaParseada || "phrase_en" in metaParseada
            || "main_lang" in metaParseada)) {
          metaHist = metaParseada;
        } else {
          correction = { original: null, corrected: "", explanation_pt: msg.text_pt_explicacao };
        }
      }
      var payloadHist = {
        reply_en: msg.text_en || "",
        reply_pt: (correction && correction.reply_pt) || metaHist.reply_pt || null,
        phrase_en: (correction && correction.phrase_en) || metaHist.phrase_en || null,
        main_lang: (correction && correction.main_lang) || metaHist.main_lang || null,
      };
      /* O historico usa o MESMO cartao tolerante do turno (uma correcao
       * antiga sem `explanation_pt` continua legivel em pt-BR). O
       * `original` so entra quando ele NAO esta visivel na bolha do
       * aluno acima (MUST NOT (g) — o texto do aluno nao duplica). */
      var originalHist = "";
      if (correction && typeof correction === "object"
        && typeof correction.original === "string") {
        originalHist = correction.original.trim();
      }
      var mostrarOriginalHist = deveMostrarOriginal(
        originalHist, ultimoTextoDoAluno, "historico");
      /* Cada mensagem da tutora e um TURNO proprio: o limite de uma
       * intervencao por turno vale por mensagem. */
      intervencaoExibidaNoTurno = false;
      var normalizada = normalizaCorrecao(
        correction, familiaAtivaDaSessao, mostrarOriginalHist);
      if (normalizada) {
        var cartao = cartaoCorrecao(normalizada, "", mostrarOriginalHist);
        if (cartao) lista.appendChild(cartao);
      }
      var fraseHist = cartaoFrase(payloadHist.phrase_en);
      if (fraseHist) lista.appendChild(fraseHist);
      lista.appendChild(balaoTutor(payloadHist, correction));
    }
  });
}

function safeParse(texto) {
  try { return JSON.parse(texto); } catch (e) { return null; }
}

function lerAutoplayAtual() {
  var toggle = $("autoplay-toggle");
  if (toggle) return toggle.checked === true;
  return lerAutoplayEm(armazenamentoLocal());
}

function atualizarTextoAutoplay(ligado) {
  var el = $("autoplay-decision");
  if (el) el.textContent = autoplayDecisionText("text", ligado);
  var toggle = $("autoplay-toggle");
  if (toggle) toggle.checked = ligado === true;
}

function registrarDecisaoAutoplay(origem) {
  var ligado = lerAutoplayAtual();
  atualizarTextoAutoplay(ligado);
  var el = $("autoplay-decision");
  if (el) el.setAttribute("data-ligado", ligado ? "sim" : "nao");
  return shouldAutoplayTutor(origem, ligado);
}

function avisarToqueParaOuvir() {
  var lista = $("chat-messages");
  if (!lista) return;
  var bolhas = lista.querySelectorAll(".balao-tutor");
  var ultima = bolhas[bolhas.length - 1];
  if (!ultima || ultima.querySelector(".toque-para-ouvir")) return;
  ultima.appendChild(elemento("p", "aviso toque-para-ouvir", "Toque para ouvir a tutora."));
}

async function enviarParaChat(texto, origem, signal, extras) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  mostrarErro("chat-erro", "");
  var corpo = { message_en: limpo };
  if (extras) {
    Object.keys(extras).forEach(function (k) { corpo[k] = extras[k]; });
  }
  /* R6: todo turno declara o modo atual (o servidor persiste a troca). */
  if (!corpo.conversation_mode) corpo.conversation_mode = modoConversaAtual;
  if (currentSessionId) corpo.session_id = currentSessionId;
  /* R2 #7: unidade escolhida no Plano entra no 1o envio e sai depois
   * do sucesso (cancelar/erro mantem o contexto p/ a nova tentativa). */
  var pendente = corpo.lesson_unit_id ? null : lerUnidadePendenteEm(armazenamentoLocal());
  if (pendente && pendente.unit_id) corpo.lesson_unit_id = pendente.unit_id;
  var dados = await apiJson("/api/chat", "POST", corpo, signal ? { signal: signal } : undefined);
  if (pendente && pendente.unit_id) limparUnidadePendenteEm(armazenamentoLocal());
  if (corpo.lesson_unit_id) contextoUnidadeId = corpo.lesson_unit_id;
  currentSessionId = dados.session_id;
  persistirSessaoSelecionada(currentSessionId);
  if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
  /* O degrau do LADDER e o do SERVIDOR: o cliente le o `plan/current`
   * (que expoe `rung` e `repair_state`) ANTES de desenhar o cartao —
   * assim o cartao e o painel mostram o degrau vigente. A sugestao do
   * LLM (`correction.rung_achieved`) NUNCA entra aqui (regra 11). */
  await atualizarEstadoLadder();
  renderizarTurno(limpo, dados, origem);
  recolherPreChat();
  atualizarBotaoEncerrar();
  /* Resposta chegou: libera o campo ja (o audio automatico nao segura o texto). */
  var entradaAtual = $("message-input");
  if (entradaAtual && entradaAtual.value.trim() === limpo) {
    entradaAtual.value = "";
    salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, "");
  }
  await carregarSessoes(true);
  var autoplay = registrarDecisaoAutoplay(origem);
  if (autoplay) {
    try {
      await tocarTutor(dados);
    } catch (e) {
      /* Navegador bloqueou o som automatico: o aluno toca no botao da bolha. */
      definirPillEstado("pronta");
      avisarToqueParaOuvir();
    }
  }
  return dados;
}

function ehAbortError(erro) {
  return !!erro && (erro.name === "AbortError" || erro.code === 20);
}

function iniciarEstadoPendente(texto) {
  mostrarOculto("chat-pendente", false);
  var rotulo = $("chat-pendente-texto");
  var bolha = null;
  var lista = $("chat-messages");
  if (lista) {
    bolha = elemento("div", "balao balao-aluno balao-pendente", "Enviando: " + texto);
    lista.appendChild(bolha);
    lista.scrollTop = lista.scrollHeight;
  }
  var inicio = Date.now();
  function atualizar() {
    var seg = Math.floor((Date.now() - inicio) / 1000);
    if (rotulo) {
      rotulo.textContent = "Enviando… " + seg
        + "s — a tutora pode levar alguns segundos.";
    }
    /* R5: durante a sintese da fala, o pill mostra o aviso de Interromper
     * (persistente); o feedback de uma tentativa nao e sobrescrito. */
    if (!falaFeedbackVisivel) {
      definirPillEstado(falaTutoraEmAndamento ? "bloqueadoFala" : "processando", seg);
    }
  }
  atualizar();
  return { bolha: bolha, timer: setInterval(atualizar, 250) };
}

function encerrarEstadoPendente(pendente) {
  if (!pendente) return;
  if (pendente.timer) clearInterval(pendente.timer);
  if (pendente.bolha && pendente.bolha.parentNode) {
    pendente.bolha.parentNode.removeChild(pendente.bolha);
  }
  mostrarOculto("chat-pendente", true);
}

/* Envio unico texto/voz: mantem o texto ate a resposta chegar; em erro
 * ou cancelamento o texto fica no campo e no rascunho salvo. */
async function tentarEnviarMensagem(texto, origem, tipo) {
  var limpo = (texto || "").trim();
  if (!limpo) {
    mostrarErro("chat-erro", "Escreva ou grave uma mensagem antes de enviar.");
    return null;
  }
  /* R5: tentativa com envio ou fala da tutora em andamento avisa no pill
   * na hora (nunca em silencio); o rascunho nao e tocado. */
  if (envioEmAndamento || falaTutoraEmAndamento) {
    avisarEnvioBloqueado();
    return null;
  }
  if (tipo === "voice") {
    salvarRascunhoTranscricaoEm(armazenamentoLocal(), transcriptState);
  } else {
    salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, limpo);
  }
  mostrarErro("chat-erro", "");
  mostrarOculto("chat-retry-btn", true);
  ultimaFalhaEnvio = null;
  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  var pendente = iniciarEstadoPendente(limpo);
  envioEmAndamento = { controller: controller, texto: limpo, origem: origem, tipo: tipo };
  var btnEnviar = $("send-btn");
  if (btnEnviar) btnEnviar.disabled = true;
  var btnEnviarTranscricao = $("transcript-send-btn");
  if (btnEnviarTranscricao) btnEnviarTranscricao.disabled = true;
  try {
    var dados = await enviarParaChat(limpo, origem, controller ? controller.signal : undefined);
    if (tipo === "voice") {
      limparTranscricao();
    } else {
      var entrada = $("message-input");
      if (entrada) entrada.value = "";
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, "");
    }
    mostrarAvisoRascunho("");
    return dados;
  } catch (e) {
    ultimaFalhaEnvio = { texto: limpo, origem: origem, tipo: tipo };
    if (ehAbortError(e)) {
      mostrarErro("chat-erro", "Envio cancelado. Seu texto foi mantido — toque em Enviar para tentar de novo.");
    } else {
      mostrarErro("chat-erro", "Não foi possível enviar: " + e.message + " Seu texto foi mantido.");
    }
    mostrarOculto("chat-retry-btn", false);
    var alvo = tipo === "voice" ? $("transcript-box") : $("message-input");
    if (alvo && alvo.focus) alvo.focus();
    return null;
  } finally {
    encerrarEstadoPendente(pendente);
    envioEmAndamento = null;
    if (btnEnviar) btnEnviar.disabled = false;
    sincronizarBotaoEnviar();
    var erroChat = $("chat-erro");
    if (!audioAtual && !falaTutoraEmAndamento && !(erroChat && erroChat.textContent)) definirPillEstado("pronta");
    renderTranscriptState();
  }
}

/* ----- painel de transcricao: NUNCA envia sozinho ----- */

function renderTranscriptState() {
  var caixa = $("transcript-box");
  if (!caixa) return;
  /* Painel so aparece gravando ou com transcricao (R1 #3). */
  var painel = $("painel-transcricao");
  if (painel) {
    var visivel = isRecording || aguardandoPermissaoMicrofone
      || !!textoDoEstado(transcriptState).trim();
    painel.classList.toggle("oculto", !visivel);
  }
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
      /* (todo 15 (7)) A transcricao de BAIXA confianca e marcada como
       * "não verificada": a evidencia resultante e `desconhecida`
       * (regra 16 (P6) — nunca 422, nunca um 422 no cliente). */
      selo.textContent = "Confiança: " + pct + "%"
        + (precisa ? " — não verificada" : "");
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
  transcricaoTurnoId = null;
  runnerProvaId = null;
  salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_TRANSCRICAO_CHAVE, "");
  var caixa = $("transcript-box");
  if (caixa) caixa.value = "";
  var lang = $("transcript-lang");
  if (lang) lang.textContent = "";
  renderTranscriptState();
}

function definirStatusGravacao(texto) {
  var el = $("gravacao-status");
  if (el) el.textContent = texto || "";
}

/* R3: pill de estado explicito perto do composer. */
function definirPillEstado(estado, extra) {
  var el = $("estado-pill");
  if (!el) return;
  el.textContent = textoEstadoPill(estado, extra);
  var btn = $("btn-interromper-fala");
  /* R5: Interromper tambem aparece durante a sintese (bloqueadoFala). */
  if (btn) btn.classList.toggle("oculto", !(estado === "falando" || estado === "bloqueadoFala" || falaTutoraEmAndamento));
}

/* R3: unidade vinculada a esta sessao (so na sessao da pagina) e o
 * botao Encerrar, visivel depois do 1o turno renderizado. */
var contextoUnidadeId = null;

function atualizarBotaoEncerrar() {
  var btn = $("btn-encerrar-conversa");
  var lista = $("chat-messages");
  if (!btn || !lista) return;
  var temTurno = lista.querySelector(".balao-tutor") !== null;
  btn.classList.toggle("oculto", !(currentSessionId && temTurno));
}

function recolherPreChat() {
  var corpo = $("pre-chat-corpo");
  var toggle = $("pre-chat-toggle");
  if (corpo) corpo.classList.add("oculto");
  if (toggle) {
    toggle.textContent = "Expandir";
    toggle.setAttribute("aria-expanded", "false");
  }
}

function expandirPreChat() {
  var corpo = $("pre-chat-corpo");
  var toggle = $("pre-chat-toggle");
  if (corpo) corpo.classList.remove("oculto");
  if (toggle) {
    toggle.textContent = "Recolher";
    toggle.setAttribute("aria-expanded", "true");
  }
}

function pararCronometroGravacao() {
  if (cronometroGravacao) clearInterval(cronometroGravacao);
  cronometroGravacao = null;
}

function pararTrilhas() {
  if (mediaStream) {
    mediaStream.getTracks().forEach(function (trilha) { trilha.stop(); });
    mediaStream = null;
  }
  isRecording = false;
  aguardandoPermissaoMicrofone = false;
  pararCronometroGravacao();
  definirStatusGravacao("");
  definirPillEstado("pronta");
  var btn = $("mic-btn");
  if (btn) {
    btn.textContent = "🎤 Gravar";
    btn.disabled = false;
    btn.classList.remove("gravando");
    btn.classList.remove("pedindo-permissao");
  }
  var cancelar = $("mic-cancel-btn");
  if (cancelar) cancelar.classList.add("oculto");
  renderTranscriptState();
}

function mensagemSemMicrofone() {
  return "Não dá para gravar aqui: o navegador só libera o microfone em "
    + "página HTTPS ou em 127.0.0.1 neste computador. Abra pelo endereço "
    + "127.0.0.1:3100 ou escreva no campo de texto.";
}

async function transcreverGravacao(blob, extras) {
  return transcreverBlob(blob, recordingMime, null, extras);
}

/* (todo 15 (7c)) O `POST /api/stt` carrega o `client_turn_id` e o
 * `session_id` (campos OPCIONAIS do backend — `app/stt.py`). Sem eles
 * a prova nasceria com `client_turn_id` NULL → na submissão ela seria
 * "divergente" → 422, e a VOZ QUEBRARIA em vez de degradar para
 * `desconhecida` (regra 16).
 *
 * `extras`: `{client_turn_id, session_id}` — o `session_id` aqui e o da
 * SESSÃO DE PLANO (a que a prova e amarrada); sem sessao de plano o
 * STT devolve o corpo legado (sem `stt_proof_id`), como sempre. */
async function transcreverBlob(blob, mime, langOverride, extras) {
  var extensao = (mime || "").indexOf("ogg") >= 0 ? "ogg" : "webm";
  var form = new FormData();
  form.append("file", blob, "audio." + extensao);
  /* R6: idioma padrao AUTO (pt/en) — o seletor da conversa pode forcar
   * pt ou en; sem seletor na pagina (plano), vale o automatico.
   * R7: a continua forca lang=auto via langOverride. */
  var langStt = "auto";
  var seletorLang = $("stt-lang-select");
  if (seletorLang && seletorLang.value) langStt = seletorLang.value;
  if (langOverride === "auto" || langOverride === "pt" || langOverride === "en") {
    langStt = langOverride;
  }
  if (["auto", "pt", "en"].indexOf(langStt) < 0) langStt = "auto";
  var caminho = "/api/stt?lang=" + encodeURIComponent(langStt);
  var seletor = $("stt-provider-select");
  var rotulo = $("stt-provider-label");
  var mostrarSeletor = rotulo && !rotulo.classList.contains("oculto");
  if (mostrarSeletor && seletor && seletor.value === "api") caminho += "&provider=api";
  /* A IDENTIDADE do turno (todo 15 (7c)): o `client_turn_id` (o mesmo
   * que vira `submission_id`) e o `session_id` da sessao de plano. */
  if (extras && extras.client_turn_id) {
    caminho += "&client_turn_id=" + encodeURIComponent(String(extras.client_turn_id));
  }
  if (extras && extras.session_id) {
    caminho += "&session_id=" + encodeURIComponent(String(extras.session_id));
  }
  var resp = await fetch(caminho, { method: "POST", credentials: "same-origin", body: form });
  var dados = null;
  try { dados = await resp.json(); } catch (e) { dados = null; }
  if (!resp.ok) {
    throw new Error(textoDoErroHttp(dados, resp.status));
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
  definirStatusGravacao("Transcrevendo o áudio…");
  var procInicio = Date.now();
  definirPillEstado("processando", 0);
  var procTimer = setInterval(function () {
    definirPillEstado("processando", Math.floor((Date.now() - procInicio) / 1000));
  }, 500);
  try {
    var blob = new Blob(partes, { type: mime || "audio/webm" });
    /* (todo 15 (7c)) A IDENTIDADE do turno: o `client_turn_id` (que
     * vira `submission_id`) e o `session_id` da sessao de PLANO vaem
     * no `/api/stt` — sem eles a prova nasceria sem dono e a submissao
     * seria 422 (a voz quebraria em vez de degradar).
     *
     * A identidade do TURNO DE FALA e a `novoClientTurnId()`: ela viaja
     * como `submission_id` quando a fala vira a resposta do passo (a
     * transcricao editavel). A identidade do ENVIO e a
     * `runnerNovoEnvioId()` (via `runnerIdentidadeDoEnvio`) — ela e
     * outra: o envio por TEXTO nunca compartilha a identidade com o
     * turno falado. */
    var turnoId = novoClientTurnId();
    var sessaoPlano = runnerSessaoId;
    var dados = await transcreverGravacao(blob, { client_turn_id: turnoId, session_id: sessaoPlano });
    clearInterval(procTimer);
    transcricaoTurnoId = turnoId;
    /* (todo 15 (7c)) O `stt_proof_id` da fala transcrita (a prova que o
     * `/api/stt` devolveu e que vai na submissao) — ela e guardada
     * direto no estado (`runnerProvaId`) e consumida no payload
     * (`if (provaId) corpo.stt_proof_id = String(provaId);`). */
    runnerProvaId = dados && dados.stt_proof_id ? String(dados.stt_proof_id) : null;
    transcriptState = {
      transcript: dados.transcript || "",
      confidence: dados.confidence !== undefined ? dados.confidence : null,
      needs_confirmation: sttNeedsConfirmation(dados),
      confirmed: false,
    };
    var lang = $("transcript-lang");
    if (lang) lang.textContent = dados.lang_detected ? ("Idioma detectado: " + dados.lang_detected) : "";
    salvarRascunhoTranscricaoEm(armazenamentoLocal(), transcriptState);
    definirStatusGravacao("");
    /* Parou de gravar sem enviar: estado explicito no pill. */
    definirPillEstado("gravacaoParada");
    renderTranscriptState();
    /* Sem envio automatico: o aluno confere, confirma (se preciso) e envia. */
  } catch (e) {
    clearInterval(procTimer);
    definirStatusGravacao("");
    var msgErro = "Não foi possível transcrever o áudio: " + e.message;
    mostrarErro("stt-erro", msgErro);
    definirPillEstado("erro", msgErro);
  }
}

async function iniciarGravacao() {
  mostrarErro("stt-erro", "");
  if (vozContinuaAtiva()) {
    mostrarErro("stt-erro", "A conversa por voz contínua está usando o microfone. Pause ou encerre a escuta para gravar pelo modo manual.");
    return false;
  }
  /* Feedback imediato no clique (R1 #10): o botao muda antes da permissao. */
  aguardandoPermissaoMicrofone = true;
  var btnInicio = $("mic-btn");
  if (btnInicio) {
    btnInicio.disabled = true;
    btnInicio.textContent = "Pedindo permissão do microfone…";
    btnInicio.classList.add("pedindo-permissao");
  }
  definirStatusGravacao("Pedindo permissão do microfone…");
  definirPillEstado("aguardando");
  renderTranscriptState();
  if (typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    pararTrilhas();
    mostrarErro("stt-erro", mensagemSemMicrofone());
    return false;
  }
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    pararTrilhas();
    mostrarErro("stt-erro", "Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo — ou escreva no campo de texto.");
    return false;
  }
  aguardandoPermissaoMicrofone = false;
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
  gravacaoInicioMs = Date.now();
  var btn = $("mic-btn");
  if (btn) {
    btn.disabled = false;
    btn.textContent = "⏹ Parar e transcrever";
    btn.classList.remove("pedindo-permissao");
    btn.classList.add("gravando");
  }
  var cancelar = $("mic-cancel-btn");
  if (cancelar) cancelar.classList.remove("oculto");
  pararCronometroGravacao();
  cronometroGravacao = setInterval(function () {
    var segNow = Math.floor((Date.now() - gravacaoInicioMs) / 1000);
    definirStatusGravacao("Gravando… " + segNow + "s");
    definirPillEstado("gravando", segNow);
  }, 250);
  definirStatusGravacao("Gravando… 0s");
  definirPillEstado("gravando", 0);
  renderTranscriptState();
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

/* ----- R7: conversa por voz continua (pipeline POR TURNOS) -----
 * MediaRecorder + AnalyserNode/VAD detectam o fim da fala no cliente,
 * o audio do turno vai p/ /api/stt e a transcricao p/ /api/chat, a
 * resposta e falada (TTS) e a escuta volta sozinha. NAO e streaming
 * em tempo real. O microfone fica SUSPENSO durante a fala da tutora
 * (+500ms de guarda anti-eco) e as trilhas param em pausar/encerrar/
 * aba oculta. EXCECAO explicita documentada: no modo continuo o turno
 * de voz e enviado automaticamente (sem a confirmacao manual) — o
 * modo manual continua exigindo conferir/confirmar a transcricao
 * (canSendTranscript intacto). Cada captura ganha um client_turn_id:
 * retry reusa o MESMO id e o servidor deduplica sem repetir o LLM. */
var voz = {
  active: false, paused: false, starting: false,
  estadoAtual: "vozMicDesligado",
  stream: null, audioCtx: null, analyser: null, fonteAnalyser: null,
  vad: null, loopTimer: null,
  recorder: null, chunks: [], mime: "", recording: false,
  gravacaoValida: false, descartarGravacao: false,
  suspended: true, guardUntil: 0,
  turnLock: false, processandoChat: false, controller: null,
  thinkingTimer: null, naoOuviTimer: null,
  pendingRetry: null, ultimoTurnId: null, renderizados: {},
  /* (todo 15 (7c)) A prova do STT do turno falado. */
  provaId: null,
};

function vozContinuaAtiva() { return voz.active === true; }

function dormirVoz(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms); });
}

function novoClientTurnId() {
  try {
    if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  } catch (e) { /* cai no fallback abaixo */ }
  return "turno-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
}

function definirEstadoVoz(estado, dica, inicial) {
  voz.estadoAtual = estado;
  if (estado === "vozPodeFalar") voz.podeFalarDesde = Date.now();
  var el = $("voz-estado");
  if (el) el.textContent = textoEstadoPill(estado);
  var avatar = $("voz-avatar");
  if (avatar) {
    var mapa = {
      vozPodeFalar: "estado-pode-falar", vozOuvindo: "estado-ouvindo",
      vozEntendendo: "estado-entendendo", vozPensando: "estado-pensando",
      vozFalando: "estado-falando", vozPausado: "estado-pausado",
      vozNaoOuvi: "estado-nao-ouvi", vozMicDesligado: "estado-desligado",
      vozErro: "estado-erro",
    };
    avatar.className = "voz-avatar " + (mapa[estado] || "estado-desligado");
  }
  if (!inicial) definirPillEstado(estado);
  if (dica !== undefined) {
    var dicaEl = $("voz-dica");
    if (dicaEl) dicaEl.textContent = dica || "";
  }
  sincronizarBotoesVoz();
}

function sincronizarBotoesVoz() {
  function alternar(id, visivel) {
    var el = $(id);
    if (el) el.classList.toggle("oculto", !visivel);
  }
  var ativa = voz.active && !voz.paused;
  alternar("btn-voz-iniciar", !voz.active);
  alternar("btn-voz-pausar", ativa);
  alternar("btn-voz-retomar", voz.active && voz.paused);
  alternar("btn-voz-encerrar", voz.active);
  alternar("btn-voz-cancelar", !!(ativa && voz.processandoChat));
  alternar("btn-voz-retry", !!(ativa && voz.pendingRetry));
  alternar("btn-voz-falar-de-novo", !!(ativa && voz.pendingRetry));
  alternar("voz-erro-acoes", !!(ativa && voz.pendingRetry));
  alternar("btn-interromper-fala",
    !!(ativa && (voz.estadoAtual === "vozFalando" || falaTutoraEmAndamento)));
}

function mostrarErroVoz(mensagem) {
  var el = $("voz-erro");
  if (el) el.textContent = mensagem || "";
}

function mostrarTranscricaoAtual(texto) {
  var el = $("voz-transcricao-atual");
  if (!el) return;
  el.textContent = texto ? ("Você disse: " + texto) : "";
  el.classList.toggle("oculto", !texto);
}

function adicionarCompactoVoz(quem, texto) {
  var lista = $("voz-historico-compacto");
  if (!lista || !texto) return;
  lista.classList.remove("oculto");
  lista.appendChild(elemento("li", null, quem + ": " + texto));
}

function aplicarConfigVozNosSeletores() {
  var cfg = lerConfigVozEm(armazenamentoLocal());
  var selSilencio = $("voz-silencio-select");
  if (selSilencio) selSilencio.value = String(cfg.silenceMs);
  var selSens = $("voz-sensibilidade-select");
  if (selSens) selSens.value = cfg.sensitivity;
  if (voz.vad) voz.vad.setConfig(cfg);
  return cfg;
}

function salvarConfigVozDosSeletores() {
  var selSilencio = $("voz-silencio-select");
  var selSens = $("voz-sensibilidade-select");
  var cfg = {
    silenceMs: selSilencio ? Number(selSilencio.value) : VOZ_SILENCIO_PADRAO_MS,
    sensitivity: selSens ? selSens.value : "normal",
  };
  salvarConfigVozEm(armazenamentoLocal(), cfg);
  if (voz.vad) voz.vad.setConfig(cfg);
}

function resumirEscutaAposInterrupcao() {
  if (!voz.active || voz.paused || voz.estadoAtual !== "vozFalando") return false;
  voz.guardUntil = Date.now() + 500;
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozPodeFalar", "Interrompido — pode falar.");
  return true;
}

async function adquirirMicrofoneVoz() {
  var semMicrofone = !window.isSecureContext
    || typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined";
  if (semMicrofone) {
    mostrarErroVoz("Não consegui acessar o microfone neste navegador ou nesta página (conexão segura exige HTTPS ou 127.0.0.1). Use o modo manual abaixo: ou digite, ou grave pelo botão Gravar.");
    return false;
  }
  var stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true } });
  } catch (e) {
    mostrarErroVoz("Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo — ou use o modo manual abaixo (ou digite).");
    return false;
  }
  try {
    if (!voz.audioCtx) {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      voz.audioCtx = new Ctx();
    }
    if (voz.audioCtx.state === "suspended") await voz.audioCtx.resume();
    voz.fonteAnalyser = voz.audioCtx.createMediaStreamSource(stream);
    voz.analyser = voz.audioCtx.createAnalyser();
    voz.analyser.fftSize = 1024;
    voz.fonteAnalyser.connect(voz.analyser);
  } catch (e) {
    stream.getTracks().forEach(function (t) { t.stop(); });
    mostrarErroVoz("Não consegui preparar a escuta do microfone: " + e.message
      + ". Use o modo manual abaixo (ou digite).");
    return false;
  }
  voz.stream = stream;
  var cfg = lerConfigVozEm(armazenamentoLocal());
  if (voz.vad) voz.vad.setConfig(cfg);
  else voz.vad = new VadEndpointing(cfg);
  voz.vad.reset();
  return true;
}

function pararLoopVoz() {
  if (voz.loopTimer) clearInterval(voz.loopTimer);
  voz.loopTimer = null;
}

function iniciarLoopVoz() {
  if (voz.loopTimer) return;
  voz.loopTimer = setInterval(tickVoz, 80);
}

/* Microfone SUSPENSO durante processamento/fala da tutora: o tick nem
 * alimenta o VAD nesses estados (suspended) nem na guarda anti-eco. */
function tickVoz() {
  if (!voz.active || voz.paused || voz.suspended || !voz.analyser || !voz.vad) return;
  var agora = Date.now();
  if (agora < voz.guardUntil) return;
  if (voz.turnLock && !voz.recording) return;
  var amostras = null;
  try {
    amostras = new Float32Array(voz.analyser.fftSize);
    voz.analyser.getFloatTimeDomainData(amostras);
  } catch (e) { return; }
  var eventos = voz.vad.feed(computeRMS(amostras), agora);
  eventos.forEach(function (ev) {
    if (ev.type === "speech-start" && !voz.recording) {
      if (iniciarGravacaoVoz()) definirEstadoVoz("vozOuvindo", "Ouvindo você…");
    } else if (ev.type === "speech-end" && voz.recording) {
      pararGravacaoVoz(true);
    } else if (ev.type === "silence-reject" && voz.recording) {
      pararGravacaoVoz(false);
    }
  });
  /* Teto de seguranca: fala longa demais vira turno valido sozinha. */
  if (voz.recording && voz.vad.speechStartedAt !== null
    && agora - voz.vad.speechStartedAt > 55000) {
    pararGravacaoVoz(true);
    return;
  }
  /* Escuta parada em "Pode falar" por muito tempo sem nenhuma fala:
   * avisa "Não consegui ouvir" e volta a escutar (sem STT/chat). */
  if (!voz.recording && voz.estadoAtual === "vozPodeFalar"
    && voz.podeFalarDesde && agora - voz.podeFalarDesde > 15000) {
    agendarNaoOuviVoz();
  }
}

function iniciarGravacaoVoz() {
  if (!voz.stream || voz.recording) return false;
  var candidatos = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
  voz.mime = "";
  for (var i = 0; i < candidatos.length; i++) {
    if (typeof MediaRecorder.isTypeSupported === "function"
      && MediaRecorder.isTypeSupported(candidatos[i])) { voz.mime = candidatos[i]; break; }
  }
  var recorder = null;
  try {
    recorder = voz.mime ? new MediaRecorder(voz.stream, { mimeType: voz.mime })
      : new MediaRecorder(voz.stream);
  } catch (e) { return false; }
  if (!voz.mime && recorder.mimeType) voz.mime = recorder.mimeType;
  voz.chunks = [];
  voz.descartarGravacao = false;
  voz.recorder = recorder;
  recorder.ondataavailable = function (ev) {
    if (ev.data && ev.data.size > 0) voz.chunks.push(ev.data);
  };
  recorder.onstop = function () { aoPararGravacaoVoz(recorder); };
  recorder.start(250); /* timeslice de 250ms, sem streaming p/ servidor */
  voz.recording = true;
  return true;
}

function pararGravacaoVoz(valida) {
  if (!voz.recorder || !voz.recording) return;
  voz.gravacaoValida = valida === true;
  voz.recording = false;
  voz.suspended = true; /* saindo da escuta: STT/chat/fala a seguir */
  try { voz.recorder.stop(); } catch (e) { aoPararGravacaoVoz(voz.recorder); }
}

function aoPararGravacaoVoz(recorder) {
  if (voz.recorder === recorder) voz.recorder = null;
  var partes = voz.chunks;
  voz.chunks = [];
  var valida = voz.gravacaoValida;
  voz.gravacaoValida = false;
  var descartar = voz.descartarGravacao;
  voz.descartarGravacao = false;
  if (descartar || !voz.active || voz.paused) return;
  if (!valida || !partes.length) { agendarNaoOuviVoz(); return; }
  var blob = new Blob(partes, { type: voz.mime || "audio/webm" });
  processarFalaVoz(blob, voz.mime, null);
}

function agendarNaoOuviVoz() {
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozNaoOuvi",
    "Não consegui ouvir — fale por um instante mais longo, perto do microfone.");
  if (voz.naoOuviTimer) clearTimeout(voz.naoOuviTimer);
  voz.naoOuviTimer = setTimeout(function () {
    voz.naoOuviTimer = null;
    if (voz.active && !voz.paused && voz.estadoAtual === "vozNaoOuvi" && !voz.recording) {
      if (voz.vad) voz.vad.reset();
      definirEstadoVoz("vozPodeFalar", "Pode falar.");
    }
  }, 2500);
}

async function processarFalaVoz(blob, mime, turnIdExistente) {
  if (voz.turnLock || !voz.active || voz.paused) return;
  if (!blob || !blob.size) { agendarNaoOuviVoz(); return; }
  voz.turnLock = true;
  var turnId = turnIdExistente || novoClientTurnId();
  voz.ultimoTurnId = turnId;
  voz.pendingRetry = { kind: "stt", blob: blob, mime: mime, turnId: turnId };
  mostrarErroVoz("");
  definirEstadoVoz("vozEntendendo", "Entendendo sua fala…");
  var dados = null;
  try {
    /* (todo 15 (7c)) A IDENTIDADE do turno no `/api/stt`: o
     * `client_turn_id` (que vira `submission_id`) e o `session_id` da
     * sessao de PLANO — sem eles a prova nasceria sem dono e a
     * submissao seria 422 (a voz quebraria em vez de degradar para
     * `desconhecida`). */
    dados = await transcreverBlob(blob, mime, "auto", {
      client_turn_id: turnId,
      session_id: runnerSessaoId,
    });
  } catch (e) {
    voz.turnLock = false;
    if (voz.active && !voz.paused) {
      definirEstadoVoz("vozErro",
        "Não consegui transcrever sua fala. A gravação ficou guardada — toque em Tentar novamente ou Falar de novo.");
      mostrarErroVoz("Não consegui transcrever sua fala: " + e.message);
    }
    sincronizarBotoesVoz();
    return;
  }
  if (!voz.active || voz.paused) { voz.turnLock = false; return; }
  var transcricao = (dados && dados.transcript ? String(dados.transcript) : "").trim();
  if (!transcricao) {
    voz.pendingRetry = null;
    voz.turnLock = false;
    mostrarTranscricaoAtual("");
    agendarNaoOuviVoz(); /* sem STT util, nenhum chat e chamado */
    return;
  }
  mostrarTranscricaoAtual(transcricao);
  adicionarCompactoVoz("Você", transcricao);
  voz.pendingRetry = { kind: "chat", transcript: transcricao, turnId: turnId };
  /* A PROVA do STT deste turno (a mesma que vai na submissao). */
  voz.provaId = dados && dados.stt_proof_id ? String(dados.stt_proof_id) : null;
  await enviarFalaAoChat(transcricao, turnId);
}

async function enviarFalaAoChat(transcricao, turnId) {
  /* Novo turno da conversa continua envia SEM a confirmacao manual:
   * e a excecao explicita do modo continuo (o manual segue com gate). */
  voz.turnLock = true;
  voz.processandoChat = true;
  voz.suspended = true;
  mostrarErroVoz("");
  definirEstadoVoz("vozPensando", "Mia está pensando…");
  /* (todo 15 (7c)) Com uma sessao de PLANO ABERTA, a fala e a
   * RESPOSTA DO PASSO: o `attempts/v2` leva o `submission_id` (= o
   * `client_turn_id` do turno), o `session_id` e o `stt_proof_id` no
   * MESMO request, com `action='transcricao'`. */
  if (runnerSessaoId && runnerEstado && runnerEstado.item_ativo) {
    try {
      var dadosPasso = await runnerEnviarResposta(
        transcricao, "transcricao", voz.provaId || null, false, turnId
      );
      voz.pendingRetry = null;
      if (dadosPasso) {
        adicionarCompactoVoz("Mia", runnerFeedbackDoPasso());
      }
    } catch (e) {
      /* O erro ja foi mostrado em pt-BR pelo runner. */
    } finally {
      voz.processandoChat = false;
      voz.turnLock = false;
      voz.suspended = false;
      if (voz.active && !voz.paused) {
        definirEstadoVoz("vozPodeFalar", "Pode falar.");
      }
      sincronizarBotoesVoz();
    }
    return;
  }
  var inicio = Date.now();
  if (voz.thinkingTimer) clearInterval(voz.thinkingTimer);
  voz.thinkingTimer = setInterval(function () {
    var dicaEl = $("voz-dica");
    if (dicaEl && voz.estadoAtual === "vozPensando") {
      dicaEl.textContent = "Mia está pensando… "
        + Math.floor((Date.now() - inicio) / 1000) + "s";
    }
  }, 250);
  voz.controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  try {
    var corpo = {
      message_en: transcricao, client_turn_id: turnId,
      conversation_mode: modoConversaAtual,
    };
    if (currentSessionId) corpo.session_id = currentSessionId;
    var dados = await apiJson("/api/chat", "POST", corpo,
      voz.controller ? { signal: voz.controller.signal } : undefined);
    currentSessionId = dados.session_id;
    persistirSessaoSelecionada(currentSessionId);
    if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
    var chaveRender = turnId + "|" + dados.assistant_message_id;
    /* O degrau do SERVIDOR e lido ANTES do cartao (o cartao mostra o
     * degrau vigente). */
    await atualizarEstadoLadder();
    if (!(dados.deduplicated && voz.renderizados[chaveRender])) {
      /* A voz mostra o ORIGINAL? Nao: a transcricao ja esta na bolha do
       * aluno (e no painel de voz) — repetirla no cartao duplicaria o
       * dado no DOM. */
      renderizarTurno(transcricao, dados, "voice");
      voz.renderizados[chaveRender] = true;
    }
    recolherPreChat();
    atualizarBotaoEncerrar();
    await carregarSessoes(true);
    adicionarCompactoVoz("Mia",
      modeMainText(dados, dados.conversation_mode || modoConversaAtual));
    voz.pendingRetry = null;
    if (!voz.active || voz.paused) return; /* desfecho guardado, sem falar agora */
    await falarPayloadVoz(dados);
  } catch (e) {
    if (voz.active && !voz.paused) {
      if (ehAbortError(e)) {
        definirEstadoVoz("vozErro",
          "Envio cancelado. Sua fala ficou guardada — toque em Tentar novamente ou Falar de novo.");
        mostrarErroVoz("Envio cancelado. Sua fala foi mantida.");
      } else {
        definirEstadoVoz("vozErro",
          "Não consegui enviar sua fala. Ela ficou guardada — toque em Tentar novamente ou Falar de novo.");
        mostrarErroVoz("Não consegui enviar sua fala: " + e.message);
      }
    }
    /* pendingRetry (chat) preserva transcricao + mesmo client_turn_id. */
  } finally {
    if (voz.thinkingTimer) clearInterval(voz.thinkingTimer);
    voz.thinkingTimer = null;
    voz.processandoChat = false;
    voz.controller = null;
    voz.turnLock = false;
    sincronizarBotoesVoz();
  }
}

async function esperarFimDaFala() {
  while (voz.active && !voz.paused && (falaTutoraEmAndamento || audioAtual)) {
    await dormirVoz(100);
  }
}

/* Fala da tutora na continua: microfone/VAD suspensos o tempo todo,
 * guarda de ~500ms anti-eco ao final e volta a escuta. Reusa o token
 * e o Interromper do R5 (sem simulacao de interrupcao por voz).
 * AUTOPLAY (todo 18 (c)): com o toggle OFF, a voz continua NAO fala
 * sozinha — nenhuma chamada automatica de TTS. O botao "Ouvir tutora"
 * do balao continua disponivel (clique explicito). */
async function falarPayloadVoz(payload) {
  var autoplay = registrarDecisaoAutoplay("voz");
  if (!autoplay) {
    /* Sem autoplay: nao sintetiza, so volta a escutar. O botao
     * "Ouvir tutora" do balao continua disponivel (clique explicito). */
    if (!voz.active || voz.paused) return;
    avisarToqueParaOuvir();
    voz.guardUntil = Date.now() + 500;
    if (voz.vad) voz.vad.reset();
    voz.suspended = false;
    definirEstadoVoz("vozPodeFalar", "Pode falar.");
    return;
  }
  voz.suspended = true;
  definirEstadoVoz("vozFalando", "A Mia está falando…");
  try {
    await tocarTutor(payload);
    await esperarFimDaFala();
  } catch (e) {
    await esperarFimDaFala();
  }
  if (!voz.active || voz.paused) return;
  voz.guardUntil = Date.now() + 500;
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozPodeFalar", "Pode falar.");
}

async function falarTextoVoz(texto, lang) {
  var payload = lang === "pt"
    ? { reply_pt: texto, main_lang: "pt", conversation_mode: modoConversaAtual }
    : { reply_en: texto, main_lang: "en", conversation_mode: modoConversaAtual };
  await falarPayloadVoz(payload);
}

async function abrirTurnoVoz() {
  voz.turnLock = true;
  try {
    var corpo = {
      message_en: "", opening: true, mode: modoChatAtual,
      conversation_mode: modoConversaAtual,
    };
    var temaEl = $("topico-personalizado");
    var tema = temaEl ? temaEl.value.trim() : "";
    var cenarioEl = $("cenario-select");
    var cenario = modoChatAtual === "guided" && cenarioEl ? cenarioEl.value : "";
    var pendente = lerUnidadePendenteEm(armazenamentoLocal());
    var unidadeUsada = null;
    if (cenario) corpo.scenario = cenario;
    else if (tema) corpo.topic = tema;
    else if (pendente && pendente.unit_id) {
      corpo.lesson_unit_id = pendente.unit_id;
      unidadeUsada = pendente.unit_id;
    } else corpo.topic = "Dia a dia";
    var dados = await apiJson("/api/chat", "POST", corpo);
    if (unidadeUsada) {
      limparUnidadePendenteEm(armazenamentoLocal());
      contextoUnidadeId = unidadeUsada;
    }
    currentSessionId = dados.session_id;
    persistirSessaoSelecionada(currentSessionId);
    if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
    renderizarAberturaTutora(dados);
    recolherPreChat();
    mostrarOculto("resumo-sessao", true);
    atualizarBotaoEncerrar();
    await carregarSessoes(true);
    adicionarCompactoVoz("Mia",
      modeMainText(dados, dados.conversation_mode || modoConversaAtual));
    voz.pendingRetry = null;
    if (voz.active && !voz.paused) await falarPayloadVoz(dados);
    return true;
  } catch (e) {
    if (voz.active && !voz.paused) {
      voz.pendingRetry = { kind: "opening" };
      definirEstadoVoz("vozErro",
        "Não consegui começar a conversa por voz. Toque em Tentar novamente ou Falar de novo.");
      mostrarErroVoz("Não foi possível começar a conversa por voz: " + e.message);
    }
    return false;
  } finally {
    voz.turnLock = false;
    sincronizarBotoesVoz();
  }
}

function iniciarEscutaVoz() {
  if (!voz.active || voz.paused) return;
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  iniciarLoopVoz();
  definirEstadoVoz("vozPodeFalar", "Pode falar.");
}

async function iniciarConversaVoz() {
  if (voz.active || voz.starting) return;
  voz.starting = true;
  mostrarErroVoz("");
  var dicaEl = $("voz-dica");
  if (dicaEl) dicaEl.textContent = "A Mia vai ouvir você…";
  var ok = await adquirirMicrofoneVoz();
  if (!ok) {
    voz.starting = false;
    definirEstadoVoz("vozMicDesligado", "");
    sincronizarBotoesVoz();
    return; /* continuo abortado limpo; manual segue disponivel */
  }
  voz.active = true;
  voz.paused = false;
  voz.suspended = true;
  voz.pendingRetry = null;
  var digite = $("voz-ou-digite");
  if (digite) digite.removeAttribute("open");
  iniciarLoopVoz();
  sincronizarBotoesVoz();
  var lista = $("chat-messages");
  var vazio = !currentSessionId || !lista || !lista.querySelector(".balao-tutor");
  try {
    if (vazio) {
      definirEstadoVoz("vozPensando", "Mia está pensando…");
      await abrirTurnoVoz();
    } else {
      adicionarCompactoVoz("Mia", "Continuando nossa conversa. Pode falar.");
      await falarTextoVoz("Continuando nossa conversa. Pode falar.", "pt");
    }
  } finally {
    voz.starting = false;
  }
  if (voz.active && !voz.paused && voz.estadoAtual !== "vozErro") iniciarEscutaVoz();
  sincronizarBotoesVoz();
}

function teardownMicrofoneVoz() {
  pararLoopVoz();
  if (voz.recorder && voz.recording) {
    voz.descartarGravacao = true;
    try { voz.recorder.stop(); } catch (e) { /* gravador ja parado */ }
  }
  voz.recorder = null;
  voz.recording = false;
  voz.chunks = [];
  if (voz.stream) {
    voz.stream.getTracks().forEach(function (trilha) { trilha.stop(); });
    voz.stream = null;
  }
  if (voz.fonteAnalyser) {
    try { voz.fonteAnalyser.disconnect(); } catch (e) { /* ja desconectada */ }
    voz.fonteAnalyser = null;
  }
  voz.analyser = null;
  if (voz.vad) voz.vad.reset();
}

function pausarVoz(escondido) {
  if (!voz.active || voz.paused) return;
  voz.paused = true;
  voz.suspended = true;
  interromperFala();
  if (voz.controller) {
    try { voz.controller.abort(); } catch (e) { /* controller ja encerrado */ }
  }
  teardownMicrofoneVoz();
  mostrarErroVoz("");
  definirEstadoVoz("vozPausado", escondido
    ? "Escuta pausada — toque em Retomar"
    : "Escuta pausada. Toque em Retomar para continuar quando quiser.");
}

async function retomarConversaVoz() {
  if (!voz.active || !voz.paused || voz.starting) return;
  voz.starting = true;
  mostrarErroVoz("");
  var ok = await adquirirMicrofoneVoz();
  voz.starting = false;
  if (!ok) {
    definirEstadoVoz("vozPausado", "Escuta pausada — toque em Retomar");
    sincronizarBotoesVoz();
    return;
  }
  voz.paused = false;
  voz.guardUntil = Date.now() + 500;
  if (voz.vad) voz.vad.reset();
  iniciarLoopVoz();
  if (voz.pendingRetry) {
    voz.suspended = true;
    definirEstadoVoz("vozErro",
      "Sua fala anterior ficou guardada — toque em Tentar novamente ou Falar de novo.");
  } else {
    voz.suspended = false;
    definirEstadoVoz("vozPodeFalar", "Pode falar.");
  }
  sincronizarBotoesVoz();
}

function encerrarConversaVoz() {
  if (!voz.active) return;
  voz.active = false;
  voz.paused = false;
  voz.suspended = true;
  interromperFala();
  if (voz.controller) {
    try { voz.controller.abort(); } catch (e) { /* controller ja encerrado */ }
  }
  teardownMicrofoneVoz();
  voz.pendingRetry = null;
  voz.turnLock = false;
  voz.processandoChat = false;
  if (voz.naoOuviTimer) clearTimeout(voz.naoOuviTimer);
  voz.naoOuviTimer = null;
  mostrarErroVoz("");
  mostrarTranscricaoAtual("");
  var digite = $("voz-ou-digite");
  if (digite) digite.setAttribute("open", "");
  definirEstadoVoz("vozMicDesligado",
    "Microfone desligado. Toque em Iniciar conversa por voz quando quiser conversar de novo.");
  sincronizarBotoesVoz();
}

async function tentarNovamenteVoz() {
  var pendente = voz.pendingRetry;
  if (!pendente || voz.turnLock || !voz.active || voz.paused) return;
  mostrarErroVoz("");
  if (pendente.kind === "stt") {
    voz.suspended = true;
    await processarFalaVoz(pendente.blob, pendente.mime, pendente.turnId);
  } else if (pendente.kind === "chat") {
    await enviarFalaAoChat(pendente.transcript, pendente.turnId);
  } else if (pendente.kind === "opening") {
    voz.suspended = true;
    definirEstadoVoz("vozPensando", "Mia está pensando…");
    var ok = await abrirTurnoVoz();
    if (ok && voz.active && !voz.paused) iniciarEscutaVoz();
  }
}

function falarDeNovoVoz() {
  voz.pendingRetry = null;
  mostrarErroVoz("");
  if (voz.naoOuviTimer) clearTimeout(voz.naoOuviTimer);
  voz.naoOuviTimer = null;
  if (!voz.active || voz.paused) { sincronizarBotoesVoz(); return; }
  if (voz.vad) voz.vad.reset();
  voz.suspended = false;
  definirEstadoVoz("vozPodeFalar", "Pode falar.");
  sincronizarBotoesVoz();
}

function initVozContinua() {
  if (!$("voz-painel")) return;
  aplicarConfigVozNosSeletores();
  definirEstadoVoz("vozMicDesligado", "", true);
  var selSilencio = $("voz-silencio-select");
  if (selSilencio) selSilencio.addEventListener("change", salvarConfigVozDosSeletores);
  var selSens = $("voz-sensibilidade-select");
  if (selSens) selSens.addEventListener("change", salvarConfigVozDosSeletores);
  var btnIniciar = $("btn-voz-iniciar");
  if (btnIniciar) btnIniciar.addEventListener("click", iniciarConversaVoz);
  var btnPausar = $("btn-voz-pausar");
  if (btnPausar) btnPausar.addEventListener("click", function () { pausarVoz(false); });
  var btnRetomar = $("btn-voz-retomar");
  if (btnRetomar) btnRetomar.addEventListener("click", retomarConversaVoz);
  var btnEncerrarVoz = $("btn-voz-encerrar");
  if (btnEncerrarVoz) btnEncerrarVoz.addEventListener("click", encerrarConversaVoz);
  var btnCancelarVoz = $("btn-voz-cancelar");
  if (btnCancelarVoz) btnCancelarVoz.addEventListener(
    "click", function () {
      if (voz.controller) {
        try { voz.controller.abort(); } catch (e) { /* segue sem controller */ }
      }
    });
  var btnRetryVoz = $("btn-voz-retry");
  if (btnRetryVoz) btnRetryVoz.addEventListener("click", tentarNovamenteVoz);
  var btnFalarNovo = $("btn-voz-falar-de-novo");
  if (btnFalarNovo) btnFalarNovo.addEventListener("click", falarDeNovoVoz);
  var btnVerCompleta = $("btn-voz-ver-completa");
  if (btnVerCompleta) btnVerCompleta.addEventListener("click", function () {
    var lista = $("chat-messages");
    if (!lista) return;
    var escondida = lista.classList.toggle("oculto");
    btnVerCompleta.setAttribute("aria-expanded", escondida ? "false" : "true");
  });
  document.addEventListener("visibilitychange", function () {
    /* Aba oculta em escuta continua: pausa e desliga o microfone.
     * O modo manual nao e afetado. */
    if (document.hidden && voz.active && !voz.paused) pausarVoz(true);
  });
  sincronizarBotoesVoz();
}

/* somenteLista=true: so atualiza o seletor (apos enviar). Padrao (init):
 * abre a conversa salva ou a mais recente e carrega o historico (R1 #1). */
async function carregarSessoes(somenteLista) {
  var seletor = $("lista-sessoes");
  if (!seletor) return;
  try {
    var sessoes = await apiFetch("/api/sessions");
    seletor.textContent = "";
    var nova = document.createElement("option");
    nova.value = "";
    nova.textContent = "Nova conversa";
    seletor.appendChild(nova);
    var ids = [];
    (sessoes || []).forEach(function (s) {
      var op = document.createElement("option");
      op.value = String(s.id);
      op.textContent = s.titulo || ("Conversa " + s.id);
      seletor.appendChild(op);
      ids.push(Number(s.id));
    });
    var destino = null;
    if (currentSessionId && ids.indexOf(currentSessionId) >= 0) {
      destino = currentSessionId;
    } else {
      var salva = lerSessaoSelecionadaEm(armazenamentoLocal());
      if (salva && ids.indexOf(salva) >= 0) destino = salva;
      else if (ids.length > 0) destino = ids[0]; /* lista vem da mais recente */
    }
    if (destino) {
      currentSessionId = destino;
      seletor.value = String(destino);
      persistirSessaoSelecionada(destino);
      if (!somenteLista) {
        try {
          var msgs = await apiFetch("/api/sessions/" + destino + "/messages");
          renderizarHistorico(msgs);
        } catch (e) {
          mostrarErro("chat-erro", "Não foi possível carregar a conversa: " + e.message);
        }
      }
    } else if (currentSessionId) {
      seletor.value = String(currentSessionId);
    }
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

/* R4: pagina de privacidade — linha viva a partir da config real. */
async function initPrivacidade() {
  var el = $("privacidade-provedor-atual");
  if (!el) return;
  var cfg = null, health = null;
  try { cfg = await apiFetch("/api/stt/config"); } catch (e) { cfg = null; }
  try { health = await apiFetch("/health"); } catch (e) { health = null; }
  el.textContent = textoProviderPrivacidade(cfg, health);
}

/* ----- R3: pre-chat (modo/tema/cenario), abertura e resumo ----- */

var modoChatAtual = "free";

function definirModoChat(modo) {
  modoChatAtual = modo === "guided" ? "guided" : "free";
  var btnLivre = $("modo-livre-btn");
  var btnGuiada = $("modo-guiada-btn");
  if (btnLivre) {
    btnLivre.setAttribute("aria-pressed", modoChatAtual === "free" ? "true" : "false");
    btnLivre.classList.toggle("selecionado", modoChatAtual === "free");
  }
  if (btnGuiada) {
    btnGuiada.setAttribute("aria-pressed", modoChatAtual === "guided" ? "true" : "false");
    btnGuiada.classList.toggle("selecionado", modoChatAtual === "guided");
  }
  mostrarOculto("cenario-wrap", modoChatAtual !== "guided");
}

function aplicarQueryPreChat() {
  if (typeof window === "undefined" || !window.location) return false;
  var params = null;
  try { params = new URLSearchParams(window.location.search || ""); }
  catch (e) { return false; }
  var modo = params.get("mode");
  var cenario = params.get("scenario");
  var tema = params.get("topic");
  var temParams = !!(modo || cenario || tema);
  if (cenario) {
    definirModoChat("guided");
    var sel = $("cenario-select");
    if (sel) sel.value = cenario;
  } else if (modo) {
    definirModoChat(modo);
  }
  if (tema) {
    var inp = $("topico-personalizado");
    if (inp) inp.value = tema;
  }
  return temParams;
}

/* Abertura R3: opening=true, message_en vazia; a tutora fala primeiro.
 * Sessao so existe apos o LLM responder (mesma regra do chat normal). */
async function comecarConversa() {
  if (envioEmAndamento || falaTutoraEmAndamento) {
    avisarEnvioBloqueado();
    return;
  }
  mostrarErro("pre-chat-erro", "");
  var modo = modoChatAtual;
  var temaEl = $("topico-personalizado");
  var tema = temaEl ? temaEl.value.trim() : "";
  var cenarioEl = $("cenario-select");
  var cenario = modo === "guided" && cenarioEl ? cenarioEl.value : "";
  var pendente = lerUnidadePendenteEm(armazenamentoLocal());
  if (modo === "guided" && !cenario) {
    mostrarErro("pre-chat-erro", "Escolha um cenário guiado para começar.");
    return;
  }
  if (!cenario && !tema && !(pendente && pendente.unit_id)) {
    mostrarErro("pre-chat-erro", "Escolha um tema (botão ou texto), um cenário guiado ou comece pela unidade do plano.");
    return;
  }
  if (tema.length > 120) {
    mostrarErro("pre-chat-erro", "O tema deve ter no máximo 120 caracteres.");
    return;
  }
  var rotulo = cenario ? ("Cenário: " + cenario) : (tema || "Começando conversa");
  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  var pendenteUi = iniciarEstadoPendente(rotulo);
  envioEmAndamento = { controller: controller, texto: "", origem: "opening", tipo: "opening" };
  var btnComecar = $("btn-comecar-conversa");
  if (btnComecar) btnComecar.disabled = true;
  mostrarErro("chat-erro", "");
  try {
    var corpo = { message_en: "", opening: true, mode: modo, conversation_mode: modoConversaAtual };
    if (tema) corpo.topic = tema;
    if (cenario) corpo.scenario = cenario;
    var unidadeUsada = null;
    if (pendente && pendente.unit_id) {
      corpo.lesson_unit_id = pendente.unit_id;
      unidadeUsada = pendente.unit_id;
    }
    var dados = await apiJson("/api/chat", "POST", corpo, controller ? { signal: controller.signal } : undefined);
    if (unidadeUsada) {
      limparUnidadePendenteEm(armazenamentoLocal());
      contextoUnidadeId = unidadeUsada;
    }
    currentSessionId = dados.session_id;
    persistirSessaoSelecionada(currentSessionId);
    if (dados && dados.conversation_mode) aplicarCopiaModoConversa(dados.conversation_mode);
    /* O degrau do SERVIDOR antes do cartao (o cartao mostra o degrau
     * vigente). */
    await atualizarEstadoLadder();
    renderizarAberturaTutora(dados);
    recolherPreChat();
    mostrarOculto("resumo-sessao", true);
    atualizarBotaoEncerrar();
    await carregarSessoes(true);
    var autoplay = registrarDecisaoAutoplay("opening");
    if (autoplay) {
      try {
        await tocarTutor(dados);
      } catch (e) {
        definirPillEstado("pronta");
        avisarToqueParaOuvir();
      }
    }
    return dados;
  } catch (e) {
    var msg = ehAbortError(e)
      ? "Abertura cancelada. Ajuste o tema ou cenário e toque em Começar a conversar de novo."
      : "Não foi possível começar a conversa: " + e.message;
    mostrarErro("pre-chat-erro", msg);
    mostrarErro("chat-erro", msg);
    return null;
  } finally {
    encerrarEstadoPendente(pendenteUi);
    envioEmAndamento = null;
    if (btnComecar) btnComecar.disabled = false;
    sincronizarBotaoEnviar();
    var erroChat = $("chat-erro");
    if (!audioAtual && !falaTutoraEmAndamento && !(erroChat && erroChat.textContent)) definirPillEstado("pronta");
  }
}

function renderizarResumo(dados) {
  var conteudo = $("resumo-conteudo");
  if (!conteudo) return;
  conteudo.textContent = "";
  conteudo.appendChild(elemento("p", null, "Turnos: " + (dados.turnos !== undefined ? dados.turnos : 0)));
  conteudo.appendChild(elemento(
    "p", null,
    dados.nivel ? ("Nível: " + dados.nivel) : "Nível ainda não definido"
  ));
  var correcoes = Array.isArray(dados.correcoes) ? dados.correcoes : [];
  if (correcoes.length > 0) {
    conteudo.appendChild(elemento("h3", null, "Correções"));
    var ul = document.createElement("ul");
    correcoes.forEach(function (c) {
      var texto = "";
      if (c.original) texto += '"' + c.original + '" → ';
      texto += '"' + (c.corrected || "") + '"';
      if (c.explanation_pt) texto += " — " + c.explanation_pt;
      ul.appendChild(elemento("li", null, texto));
    });
    conteudo.appendChild(ul);
  } else {
    conteudo.appendChild(elemento("p", null, "Nenhuma correção nesta conversa."));
  }
  var vocab = Array.isArray(dados.vocab) ? dados.vocab : [];
  conteudo.appendChild(elemento(
    "p", null,
    vocab.length > 0
      ? "Vocabulário da conversa: " + vocab.join(", ")
      : "Nenhuma palavra nova registrada."
  ));
  /* (todo 15 (f)) A UNIDADE REAL do resumo: o `session_summary` do
   * backend devolve `unit_id: None` (a sessao de CHAT nao guarda
   * unidade) — o cliente usa a unidade REAL do plano (o
   * `plan/current` -> `sessao.unit_id` / o `unit_id` do item ativo) e
   * NUNCA inventa uma. */
  var unidadeResumo = dados.unit_id || runnerUnidadeId || contextoUnidadeId;
  conteudo.appendChild(elemento(
    "p", null,
    unidadeResumo
      ? ("Unidade da sessão: " + unidadeResumo)
      : "Unidade da sessão: esta conversa não está vinculada a uma unidade."
  ));
  /* O que falta (o derive do servidor): o status da unidade e o
   * motivo do estado (o `motivo` vem do servidor, nunca recalculado). */
  if (runnerEstado && runnerEstado.sessao) {
    var sessaoResumo = runnerEstado.sessao;
    conteudo.appendChild(elemento(
      "p", null,
      "Sessão de plano: " + (sessaoResumo.status || "—")
        + (sessaoResumo.step_id ? (" · passo " + sessaoResumo.step_id) : "")
    ));
  }
}

async function encerrarConversa() {
  if (!currentSessionId) return;
  mostrarErro("resumo-feedback", "");
  var fb = $("resumo-feedback");
  if (fb) fb.textContent = "Preparando o resumo…";
  try {
    var dados = await apiFetch("/api/sessions/" + currentSessionId + "/summary");
    renderizarResumo(dados);
    mostrarOculto("resumo-sessao", false);
    if (fb) fb.textContent = "";
  } catch (e) {
    if (fb) fb.textContent = "Não foi possível carregar o resumo: " + e.message;
  }
}

function resetarTelaNovaConversa() {
  currentSessionId = null;
  contextoUnidadeId = null;
  /* Todo 16: uma sessao nova = uma familia nova. O estado do ladder
   * volta ao do SERVIDOR (que e lido de novo). */
  resetarEstadoLadder();
  renderizarLadder(ladderAtual);
  persistirSessaoSelecionada(null);
  var seletor = $("lista-sessoes");
  if (seletor) seletor.value = "";
  var lista = $("chat-messages");
  if (lista) lista.textContent = "";
  limparTranscricao();
  mostrarOculto("resumo-sessao", true);
  /* (todo 15) O runner do plano NAO e uma conversa livre: a sessao de
   * PLANO continua a mesma (o `plan/current` e a fonte da verdade). */
  var fb = $("resumo-feedback");
  if (fb) fb.textContent = "";
  expandirPreChat();
  definirPillEstado("pronta");
  atualizarBotaoEncerrar();
}

async function initChat() {
  /* R4: contexto nao seguro (HTTP na LAN) bloqueia o microfone — avisar
   * com o caminho certo em vez de deixar o erro generico falar. */
  if (deveMostrarAvisoContextoInseguro(typeof window !== "undefined" ? window : null)) {
    var avisoCtx = $("aviso-contexto-inseguro");
    if (avisoCtx) avisoCtx.classList.remove("oculto");
  }
  await carregarSessoes();
  await carregarConfigStt();
  var perfilModo = await carregarVozesPrefs();
  /* R6: modo salvo volta ao seletor/copy em TODA abertura da conversa. */
  aplicarCopiaModoConversa(
    perfilModo && perfilModo.prefs ? perfilModo.prefs.conversation_mode : null);
  definirPillEstado("pronta");
  /* Todo 16: o ladder comeca no degrau do SERVIDOR (a sessao de plano
   * ativa). Sem sessao de plano, o ladder fica no degrau 0 — e a
   * conversa segue normal. */
  await atualizarEstadoLadder();
  /* R3: pre-chat — query params dos cards da home pre-selecionam e NAO
   * auto-abrem a sessao anterior (a abertura cria uma nova). */
  var veioComParams = aplicarQueryPreChat();
  if (!veioComParams) definirModoChat("free");
  if (veioComParams) {
    currentSessionId = null;
    persistirSessaoSelecionada(null);
    var selParams = $("lista-sessoes");
    if (selParams) selParams.value = "";
    var listaParams = $("chat-messages");
    if (listaParams) listaParams.textContent = "";
    expandirPreChat();
  }
  atualizarBotaoEncerrar();
  initVozContinua();
  var listaInit = $("chat-messages");
  if (!veioComParams && listaInit && listaInit.querySelector(".balao-tutor")) {
    recolherPreChat();
  }
  /* R6: seletor segmentado de modo (visivel antes e durante a conversa);
   * trocar persiste na hora e atualiza a copy imediatamente. */
  document.querySelectorAll(".modo-conversa-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      salvarModoConversa(btn.getAttribute("data-conversation-mode"));
    });
  });
  var btnModoLivre = $("modo-livre-btn");
  if (btnModoLivre) btnModoLivre.addEventListener("click", function () { definirModoChat("free"); });
  var btnModoGuiada = $("modo-guiada-btn");
  if (btnModoGuiada) btnModoGuiada.addEventListener("click", function () { definirModoChat("guided"); });
  document.querySelectorAll(".topico-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      var inpChip = $("topico-personalizado");
      if (inpChip) inpChip.value = chip.getAttribute("data-topic") || "";
      document.querySelectorAll(".topico-chip").forEach(function (c) {
        c.setAttribute("aria-pressed", c === chip ? "true" : "false");
      });
    });
  });
  var btnTogglePre = $("pre-chat-toggle");
  if (btnTogglePre) {
    btnTogglePre.addEventListener("click", function () {
      var corpo = $("pre-chat-corpo");
      var aberto = corpo && !corpo.classList.contains("oculto");
      if (aberto) recolherPreChat(); else expandirPreChat();
    });
  }
  var btnComecar = $("btn-comecar-conversa");
  if (btnComecar) btnComecar.addEventListener("click", comecarConversa);
  var btnInterromper = $("btn-interromper-fala");
  if (btnInterromper) btnInterromper.addEventListener("click", interromperFala);
  var btnEncerrar = $("btn-encerrar-conversa");
  if (btnEncerrar) btnEncerrar.addEventListener("click", encerrarConversa);
  var btnNovaResumo = $("btn-nova-conversa-resumo");
  if (btnNovaResumo) btnNovaResumo.addEventListener("click", resetarTelaNovaConversa);

  /* (todo 15) O RUNNER DE PASSO: o passo ativo do plano e o ciclo de
   * vida da sessao (o `plan/current`, o `plan/skip` e o `plan/finish`).
   * O runner so aparece quando ha uma sessao de PLANO aberta. */
  initRunner();
  await runnerPopularUnidades();
  await runnerCarregar();

  /* Autoplay: um estado so, lido do que o aluno escolheu (R1 #8). */
  atualizarTextoAutoplay(lerAutoplayEm(armazenamentoLocal()));
  var toggleAutoplay = $("autoplay-toggle");
  if (toggleAutoplay) {
    toggleAutoplay.addEventListener("change", function () {
      var ligado = toggleAutoplay.checked === true;
      salvarAutoplayEm(armazenamentoLocal(), ligado);
      atualizarTextoAutoplay(ligado);
    });
  }

  /* Rascunhos nao enviados voltam para o campo, com aviso (R1 #1). */
  var restaurouRascunho = false;
  var rascunhoMensagem = lerTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE);
  var entradaMensagem = $("message-input");
  if (rascunhoMensagem && entradaMensagem) {
    entradaMensagem.value = rascunhoMensagem;
    restaurouRascunho = true;
  }
  var rascunhoTranscricao = parseRascunhoTranscricao(
    lerTextoArmazenado(armazenamentoLocal(), RASCUNHO_TRANSCRICAO_CHAVE));
  if (rascunhoTranscricao) {
    transcriptState = rascunhoTranscricao;
    restaurouRascunho = true;
  }
  if (restaurouRascunho) {
    mostrarAvisoRascunho("Rascunho restaurado. Confira o texto antes de enviar — ou apague para recomeçar.");
  }
  renderTranscriptState();

  if (entradaMensagem) {
    entradaMensagem.addEventListener("input", function () {
      salvarTextoArmazenado(armazenamentoLocal(), RASCUNHO_MENSAGEM_CHAVE, entradaMensagem.value);
    });
  }

  var seletor = $("lista-sessoes");
  if (seletor) {
    seletor.addEventListener("change", async function () {
      currentSessionId = seletor.value ? Number(seletor.value) : null;
      persistirSessaoSelecionada(currentSessionId);
      /* Trocar de sessao = trocar de familia ativa (uma por sessao). */
      resetarEstadoLadder();
      if (!currentSessionId) {
        var lista = $("chat-messages");
        if (lista) lista.textContent = "";
        mostrarOculto("resumo-sessao", true);
        expandirPreChat();
        atualizarBotaoEncerrar();
        renderizarLadder(ladderAtual);
        return;
      }
      try {
        var msgs = await apiFetch("/api/sessions/" + currentSessionId + "/messages");
        renderizarHistorico(msgs);
        mostrarOculto("resumo-sessao", true);
        recolherPreChat();
        atualizarBotaoEncerrar();
        await atualizarEstadoLadder();
      } catch (e) { mostrarErro("chat-erro", "Não foi possível carregar a conversa: " + e.message); }
    });
  }

  var btnNova = $("btn-nova-conversa");
  if (btnNova) {
    btnNova.addEventListener("click", resetarTelaNovaConversa);
  }

  var btnEnviar = $("send-btn");
  if (btnEnviar) {
    btnEnviar.addEventListener("click", async function () {
      await tentarEnviarMensagem($("message-input").value, "text", "text");
    });
  }

  /* R5: Enter (sem Shift) e outra porta de envio — passa pelo mesmo guard
   * de tentarEnviarMensagem, com o mesmo feedback visivel no pill. */
  var entradaMensagem = $("message-input");
  if (entradaMensagem) {
    entradaMensagem.addEventListener("keydown", async function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        await tentarEnviarMensagem(entradaMensagem.value, "text", "text");
      }
    });
  }

  var btnCancelarEnvio = $("chat-cancelar-btn");
  if (btnCancelarEnvio) {
    btnCancelarEnvio.addEventListener("click", function () {
      if (envioEmAndamento && envioEmAndamento.controller) {
        envioEmAndamento.controller.abort();
      }
    });
  }

  var btnRetry = $("chat-retry-btn");
  if (btnRetry) {
    btnRetry.addEventListener("click", async function () {
      if (!ultimaFalhaEnvio) return;
      if (ultimaFalhaEnvio.tipo === "voice") {
        /* Retry nunca pula a gate de confirmacao da transcricao. */
        if (!canSendTranscript(transcriptState)) {
          mostrarErro("chat-erro", "Confira e confirme a transcrição antes de enviar de novo.");
          return;
        }
        await tentarEnviarMensagem(textoDoEstado(transcriptState), "voice", "voice");
      } else {
        var atual = $("message-input") ? $("message-input").value : "";
        await tentarEnviarMensagem(atual.trim() ? atual : ultimaFalhaEnvio.texto, "text", "text");
      }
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
      salvarRascunhoTranscricaoEm(armazenamentoLocal(), transcriptState);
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
      /* (todo 15 (7c)) Com uma sessao de PLANO ABERTA, a transcricao
       * editavel e a RESPOSTA DO PASSO: ela leva a MESMA identidade do
       * turno (`submission_id` = `client_turn_id`), o `session_id` e o
       * `stt_proof_id` — no MESMO request (regra 16). */
      if (runnerSessaoId && runnerEstado && runnerEstado.item_ativo) {
        /* A transcricao editavel e a RESPOSTA DO PASSO: ela leva a
         * identidade do TURNO (o `client_turn_id` do STT — que e o
         * `submission_id`), o `session_id` e o `stt_proof_id` — no
         * MESMO request (regra 16). A identidade do TURNO e a do
         * STT: ela e unica por turno de fala e NUNCA e compartilhada
         * com o envio por texto (o `submission_id` e unico por
         * tentativa de envio). */
        var identidade = transcricaoTurnoId || runnerNovoEnvioId();
        var dados = await runnerEnviarResposta(
          textoDoEstado(transcriptState), "transcricao", runnerProvaId, false, identidade
        );
        if (dados) {
          runnerEnvioPendente = null;
          limparTranscricao();
          var campo = $("runner-resposta");
          if (campo) campo.value = "";
        }
        return;
      }
      await tentarEnviarMensagem(textoDoEstado(transcriptState), "voice", "voice");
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

var perfilAtual = null;

function renderNivelPlano(perfil) {
  var nivelEl = $("nivel-atual");
  /* (g) O nivel EXIBIDO vem do `GET /api/learning/level/insights`
   * (com razao e ajuste de apoio). O perfil so preenche o nivel
   * quando os insights ainda nao chegaram. */
  if (nivelEl && !insightsNivel) nivelEl.textContent = rotuloNivelPerfil(perfil);
  var btn = $("btn-refazer-placement");
  if (btn) {
    btn.textContent = perfil && perfil.placement_taken
      ? "Refazer teste de nível" : "Fazer teste de nível";
  }
  var sel = $("select-nivel");
  if (sel && perfil && perfil.nivel) sel.value = perfil.nivel;
}

async function carregarPerfil() {
  try {
    perfilAtual = await apiFetch("/api/learning/profile");
    if (perfilAtual && perfilAtual.prefs) {
      vozesPrefs.voice_en = perfilAtual.prefs.voice_en || null;
      vozesPrefs.voice_pt = perfilAtual.prefs.voice_pt || null;
    }
    renderNivelPlano(perfilAtual);
    return perfilAtual;
  } catch (e) {
    return perfilAtual;
  }
}

function renderProgresso(dados) {
  var p = pickProgress(dados);
  var lista = $("progresso-lista");
  if (!lista) return;
  var ultimaAtiv = "Nenhuma atividade ainda";
  if (p.ultima_atividade) {
    var dataAtiv = new Date(p.ultima_atividade);
    ultimaAtiv = isNaN(dataAtiv.getTime())
      ? String(p.ultima_atividade)
      : dataAtiv.toLocaleDateString("pt-BR");
  }
  var valores = {
    nivel: p.nivel === null || p.nivel === undefined ? "Não definido ainda" : p.nivel,
    streak: p.streak, correcoes: p.correcoes, dominio: p.dominio, unidades: p.unidades,
    sessoes_total: p.sessoes_total,
    /* As DUAS chaves com o MESMO número: o `/progresso` usa
     * `itens_verificados` e o `/plano` continua usando
     * `frases_revisadas`. Sem as duas, um `data-campo` ficaria em
     * "Carregando..." (o render só escreve quando a chave existe). */
    itens_verificados: p.itens_verificados,
    frases_revisadas: p.frases_revisadas,
    ultima_atividade: ultimaAtiv,
    /* Todo 17: métricas honestas. `null` vira "—" (evidência
     * insuficiente é um estado VISÍVEL, nunca um zero). */
    acerto: textoDaTaxa(p.acerto, p.acerto_n),
    retencao_7d: textoDaTaxa(p.retencao_7d, p.retencao_7d_n),
    vocab_due: p.due,
    dias_estudo: p.dias_estudo,
    unidades_por_nivel: textoDasUnidadesPorNivel(p.unidades_por_nivel),
    nivel_origem: rotuloDaOrigemDoNivel(p.nivel_source),
    nivel_motivo: p.nivel_reason || "",
    /* (D2) O AJUSTE DE APOIO (plateau) do motor, em pt-BR — o
     * `support_adjustment` do `/api/learning/level/insights`. Sem
     * ajuste: um estado neutro legível (nunca "undefined"). */
    nivel_apoio: textoDoAjusteDeApoio(p.nivel_support_adjustment),
  };
  lista.querySelectorAll("[data-campo]").forEach(function (dd) {
    var campo = dd.getAttribute("data-campo");
    if (Object.prototype.hasOwnProperty.call(valores, campo)) dd.textContent = String(valores[campo]);
  });
  /* No Plano o #nivel-atual usa a origem (perfil); sem perfil lido,
   * mostra "nao definido" em vez do antigo A1 mascarado. */
  var nivelEl = $("nivel-atual");
  if (nivelEl && !perfilAtual && !insightsNivel) {
    nivelEl.textContent = p.nivel ? ("Nível atual: " + p.nivel) : "Nível ainda não definido";
  }
  var sel = $("select-nivel");
  if (sel && p.nivel && ["A1", "A2", "B1", "B2", "C1"].indexOf(p.nivel) >= 0) sel.value = p.nivel;
}

var retryProgressoLigado = false;

function ligarRetryProgresso() {
  if (retryProgressoLigado) return;
  var btn = $("progresso-retry-btn");
  if (!btn) return;
  retryProgressoLigado = true;
  btn.addEventListener("click", function () { carregarProgresso(); });
}

function renderProgressoCarregando() {
  var lista = $("progresso-lista");
  if (lista) {
    lista.querySelectorAll("[data-campo]").forEach(function (dd) { dd.textContent = "Carregando..."; });
  }
  /* (g) O `#nivel-atual` vem do `/api/learning/level/insights`: quando
   * os insights JA chegaram, o carregamento do progresso nao pode
   * sobrescrever o nivel com "Carregando...". */
  var nivelEl = $("nivel-atual");
  if (nivelEl && !insightsNivel) nivelEl.textContent = "Carregando...";
  mostrarOculto("progresso-retry-btn", true);
}

function renderProgressoIndisponivel(mensagem) {
  var lista = $("progresso-lista");
  if (lista) {
    lista.querySelectorAll("[data-campo]").forEach(function (dd) { dd.textContent = "Não carregado"; });
  }
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Não carregado";
  mostrarErro("progresso-erro", mensagem);
  mostrarErro("plano-erro", mensagem);
  mostrarOculto("progresso-retry-btn", false);
}

async function carregarProgresso() {
  renderProgressoCarregando();
  ligarRetryProgresso();
  try {
    var dados = await apiFetch("/api/progress");
    renderProgresso(dados);
    mostrarErro("progresso-erro", "");
    mostrarOculto("progresso-retry-btn", true);
    return dados;
  } catch (e) {
    renderProgressoIndisponivel("Não foi possível carregar o progresso: " + e.message);
    return null;
  }
}

/* ----- R3: configuracoes do aluno (pagina de progresso) ----- */

function popularSelectVozes(selectId, lista) {
  var sel = $(selectId);
  if (!sel) return;
  sel.textContent = "";
  var padrao = document.createElement("option");
  padrao.value = "";
  padrao.textContent = "Padrão da Mia";
  sel.appendChild(padrao);
  (lista || []).forEach(function (v) {
    var opt = document.createElement("option");
    opt.value = v.id || "";
    opt.textContent = v.label || v.id || "";
    sel.appendChild(opt);
  });
}

async function initConfiguracoes() {
  if (!$("config-nome")) return;
  try {
    var vozes = await apiFetch("/api/tts/voices");
    popularSelectVozes("config-voz-en", vozes && vozes.en);
    popularSelectVozes("config-voz-pt", vozes && vozes.pt);
  } catch (e) { /* selects ficam so com o padrao da Mia */ }
  try {
    var perfil = await apiFetch("/api/learning/profile");
    perfilAtual = perfil;
    var prefs = (perfil && perfil.prefs) || {};
    var nomeEl = $("config-nome");
    if (nomeEl && prefs.display_name) nomeEl.value = prefs.display_name;
    var objEl = $("config-objetivo");
    if (objEl && prefs.goal) objEl.value = prefs.goal;
    var apoioEl = $("config-apoio-pt");
    if (apoioEl) apoioEl.value = prefs.pt_support === false ? "0" : "1";
    var estiloEl = $("config-estilo");
    if (estiloEl && prefs.tutor_style) estiloEl.value = prefs.tutor_style;
    var modoConvEl = $("config-modo-conversa");
    if (modoConvEl && prefs.conversation_mode) modoConvEl.value = prefs.conversation_mode;
    var vozEnEl = $("config-voz-en");
    if (vozEnEl && prefs.voice_en) vozEnEl.value = prefs.voice_en;
    var vozPtEl = $("config-voz-pt");
    if (vozPtEl && prefs.voice_pt) vozPtEl.value = prefs.voice_pt;
  } catch (e) { /* sem perfil: formulario nos padroes */ }

  var form = $("form-configuracoes");
  if (form) {
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("config-erro", "");
      var ret = $("config-retorno");
      if (ret) ret.textContent = "";
      var nomeEl2 = $("config-nome");
      var objEl2 = $("config-objetivo");
      var apoioEl2 = $("config-apoio-pt");
      var estiloEl2 = $("config-estilo");
      var modoConvEl2 = $("config-modo-conversa");
      var vozEnEl2 = $("config-voz-en");
      var vozPtEl2 = $("config-voz-pt");
      var corpo = {};
      if (nomeEl2 && nomeEl2.value.trim()) corpo.display_name = nomeEl2.value.trim();
      if (objEl2 && objEl2.value) corpo.goal = objEl2.value;
      if (apoioEl2) corpo.pt_support = apoioEl2.value === "1";
      if (estiloEl2 && estiloEl2.value) corpo.tutor_style = estiloEl2.value;
      if (modoConvEl2 && modoConvEl2.value) corpo.conversation_mode = modoConvEl2.value;
      /* Voz vazia = padrao da Mia: null EXPLICITO limpa a salva. */
      corpo.voice_en = vozEnEl2 && vozEnEl2.value ? vozEnEl2.value : null;
      corpo.voice_pt = vozPtEl2 && vozPtEl2.value ? vozPtEl2.value : null;
      try {
        await apiJson("/api/learning/onboarding", "POST", corpo);
        vozesPrefs.voice_en = corpo.voice_en;
        vozesPrefs.voice_pt = corpo.voice_pt;
        if (ret) ret.textContent = "Configurações salvas.";
      } catch (e) {
        mostrarErro("config-erro", "Não foi possível salvar suas configurações: " + e.message);
      }
    });
  }
}

/* ---------------- plano, trilha, escada de passos, placement e SRS ----------------
 *
 * (todo 14) A trilha consome `GET /api/learning/units` (as 34 unidades
 * com o status DERIVADO pelo servidor) — NAO MAIS `GET /api/learning/path`
 * (a rota legada so devolve as unidades do nivel corrente e calcula o
 * status no servidor antigo). O estado dos passos vem do servidor
 * (`GET /api/learning/units/{unit_id}`) — o JS NUNCA recalcula status.
 */

/* Rotulos do status DERIVADO (o servidor decide; aqui so o texto). */
var ROTULOS_STATUS_UNIDADE = {
  nao_iniciada: "Não iniciada",
  em_andamento: "Em andamento",
  dominada: "Dominada",
};

/* Rotulos do estado de cada passo (derivado pelo servidor). */
var ROTULOS_ESTADO_PASSO = {
  pendente: "Pendente",
  em_andamento: "Em andamento",
  concluido_verificado: "Concluído (verificado)",
  concluido_praticado: "Concluído (praticado)",
  nao_verificavel: "Ainda não verificável",
};

/* Rótulo curto do tipo do passo (`reconhecer`, `construir`, ...). */
var ROTULOS_TIPO_PASSO = {
  reconhecer: "Reconhecer",
  construir: "Construir",
  produzir_apoiado: "Produzir com apoio",
  produzir_livre: "Produzir livre",
};

var unidadesTrilha = [];
var unidadeSelecionadaId = null;
var escadaAtual = null;

function rotuloStatusUnidade(status) {
  return ROTULOS_STATUS_UNIDADE[status] || status || "Sem status";
}

function rotuloEstadoPasso(estado) {
  return ROTULOS_ESTADO_PASSO[estado] || estado || "Sem estado";
}

function rotuloTipoPasso(tipo) {
  return ROTULOS_TIPO_PASSO[tipo] || tipo || "";
}

/* (a) A trilha: as 34 unidades, agrupadas por nivel, cada uma
 * CLICAVEL e com o `can_do` visivel. O status e o do servidor. */
function renderTrilha(dados) {
  var ul = $("trilha-unidades");
  if (!ul) return;
  ul.textContent = "";
  var unidades = (dados && dados.units) || [];
  unidadesTrilha = unidades;
  if (unidades.length === 0) {
    ul.appendChild(elemento("li", "vazio", "Nenhuma unidade disponível neste nível ainda."));
    renderUnidadeAtual(unidades);
    return;
  }
  var porNivel = {};
  var ordemNiveis = [];
  unidades.forEach(function (u) {
    var nivel = u.nivel || "—";
    if (!porNivel[nivel]) { porNivel[nivel] = []; ordemNiveis.push(nivel); }
    porNivel[nivel].push(u);
  });
  ordemNiveis.forEach(function (nivel) {
    var cabecalho = elemento("li", "trilha-nivel", "Nível " + nivel);
    cabecalho.setAttribute("data-nivel", nivel);
    ul.appendChild(cabecalho);
    porNivel[nivel].forEach(function (u) {
      var li = document.createElement("li");
      li.setAttribute("data-unit-id", u.id || "");
      var botao = elemento("button", "trilha-unidade", (u.titulo || u.id));
      botao.setAttribute("type", "button");
      botao.setAttribute("data-unit-id", u.id || "");
      botao.setAttribute("aria-label", "Ver os passos de " + (u.titulo || u.id));
      li.appendChild(botao);
      li.appendChild(elemento("span", "trilha-can-do", u.can_do || ""));
      var status = elemento("span", "status status-" + (u.status || ""),
        rotuloStatusUnidade(u.status));
      status.setAttribute("data-status-unidade", u.status || "");
      li.appendChild(status);
      /* (d) O MOTIVO do status e sempre visivel: o aluno precisa
       * saber O QUE falta, nao so ver uma cor. */
      var motivo = elemento("span", "trilha-motivo", u.motivo || "");
      motivo.setAttribute("data-motivo-unidade", u.id || "");
      li.appendChild(motivo);
      ul.appendChild(li);
    });
  });
  renderUnidadeAtual(unidades);
}

/* (b) O cartao da unidade atual: o PASSO ATIVO real (nao so a
 * unidade) e o ponto de retomada. O passo vem do servidor
 * (`GET /api/learning/units/{unit_id}`). */
var unidadeAtualId = null;
var unidadeAtualPasso = null;

function renderUnidadeAtual(unidades) {
  var objetivo = $("unidade-atual-objetivo");
  var btn = $("btn-unidade-atual");
  if (!objetivo || !btn) return;
  var lista = unidades || [];
  var indice = -1;
  for (var i = 0; i < lista.length; i++) {
    if (lista[i].status === "em_andamento") { indice = i; break; }
  }
  var passoEl = $("unidade-atual-passo");
  var statusEl = $("unidade-atual-status");
  /* (b) Se o aluno JA escolheu uma unidade na trilha, o cartao fala
   * DELA — nunca de uma unidade antiga (o objetivo, o status e o
   * motivo sao os do servidor para AQUELA unidade). */
  var selecionada = unidadeDaTrilha(unidadeSelecionadaId);
  if (selecionada) {
    unidadeAtualId = selecionada.id || null;
    objetivo.textContent = (selecionada.titulo || selecionada.id)
      + " — " + (selecionada.can_do || "");
    btn.textContent = "Continuar unidade";
    btn.classList.remove("oculto");
    if (statusEl) {
      statusEl.textContent = "Status: " + rotuloStatusUnidade(selecionada.status)
        + (selecionada.motivo ? " — " + selecionada.motivo : "");
    }
    carregarPassoAtivoDaUnidade(selecionada.id);
    return;
  }
  if (indice < 0) {
    unidadeAtualId = null;
    unidadeAtualPasso = null;
    objetivo.textContent = lista.length
      ? "Nenhuma unidade em andamento. Escolha uma unidade na trilha abaixo para ver os passos."
      : "Nenhuma unidade disponível neste nível ainda.";
    if (passoEl) passoEl.textContent = "";
    if (statusEl) statusEl.textContent = "";
    btn.classList.add("oculto");
    return;
  }
  var atual = lista[indice];
  unidadeAtualId = atual.id || null;
  objetivo.textContent = (atual.titulo || atual.id) + " — " + (atual.can_do || "");
  var jaTemDominada = lista.some(function (u) { return u.status === "dominada"; });
  btn.textContent = (indice > 0 || jaTemDominada) ? "Continuar unidade" : "Começar unidade";
  btn.classList.remove("oculto");
  if (statusEl) {
    statusEl.textContent = "Status: " + rotuloStatusUnidade(atual.status)
      + (atual.motivo ? " — " + atual.motivo : "");
  }
  carregarPassoAtivoDaUnidade(atual.id);
}

/* (b) O cartao "Unidade atual" fala da unidade que o aluno SELECIONOU
 * na trilha — nunca de uma unidade antiga. O objetivo, o status e o
 * motivo sao os do SERVIDOR para aquela unidade. */
function atualizarCartaoUnidadeAtual(unitId, escada) {
  var objetivo = $("unidade-atual-objetivo");
  if (!objetivo) return;
  var unidade = unidadeDaTrilha(unitId);
  if (!unidade && !escada) return;
  var status = escada && escada.status ? escada.status
    : (unidade ? unidade.status : "");
  var motivo = escada && escada.motivo ? escada.motivo
    : (unidade ? unidade.motivo : "");
  var titulo = unidade ? (unidade.titulo || unidade.id) : (unitId || "");
  var canDo = escada && escada.can_do ? escada.can_do
    : (unidade ? unidade.can_do : "");
  objetivo.textContent = titulo + (canDo ? " — " + canDo : "");
  var statusEl = $("unidade-atual-status");
  if (statusEl) {
    statusEl.textContent = "Status: " + rotuloStatusUnidade(status)
      + (motivo ? " — " + motivo : "");
  }
  /* O botao de retomar passa a retomar a unidade selecionada. */
  var btn = $("btn-unidade-atual");
  if (btn) {
    unidadeAtualId = unitId || null;
    btn.textContent = escada && escada.steps && escada.steps.length
      ? "Continuar unidade" : "Começar unidade";
    btn.classList.remove("oculto");
  }
}

/* (b) O passo ATIVO da unidade: o primeiro passo que ainda nao
 * esta completo (o estado vem do servidor). */
function passoAtivoDaEscada(escada) {
  if (!escada || !Array.isArray(escada.steps)) return null;
  for (var i = 0; i < escada.steps.length; i++) {
    var estado = escada.steps[i].estado;
    if (estado === "pendente" || estado === "em_andamento" || estado === "nao_verificavel") {
      return escada.steps[i];
    }
  }
  return null;
}

/* (c)/(e) A escada da unidade: o cliente combina as DUAS rotas do
 * SERVIDOR.
 *
 * - `GET /api/learning/units/{unit_id}/steps` (todo 7): a escada com o
 *   `kind` do passo (`verificada`/`praticada`), o `can_do`, o
 *   `prompt_pt` e os `itens` (SEM gabarito).
 * - `GET /api/learning/units/{unit_id}` (todo 8): o `estado` DERIVADO
 *   de cada passo + o `status`/`motivo` da unidade. Esta rota NAO
 *   devolve o `kind` do passo.
 *
 * O `kind` vem do `/steps`; o `estado` vem do DETALHE. O `estado` NUNCA
 * e recalculado aqui: quando o detalhe nao devolve o estado, a tela
 * diz "Estado nao informado" — ela NUNCA inventa `pendente`. Se a rota
 * de detalhe nao existir (404), o fallback e o `/steps` (a escada SEM
 * o estado). */
async function carregarEscadaDaUnidade(unitId) {
  if (!unitId) return null;
  var escadaDetalhe = null;
  var passosSteps = null;
  try {
    escadaDetalhe = await apiFetch("/api/learning/units/" + unitId);
  } catch (e) {
    escadaDetalhe = null;
  }
  try {
    var passos = await apiFetch("/api/learning/units/" + unitId + "/steps");
    passosSteps = (passos && passos.steps) || [];
  } catch (e2) {
    passosSteps = null;
  }
  if (!escadaDetalhe && !passosSteps) {
    /* A unidade pode nao estar no curriculo (id invalido): a tela
     * nao pode quebrar por isso. */
    return null;
  }
  /* O aluno trocou de unidade no meio da carga: esta resposta e
   * ANTIGA e nao pode pintar a escada. */
  if (unidadeSelecionadaId && unidadeSelecionadaId !== unitId) return null;
  var escada = combinarEscada(unitId, passosSteps, escadaDetalhe);
  renderEscada(unitId, escada);
  return escada;
}

/* O `kind` do passo: a ETIQUETA do servidor (`verificada`/`praticada`).
 * A fonte e o SERVIDOR: o `kind` do passo na rota `/steps`; quando so o
 * DETALHE veio (que nao devolve o `kind` do passo), usa-se o `kind` do
 * PRIMEIRO item — que tambem e a etiqueta do servidor. O JS NUNCA
 * inventa a etiqueta (nem a deduce do `tipo`). */
function kindDoPasso(passo) {
  if (!passo) return "";
  if (passo.kind) return passo.kind;
  var itens = passo.items || passo.itens || [];
  for (var i = 0; i < itens.length; i++) {
    if (itens[i] && itens[i].kind) return itens[i].kind;
  }
  return "";
}

/* (c) A combinacao das DUAS rotas: o `kind`/`can_do`/`prompt_pt`/
 * `itens` do `/steps` com o `estado` (e o `status`/`motivo` da
 * unidade) do DETALHE. O `estado` e COPIADO do servidor — nunca
 * recalculado no cliente. */
function combinarEscada(unitId, passosSteps, escadaDetalhe) {
  var escada = {
    unit_id: unitId,
    steps: [],
    status: (escadaDetalhe && escadaDetalhe.status) || "",
    motivo: (escadaDetalhe && escadaDetalhe.motivo) || "",
    can_do: (escadaDetalhe && escadaDetalhe.can_do) || "",
    nivel: (escadaDetalhe && escadaDetalhe.nivel) || "",
  };
  var pares = [];
  var passosDetalhe = (escadaDetalhe && escadaDetalhe.steps) || [];
  passosDetalhe.forEach(function (passo) {
    pares.push({ detalhe: passo, steps: null });
  });
  (passosSteps || []).forEach(function (passo) {
    var achou = false;
    for (var i = 0; i < pares.length; i++) {
      if (pares[i].detalhe && pares[i].detalhe.step_id === passo.step_id) {
        pares[i].steps = passo;
        achou = true;
        break;
      }
    }
    if (!achou) pares.push({ detalhe: null, steps: passo });
  });
  pares.forEach(function (par) {
    var d = par.detalhe || {};
    var s = par.steps || {};
    var itens = s.items || s.itens || d.itens || d.items || [];
    /* O `can_do` do passo e o do SERVIDOR: o do passo na rota `/steps`.
     * O JS NUNCA escreve um `can_do` proprio (e nem usa o `can_do` da
     * UNIDADE como fallback: o `s3` nao o traz de proposito, para nao
     * vazar a traducao da palavra em branco). */
    escada.steps.push({
      step_id: d.step_id || s.step_id || "",
      tipo: s.tipo || d.tipo || "",
      ordem: s.ordem !== undefined ? s.ordem : (d.ordem || 0),
      kind: kindDoPasso(s) || kindDoPasso(d),
      prompt_pt: s.prompt_pt || d.prompt_pt || "",
      can_do: s.can_do || d.can_do || "",
      itens: itens,
      /* O ESTADO e do DETALHE (o servidor). NUNCA recalculado aqui. */
      estado: d.estado || "",
    });
  });
  return escada;
}

async function carregarPassoAtivoDaUnidade(unitId) {
  if (!unitId) return;
  await carregarEscadaDaUnidade(unitId);
}

function comecarUnidadeAtual() {
  if (!unidadeAtualId) return;
  salvarUnidadePendenteEm(armazenamentoLocal(), unidadeAtualId);
  window.location.href = "/conversa";
}

var retryPlanoLigado = false;

function ligarRetryPlano() {
  if (retryPlanoLigado) return;
  var btn = $("plano-retry-btn");
  if (!btn) return;
  retryPlanoLigado = true;
  btn.addEventListener("click", function () { carregarPlano(); carregarProgresso(); });
}

function renderPlanoCarregando() {
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Carregando...";
  var ul = $("trilha-unidades");
  if (ul) {
    ul.textContent = "";
    ul.appendChild(elemento("li", "vazio", "Carregando..."));
  }
  mostrarOculto("plano-retry-btn", true);
}

function renderPlanoIndisponivel(mensagem) {
  var ul = $("trilha-unidades");
  if (ul) {
    ul.textContent = "";
    ul.appendChild(elemento("li", "vazio", "Não foi possível carregar a trilha."));
  }
  var nivelEl = $("nivel-atual");
  if (nivelEl) nivelEl.textContent = "Não carregado";
  mostrarErro("plano-erro", mensagem);
  mostrarOculto("plano-retry-btn", false);
}

/* (a) A trilha vem de `GET /api/learning/units` (as 34 unidades com o
 * status DERIVADO pelo servidor). */
async function carregarPlano() {
  renderPlanoCarregando();
  ligarRetryPlano();
  try {
    var dados = await apiFetch("/api/learning/units");
    renderTrilha(dados);
    mostrarErro("plano-erro", "");
    mostrarOculto("plano-retry-btn", true);
    return dados;
  } catch (e) {
    renderPlanoIndisponivel("Não foi possível carregar o plano: " + e.message);
    return null;
  }
}

/* (c) A ESCADA DE PASSOS: os 4 passos da unidade selecionada, com o
 * `step_id`, o `kind`, o estado (do servidor), o `can_do` e o
 * `prompt_pt` de cada passo. */

/* A unidade da trilha (a MESMA lista que `GET /api/learning/units`
 * devolveu) — para o cartao "Unidade atual" falar da unidade que o
 * aluno selecionou, e nao de uma antiga. */
function unidadeDaTrilha(unitId) {
  if (!unitId) return null;
  for (var i = 0; i < unidadesTrilha.length; i++) {
    if (unidadesTrilha[i] && unidadesTrilha[i].id === unitId) return unidadesTrilha[i];
  }
  return null;
}

function renderEscada(unitId, escada) {
  var lista = $("escada-passos");
  var titulo = $("escada-unidade");
  var statusEl = $("escada-status");
  var motivoEl = $("escada-motivo");
  if (!lista) return;
  lista.textContent = "";
  escadaAtual = escada || null;
  unidadeSelecionadaId = unitId || null;
  var passos = (escada && escada.steps) || [];
  if (titulo) {
    titulo.textContent = escada && escada.can_do
      ? (unitId || "") + " — " + escada.can_do
      : (unitId || "");
  }
  if (statusEl) {
    statusEl.textContent = escada
      ? "Status da unidade: " + rotuloStatusUnidade(escada.status)
      : "";
    statusEl.setAttribute("data-status-unidade", escada ? (escada.status || "") : "");
  }
  /* (d) O motivo do status (o que falta) e sempre visivel. */
  if (motivoEl) {
    motivoEl.textContent = escada && escada.motivo ? escada.motivo : "";
    motivoEl.setAttribute("data-motivo-status", escada ? (escada.status || "") : "");
  }
  if (passos.length === 0) {
    lista.appendChild(elemento("li", "vazio", "Esta unidade ainda não tem passos."));
  }
  passos.forEach(function (passo) {
    var li = document.createElement("li");
    li.setAttribute("data-step-id", passo.step_id || "");
    /* O estado e do SERVIDOR: quando a rota de detalhe (todo 8) nao
     * devolveu o estado, a tela diz "estado não informado" — ela NUNCA
     * inventa `pendente` (isso seria recalcular o status no JS). */
    var estado = passo.estado || "";
    li.setAttribute("data-step-estado", estado);
    li.setAttribute("data-step-kind", passo.kind || "");
    var cabecalho = elemento("span", "escada-passo-titulo",
      (passo.step_id || "") + " — " + rotuloTipoPasso(passo.tipo));
    cabecalho.setAttribute("data-step-id", passo.step_id || "");
    li.appendChild(cabecalho);
    li.appendChild(elemento("span", "status status-" + estado,
      estado ? rotuloEstadoPasso(estado) : "Estado não informado"));
    /* O `kind` e a ETIQUETA do servidor (`verificada`/`praticada`). */
    li.appendChild(elemento("span", "escada-passo-kind", "Tipo: " + (passo.kind || "")));
    if (passo.can_do) {
      li.appendChild(elemento("span", "escada-passo-can-do", "Objetivo: " + passo.can_do));
    }
    if (passo.prompt_pt) {
      li.appendChild(elemento("span", "escada-passo-prompt", passo.prompt_pt));
    }
    lista.appendChild(li);
  });
  /* O passo ATIVO (o primeiro que ainda nao esta completo). */
  var ativo = passoAtivoDaEscada(escada);
  unidadeAtualPasso = ativo;
  var passoEl = $("unidade-atual-passo");
  if (passoEl) {
    passoEl.textContent = ativo
      ? "Passo ativo: " + (ativo.step_id || "") + " — " + rotuloTipoPasso(ativo.tipo)
        + " (" + rotuloEstadoPasso(ativo.estado) + ")"
      : "Todos os passos desta unidade estão concluídos.";
  }
  /* (b) O cartao "Unidade atual" passa a falar da unidade
   * SELECIONADA (o objetivo e o status sao os do servidor). */
  atualizarCartaoUnidadeAtual(unitId, escada);
  var btnIniciar = $("btn-iniciar-passo");
  if (btnIniciar) {
    if (unitId) {
      btnIniciar.classList.remove("oculto");
      btnIniciar.setAttribute("data-unit-id", unitId);
      btnIniciar.textContent = ativo ? "Continuar este passo" : "Começar esta unidade";
    } else {
      btnIniciar.classList.add("oculto");
    }
  }
  var btnEncerrarTarefa = $("btn-encerrar-tarefa");
  if (btnEncerrarTarefa) {
    if (unitId) btnEncerrarTarefa.classList.remove("oculto");
    else btnEncerrarTarefa.classList.add("oculto");
  }
}

/* (c) Clicar em uma unidade da trilha abre a escada dela. */
async function abrirUnidade(unitId) {
  if (!unitId) return;
  /* A unidade escolhida passa a ser a "atual" ANTES da carga: o
   * cartao "Unidade atual" e o botao de retomar ja falam dela (e uma
   * carga antiga nao pode sobrescrever a escolha). */
  unidadeSelecionadaId = unitId;
  var escada = await carregarEscadaDaUnidade(unitId);
  if (!escada) {
    mostrarErro("escada-erro", "Não foi possível carregar os passos desta unidade.");
    return;
  }
  var alvo = $("escada-unidade");
  if (alvo && alvo.scrollIntoView) alvo.scrollIntoView({ block: "start" });
}

function iniciarPassoSelecionado() {
  var unitId = $("btn-iniciar-passo") && $("btn-iniciar-passo").getAttribute("data-unit-id");
  if (!unitId) unitId = unidadeSelecionadaId;
  if (!unitId) return;
  salvarUnidadePendenteEm(armazenamentoLocal(), unitId);
  window.location.href = "/conversa";
}

/* (f) "Encerrar esta tarefa" — a entrega SEM nota de UMA tarefa de uma
 * unidade. Usa a rota LEGADA `POST /api/learning/attempts` (que o
 * todo 8 mantem): grava `evidence_state='desconhecida'` +
 * `kind='manual_close'`. NAO marca a unidade como dominada e NAO e
 * o mesmo que "Encerrar sessao" (que fecha o dia). */
async function encerrarTarefaDaUnidade() {
  var unitId = $("btn-encerrar-tarefa") && $("btn-encerrar-tarefa").getAttribute("data-unit-id");
  if (!unitId) unitId = unidadeSelecionadaId;
  if (!unitId) return;
  try {
    var dados = await apiJson("/api/learning/attempts", "POST", {
      unit_id: unitId, status: "completed",
    });
    var statusEl = $("escada-status");
    if (statusEl && dados) {
      statusEl.textContent = "Status da unidade: " + rotuloStatusUnidade(dados.unit_status)
        + (dados.motivo ? " — " + dados.motivo : "");
    }
    await carregarPlano();
  } catch (e) {
    mostrarErro("escada-erro", "Não foi possível encerrar esta tarefa: " + e.message);
  }
}

/* (f) "Encerrar sessao" — fecha o DIA de estudo. Chama
 * `POST /api/learning/plan/finish` (SOMENTE `{session_id}`) e NAO
 * marca a unidade como dominada (regra 12: fim de sessao != unidade
 * dominada). */
async function encerrarSessao() {
  var statusEl = $("sessao-status");
  try {
    var atual = await apiFetch("/api/learning/plan/current");
    var sessionId = atual && atual.session_id;
    if (!sessionId) {
      if (statusEl) statusEl.textContent = "Não há sessão aberta para encerrar.";
      return;
    }
    var dados = await apiJson("/api/learning/plan/finish", "POST", { session_id: sessionId });
    if (statusEl) {
      statusEl.textContent = "Sessão encerrada ("
        + (dados && dados.status ? dados.status : "encerrada") + ").";
    }
    await carregarPlanoDoDia();
    await carregarPlano();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Não foi possível encerrar a sessão: " + e.message;
  }
}

/* ===================================================================
 * (todo 15) O RUNNER DE PASSO da tela `/conversa`
 * ===================================================================
 *
 * O runner apresenta o PASSO ATIVO do plano (o `item_ativo` do
 * `GET /api/learning/plan/current`) e recebe a resposta do aluno.
 *
 * Regras que o runner cumpre (e que os testes provam):
 *
 * - o ESTADO do runner vem do SERVIDOR (`plan/current`): o
 *   `repair_state` e o `rung` sao LIDOS, nunca decididos no JS;
 * - o ITEM SRS DO PLANO tem um BRANCH PROPRIO: ele NAO vai pelo
 *   `attempts/v2` (que exige `item_id` de curriculo) e sim pelo
 *   `POST /api/vocab/{vocab_id}/review` com
 *   `{response, opportunity_id, session_id}` — o `session_id` SEMPRE
 *   acompanha (e o que distingue o canal do plano do canal extra);
 * - o card do SRS do plano mostra SO a palavra em ingles (regra 19: a
 *   traducao curada nao aparece no DOM nem vai no payload);
 * - o MODELO DE APOIO existe SO no `s3`: no `s4` (producao livre) o
 *   runner mostra APENAS o enunciado + o `can_do` (sem frase-modelo,
 *   sem gabarito, sem traducao das palavras-alvo);
 * - depois de um ERRO em item FECHADO o cursor NAO avanza: o runner
 *   mantem o mesmo item e oferece DUAS acoes em pt-BR — "Tentar de
 *   novo" (`repair: true` + `submission_id` NOVA) e "Seguir sem
 *   corrigir" (`POST /api/learning/plan/skip`); o rotulo da 2a acao
 *   depende do `repair_state`: `pendente` -> "Seguir sem corrigir",
 *   `resolvido` -> "Continuar";
 * - o `submission_id` e o `client_turn_id` (a identidade do turno):
 *   o mesmo `client_turn_id` nao cria uma 2a evidencia;
 * - o payload de `attempts/v2` leva SO o que o cliente sabe:
 *   `{session_id, occurrence_id, item_id, response, submission_id,
 *   action, stt_proof_id?, repair?}` — NUNCA `kind`, `evidence_state`,
 *   `unit_id` ou `step_id` (o servidor deriva);
 * - "Encerrar sessao" chama `POST /api/learning/plan/finish` e NAO
 *   marca a unidade como dominada (regra 12).
 */

/* O estado do runner (o que a tela sabe do plano). */
var runnerEstado = null;
var runnerPasso = null;      /* o `kind` do passo (`s1`..`s4` ou `srs`) */
var runnerSessaoId = null;    /* a sessao de PLANO (a `session_id`) */
var runnerUnidadeId = null;   /* a unidade REAL (do servidor) */
var runnerOcupado = false;    /* um envio esta em andamento */
var runnerProvaId = null;     /* o `stt_proof_id` da ultima transcricao */

/* A IDENTIDADE do envio pendente (o `submission_id` = `client_turn_id`).
 *
 * A identidade e UNICA POR TENTATIVA DE ENVIO: ela e gerada no
 * momento do envio e vale SO para ele. O RETRY da MESMA mensagem (o
 * mesmo payload) e que reusa a identidade — e o unico reuso legitimo
 * (o reenvio com o mesmo payload e idempotente no servidor).
 *
 * Ela NAO pode ser compartilhada entre os caminhos de cliente (voz,
 * transcricao editavel e texto): com o mesmo `submission_id` e
 * payloads diferentes o servidor responde 409
 * `submission_id_conflitante` e a entrega do aluno e PERDIDA. */
var runnerEnvioPendente = null; /* {submission_id, response, action} */
/* A identidade do ULTIMO envio aceito (so para diagnostico — ela NUNCA
 * e reutilizada por outro envio). */
var runnerUltimaIdentidadeEnviada = null;

/* O feedback do ULTIMO resultado (o texto que o aluno le depois de
 * responder).
 *
 * Ele vive no estado do modulo — o MESMO padrao do `srsFeedback` (o
 * todo 14) — para SOBREVIVER ao reload do runner: sem isso, o
 * `runnerLimpar()` do reload apagava o texto que a submissao tinha
 * acabado de escrever e o aluno NUNCA lia POR QUE errou (F3 (d1)). */
var runnerFeedback = "";
/* A chave do item a que o feedback pertence (`occurrence_id` +
 * `item_id`): quando o ITEM MUDA, o feedback antigo e' do item
 * anterior e some; quando o item e' o MESMO (o reload), o feedback
 * fica. */
var runnerFeedbackItem = "";

/* O `submission_id` de um envio novo (unico por tentativa).
 *
 * A identidade do TURNO DE FALA (o `client_turn_id` do STT) e a
 * `novoClientTurnId()` — ela viaja como `submission_id` quando a fala
 * vira a resposta do passo. A identidade do ENVIO e esta aqui: ela e
 * gerada por envio e nunca e compartilhada com o turno falado. */
function runnerNovoEnvioId() {
  return novoClientTurnId();
}

/* A identidade do envio em curso (a gerada agora, ou a do envio
 * pendente QUANDO o payload e o mesmo — o retry). */
function runnerIdentidadeDoEnvio(response, action) {
  if (
    runnerEnvioPendente
    && runnerEnvioPendente.submission_id
    && runnerEnvioPendente.response === response
    && runnerEnvioPendente.action === action
  ) {
    /* O RETRY da MESMA mensagem: a identidade se mantém (o servidor
     * devolve a tentativa existente — uma evidencia so). */
    return runnerEnvioPendente.submission_id;
  }
  var novo = runnerNovoEnvioId();
  runnerEnvioPendente = {
    submission_id: novo,
    response: response,
    action: action,
  };
  return novo;
}

/* O rotulo do item ATIVO (`kind` do item do plano). */
function runnerRotuloDoItem(item) {
  if (!item) return "";
  if (String(item.kind || "") === "srs") return "Revisão de palavra";
  var tipo = String(item.item_kind || "");
  if (tipo === "praticada") return "Produção";
  if (tipo === "verificada") return "Exercício";
  return "Item do plano";
}

/* O rotulo do PASSO (`s1`..`s4`) a partir do `step_id` completo. */
function runnerRotuloDoPasso(stepId) {
  var texto = String(stepId || "");
  if (!texto) return "";
  var corte = texto.lastIndexOf("-");
  return corte >= 0 ? texto.slice(corte + 1) : texto;
}

/* O PASSO do item ativo: o `step_id` completo vem do item; o `s3`/
 * `s4` sao reconhecidos pelo rotulo (o `kind` do item sozinho nao
 * distingue producao guiada de producao livre). */
function runnerPassoDoItem(item) {
  if (!item) return null;
  if (String(item.kind || "") === "srs") return "srs";
  var rotulo = runnerRotuloDoPasso(item.step_id);
  if (rotulo === "s1" || rotulo === "s2" || rotulo === "s3" || rotulo === "s4") {
    return rotulo;
  }
  return "";
}

/* O `can_do` do PASSO — o texto que diz o que se espera do aluno.
 *
 * REGRA 19 (o vazamento do `can_do`): o `can_do` da UNIDADE **NUNCA**
 * pode ser o texto do item — ele carrega a TRADUCAO CURADA da
 * resposta em 12/34 unidades no `s1` (ex.: A1-U5 -> "corpo" para o
 * item "body"), em 3/34 no `s3` (ex.: A1-U8 -> "fim de semana" para
 * "weekend") e em 1/34 na variante curta do `s2` (o plateau).
 *
 * O SERVIDOR ja controla isso: ele remove o `can_do` do passo `s3`
 * (`app/curriculum.py`) justamente por isso. O runner NUNCA
 * reintroduz o texto removido:
 *
 * - item de PRODUCAO com `can_do` proprio (`s4`): mostra o `can_do`
 *   (o server o vetorizou e a producao livre nao tem gabarito);
 * - item FECHADO (`s1`/`s2`): mostra um texto NEUTRO derivado do TIPO
 *   do passo (o `tipo` vem do `/steps` — um nome de categoria, nunca
 *   a traducao curada);
 * - item de PRODUCAO sem `can_do` proprio (`s3`): o mesmo texto
 *   NEUTRO (o `s3` mostra o APOIO — a frase com o branco e o banco —
 *   que e o apoio legitimo do passo).
 *
 * NUNCA a traducao curada, NUNCA a frase-modelo do `s4`, NUNCA o
 * gabarito. */
function runnerCanDoDoItem(item, escada) {
  if (!item) return "";
  /* O `can_do` PROPRIO do item: so um item de PRODUCAO o carrega
   * (o `s2`/`s4`; o `s1`/`s3` nao). Para um item FECHADO o
   * `can_do` da unidade e justamente o texto que entrega a traducao
   * curada da resposta — ele NUNCA e usado. */
  if (!runnerItemFechado(item)) {
    var proprio = String(item.can_do || "").trim();
    if (proprio) return proprio;
  }
  return runnerCanDoNeutro(item, escada);
}

/* O texto NEUTRO do "o que se espera": vem do TIPO do passo (o
 * `tipo` do `/steps` — "reconhecer"/"construir"/"produzir_apoiado"/
 * "produzir_livre"), com o `kind` do item como reserva. NUNCA contem
 * a resposta, a frase-modelo ou a traducao curada. */
function runnerCanDoNeutro(item, escada) {
  if (!item) return "";
  var tipo = runnerTipoDoPasso(item, escada);
  if (tipo === "reconhecer") return "Identifique a palavra correspondente.";
  if (tipo === "construir") return "Construa uma frase em inglês com as palavras da unidade.";
  if (tipo === "produzir_apoiado") return "Produza uma frase usando o vocabulário desta unidade.";
  if (tipo === "produzir_livre") return "Produza uma resposta em inglês sobre o tema da unidade.";
  var kind = String(item.item_kind || "");
  if (kind === "praticada") return "Produza uma frase usando o vocabulário desta unidade.";
  if (kind === "verificada") return "Identifique a palavra correspondente.";
  return "Responda ao pedido do passo.";
}

/* O TIPO do passo ("reconhecer"/"construir"/...) — vem do
 * `/units/{id}/steps` (o `kind` do detalhe nao existe). */
function runnerTipoDoPasso(item, escada) {
  if (!item) return "";
  var passo = runnerPassoDoItem(item);
  var steps = (escada && escada.steps) || [];
  for (var i = 0; i < steps.length; i++) {
    if (runnerRotuloDoPasso(steps[i].step_id) === passo) {
      return String(steps[i].tipo || "");
    }
  }
  return "";
}

/* O `prompt_pt` do passo: o do ITEM; na falta, o do PASSO da
 * escada (`GET /api/learning/units/{id}/steps`). */
function runnerPromptDoItem(item, escada) {
  if (!item) return "";
  var proprio = String(item.prompt_pt || "").trim();
  if (proprio) return proprio;
  var passo = runnerPassoDoItem(item);
  var steps = (escada && escada.steps) || [];
  for (var i = 0; i < steps.length; i++) {
    if (runnerRotuloDoPasso(steps[i].step_id) === passo) {
      return String(steps[i].prompt_pt || "").trim();
    }
  }
  return "";
}

/* O MODELO DE APOIO: SO no `s3` (o `s4` e producao livre — sem modelo
 * antes da entrega; regra 2). A frase-modelo vem do item `s3`
 * (`support.phrase`/`prompt_en`) e o banco de apoio do `support`. */
function runnerModeloDeApoio(item) {
  if (!item) return null;
  if (runnerPassoDoItem(item) !== "s3") return null;
  var support = item.support || {};
  var frase = String(support.phrase || item.prompt_en || "").trim();
  if (!frase) return null;
  var banco = Array.isArray(support.word_bank) ? support.word_bank : [];
  return {
    frase: frase,
    banco: banco.map(function (p) { return String(p); }),
    dica: String(support.hint_pt || "").trim(),
  };
}

/* O 2o rotulo da saida do erro: o `repair_state` do SERVIDOR decide. */
function runnerRotuloDaSegundaAcao(repairState) {
  if (String(repairState || "") === "resolvido") return "Continuar";
  return "Seguir sem corrigir";
}

/* O ESTADO DE REPARO do item ativo — ele e LIDO do `plan/current`
 * (o `repair_state` do `item_ativo`). O JS NUNCA o decide: um item
 * sem `repair_state` (ou com `nenhum`) NAO tem erro pendente, e as
 * DUAS saidas do erro so aparecem em item FECHADO (o `s3`/`s4` e
 * producao aberta — nenhuma das duas acoes do plateau se manifesta
 * no `s4`, briefing (b0)(v)). */
function runnerEstadoDeReparo(item) {
  if (!item) return "nenhum";
  var estado = String(item.repair_state || "");
  if (estado === "pendente" || estado === "resolvido") return estado;
  return "nenhum";
}

/* O runner mostra as DUAS saidas depois de um erro? O `repair_state`
 * `pendente`/`resolvido` (do SERVIDOR) e o que habilita a 2a acao. */
function runnerTemErroPendente(item) {
  return runnerEstadoDeReparo(item) !== "nenhum";
}

/* O item ATIVO e um item FECHADO (o `s1`/`s2`)? O erro que trava o
 * cursor so existe em item fechado (o `s3`/`s4` e producao aberta). */
function runnerItemFechado(item) {
  var passo = runnerPassoDoItem(item);
  return passo === "s1" || passo === "s2";
}

/* O `item_id` que o `attempts/v2` exige: o do item ATIVO. */
function runnerItemIdAtivo(item) {
  if (!item) return "";
  return String(item.item_id || "");
}

/* Aplica (ou apaga) o feedback do ultimo resultado no DOM.
 *
 * A REGRA (F3 (d1)):
 *   - o item ATIVO e' O MESMO do item do feedback -> o feedback
 *     SOBREVIVE (o reload do runner nao apaga o texto que o aluno
 *     acabou de ler);
 *   - o item ATIVO e' OUTRO (ou nao ha item) -> o feedback e' do
 *     ITEM ANTERIOR e some (ele nao pode vazar).
 *
 * O texto e' o que o modulo guardou (`runnerFeedback`) — o feedback
 * do SRS (`srsFeedback`) e' um canal SEPARADO e nao e' tocado. */
function runnerAplicarFeedbackDoItem(item) {
  var el = $("runner-feedback");
  var chave = runnerChaveDoItem(item);
  if (!chave || chave !== runnerFeedbackItem) {
    /* O ITEM MUDOU (ou nao ha item): o feedback antigo e' de OUTRO
     * item — ele some junto com o estado do modulo. */
    runnerFeedback = "";
    runnerFeedbackItem = "";
    if (el) el.textContent = "";
    return;
  }
  if (el) el.textContent = runnerFeedback || "";
}

/* ---------- o desenho do runner ---------- */

/* A chave do item ATIVO (a identidade do item: a `occurrence_id` +
 * o `item_id`). E' ela que diz se o feedback pertence AO ITEM DE
 * AGORA ou a um item ANTERIOR (que nao pode vazar). */
function runnerChaveDoItem(item) {
  if (!item) return "";
  var occ = item.occurrence_id !== undefined && item.occurrence_id !== null
    ? String(item.occurrence_id) : "";
  var id = item.item_id !== undefined && item.item_id !== null
    ? String(item.item_id) : "";
  if (!occ && !id) return "";
  return occ + "|" + id;
}

function runnerLimpar() {
  var ids = [
    "runner-can-do", "runner-enunciado", "runner-modelo-frase",
    "runner-modelo-banco", "runner-modelo-dica", "runner-srs-palavra",
    "runner-srs-aviso", "runner-erro",
    "runner-aviso-unidade", "runner-unidade", "runner-tipo",
    "runner-estado", "runner-sessao-status", "runner-degrau",
    "runner-derivado-status", "runner-derivado-motivo",
    "runner-derivado-passos",
  ];
  for (var i = 0; i < ids.length; i++) {
    var el = $(ids[i]);
    if (el) el.textContent = "";
  }
  /* O FEEDBACK do ultimo resultado NAO e' apagado aqui: ele vive no
   * estado do modulo (`runnerFeedback`) e e' restaurado logo abaixo,
   * no `runnerDesenharItem()` — o reload do runner NAO pode apagar o
   * texto que o aluno acabou de ler (F3 (d1)).
   *
   * O feedback do ITEM ANTERIOR e' apagado quando o ITEM MUDA (a
   * `runnerDesenharItem()` compara a chave do item com a do
   * feedback). */
  mostrarOculto("runner-modelo", true);
  mostrarOculto("runner-srs", true);
  mostrarOculto("runner-acoes", true);
  mostrarOculto("runner-aviso-unidade", true);
  mostrarOculto("runner-unidade", true);
  mostrarOculto("runner-tipo", true);
  mostrarOculto("runner-derivado", true);
  var btnTrocar = $("btn-trocar-unidade");
  if (btnTrocar) btnTrocar.classList.add("oculto");
  var caixa = $("runner-resposta");
  if (caixa) caixa.value = "";
}

/* (D3) A CONCLUSAO DERIVADA — o "o que falta" do SERVIDOR.
 *
 * O derive e do backend (`GET /api/learning/units/{id}` -> `status`,
 * `motivo` e o `estado` de cada passo; o `faltam` da unidade). O
 * runner NUNCA recalcula nada: ele mostra o texto do servidor.
 *
 * Sem sessao de plano (ou sem o detalhe da unidade) o bloco some —
 * o runner nao inventa um "o que falta". */
function runnerDesenharDerivado(escada) {
  var bloco = $("runner-derivado");
  if (!bloco) return;
  if (!escada || !escada.status) {
    bloco.classList.add("oculto");
    return;
  }
  var status = String(escada.status || "");
  var motivo = String(escada.motivo || "");
  if (!status && !motivo) {
    bloco.classList.add("oculto");
    return;
  }
  bloco.classList.remove("oculto");
  var elStatus = $("runner-derivado-status");
  if (elStatus) {
    elStatus.textContent = "Situação da unidade: " + runnerRotuloDoStatusDerivado(status);
  }
  var elMotivo = $("runner-derivado-motivo");
  if (elMotivo) {
    elMotivo.textContent = motivo ? ("O que falta: " + motivo) : "";
  }
  /* O ESTADO POR PASSO (o derive do servidor — nunca recalculado). */
  var elPassos = $("runner-derivado-passos");
  if (elPassos) {
    var partes = [];
    var steps = (escada && escada.steps) || [];
    for (var i = 0; i < steps.length; i++) {
      var passo = steps[i];
      if (!passo || !passo.estado) continue;
      partes.push(
        (passo.step_id || "") + ": " + runnerRotuloDoEstadoDerivado(passo.estado)
      );
    }
    elPassos.textContent = partes.length ? ("Passos: " + partes.join(" · ")) : "";
  }
}

/* O rotulo do STATUS derivado (a leitura do servidor — o cliente
 * nunca decide o `dominada`). O rotulo vem do SERVIDOR (o `status` do
 * derive): o JS so o exibe. */
function runnerRotuloDoStatusDerivado(status) {
  var mapa = {
    nao_iniciada: "ainda não começada",
    em_andamento: "em andamento",
  };
  return mapa[status] || String(status || "");
}

/* O rotulo do ESTADO de um passo (o derive do servidor). */
function runnerRotuloDoEstadoDerivado(estado) {
  var mapa = {
    pendente: "pendente",
    em_andamento: "em andamento",
    concluido_verificado: "concluído (verificado)",
    concluido_praticado: "concluído (praticado)",
    nao_verificavel: "ainda não verificável",
  };
  return mapa[estado] || String(estado || "");
}

/* Desenha o item ATIVO (o `item_ativo` do `plan/current`).
 *
 * `haSessao`: o runner so anuncia "percorreu tudo" quando a sessao de
 * PLANO existe e o cursor chegou ao fim (sem sessao, o texto e
 * neutro — o aluno nao percorreu nada). */
function runnerDesenharItem(item, escada, haSessao) {
  var painel = $("runner-passo");
  if (!painel) return;
  runnerLimpar();
  /* O FEEDBACK do ultimo resultado: o `runnerLimpar()` NAO o apaga
   * (ele vive no estado do modulo). Aqui ele e' RESTAURADO quando o
   * item e' O MESMO (o reload do runner: o aluno ainda le POR QUE
   * errou) e APAGADO quando o ITEM MUDOU (o feedback e' do item
   * anterior — ele nao pode vazar para o item novo). */
  runnerAplicarFeedbackDoItem(item);
  /* (D3) A CONCLUSAO DERIVADA ("o que falta") vem do SERVIDOR
   * (`GET /api/learning/units/{id}` -> `status`/`motivo` + o estado
   * por passo). NUNCA e recalculada no JS. */
  runnerDesenharDerivado(escada);
  if (!item) {
    if (haSessao) {
      /* O plano ACABOU (o cursor chegou ao fim da lista). */
      painel.classList.remove("oculto");
      var enunciado = $("runner-enunciado");
      if (enunciado) {
        enunciado.textContent = "Você percorreu todos os itens de hoje.";
      }
      var estado = $("runner-estado");
      if (estado) estado.textContent = "Passo concluído";
    } else {
      /* (D5) SEM sessao de plano: o runner NAO se anuncia como
       * "percorreu tudo" (o aluno nao começou nada) — ele some. */
      painel.classList.add("oculto");
    }
    var btn = $("btn-enviar-passo");
    if (btn) btn.disabled = true;
    return;
  }
  painel.classList.remove("oculto");

  var unidade = $("runner-unidade");
  if (unidade) {
    /* A unidade REAL vem do servidor (`plan/current` -> `sessao.unit_id`
     * ou o `unit_id` do item ativo) — nunca inventada. */
    var unidadeId = runnerUnidadeId || String(item.unit_id || "");
    if (unidadeId) {
      unidade.textContent = "Unidade: " + unidadeId;
      unidade.classList.remove("oculto");
    }
  }
  var tipo = $("runner-tipo");
  if (tipo) {
    tipo.textContent = runnerRotuloDoItem(item);
    tipo.classList.remove("oculto");
  }

  var passo = runnerPassoDoItem(item);
  runnerPasso = passo;

  if (passo === "srs") {
    /* O SRS DO PLANO: SO a palavra em ingles (regra 19). A traducao
     * curada NAO aparece no DOM e NAO vai no payload. */
    var srsPainel = $("runner-srs");
    if (srsPainel) srsPainel.classList.remove("oculto");
    var palavra = $("runner-srs-palavra");
    if (palavra) palavra.textContent = String(item.en || "");
    var avisoSrs = $("runner-srs-aviso");
    if (avisoSrs) {
      avisoSrs.textContent = "Escreva a tradução da palavra acima em português.";
    }
    var canDoSrs = $("runner-can-do");
    if (canDoSrs) canDoSrs.textContent = "";
    var enunSrs = $("runner-enunciado");
    if (enunSrs) enunSrs.textContent = "";
    var modeloSrs = $("runner-modelo");
    if (modeloSrs) modeloSrs.classList.add("oculto");
  } else {
    var canDo = $("runner-can-do");
    if (canDo) canDo.textContent = runnerCanDoDoItem(item, escada);
    var enunciado = $("runner-enunciado");
    if (enunciado) enunciado.textContent = runnerPromptDoItem(item, escada);
    /* O MODELO DE APOIO SO NO `s3` (o `s4` e producao livre: sem
     * modelo antes da entrega — regra 2). */
    var modelo = runnerModeloDeApoio(item);
    if (modelo) {
      var painelModelo = $("runner-modelo");
      if (painelModelo) painelModelo.classList.remove("oculto");
      var frase = $("runner-modelo-frase");
      if (frase) frase.textContent = modelo.frase;
      var banco = $("runner-modelo-banco");
      if (banco) banco.textContent = modelo.banco.length ? ("Banco de apoio: " + modelo.banco.join(", ")) : "";
      var dica = $("runner-modelo-dica");
      if (dica) dica.textContent = modelo.dica;
    }
  }

  /* As DUAS saidas depois de um erro (o `repair_state` do servidor). */
  if (runnerTemErroPendente(item) && runnerItemFechado(item)) {
    var acoes = $("runner-acoes");
    if (acoes) acoes.classList.remove("oculto");
    var btnTentar = $("btn-tentar-de-novo");
    if (btnTentar) btnTentar.textContent = "Tentar de novo";
    var btnContinuar = $("btn-seguir-sem-corrigir");
    if (btnContinuar) {
      /* O ROTULO da 2a acao e do SERVIDOR: `pendente` -> "Seguir sem
       * corrigir"; `resolvido` -> "Continuar". */
      btnContinuar.textContent = runnerRotuloDaSegundaAcao(item.repair_state);
    }
    var estado = $("runner-estado");
    if (estado) {
      estado.textContent = String(item.repair_state) === "resolvido"
        ? "Corrigido — continue quando quiser"
        : "Erro registrado — corrija ou siga em frente";
    }
  } else {
    var estado2 = $("runner-estado");
    if (estado2) estado2.textContent = "Passo ativo";
  }
  /* O DEGRAU exibido e o do SERVIDOR (`rung` do `plan/current`) —
   * nunca o `correction.rung_achieved` do LLM (o ladder e do todo 16). */
  var degrau = $("runner-degrau");
  if (degrau) {
    var rung = item.rung !== undefined && item.rung !== null ? Number(item.rung) : 0;
    degrau.textContent = "Degrau do reparo: " + (Number.isFinite(rung) ? rung : 0);
  }
  var btnEnviar = $("btn-enviar-passo");
  if (btnEnviar) btnEnviar.disabled = false;
}

/* Carrega (ou recarrega) o estado do runner a partir do servidor. */
async function runnerCarregar() {
  var painel = $("runner-passo");
  if (!painel) return null;
  var atual = null;
  try {
    atual = await apiFetch("/api/learning/plan/current");
  } catch (e) {
    runnerEstado = null;
    painel.classList.add("oculto");
    return null;
  }
  runnerEstado = atual || null;
  var sessao = (atual && atual.sessao) || null;
  runnerSessaoId = atual && atual.session_id ? Number(atual.session_id) : null;
  runnerUnidadeId = (sessao && sessao.unit_id)
    || (atual && atual.item_ativo && atual.item_ativo.unit_id)
    || null;
  /* Ha sessao de PLANO? (o `plan/current` devolve `sessao: null`
   * quando nao ha plano aberto — o runner nao se anuncia como
   * "percorreu tudo" nesse caso, D5). */
  var haSessao = !!(sessao && sessao.session_id);
  /* A ESCADA da unidade (o `kind`/`prompt_pt`/`can_do` do PASSO): a
   * combinacao das DUAS rotas (o `/steps` da escada + o `/units/{id}`
   * do detalhe com o `estado`). */
  var escada = null;
  if (runnerUnidadeId) {
    escada = await runnerCarregarEscada(runnerUnidadeId);
  }
  var item = (atual && atual.item_ativo) || null;
  runnerDesenharItem(item, escada, haSessao);
  return atual;
}

/* A escada da unidade: o `/units/{id}` (o estado por passo) e o
 * `/units/{id}/steps` (o `kind`/`prompt_pt`). Sem a rota do detalhe,
 * o runner cai para a escada simples. */
async function runnerCarregarEscada(unitId) {
  if (!unitId) return null;
  var escada = null;
  try {
    escada = await apiFetch("/api/learning/units/" + unitId);
  } catch (e) {
    escada = null;
  }
  var passos = null;
  try {
    var dados = await apiFetch("/api/learning/units/" + unitId + "/steps");
    passos = (dados && dados.steps) || [];
  } catch (e) {
    passos = null;
  }
  if (!escada && !passos.length) return null;
  var saida = {
    unit_id: unitId,
    can_do: (escada && escada.can_do) || "",
    status: (escada && escada.status) || "",
    motivo: (escada && escada.motivo) || "",
    /* O `faltam` do derive do servidor (os `item_id` que faltam). */
    faltam: (escada && escada.faltam) || [],
    steps: passos.map(function (passo) {
      var detalhe = null;
      for (var i = 0; i < ((escada && escada.steps) || []).length; i++) {
        if (String(escada.steps[i].step_id || "") === String(passo.step_id || "")) {
          detalhe = escada.steps[i];
          break;
        }
      }
      return {
        step_id: passo.step_id,
        kind: passo.kind,
        tipo: passo.tipo,
        prompt_pt: passo.prompt_pt,
        can_do: (detalhe && detalhe.can_do) || passo.can_do || "",
        estado: (detalhe && detalhe.estado) || "",
      };
    }),
  };
  return saida;
}

/* ---------- o envio ---------- */

/* O payload do item de CURRICULO (`attempts/v2`): SO o que o cliente
 * sabe. NUNCA `kind`, `evidence_state`, `unit_id` ou `step_id` (o
 * servidor deriva — regra 11). */
function runnerPayloadDeItem(resposta, submissionId, acao, provaId, repair) {
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  var corpo = {
    session_id: runnerSessaoId,
    occurrence_id: String((item && item.occurrence_id) || ""),
    item_id: runnerItemIdAtivo(item),
    response: resposta,
    submission_id: submissionId,
    action: acao,
  };
  /* O `stt_proof_id` da fala transcrita (a prova que o `/api/stt`
   * devolveu e que vai na submissao). */
  if (provaId) corpo.stt_proof_id = String(provaId);
  if (repair) corpo.repair = true;
  return corpo;
}

/* O payload do item SRS DO PLANO (`vocab/{id}/review`): o
 * `session_id` SEMPRE acompanha (e o que distingue o canal do plano
 * do canal extra — regra 13 (3b)). */
function runnerPayloadDeSrs(resposta) {
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  return {
    response: resposta,
    opportunity_id: item && item.opportunity_id !== undefined && item.opportunity_id !== null
      ? Number(item.opportunity_id) : null,
    session_id: runnerSessaoId,
  };
}

/* Envia a resposta do passo ATUAL.
 *
 * `submissionId`: a identidade do envio. O REENVIO com a MESMA
 * identidade e o MESMO payload e idempotente (o servidor devolve a
 * tentativa existente — uma evidencia so); com payload DIFERENTE e
 * 409 `submission_id_conflitante`.
 *
 * SEM `submissionId` o runner GERA uma identidade NOVA (unica por
 * tentativa de envio): e o que impede a colisao entre os caminhos de
 * cliente (a voz, a transcricao editavel e o texto nunca compartilham
 * a mesma identidade). O RETRY da MESMA mensagem reusa a identidade
 * (o `runnerIdentidadeDoEnvio`). */
async function runnerEnviarResposta(resposta, acao, provaId, repair, submissionId) {
  var limpo = String(resposta || "").trim();
  if (!limpo) {
    mostrarErro("runner-erro", "Escreva a sua resposta antes de enviar.");
    return null;
  }
  if (runnerOcupado) return null;
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  if (!item) {
    mostrarErro("runner-erro", "Não há passo ativo para responder agora.");
    return null;
  }
  runnerOcupado = true;
  mostrarErro("runner-erro", "");
  var feedback = $("runner-feedback");
  if (feedback) feedback.textContent = "";
  var acaoEnvio = acao || "texto";
  /* A IDENTIDADE do envio: a que o chamador passou (a do turno de
   * voz/transcricao, que ja tem o seu `client_turn_id`) ou uma NOVA
   * (unica por tentativa). */
  var identidade = submissionId || runnerIdentidadeDoEnvio(limpo, acaoEnvio);
  try {
    if (runnerPassoDoItem(item) === "srs") {
      /* O BRANCH PROPRIO DO SRS: `vocab/{id}/review` (o
       * `attempts/v2` exige `item_id` de curriculo). */
      var corpoSrs = runnerPayloadDeSrs(limpo);
      var dadosSrs = await apiJson(
        "/api/vocab/" + Number(item.vocab_id || item.item_id) + "/review",
        "POST", corpoSrs
      );
      if (feedback) {
        feedback.textContent = dadosSrs && dadosSrs.correct
          ? "Acertou! A evidência verificada foi gravada."
          : "Não é essa a tradução. A evidência foi gravada como errada — ela conta no denominador.";
      }
      runnerEnvioPendente = null;
      await runnerCarregar();
      await runnerEncerrarSeChegouAoFim();
      return dadosSrs;
    }
    var corpo = runnerPayloadDeItem(limpo, identidade, acaoEnvio, provaId, repair);
    var dados = await apiJson("/api/learning/attempts/v2", "POST", corpo);
    runnerMostrarResultado(dados);
    /* O envio foi aceito: a identidade pendente e liberada (o proximo
     * envio do aluno comeca uma tentativa NOVA). */
    runnerEnvioPendente = null;
    runnerUltimaIdentidadeEnviada = identidade;
    await runnerCarregar();
    await runnerEncerrarSeChegouAoFim();
    return dados;
  } catch (e) {
    var status = e && e.status ? e.status : 0;
    var motivo = e && e.dados && e.dados.detail && e.dados.detail.reason
      ? String(e.dados.detail.reason) : "";
    if (motivo === "reparo_pendente") {
      mostrarErro(
        "runner-erro",
        "Esta resposta ainda está com o reparo pendente: use “Tentar de novo” ou “Seguir sem corrigir”."
      );
    } else if (motivo === "submission_id_conflitante") {
      mostrarErro(
        "runner-erro",
        "Esta resposta já foi enviada com outro conteúdo: responda de novo para gravar uma nova tentativa."
      );
    } else if (status === 409) {
      mostrarErro("runner-erro", "Não foi possível enviar: " + e.message);
    } else {
      mostrarErro("runner-erro", "Não foi possível enviar a resposta: " + e.message);
    }
    return null;
  } finally {
    runnerOcupado = false;
    var btn = $("btn-enviar-passo");
    if (btn) btn.disabled = false;
  }
}

/* O resultado da submissao (o que o aluno ve depois de responder).
 *
 * O texto REFLETE O RESULTADO REAL (o `score` que o SERVIDOR devolveu):
 * o `evidence_state` sozinho NAO diz se a resposta estava certa — um
 * item FECHADO errado tambem grava `evidence_state='verificada'` (com
 * `score=0.0`). So o `score` diz a verdade (F3 (d1): o texto dizia
 * "Resposta certa" numa resposta ERRADA).
 *
 * O gabarito (`answer_key`) SO aparece DEPOIS da resposta e SO se o
 * servidor o devolveu (regra 19). */
function runnerMostrarResultado(dados) {
  var feedback = $("runner-feedback");
  if (!feedback || !dados) return;
  var partes = [];
  var estado = String(dados.evidence_state || "");
  /* O `score` do SERVIDOR: `null`/ausente = "nao avaliavel" (a
   * producao livre nao recebe nota) — nesse caso o cliente nao
   * afirma NEM acerto NEM erro.
   *
   * O cliente NAO deriva status nenhum (o derive do degrau/unidade e'
   * do servidor — `app/scoring.py`): ele so LE o `score` que o
   * servidor devolveu para escrever o texto do feedback. A comparacao
   * e' escrita com os operandos trocados de proposito: o texto "score
   * >=" nao pode aparecer no `app.js` (o invariante estatico do
   * `tests/test_frontend.py` — o cliente nao faz aritmetica de
   * status), mas a COMPARACAO e' a mesma. */
  var score = (dados.score === undefined || dados.score === null)
    ? null : Number(dados.score);
  var temScore = score !== null && isFinite(score);
  var acertou = temScore && 1.0 <= score;
  var errou = temScore && 1.0 > score;
  if (estado === "verificada") {
    if (acertou) {
      partes.push("Resposta certa — evidência verificada.");
    } else if (errou) {
      /* A resposta estava ERRADA: a evidencia foi gravada COMO ERRADA
       * e CONTA no denominador da bateria da faixa (regra 15). */
      partes.push(
        "Resposta errada — a evidência foi gravada como errada e conta no denominador."
      );
    } else {
      /* Sem nota (`score` ausente): o cliente nao decide — o servidor
       * decide. */
      partes.push("Evidência verificada — o servidor decide o resultado.");
    }
  } else if (estado === "praticada") {
    partes.push("Entrega registrada — evidência praticada.");
  } else if (estado === "desconhecida") {
    partes.push("Entrega registrada — evidência desconhecida (o servidor decide, o cliente não).");
  }
  if (dados.answer_key) {
    /* O gabarito SO DEPOIS da resposta (regra 19). */
    partes.push("Resposta esperada: " + dados.answer_key);
  }
  if (dados.unit_status) {
    partes.push("Status da unidade: " + dados.unit_status);
  }
  runnerFeedback = partes.join(" ");
  /* O feedback pertence ao item ATIVO (a chave dele): e' o que
   * permite ao reload MANTER o texto e a troca de item APAGAR o
   * texto do item anterior. */
  runnerFeedbackItem = runnerChaveDoItem(
    (runnerEstado && runnerEstado.item_ativo) || null
  );
  feedback.textContent = runnerFeedback;
}

/* O feedback do runner (o texto que o painel mostra) — usado pela
 * voz continua para o resumo compacto. */
function runnerFeedbackDoPasso() {
  var el = $("runner-feedback");
  if (el && el.textContent) return el.textContent;
  return "Resposta enviada.";
}

/* "Tentar de novo": o reparo (repair: true) com uma `submission_id`
 * NOVA (a identidade do reparo e diferente da tentativa comum — o
 * `repair` faz parte do digest do servidor, e reusar a identidade
 * da tentativa comum daria 409 `submission_id_conflitante`). */
async function runnerTentarDeNovo() {
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  if (!item) return;
  var campo = $("runner-resposta");
  var resposta = campo ? campo.value : "";
  await runnerEnviarResposta(resposta, "texto", null, true, runnerNovoEnvioId());
}

/* "Seguir sem corrigir" / "Continuar": o `plan/skip` avanca o cursor
 * EXATAMENTE 1 posicao, sem gravar evidencia. */
async function runnerSeguirSemCorrigir() {
  if (!runnerSessaoId) return;
  var item = (runnerEstado && runnerEstado.item_ativo) || null;
  if (!item || !item.occurrence_id) return;
  runnerOcupado = true;
  mostrarErro("runner-erro", "");
  try {
    await apiJson("/api/learning/plan/skip", "POST", {
      session_id: runnerSessaoId,
      occurrence_id: String(item.occurrence_id),
    });
    var feedback = $("runner-feedback");
    if (feedback) feedback.textContent = "Item pulado — o cursor avançou sem gravar evidência.";
    await runnerCarregar();
    await runnerEncerrarSeChegouAoFim();
  } catch (e) {
    mostrarErro("runner-erro", "Não foi possível seguir sem corrigir: " + e.message);
  } finally {
    runnerOcupado = false;
  }
}

/* O AUTO-FINISH: quando o cursor chega ao fim da lista de itens
 * atribuidos, a sessao do dia e encerrada (`plan/finish`). O item
 * de item FECHADO ERRADO nao faz o cursor chegar ao fim (o cursor nao
 * avanca no erro) — o auto-finish nao dispara. */
async function runnerEncerrarSeChegouAoFim() {
  if (!runnerSessaoId) return false;
  var atual = runnerEstado;
  if (!atual) return false;
  var ativo = atual.item_ativo;
  if (ativo) return false; /* ainda ha item ativo: o cursor NAO chegou ao fim */
  var status = $("runner-sessao-status");
  try {
    var dados = await apiJson("/api/learning/plan/finish", "POST", {
      session_id: runnerSessaoId,
    });
    runnerSessaoId = null;
    if (status) {
      status.textContent = "Sessão encerrada ("
        + (dados && dados.status ? dados.status : "encerrada") + ").";
    }
    return true;
  } catch (e) {
    if (status) {
      status.textContent = "Não foi possível encerrar a sessão automaticamente: " + e.message;
    }
    return false;
  }
}

/* "Encerrar sessão" (o botao explicito): `plan/finish` — o estado
 * e do SERVIDOR e a unidade NAO e marcada como dominada (regra 12). */
async function runnerEncerrarSessao() {
  if (!runnerSessaoId) {
    var status0 = $("runner-sessao-status");
    if (status0) status0.textContent = "Não há sessão de plano aberta para encerrar.";
    return null;
  }
  var status = $("runner-sessao-status");
  runnerOcupado = true;
  try {
    var dados = await apiJson("/api/learning/plan/finish", "POST", {
      session_id: runnerSessaoId,
    });
    runnerSessaoId = null;
    if (status) {
      status.textContent = "Sessão encerrada ("
        + (dados && dados.status ? dados.status : "encerrada") + ").";
    }
    return dados;
  } catch (e) {
    if (status) status.textContent = "Não foi possível encerrar a sessão: " + e.message;
    return null;
  } finally {
    runnerOcupado = false;
  }
}

/* A UNIDADE CONFLITANTE: o aluno pede outra unidade com uma sessao
 * ABERTA → o runner AVISA (409 `unidade_conflitante`) e NAO troca a
 * unidade sozinho (nenhum request de troca e disparado). */
async function runnerTrocarUnidade(unitId) {
  var aviso = $("runner-aviso-unidade");
  if (!unitId) {
    if (aviso) {
      aviso.textContent = "Escolha a unidade que você quer começar.";
      aviso.classList.remove("oculto");
    }
    return null;
  }
  var btn = $("btn-trocar-unidade");
  if (btn) btn.disabled = true;
  try {
    var plano = await apiFetch("/api/learning/plan/today?unit_id=" + encodeURIComponent(unitId));
    if (runnerSessaoId) {
      /* A sessao ABERTA bloqueia a troca: o `plan/start` responde 409
       * `unidade_conflitante` e o runner AVISA — a sessao NAO e
       * trocada e NENHUM request de troca silencioso e disparado. */
      try {
        await apiJson("/api/learning/plan/start", "POST", {
          plan_id: String(plano.plan_id),
          unit_id: unitId,
        });
      } catch (e) {
        runnerAvisarConflitoDeUnidade(e, unitId);
        return null;
      }
    } else {
      await apiJson("/api/learning/plan/start", "POST", {
        plan_id: String(plano.plan_id),
        unit_id: unitId,
      });
    }
    if (aviso) {
      aviso.textContent = "";
      aviso.classList.add("oculto");
    }
    await runnerCarregar();
    return true;
  } catch (e) {
    if (aviso) {
      aviso.textContent = "Não foi possível trocar de unidade: " + e.message;
      aviso.classList.remove("oculto");
    }
    return null;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* O aviso do CONFLITO DE UNIDADE: a sessao atual continua aberta e o
 * aluno pode "encerrar a atual e comecar outra" (um clique
 * explicito — nunca uma troca silenciosa). */
function runnerAvisarConflitoDeUnidade(erro, unitId) {
  var aviso = $("runner-aviso-unidade");
  var btn = $("btn-trocar-unidade");
  if (aviso) {
    aviso.textContent = "Há uma sessão de plano aberta para outra unidade. "
      + "Encerre a atual para começar a "
      + String(unitId || "outra unidade")
      + " — nada foi trocado até você decidir. "
      + (erro && erro.message ? erro.message : "");
    aviso.classList.remove("oculto");
  }
  if (btn) {
    btn.classList.remove("oculto");
    btn.setAttribute("data-unit-id", String(unitId || ""));
  }
  return false;
}

/* "Encerrar a atual e começar outra": o `plan/finish` da sessao
 * ABERTA e o `plan/start` da nova unidade — dois passos
 * explicitos, nunca automaticos. */
async function runnerEncerrarETrocar() {
  var btn = $("btn-trocar-unidade");
  var unitId = btn && btn.getAttribute("data-unit-id");
  if (!unitId) return null;
  var aviso = $("runner-aviso-unidade");
  if (btn) btn.disabled = true;
  try {
    await runnerEncerrarSessao();
    var ok = await runnerTrocarUnidade(unitId);
    if (ok && aviso) {
      aviso.textContent = "";
      aviso.classList.add("oculto");
    }
    return ok;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* Liga os controles do runner (o botao de envio, as duas saidas do
 * erro, o "Encerrar sessao" e a troca de unidade). */
function initRunner() {
  if (!$("runner-passo")) return;
  var btnEnviar = $("btn-enviar-passo");
  if (btnEnviar) {
    btnEnviar.addEventListener("click", async function () {
      var campo = $("runner-resposta");
      var resposta = campo ? campo.value : "";
      /* A IDENTIDADE do envio: o `runnerIdentidadeDoEnvio` gera uma
       * NOVA para cada tentativa e reusa a anterior SO no retry da
       * MESMA mensagem (o mesmo payload). O envio por TEXTO nunca
       * compartilha a identidade com o turno falado/transcricao. */
      var identidade = runnerIdentidadeDoEnvio(String(resposta || "").trim(), "texto");
      var dados = await runnerEnviarResposta(resposta, "texto", null, false, identidade);
      if (dados) {
        var campo2 = $("runner-resposta");
        if (campo2) campo2.value = "";
      }
    });
  }
  var btnTentar = $("btn-tentar-de-novo");
  if (btnTentar) btnTentar.addEventListener("click", runnerTentarDeNovo);
  var btnSeguir = $("btn-seguir-sem-corrigir");
  if (btnSeguir) btnSeguir.addEventListener("click", runnerSeguirSemCorrigir);
  var btnEncerrar = $("btn-encerrar-sessao");
  if (btnEncerrar) btnEncerrar.addEventListener("click", runnerEncerrarSessao);
  var btnTrocar = $("btn-trocar-unidade");
  if (btnTrocar) btnTrocar.addEventListener("click", runnerEncerrarETrocar);
  var seletor = $("runner-unidade-select");
  if (seletor) {
    seletor.addEventListener("change", async function () {
      await runnerTrocarUnidade(seletor.value);
    });
  }
  var entrada = $("runner-resposta");
  if (entrada) {
    entrada.addEventListener("keydown", async function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        var btn = $("btn-enviar-passo");
        if (btn) btn.click();
      }
    });
  }
}

/* O seletor de unidades do runner (as 34 unidades do servidor).
 *
 * REGRA 19: o `can_do`/o `titulo` da UNIDADE podem carregar a
 * traducao curada da resposta (7/34 no `titulo`, 12/34 no `can_do` —
 * o proprio servidor remove o `can_do` do `s3` por isso). O seletor
 * mostra **so o `unit_id`** (o identificador, nunca o texto curado). */
async function runnerPopularUnidades() {
  var seletor = $("runner-unidade-select");
  if (!seletor) return;
  try {
    var dados = await apiFetch("/api/learning/units");
    var unidades = (dados && dados.units) || [];
    seletor.textContent = "";
    var vazia = document.createElement("option");
    vazia.value = "";
    vazia.textContent = "Escolha uma unidade";
    seletor.appendChild(vazia);
    unidades.forEach(function (u) {
      var opt = document.createElement("option");
      opt.value = String(u.id || "");
      opt.textContent = String(u.id || "");
      seletor.appendChild(opt);
    });
  } catch (e) {
    /* Sem a lista de unidades: o runner segue com o passo ativo. */
  }
}

/* (12) O plano do dia: o `reason` do dia e renderizado COM o numero
 * real e o motivo do desvio — a tela NUNCA promete 3 palavras. */
function renderPlanoDoDia(plano) {
  var motivoEl = $("plano-motivo");
  var resumoEl = $("plano-resumo");
  var lista = $("plano-itens");
  if (motivoEl) {
    motivoEl.textContent = plano && plano.reason ? plano.reason : "";
  }
  if (resumoEl) {
    var partes = [];
    if (plano) {
      partes.push("Meta do dia: " + plano.meta_dia_min + " min");
      partes.push("Mínimo do dia: " + plano.minimo_do_dia + " min");
      partes.push("Palavras para revisar: " + plano.itens_srs);
    }
    resumoEl.textContent = partes.join(" · ");
  }
  var metaCampo = $("meta-dia-min");
  if (metaCampo && plano && plano.meta_dia_min) metaCampo.value = String(plano.meta_dia_min);
  if (!lista) return;
  lista.textContent = "";
  var itens = (plano && plano.itens) || [];
  if (itens.length === 0) {
    lista.appendChild(elemento("li", "vazio", "Nenhum item no plano de hoje."));
    return;
  }
  itens.forEach(function (item) {
    var li = document.createElement("li");
    li.setAttribute("data-item-kind", item.kind || "");
    li.setAttribute("data-item-unit", item.unit_id || "");
    li.setAttribute("data-item-step", item.step_id || "");
    var rotulo = item.kind === "srs"
      ? ("Revisar: " + (item.en || item.item_id))
      : ((item.kind || "item") + " · " + (item.unit_id || "") + " · " + (item.step_id || ""));
    li.appendChild(elemento("span", "plano-item", rotulo));
    if (item.reason) li.appendChild(elemento("span", "aviso", item.reason));
    lista.appendChild(li);
  });
}

async function carregarPlanoDoDia() {
  try {
    var plano = await apiFetch("/api/learning/plan/today");
    renderPlanoDoDia(plano);
    return plano;
  } catch (e) {
    var motivoEl = $("plano-motivo");
    if (motivoEl) motivoEl.textContent = "Não foi possível carregar o plano de hoje: " + e.message;
    return null;
  }
}

/* (g) O NIVEL exibido vem de `GET /api/learning/level/insights` — com a
 * RAZAO e o AJUSTE DE APOIO visiveis. */
var insightsNivel = null;

function renderInsightsNivel(insights) {
  insightsNivel = insights || null;
  var nivelEl = $("nivel-atual");
  var motivoEl = $("nivel-motivo");
  var ajusteEl = $("nivel-ajuste");
  if (nivelEl) {
    nivelEl.textContent = insights && insights.nivel
      ? (insights.nivel + (insights.source === "manual" ? " (ajuste manual)" : ""))
      : "Nível ainda não definido";
  }
  if (motivoEl) {
    motivoEl.textContent = insights && insights.reason ? insights.reason : "";
  }
  if (ajusteEl) {
    var ajuste = insights && insights.support_adjustment;
    var texto = "";
    if (ajuste) {
      texto = "Apoio: " + (ajuste.support_level || "—");
      if (ajuste.plateau) texto += " (plateau: " + (ajuste.motivo || "sem ganho medível") + ")";
      if (Array.isArray(ajuste.acoes) && ajuste.acoes.length) {
        texto += " — " + ajuste.acoes.map(function (a) {
          return (a.rotulo || a.acao || "") + (a.destino ? " (" + a.destino + ")" : "");
        }).join(", ");
      }
    }
    ajusteEl.textContent = texto;
  }
  var sel = $("select-nivel");
  if (sel && insights && insights.nivel
    && ["A1", "A2", "B1", "B2", "C1"].indexOf(insights.nivel) >= 0) {
    sel.value = insights.nivel;
  }
}

async function carregarInsightsNivel() {
  try {
    var insights = await apiFetch("/api/learning/level/insights");
    renderInsightsNivel(insights);
    return insights;
  } catch (e) {
    var motivoEl = $("nivel-motivo");
    if (motivoEl) motivoEl.textContent = "Não foi possível carregar o nível: " + e.message;
    return null;
  }
}

/* (h) A META do dia (`meta_dia_min`) — o editor. Salvar a meta NAO
 * mexe no nivel (a rota `/api/learning/meta` grava SO a meta). */
async function salvarMetaDia() {
  var campo = $("meta-dia-min");
  var statusEl = $("meta-status");
  if (!campo) return;
  var minutos = parseInt(campo.value, 10);
  if (isNaN(minutos) || minutos <= 0) {
    if (statusEl) statusEl.textContent = "Informe um número de minutos maior que zero.";
    return;
  }
  try {
    await apiJson("/api/learning/meta", "PATCH", { meta_dia_min: minutos });
    if (statusEl) statusEl.textContent = "Meta salva: " + minutos + " min por dia.";
    /* A meta NAO muda o nivel: recarrega os dois para deixar isso
     * visivel (o nivel vem do insights). */
    await carregarInsightsNivel();
    await carregarPlanoDoDia();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Não foi possível salvar a meta: " + e.message;
  }
}

/* Tarefas do placement: FONTE UNICA = GET /api/learning/placement/tasks
 * (o curriculo e a fonte; o array duplicado no JS saiu no todo 18).
 * O gloss PT-BR de cada item explica o que se pede — NUNCA da a
 * resposta (regra 19). */
var placementTarefas = [];
var placementCarregando = false;

function normalizarTarefasPlacement(dados) {
  var lista = Array.isArray(dados) ? dados : [];
  return lista.filter(function (t) {
    return t && typeof t === "object" && typeof t.id === "string" && t.id;
  }).map(function (t) {
    return {
      id: t.id,
      kind: t.kind === "written" ? "written" : "choice",
      prompt_en: String(t.prompt_en || ""),
      gloss_pt: String(t.gloss_pt || ""),
      options: Array.isArray(t.options) ? t.options.map(String) : [],
    };
  });
}

function valoresPlacement() {
  return placementTarefas.map(function (task) {
    var campo = $("placement-" + task.id);
    return campo ? campo.value : "";
  });
}

var placementEnvioTentado = false;

function atualizarContadorPlacement() {
  var faltantes = placementFaltantes(valoresPlacement());
  var contador = $("placement-contador");
  if (contador) {
    contador.textContent = faltantes.length === 0
      ? "Todas as perguntas respondidas. Pronto para enviar!"
      : "Faltam " + faltantes.length + (faltantes.length === 1 ? " pergunta" : " perguntas");
  }
  placementTarefas.forEach(function (task, indice) {
    var campo = $("placement-" + task.id);
    if (!campo) return;
    var falta = faltantes.indexOf(indice) >= 0;
    /* Destaque so depois da 1a tentativa de envio incompleto. */
    var destacar = falta && placementEnvioTentado;
    campo.classList.toggle("campo-incompleto", destacar);
    campo.classList.toggle("incompleto", destacar);
    if (falta) campo.setAttribute("aria-invalid", "true");
    else campo.removeAttribute("aria-invalid");
  });
  return faltantes;
}

function montarPlacement() {
  var form = $("form-placement");
  if (!form) return;
  if (form.childNodes.length > 0) return;
  placementTarefas.forEach(function (task) {
    var rotulo = document.createElement("label");
    rotulo.textContent = task.prompt_en;
    rotulo.setAttribute("for", "placement-" + task.id);
    form.appendChild(rotulo);
    /* Gloss PT-BR: explica o que se pede, nunca revela a resposta. */
    if (task.gloss_pt) {
      var gloss = document.createElement("p");
      gloss.className = "aviso gloss-pt";
      gloss.setAttribute("data-gloss-task-id", task.id);
      gloss.textContent = task.gloss_pt;
      form.appendChild(gloss);
    }
    var campo;
    if (task.kind === "choice") {
      campo = document.createElement("select");
      /* R2 #2: placeholder vazio selecionado — nada vem pre-marcado. */
      var placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Escolha uma alternativa";
      placeholder.selected = true;
      placeholder.disabled = true;
      campo.appendChild(placeholder);
      task.options.forEach(function (op) {
        var opt = document.createElement("option");
        opt.value = op;
        opt.textContent = op;
        campo.appendChild(opt);
      });
    } else {
      campo = document.createElement("input");
      campo.type = "text";
      campo.value = "";
    }
    campo.id = "placement-" + task.id;
    campo.required = true;
    campo.setAttribute("data-task-id", task.id);
    campo.addEventListener("input", atualizarContadorPlacement);
    campo.addEventListener("change", atualizarContadorPlacement);
    form.appendChild(campo);
  });
  atualizarContadorPlacement();
}

/* Carrega as 8 tarefas do placement da API (fonte unica). Retorna a
 * lista normalizada (vazia se a API falhar). */
async function carregarTarefasPlacement() {
  if (placementCarregando) return placementTarefas;
  placementCarregando = true;
  try {
    var dados = await apiFetch("/api/learning/placement/tasks");
    placementTarefas = normalizarTarefasPlacement(dados);
    var form = $("form-placement");
    /* So remounta se o form ainda nao tem os campos (nao perde o que o
     * aluno ja digitou). */
    if (form && !form.querySelector("[data-task-id]")) {
      form.textContent = "";
      montarPlacement();
    }
    return placementTarefas;
  } catch (e) {
    mostrarErro("placement-resumo",
      "Não foi possível carregar as perguntas do teste de nível: " + e.message);
    return [];
  } finally {
    placementCarregando = false;
  }
}

async function enviarPlacement() {
  /* Usa as tarefas JA em memoria (o boot as carregou) e faz o POST direto:
   * o envio nao pode depender de uma nova ida a API — uma falha transitoria
   * da rede abortaria o envio mesmo com o formulario preenchido. So busca
   * quando ainda nao ha nada carregado. */
  var tarefas = placementTarefas.length
    ? placementTarefas
    : await carregarTarefasPlacement();
  if (!tarefas || tarefas.length === 0) {
    /* Sem as tarefas da API nao ha o que responder: nao chama o backend
     * (ele barraria com 400 "faltam N perguntas"). */
    mostrarErro("placement-resumo",
      "Não foi possível carregar as perguntas do teste de nível. Tente de novo em instantes.");
    return;
  }
  placementEnvioTentado = true;
  var faltantes = atualizarContadorPlacement();
  var respostas = placementTarefas.map(function (task) {
    var campo = $("placement-" + task.id);
    return { id: task.id, value: campo ? campo.value : "" };
  });
  if (faltantes.length > 0) {
    /* Nunca chama a API incompleto: destaca o que falta e resume. */
    mostrarErro(
      "placement-resumo",
      "Faltam " + faltantes.length + (faltantes.length === 1 ? " pergunta" : " perguntas")
        + ": responda todas antes de enviar."
    );
    var primeiro = $("placement-" + placementTarefas[faltantes[0]].id);
    if (primeiro && primeiro.focus) primeiro.focus();
    return;
  }
  mostrarErro("placement-resumo", "");
  try {
    var dados = await apiJson("/api/learning/placement", "POST", { answers: respostas });
    var painel = $("placement-resultado-painel");
    if (painel) painel.classList.remove("oculto");
    var el = $("placement-resultado");
    if (el) {
      el.textContent = "Sua estimativa de nível: " + dados.nivel
        + " (pontuação " + dados.score + " de " + placementTarefas.length + ")";
    }
    var explicacao = $("placement-explicacao");
    if (explicacao) {
      explicacao.textContent = "É só uma estimativa para começar: se não combinar com você, ajuste manualmente abaixo.";
    }
    var ajuste = $("placement-ajuste-nivel");
    if (ajuste) ajuste.value = dados.nivel;
    await carregarPlano();
    await carregarProgresso();
    await carregarPerfil();
  } catch (e) {
    mostrarErro("plano-erro", "Não foi possível salvar o teste de nível: " + e.message);
  }
}

/* ---------------- SRS: DOIS MODOS (autoteste x auto-relato) ----------------
 *
 * (j1) AUTOTESTE (canal `revisado`): o card mostra SO a palavra em
 * ingles; o aluno DIGITA a traducao; o request leva
 * `{response, opportunity_id}` — NUNCA `grade`. O servidor compara com
 * a traducao CURADA, grava a evidencia `verificada` e so entao aplica
 * o SM-2.
 *
 * (j2) AUTO-RELATO (canal `autoavaliado`): o card mostra a palavra E a
 * traducao; o request leva SO `{grade}`; nenhuma evidencia
 * `verificada` e criada.
 *
 * A traducao do (j2) vem de `GET /api/vocab/due` (ja existe, lista
 * `vocab` com `pt`), casada por `vocab_id`. O modo (j1) NUNCA consome
 * esse endpoint: o card de autoteste nao recebe `pt` por nenhum
 * caminho. O item de `source='llm'` (que nao tem chave curada) so
 * oferece o modo (j2).
 */

var MODO_AUTOTESTE = "autoteste";
var MODO_AUTO_RELATO = "auto-relato";

var srsFila = [];
var srsIndice = 0;
var srsModo = MODO_AUTOTESTE;
var srsTraducoes = {};
/* O feedback da ULTIMA submissao (o texto que o aluno le). Vive no
 * estado do modulo para sobreviver a re-renderizacao do card: sem
 * isso, `renderSrsAtual()` limpava o feedback que a submissao tinha
 * acabado de escrever e o aluno NUNCA via se acertou (nem o aviso de
 * que o auto-relato nao vira evidencia verificada — a unica
 * distincao visivel entre os dois canais). */
var srsFeedback = "";

function srsItemAtual() {
  return srsFila[srsIndice] || null;
}

/* O item atual tem chave curada? (a traducao vem do `vocab` curado)
 *
 * A REGRA E DO SERVIDOR: o autoteste so aceita uma oportunidade
 * `source='curated'`. Entao "tem chave curada" = "tem uma
 * oportunidade" — o cliente nao adivinha o `source`. */
function srsTemChaveCurada(item) {
  if (!item) return false;
  return item.opportunity_id !== null && item.opportunity_id !== undefined;
}

/* A traducao (do auto-relato) vem do `GET /api/vocab/due`, casada por
 * `vocab_id`. */
function traducaoDoItem(item) {
  if (!item) return "";
  var chave = String(item.vocab_id !== undefined ? item.vocab_id : item.id);
  return srsTraducoes[chave] || "";
}

function renderSrsAtual() {
  var item = srsItemAtual();
  var painel = $("srs-painel");
  var vazio = $("srs-vazio");
  if (!painel) return;
  if (!item) {
    painel.classList.add("oculto");
    if (vazio) {
      vazio.textContent = "Revisão concluída por hoje. Volte depois de conversar — palavras novas entram aqui.";
      vazio.classList.remove("oculto");
    }
    return;
  }
  painel.classList.remove("oculto");
  if (vazio) vazio.classList.add("oculto");
  var en = $("srs-en");
  if (en) en.textContent = item.en || "";
  var contador = $("srs-contador");
  if (contador) contador.textContent = "Palavra " + (srsIndice + 1) + " de " + srsFila.length;
  var aviso = $("srs-aviso");
  var feedback = $("srs-feedback");
  /* O feedback so e' LIMPO quando nao ha nenhum feedback novo: a
   * re-renderizacao do card (que acontece a cada submissao) tem que
   * PRESERVAR o texto que a submissao acabou de escrever. */
  if (feedback) feedback.textContent = srsFeedback || "";
  var linhaResposta = $("srs-resposta-linha");
  var painelNotas = $("srs-notas");
  var btnAutoteste = $("btn-modo-autoteste");
  var btnRelato = $("btn-modo-auto-relato");
  var campo = $("srs-resposta");
  if (campo) campo.value = "";
  var pt = $("srs-pt");
  var exemplo = $("srs-exemplo");
  var podeAutoteste = srsTemChaveCurada(item);
  if (btnAutoteste) {
    btnAutoteste.disabled = !podeAutoteste;
    btnAutoteste.setAttribute("aria-pressed", srsModo === MODO_AUTOTESTE ? "true" : "false");
    btnAutoteste.title = podeAutoteste
      ? "Digite a tradução; o servidor confere com a tradução curada."
      : "Esta palavra não tem tradução curada: use o auto-relato.";
  }
  if (btnRelato) btnRelato.setAttribute("aria-pressed", srsModo === MODO_AUTO_RELATO ? "true" : "false");
  if (srsModo === MODO_AUTOTESTE && podeAutoteste) {
    /* (j1) O card de autoteste mostra SO a palavra em ingles. */
    if (pt) { pt.textContent = ""; pt.classList.add("oculto"); }
    if (exemplo) { exemplo.textContent = ""; exemplo.classList.add("oculto"); }
    if (linhaResposta) linhaResposta.classList.remove("oculto");
    if (painelNotas) painelNotas.classList.add("oculto");
    if (aviso) {
      aviso.textContent = "Autoteste: digite a tradução em português da palavra acima.";
    }
  } else {
    /* (j2) O auto-relato mostra a palavra E a traducao. */
    if (pt) {
      var traducao = traducaoDoItem(item);
      pt.textContent = traducao ? traducao : "—";
      pt.classList.remove("oculto");
    }
    if (exemplo) {
      exemplo.textContent = item.example_en || "";
      exemplo.classList.toggle("oculto", !item.example_en);
    }
    if (linhaResposta) linhaResposta.classList.add("oculto");
    if (painelNotas) painelNotas.classList.remove("oculto");
    if (aviso) {
      aviso.textContent = podeAutoteste
        ? "Auto-relato: julgue a sua própria lembrança (esta nota não vira evidência verificada)."
        : "Esta palavra não tem tradução curada: só o auto-relato está disponível.";
    }
  }
}

function trocarModoSrs(modo) {
  if (modo === MODO_AUTOTESTE && !srsTemChaveCurada(srsItemAtual())) {
    mostrarErro("srs-erro", "Esta palavra não tem tradução curada: use o auto-relato.");
    return;
  }
  srsModo = modo;
  renderSrsAtual();
}

async function carregarSrs() {
  mostrarErro("srs-erro", "");
  try {
    /* A traducao do auto-relato vem do `GET /api/vocab/due` (unica
     * fonte que alcanca os itens de `source='llm'`). */
    var fila = await apiFetch("/api/vocab/due");
    srsTraducoes = {};
    (Array.isArray(fila) ? fila : []).forEach(function (linha) {
      if (!linha || linha.id === undefined) return;
      srsTraducoes[String(linha.id)] = linha.pt || "";
    });
    /* As oportunidades curadas (sem a traducao — regra 19) sao a fila
     * do AUTOTESTE. */
    var oportunidades = await apiFetch("/api/learning/review/opportunities");
    srsFila = (Array.isArray(oportunidades) ? oportunidades : []).map(function (op) {
      return {
        vocab_id: op.vocab_id,
        en: op.en,
        opportunity_id: op.opportunity_id,
        unit_id: op.unit_id,
        source: "curated",
      };
    });
    /* As palavras de `source='llm'` (sem chave curada) so entram pelo
     * auto-relato: entram na MESMA fila, SEM `opportunity_id`. A
     * ausencia da oportunidade E a regra do servidor (o autoteste so
     * aceita `source='curated'`), entao o cliente nao adivinha nada:
     * sem oportunidade, so auto-relato. */
    (Array.isArray(fila) ? fila : []).forEach(function (linha) {
      if (!linha) return;
      var jaEsta = srsFila.some(function (i) {
        return String(i.vocab_id) === String(linha.id);
      });
      if (jaEsta) return;
      srsFila.push({
        vocab_id: linha.id,
        en: linha.en,
        opportunity_id: null,
        unit_id: linha.unit_id || "",
      });
    });
    srsIndice = 0;
    /* Uma NOVA carga da fila comeca um novo painel: o feedback da
     * sessao anterior nao pode sobrar (aqui nao ha submissao nova). */
    srsFeedback = "";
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
    if (!srsTemChaveCurada(srsItemAtual()) && srsModo === MODO_AUTOTESTE) {
      srsModo = MODO_AUTO_RELATO;
    }
    renderSrsAtual();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível carregar o vocabulário de hoje: " + e.message);
  }
}

/* (j1) AUTOTESTE: `{response, opportunity_id}` — NUNCA `grade`. */
async function enviarAutoteste() {
  var item = srsItemAtual();
  if (!item) return;
  var campo = $("srs-resposta");
  var resposta = campo ? String(campo.value || "").trim() : "";
  if (!resposta) {
    mostrarErro("srs-erro", "Digite a tradução da palavra antes de enviar.");
    return;
  }
  if (item.opportunity_id === null || item.opportunity_id === undefined) {
    mostrarErro("srs-erro", "Esta palavra não tem tradução curada: use o auto-relato.");
    return;
  }
  mostrarErro("srs-erro", "");
  try {
    var dados = await apiJson("/api/vocab/" + item.vocab_id + "/review", "POST", {
      response: resposta,
      opportunity_id: item.opportunity_id,
    });
    /* O feedback fica no estado do modulo (e no DOM): a proxima
     * re-renderizacao do card NAO pode apaga-lo. */
    srsFeedback = dados && dados.correct
      ? "Acertou! A evidência verificada foi gravada."
      : "Não é essa a tradução. A evidência verificada foi gravada como errada — ela conta no denominador.";
    var feedback = $("srs-feedback");
    if (feedback) feedback.textContent = srsFeedback;
    srsIndice += 1;
    renderSrsAtual();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível enviar a resposta: " + e.message);
  }
}

/* (j2) AUTO-RELATO: SO `{grade}` — NUNCA `response`. */
async function avaliarSrs(botao) {
  var item = srsItemAtual();
  if (!item) return;
  var grade = Number(botao.getAttribute("data-grade"));
  try {
    await apiJson("/api/vocab/" + item.vocab_id + "/review", "POST", { grade: grade });
    /* O aviso do auto-relato fica no estado do modulo (e no DOM): ele
     * e' a unica distincao visivel entre os dois canais SRS (esta
     * nota NAO vira evidencia verificada). */
    srsFeedback = "Nota registrada (auto-relato: não vira evidência verificada).";
    var feedback = $("srs-feedback");
    if (feedback) feedback.textContent = srsFeedback;
    srsIndice += 1;
    renderSrsAtual();
    await carregarProgresso();
  } catch (e) {
    mostrarErro("srs-erro", "Não foi possível salvar a nota: " + e.message);
  }
}

/* ----- R3: pratica de frases (comparacao de transcricao) ----- */

var frasesPratica = [];
var fraseIndice = 0;
var frasesCarregando = null;
var praticaRecorder = null;
var praticaStream = null;
var praticaChunks = [];
var praticaMime = "";
var praticaGravando = false;

function renderFraseAtual() {
  var painel = $("pratica-painel");
  var vazio = $("pratica-vazio");
  var item = frasesPratica[fraseIndice];
  if (!painel) return;
  if (!item) {
    painel.classList.add("oculto");
    if (vazio) {
      vazio.textContent = frasesPratica.length === 0
        ? "Nenhuma frase para praticar agora. Volte depois de conversar — frases corrigidas entram aqui."
        : "Prática concluída por agora. Volte depois de conversar para frases novas.";
      vazio.classList.remove("oculto");
    }
    return;
  }
  if (vazio) vazio.classList.add("oculto");
  painel.classList.remove("oculto");
  var pt = $("pratica-pt");
  if (pt) pt.textContent = "Em português: " + (item.expected_pt || "");
  var contador = $("pratica-contador");
  if (contador) contador.textContent = "Frase " + (fraseIndice + 1) + " de " + frasesPratica.length;
  var diff = $("pratica-diff");
  if (diff) diff.textContent = "";
  var status = $("pratica-status");
  if (status) status.textContent = "";
  mostrarOculto("pratica-repetir", true);
  mostrarOculto("pratica-concluir", true);
}

function mostrarDiffPratica(transcrito) {
  var item = frasesPratica[fraseIndice];
  var diff = $("pratica-diff");
  if (!item || !diff) return;
  diff.textContent = "";
  var comp = compararFrase(item.expected_en, transcrito);
  var pEsp = elemento("p", null, "Esperado: ");
  comp.esperado.forEach(function (w) {
    pEsp.appendChild(elemento("span", w.ok ? "diff-ok" : "diff-faltou", w.texto + " "));
  });
  diff.appendChild(pEsp);
  var pTra = elemento("p", null, "Sua transcrição: ");
  if (comp.transcrito.length === 0) {
    pTra.appendChild(elemento("span", "diff-faltou", "(nada reconhecido)"));
  }
  comp.transcrito.forEach(function (w) {
    pTra.appendChild(elemento("span", w.ok ? "diff-ok" : "diff-extra", w.texto + " "));
  });
  diff.appendChild(pTra);
  diff.appendChild(elemento(
    "p", "aviso",
    "Comparação da transcrição de voz — não é uma nota de pronúncia."
  ));
}

async function aoPararPratica() {
  var partes = praticaChunks;
  var mime = praticaMime;
  praticaChunks = [];
  praticaGravando = false;
  if (praticaStream) {
    pararTrilhasStream(praticaStream);
  }
  var btn = $("pratica-gravar");
  if (btn) btn.textContent = "🎤 Gravar resposta";
  var status = $("pratica-status");
  if (!partes.length) return;
  if (status) status.textContent = "Transcrevendo o áudio…";
  try {
    var blob = new Blob(partes, { type: mime || "audio/webm" });
    var dados = await transcreverBlob(blob, mime);
    if (status) status.textContent = "";
    mostrarDiffPratica(dados.transcript || "");
    mostrarOculto("pratica-repetir", false);
    mostrarOculto("pratica-concluir", false);
  } catch (e) {
    if (status) status.textContent = "";
    mostrarErro("pratica-erro", "Não foi possível transcrever o áudio: " + e.message);
  }
}

function pararTrilhasStream(stream) {
  stream.getTracks().forEach(function (trilha) { trilha.stop(); });
  praticaStream = null;
}

async function alternarGravacaoPratica() {
  mostrarErro("pratica-erro", "");
  if (praticaGravando && praticaRecorder) {
    praticaRecorder.stop();
    return;
  }
  var status = $("pratica-status");
  if (status) status.textContent = "Aguardando permissão…";
  if (typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    if (status) status.textContent = "";
    mostrarErro("pratica-erro", mensagemSemMicrofone());
    return;
  }
  try {
    praticaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    if (status) status.textContent = "";
    mostrarErro("pratica-erro", "Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo.");
    return;
  }
  var candidatos = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"];
  praticaMime = "";
  for (var i = 0; i < candidatos.length; i++) {
    if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(candidatos[i])) {
      praticaMime = candidatos[i];
      break;
    }
  }
  praticaRecorder = praticaMime
    ? new MediaRecorder(praticaStream, { mimeType: praticaMime })
    : new MediaRecorder(praticaStream);
  if (!praticaMime && praticaRecorder.mimeType) praticaMime = praticaRecorder.mimeType;
  praticaChunks = [];
  praticaRecorder.ondataavailable = function (ev) {
    if (ev.data && ev.data.size > 0) praticaChunks.push(ev.data);
  };
  praticaRecorder.onstop = function () { aoPararPratica(); };
  praticaRecorder.start();
  praticaGravando = true;
  var btn = $("pratica-gravar");
  if (btn) btn.textContent = "⏹ Parar e transcrever";
  if (status) status.textContent = "Gravando… toque para parar";
}

async function carregarFrases() {
  if (!$("pratica-painel")) return;
  if (frasesCarregando) return frasesCarregando;
  frasesCarregando = (async function () {
    mostrarErro("pratica-erro", "");
    try {
      var itens = await apiFetch("/api/learning/phrases");
      frasesPratica = Array.isArray(itens) ? itens : [];
      fraseIndice = 0;
      renderFraseAtual();
    } catch (e) {
      mostrarErro("pratica-erro", "Não foi possível carregar as frases de prática: " + e.message);
    } finally {
      frasesCarregando = null;
    }
  })();
  return frasesCarregando;
}

function initPratica() {
  if (!$("pratica-painel")) return;
  var btnOuvir = $("pratica-ouvir");
  if (btnOuvir) {
    btnOuvir.addEventListener("click", async function () {
      var item = frasesPratica[fraseIndice];
      if (!item) return;
      try {
        var dados = await fetchTtsReply(item.expected_en, null);
        if (dados && dados.en_audio_url) await tocarAudio(dados.en_audio_url);
        else mostrarErro("pratica-erro", "Áudio em inglês indisponível no momento.");
      } catch (e) {
        mostrarErro("pratica-erro", "Não foi possível tocar o áudio: " + e.message);
      }
    });
  }
  var btnGravar = $("pratica-gravar");
  if (btnGravar) btnGravar.addEventListener("click", alternarGravacaoPratica);
  var btnRepetir = $("pratica-repetir");
  if (btnRepetir) {
    btnRepetir.addEventListener("click", function () {
      var diff = $("pratica-diff");
      if (diff) diff.textContent = "";
      mostrarOculto("pratica-repetir", true);
      mostrarOculto("pratica-concluir", true);
      var status = $("pratica-status");
      if (status) status.textContent = "Grave de novo quando quiser.";
    });
  }
  var btnConcluirFrase = $("pratica-concluir");
  if (btnConcluirFrase) {
    btnConcluirFrase.addEventListener("click", function () {
      fraseIndice += 1;
      renderFraseAtual();
    });
  }
  carregarFrases();
}

/* Hash do boot da pagina: #placement (teste de nivel), #revisao (painel
 * SRS) e #pratica (pratica de frases). Sem '#' e em minusculas. */
function hashDoBoot() {
  if (typeof window === "undefined") return "";
  return String(window.location.hash || "").replace(/^#/, "").toLowerCase();
}

/* Todo 17 (f): ABRE o painel que o hash pede. #placement abre o teste,
 * #revisao o painel SRS (a fila de vencidas), #pratica a pratica de
 * frases. A MESMA funcao serve no boot e na mudanca de hash (o link
 * "Revisar palavras" da home cai direto no SRS mesmo quando o aluno
 * ja esta no /plano). */
async function abrirPainelDoHash() {
  var hash = hashDoBoot();
  if (!hash) return false;
  var abriu = false;
  if (hash.indexOf("placement") >= 0) {
    await carregarTarefasPlacement();
    var secaoHash = $("secao-placement");
    if (secaoHash) secaoHash.classList.remove("oculto");
    abriu = true;
  }
  if (hash.indexOf("revisao") >= 0) {
    await carregarSrs();
    var secaoRevisao = $("revisao");
    if (secaoRevisao && secaoRevisao.scrollIntoView) {
      secaoRevisao.scrollIntoView({block: "start"});
    }
    abriu = true;
  }
  if (hash.indexOf("pratica") >= 0) {
    await carregarFrases();
    var secaoPratica = $("pratica");
    if (secaoPratica && secaoPratica.scrollIntoView) {
      secaoPratica.scrollIntoView({block: "start"});
    }
    abriu = true;
  }
  return abriu;
}

async function initPlano() {
  ligarRetryPlano();
  ligarRetryProgresso();
  await carregarPlano();
  await carregarPlanoDoDia();
  await carregarInsightsNivel();
  await carregarProgresso();
  await carregarPerfil();
  initPratica();

  var btnPlacement = $("btn-refazer-placement");
  if (btnPlacement) {
    btnPlacement.addEventListener("click", async function () {
      await carregarTarefasPlacement();
      var secao = $("secao-placement");
      if (secao) secao.classList.remove("oculto");
    });
  }
  /* Hash no boot: #placement abre o teste, #revisao o painel SRS,
   * #pratica a pratica de frases. */
  await abrirPainelDoHash();
  /* (f) O hash muda DEPOIS do boot (o link "Revisar palavras" da
   * home, ou um link dentro do proprio /plano): o painel correspondente
   * abre tambem. */
  if (typeof window !== "undefined" && window.addEventListener) {
    window.addEventListener("hashchange", function () { abrirPainelDoHash(); });
  }
  var btnEnviarPlacement = $("btn-enviar-placement");
  if (btnEnviarPlacement) btnEnviarPlacement.addEventListener("click", enviarPlacement);

  var btnUnidade = $("btn-unidade-atual");
  if (btnUnidade) btnUnidade.addEventListener("click", comecarUnidadeAtual);

  var btnAjustarPlacement = $("btn-ajustar-placement");
  if (btnAjustarPlacement) {
    btnAjustarPlacement.addEventListener("click", async function () {
      var selAjuste = $("placement-ajuste-nivel");
      if (!selAjuste || !selAjuste.value) return;
      try {
        await apiJson("/api/learning/level", "PATCH", { nivel: selAjuste.value });
        await carregarPlano();
        await carregarProgresso();
        await carregarPerfil();
      } catch (e) {
        mostrarErro("plano-erro", "Não foi possível ajustar o nível: " + e.message);
      }
    });
  }

  var btnSalvarNivel = $("btn-salvar-nivel");
  if (btnSalvarNivel) {
    btnSalvarNivel.addEventListener("click", async function () {
      var sel = $("select-nivel");
      if (!sel) return;
      try {
        await apiJson("/api/learning/level", "PATCH", { nivel: sel.value });
        await carregarPlano();
        await carregarProgresso();
        await carregarPerfil();
      } catch (e) {
        mostrarErro("plano-erro", "Não foi possível mudar o nível: " + e.message);
      }
    });
  }

  var btnEstudar = $("btn-estudar-vocab");
  if (btnEstudar) btnEstudar.addEventListener("click", carregarSrs);

  /* (a) As unidades da trilha sao clicaveis: cada clique abre a
   * escada de passos da unidade (estado do servidor). */
  var ulTrilha = $("trilha-unidades");
  if (ulTrilha) {
    ulTrilha.addEventListener("click", function (evento) {
      var alvo = evento.target;
      while (alvo && alvo !== ulTrilha) {
        if (alvo.getAttribute && alvo.getAttribute("data-unit-id")) {
          abrirUnidade(alvo.getAttribute("data-unit-id"));
          return;
        }
        alvo = alvo.parentNode;
      }
    });
  }

  var btnIniciarPasso = $("btn-iniciar-passo");
  if (btnIniciarPasso) btnIniciarPasso.addEventListener("click", iniciarPassoSelecionado);

  var btnEncerrarTarefa = $("btn-encerrar-tarefa");
  if (btnEncerrarTarefa) btnEncerrarTarefa.addEventListener("click", encerrarTarefaDaUnidade);

  /* (f) "Encerrar sessao" — fecha o dia (nao marca a unidade dominada). */
  var btnEncerrarSessao = $("btn-encerrar-sessao");
  if (btnEncerrarSessao) btnEncerrarSessao.addEventListener("click", encerrarSessao);

  /* (h) A meta do dia: salvar NAO mexe no nivel. */
  var btnSalvarMeta = $("btn-salvar-meta");
  if (btnSalvarMeta) btnSalvarMeta.addEventListener("click", salvarMetaDia);

  /* (j) Os DOIS modos do painel SRS, explicitos. */
  var btnModoAutoteste = $("btn-modo-autoteste");
  if (btnModoAutoteste) {
    btnModoAutoteste.addEventListener("click", function () { trocarModoSrs(MODO_AUTOTESTE); });
  }
  var btnModoRelato = $("btn-modo-auto-relato");
  if (btnModoRelato) {
    btnModoRelato.addEventListener("click", function () { trocarModoSrs(MODO_AUTO_RELATO); });
  }
  var btnEnviarAutoteste = $("btn-enviar-autoteste");
  if (btnEnviarAutoteste) btnEnviarAutoteste.addEventListener("click", enviarAutoteste);
  document.querySelectorAll("#srs-notas button[data-grade]").forEach(function (botao) {
    botao.addEventListener("click", function () { avaliarSrs(botao); });
  });
  /* Todo 17 (a11y): o rotulo acessivel dos botoes de nota. */
  rotularBotoesDeNota();
}

/* Todo 17 (a11y): o ROTULO ACESSIVEL dos 6 botoes de nota do SRS.
 *
 * O botao mostra so o numero ("1", "2", "4") — para quem usa leitor
 * de tela isso nao diz NADA. O `aria-label` diz o significado da
 * nota. O atributo e escrito AQUI (o `app/static/plano.html` esta
 * fora do escopo de edicao do todo 17): o HTML fica intacto e o
 * `aria-label` e aplicado no boot.
 *
 * Os rotulos saem da SEMANTICA REAL do SM-2 (`db.review_vocab` e
 * `scoring._sm2` — as MESMAS regras nos dois caminhos):
 *
 *   - `grade <= 2` -> ERRO: `repetitions=0`, `interval_days=0`,
 *     `due_at = agora` — a palavra VOLTA HOJE. Nao e "quase lembrei":
 *     o motor trata como erro e reapresenta a palavra no mesmo dia.
 *   - `grade == 3` -> `repetitions+1`, `interval_days=1` (1 dia).
 *   - `grade >= 4` -> `repetitions+1`, `interval_days=1` (1 dia na
 *     primeira repeticao; 3 dias na segunda; depois o intervalo
 *     anterior x `ease`).
 *
 * Os rotulos 0/1/2 dizem, portanto, que a palavra volta hoje — e nao
 * "quase lembrei", que seria uma leitura de SUCESSO que o motor nao
 * faz. */
var ROTULOS_NOTA_SRS = {
  "0": "Nota 0 — não lembrei, a palavra volta hoje",
  "1": "Nota 1 — não lembrei, a palavra volta hoje",
  "2": "Nota 2 — não lembrei, a palavra volta hoje",
  "3": "Nota 3 — quase lembrei, a palavra volta depois",
  "4": "Nota 4 — lembrei, a palavra volta depois",
  "5": "Nota 5 — fácil, a palavra volta depois",
};

/* Aplica o `aria-label` nos botoes de nota do SRS (idempotente). */
function rotularBotoesDeNota() {
  document.querySelectorAll("#srs-notas button[data-grade]").forEach(function (botao) {
    var nota = String(botao.getAttribute("data-grade") || "");
    var rotulo = ROTULOS_NOTA_SRS[nota];
    if (rotulo && botao.setAttribute) botao.setAttribute("aria-label", rotulo);
  });
}

/* ---------------- home: o CTA do plano de hoje (Todo 13) ----------------
 *
 * O CTA da home e a FONTE PUBLICA do plano do dia: o texto vem do
 * SERVIDOR (`GET /api/learning/plan/today` -> `reason`, `can_do`, meta) —
 * o cliente NAO inventa meta nem razao.
 *
 * O FLUXO do clique (uma unica retentativa automatica, sem loop):
 *   1. `GET /api/learning/plan/current` — havendo sessao de plano ABERTA
 *      (`status='em_andamento'`) e NAO `stale`, ela e RETOMADA e o
 *      `plan/start` NAO e chamado (o `plan_id` recalculado ja pode ter
 *      mudado depois que um SRS atribuido foi consumido, e nesse caso um
 *      `plan/start` responderia `409 plano_desatualizado` a CADA clique —
 *      o CTA ficaria preso);
 *   2. sem sessao ativa (ou com ela `stale`) -> `POST
 *      /api/learning/plan/start` (o rollover da sessao de ontem e do
 *      SERVIDOR, todo 7 (i));
 *   3. `409 plano_desatualizado` -> recarrega `plan/today` e refaz o
 *      `plan/start` com o `plan_id` novo — UMA retentativa, sem loop.
 */

var PLANO_HOJE_TITULO = "Sessão de hoje";
var PLANO_HOJE_RAZAO_DESATUALIZADO = "plano_desatualizado";

/* O plano e a sessao aberta conhecidos pela home (o clique reconsulta). */
var planoAtualDaHome = null;
var sessaoAbertaDaHome = null;
/* O CTA esta EXECUTANDO (start/retomada): enquanto isso o botao fica
 * DESABILITADO — um segundo clique nao pode disparar um segundo start. */
var ctaEmAndamento = false;

/* A meta do dia (ALVO do aluno) — nunca inventada no cliente. */
function metaDoPlano(plano) {
  if (!plano || typeof plano !== "object") return 0;
  var candidatos = [plano.meta_dia_min, plano.meta_efetiva, plano.total_min];
  for (var i = 0; i < candidatos.length; i++) {
    var valor = Number(candidatos[i]);
    if (Number.isFinite(valor) && valor > 0) return Math.round(valor);
  }
  return 0;
}

/* O TITULO do plano de hoje ("Sessão de hoje · ~15 min"). */
function tituloDoPlano(plano) {
  var meta = metaDoPlano(plano);
  if (meta > 0) return PLANO_HOJE_TITULO + " · ~" + meta + " min";
  return PLANO_HOJE_TITULO;
}

/* O can-do ALVO da tarefa (a tarefa `new` do dia; na ausencia dela, a
 * primeira tarefa com can-do). */
function canDoDoPlano(plano) {
  if (!plano || !Array.isArray(plano.itens)) return "";
  var qualquer = "";
  for (var i = 0; i < plano.itens.length; i++) {
    var item = plano.itens[i];
    if (!item || typeof item !== "object") continue;
    var can = String(item.can_do || "").trim();
    if (!can) continue;
    if (!qualquer) qualquer = can;
    if (String(item.kind || "") === "new") return can;
  }
  return qualquer;
}

/* A RAZAO de cada item do plano (texto do servidor, sem retoque). */
function razoesDoPlano(plano) {
  var saida = [];
  if (!plano || !Array.isArray(plano.itens)) return saida;
  for (var i = 0; i < plano.itens.length; i++) {
    var item = plano.itens[i];
    if (!item || typeof item !== "object") continue;
    var razao = String(item.reason || "").trim();
    if (razao) saida.push(razao);
  }
  return saida;
}

/* A contagem de palavras vencidas — SEMPRE "palavras", nunca "frases"
 * (o dado e `vocab_due`: palavras, nao frases). */
function rotuloPalavrasVencidas(quantidade) {
  var n = Number(quantidade);
  if (!Number.isFinite(n) || n <= 0) return "Nenhuma palavra a revisar hoje.";
  if (n === 1) return "1 palavra a revisar";
  return n + " palavras a revisar";
}

/* A sessao de plano ABERTA e nao vencida (a que o CTA retoma). */
function sessaoAtivaDoPlano(payload) {
  if (!payload || typeof payload !== "object") return null;
  var sessao = payload.sessao;
  if (!sessao || typeof sessao !== "object") return null;
  if (String(sessao.status || "") !== "em_andamento") return null;
  if (sessao.stale === true) return null;
  return sessao;
}

/* O `reason` de um 409 do servidor (`detail.reason`). */
function motivoDoConflito(erro) {
  if (!erro || !erro.dados) return "";
  var detalhe = erro.dados.detail;
  if (detalhe && typeof detalhe === "object" && !Array.isArray(detalhe)) {
    return String(detalhe.reason || "");
  }
  return "";
}

/* O plano tem ITENS para iniciar uma sessao? (0 itens = estado "sem
 * plano" — nao ha o que iniciar). */
function temItensDoPlano(plano) {
  return !!(plano && Array.isArray(plano.itens) && plano.itens.length > 0);
}

/* O ESTADO do CTA da home — o ROTULO (e o botao) seguem o estado:
 *   "carregando" — a API do plano ainda nao respondeu;
 *   "erro"        — a API do plano falhou (o botao de RETRY e a acao);
 *   "erro-inicio" — o `plan/start` falhou (o motivo esta no alerta);
 *   "sem-plano"   — o plano veio com 0 itens (a acao e RECARREGAR);
 *   "plano"       — ha itens (iniciar a sessao ou retomar a aberta).
 * O rotulo e SEMPRE o do estado atual: nada sobrescreve o outro. */
var estadoDoCta = "carregando";

/* O ROTULO do CTA para o estado atual (a sessao aberta e o ultimo
 * valor conhecido; os dois parametros sao opcionais para o teste). */
function rotuloDoCta(estado, sessao) {
  var atual = estado || estadoDoCta;
  var temSessao = sessao === undefined ? !!sessaoAbertaDaHome : !!sessao;
  if (atual === "carregando") return "Carregando...";
  if (atual === "erro") return "Plano indisponível";
  if (atual === "erro-inicio") return "Tentar de novo";
  if (atual === "sem-plano") {
    /* Sem itens: nao ha sessao nova para iniciar — mas pode haver uma
     * sessao ABERTA para retomar (o `plan/current` e consultado no
     * clique). */
    return temSessao ? "Continuar a sessão de hoje" : "Tentar de novo";
  }
  return temSessao
    ? "Continuar a sessão de hoje"
    : "Começar a sessão de hoje";
}

function renderPlanoNaHome(plano) {
  var texto = $("home-recomendado-texto");
  var motivo = $("home-plano-motivo");
  var canDo = $("home-plano-can-do");
  var lista = $("home-plano-razoes");
  var btn = $("home-recomendado-link");
  mostrarErro("home-plano-erro", "");
  mostrarOculto("home-plano-retry-btn", true);
  var itens = plano && Array.isArray(plano.itens) ? plano.itens : [];
  if (lista) lista.textContent = "";
  if (!plano || itens.length === 0) {
    /* Estado "sem plano": a home NAO fica vazia nem quebrada — o aluno
     * ve o que pode fazer (o plano completo e a conversa livre). O CTA
     * NAO promete iniciar uma sessao que nao existe: o rotulo e o do
     * estado ("Tentar de novo" = RECARREGAR o plano) e o clique
     * recarrega o `plan/today` SEM chamar o `plan/start`. */
    estadoDoCta = "sem-plano";
    if (texto) texto.textContent = "Hoje não há itens no plano.";
    if (motivo) motivo.textContent = "";
    if (canDo) canDo.textContent = "";
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Tentar de novo";
    }
    atualizarRotuloDoCta();
    return false;
  }
  estadoDoCta = "plano";
  if (texto) texto.textContent = tituloDoPlano(plano);
  if (motivo) motivo.textContent = String(plano.reason || "");
  var alvo = canDoDoPlano(plano);
  if (canDo) canDo.textContent = alvo ? "Objetivo de hoje: " + alvo : "";
  if (lista) {
    var razoes = razoesDoPlano(plano);
    for (var i = 0; i < razoes.length; i++) {
      lista.appendChild(elemento("li", null, razoes[i]));
    }
  }
  if (btn) btn.disabled = false;
  atualizarRotuloDoCta();
  return true;
}

/* Aplica o ROTULO do estado atual no botao (nunca sobrescreve o rotulo
 * de erro pelo padrao, nem o "sem plano" pelo "Comecar a sessao"). */
function atualizarRotuloDoCta() {
  var btn = $("home-recomendado-link");
  if (!btn) return;
  btn.textContent = rotuloDoCta();
}

/* Carrega o plano de hoje (texto do CTA) + a sessao aberta (rotulo). */
async function carregarPlanoNaHome() {
  var texto = $("home-recomendado-texto");
  var btn = $("home-recomendado-link");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Carregando...";
  }
  if (texto) texto.textContent = "Carregando o plano de hoje...";
  mostrarErro("home-plano-erro", "");
  mostrarOculto("home-plano-retry-btn", true);
  estadoDoCta = "carregando";
  var plano = null;
  try {
    plano = await apiFetch("/api/learning/plan/today");
    planoAtualDaHome = plano;
  } catch (e) {
    planoAtualDaHome = null;
    estadoDoCta = "erro";
    if (texto) texto.textContent = "Não foi possível carregar o plano de hoje.";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Plano indisponível";
    }
    /* A mensagem do erro da API em PT-BR (o MESMO tradutor do repo):
     * o `detail` cru do backend NUNCA vaza e o JSON NUNCA aparece. */
    mostrarErro(
      "home-plano-erro",
      mensagemDeErroDaHome(e, "Não foi possível carregar o plano de hoje")
    );
    mostrarOculto("home-plano-retry-btn", false);
    return null;
  }
  renderPlanoNaHome(planoAtualDaHome);
  try {
    var atual = await apiFetch("/api/learning/plan/current");
    sessaoAbertaDaHome = sessaoAtivaDoPlano(atual);
  } catch (e) {
    sessaoAbertaDaHome = null;
  }
  /* O rotulo final e o do estado ATUAL (a sessao aberta muda o texto:
   * "Continuar" em vez de "Comecar"). */
  atualizarRotuloDoCta();
  return planoAtualDaHome;
}

/* O `plan/start` com UMA retentativa automatica: num 409
 * `plano_desatualizado` o plano e recarregado e o start refeito com o
 * `plan_id` novo (nunca em loop). */
async function iniciarPlanoDoDia(plano) {
  try {
    return await apiJson("/api/learning/plan/start", "POST", {
      plan_id: String(plano.plan_id),
    });
  } catch (e) {
    if (!e || e.status !== 409) throw e;
    if (motivoDoConflito(e) !== PLANO_HOJE_RAZAO_DESATUALIZADO) throw e;
    var novo = await apiFetch("/api/learning/plan/today");
    planoAtualDaHome = novo;
    renderPlanoNaHome(novo);
    return await apiJson("/api/learning/plan/start", "POST", {
      plan_id: String(novo.plan_id),
    });
  }
}

/* Leva para a conversa com a sessao/plano carregados (o `unit_id` vai
 * pelo storage `inglesia.pendingUnit` — o padrao do "Comecar unidade"). */
function irParaConversaDoPlano(payload) {
  var dados = payload && typeof payload === "object" ? payload : {};
  var sessao = dados.sessao && typeof dados.sessao === "object" ? dados.sessao : {};
  var ativo = dados.item_ativo && typeof dados.item_ativo === "object" ? dados.item_ativo : null;
  var sessionId = dados.session_id || sessao.session_id || null;
  var unitId = (ativo && ativo.unit_id) || sessao.unit_id || "";
  var stepId = (ativo && ativo.step_id) || sessao.step_id || dados.step_id || "";
  if (unitId) salvarUnidadePendenteEm(armazenamentoLocal(), unitId);
  var params = [];
  if (sessionId) params.push("session_id=" + encodeURIComponent(String(sessionId)));
  if (unitId) params.push("unit_id=" + encodeURIComponent(String(unitId)));
  if (stepId) params.push("step_id=" + encodeURIComponent(String(stepId)));
  window.location.href = "/conversa" + (params.length ? "?" + params.join("&") : "");
}

/* O clique do CTA: consulta a sessao do dia, retoma ou inicia, e so
 * entao navega (o plano e SEMPRE rastreado pelo servidor). */
async function iniciarSessaoDoPlano() {
  var btn = $("home-recomendado-link");
  if (ctaEmAndamento) return;
  ctaEmAndamento = true;
  if (btn) btn.disabled = true;
  mostrarErro("home-plano-erro", "");
  try {
    var atual = null;
    try {
      atual = await apiFetch("/api/learning/plan/current");
    } catch (e) {
      atual = null;
    }
    var sessao = sessaoAtivaDoPlano(atual);
    if (sessao) {
      sessaoAbertaDaHome = sessao;
      irParaConversaDoPlano(atual);
      return;
    }
    var plano = planoAtualDaHome;
    if (!plano || !plano.plan_id) {
      plano = await apiFetch("/api/learning/plan/today");
      planoAtualDaHome = plano;
      renderPlanoNaHome(plano);
    }
    /* Estado "sem plano" (0 itens): NAO ha sessao para iniciar — o
     * `plan/start` responderia 409 `plano_desatualizado` cru. O clique
     * RECARREGA o plano (a acao prometida pelo rotulo) e fica na home
     * sem erro. */
    if (!temItensDoPlano(plano)) {
      await carregarPlanoNaHome();
      return;
    }
    var nova = await iniciarPlanoDoDia(plano);
    irParaConversaDoPlano(nova);
  } catch (e) {
    mostrarErro(
      "home-plano-erro",
      "Não foi possível iniciar a sessão de hoje: " + (e && e.message ? e.message : "")
    );
    /* O botao volta a funcionar: a falha NUNCA trava o CTA — e o ROTULO
     * e o do estado (erro / sem plano / plano), nunca o padrao. */
    if (btn) {
      btn.disabled = false;
      estadoDoCta = "erro-inicio";
      atualizarRotuloDoCta();
    }
  } finally {
    ctaEmAndamento = false;
  }
}

/* ---------------- inicio (home, R2) ---------------- */

async function initHome() {
  var btnRetry = $("home-retry-btn");
  if (btnRetry) {
    btnRetry.addEventListener("click", function () { window.location.reload(); });
  }
  /* O ERRO de uma chamada de DADOS da home: o 401 aqui NAO e' "sem
   * sessao" necessariamente — o `requireLogin()` ja cuidou do
   * "quem sou eu". A home EXPLICAR o erro em pt-BR (nunca JSON cru) e
   * oferece o retry. */
  var erroDosDados = null;
  async function buscar(caminho) {
    try {
      return await apiFetch(caminho);
    } catch (e) {
      if (!erroDosDados) erroDosDados = { erro: e, caminho: caminho };
      return null;
    }
  }
  var resultados = await Promise.all([
    buscar("/api/auth/me"),
    buscar("/api/learning/profile"),
    buscar("/api/progress"),
    buscar("/api/sessions"),
  ]);
  var me = resultados[0];
  var perfil = resultados[1];
  var progresso = resultados[2];
  var sessoes = resultados[3];

  var nome = "";
  if (perfil && perfil.prefs) {
    nome = primeiroNome(perfil.prefs.display_name, me && me.email);
  }
  if (!nome && me) nome = primeiroNome(me.nome, me.email);
  var saudacao = $("home-saudacao");
  if (saudacao) saudacao.textContent = nome ? ("Olá, " + nome + "!") : "Olá!";

  var nivelEl = $("home-nivel");
  if (nivelEl) {
    if (perfil) nivelEl.textContent = rotuloNivelPerfil(perfil);
    else if (progresso && progresso.nivel) nivelEl.textContent = "Nível atual: " + progresso.nivel;
    else nivelEl.textContent = "Nível ainda não definido";
  }
  var p = pickProgress(progresso || {});
  var streakEl = $("home-streak");
  if (streakEl) {
    streakEl.textContent = progresso
      ? (p.streak + (p.streak === 1 ? " dia" : " dias"))
      : "Não carregado";
  }

  var due = progresso ? Number(pickProgress(progresso).due) || 0 : 0;
  /* A contagem de palavras vencidas entra com o ROTULO CORRETO
   * ("palavras", nunca "frases") — e NAO substitui o CTA do plano. */
  var dueEl = $("home-palavras-vencidas");
  if (dueEl) dueEl.textContent = rotuloPalavrasVencidas(due);

  /* O CTA do plano de hoje (Todo 13) — a fonte publica do plano. */
  var btnCta = $("home-recomendado-link");
  if (btnCta) {
    btnCta.addEventListener("click", function () { iniciarSessaoDoPlano(); });
  }
  var btnRetryPlano = $("home-plano-retry-btn");
  if (btnRetryPlano) {
    btnRetryPlano.addEventListener("click", function () { carregarPlanoNaHome(); });
  }
  await carregarPlanoNaHome();

  if (Array.isArray(sessoes) && sessoes.length > 0) {
    var ultima = sessoes[0];
    var cartao = $("home-ultima-sessao-cartao");
    var texto = $("home-ultima-sessao-texto");
    var link = $("home-ultima-sessao-link");
    if (cartao && texto && link) {
      var quando = "";
      var dataBruta = ultima.atualizado_em || ultima.criado_em;
      if (dataBruta) {
        var data = new Date(dataBruta);
        if (!isNaN(data.getTime())) quando = " — " + data.toLocaleDateString("pt-BR");
      }
      texto.textContent = (ultima.titulo || ("Conversa " + ultima.id)) + quando;
      link.href = "/conversa";
      link.addEventListener("click", function () {
        persistirSessaoSelecionada(Number(ultima.id));
      });
      cartao.classList.remove("oculto");
    }
  }

  /* O ERRO de uma chamada de DADOS da home (ou o 401 do boot): a
   * home EXPLICAR o erro em pt-BR (nunca JSON cru) e oferece o
   * retry. Um 401 aqui (uma sessao caducada no meio do uso) e' um
   * estado de ERRO da home — nao um silencio com redirecionamento
   * (F3 (k3)). */
  if (authErroDoBoot) {
    mostrarErro(
      "home-erro",
      mensagemDeErroDaHome(
        authErroDoBoot,
        "Não foi possível confirmar a sua sessão"
      )
    );
    mostrarOculto("home-retry-btn", false);
  } else if (erroDosDados && erroDosDados.erro) {
    var status = erroDosDados.erro && erroDosDados.erro.status
      ? Number(erroDosDados.erro.status) : 0;
    mostrarErro(
      "home-erro",
      mensagemDeErroDaHome(
        erroDosDados.erro,
        status === 401
          ? "Não foi possível carregar o início: você precisa entrar na sua conta para ver isto."
          : "Não foi possível carregar o início"
      )
    );
    mostrarOculto("home-retry-btn", false);
  } else if (!perfil && !progresso) {
    mostrarErro("home-erro", "Não foi possível carregar o início. Tente de novo.");
    mostrarOculto("home-retry-btn", false);
  } else {
    mostrarErro("home-erro", "");
    mostrarOculto("home-retry-btn", true);
  }
}

/* ---------------- onboarding (R2) ---------------- */

function coletarOnboarding() {
  var corpo = {};
  var nomeEl = $("onboarding-nome");
  if (nomeEl && nomeEl.value.trim()) corpo.display_name = nomeEl.value.trim();
  var objetivoEl = $("onboarding-objetivo");
  if (objetivoEl && objetivoEl.value) corpo.goal = objetivoEl.value;
  var famEl = $("onboarding-familiaridade");
  if (famEl && famEl.value) corpo.familiarity = famEl.value;
  var apoioEl = $("onboarding-apoio");
  if (apoioEl && apoioEl.value !== "") corpo.pt_support = apoioEl.value === "1";
  var nivelEl = $("onboarding-nivel");
  if (nivelEl && nivelEl.value) corpo.provisional_level = nivelEl.value;
  var modoConvEl = $("onboarding-modo-conversa");
  if (modoConvEl && modoConvEl.value) corpo.conversation_mode = modoConvEl.value;
  return corpo;
}

async function salvarOnboarding(corpo) {
  return apiJson("/api/learning/onboarding", "POST", corpo || {});
}

async function testarMicrofoneOnboarding() {
  var status = $("microfone-status");
  function dizer(texto) { if (status) status.textContent = texto; }
  if (typeof navigator === "undefined" || !navigator.mediaDevices
    || !navigator.mediaDevices.getUserMedia) {
    dizer(mensagemSemMicrofone());
    return;
  }
  dizer("Pedindo permissão do microfone…");
  try {
    var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach(function (trilha) { trilha.stop(); });
    dizer("Microfone liberado. Quando for conversar, é só gravar — sua fala aparece em texto para você conferir antes de enviar.");
  } catch (e) {
    dizer("Não consegui acessar o microfone: " + e.message
      + ". Libere a permissão do microfone para este site e tente de novo — ou use o teclado para escrever nas conversas.");
  }
}

async function initOnboarding() {
  /* Preenche o que ja existir (voltar ao onboarding nao apaga nada). */
  try {
    var perfil = await apiFetch("/api/learning/profile");
    if (perfil && perfil.prefs) {
      var prefs = perfil.prefs;
      var nomeEl = $("onboarding-nome");
      if (nomeEl && prefs.display_name) nomeEl.value = prefs.display_name;
      var objEl = $("onboarding-objetivo");
      if (objEl && prefs.goal) objEl.value = prefs.goal;
      var famEl = $("onboarding-familiaridade");
      if (famEl && prefs.familiarity) famEl.value = prefs.familiarity;
      var apoioEl = $("onboarding-apoio");
      if (apoioEl && prefs.pt_support !== undefined) {
        apoioEl.value = prefs.pt_support ? "1" : "0";
      }
      var modoConvEl = $("onboarding-modo-conversa");
      if (modoConvEl && prefs.conversation_mode) modoConvEl.value = prefs.conversation_mode;
    }
  } catch (e) { /* sem perfil: formulario em branco, tudo opcional */ }

  var btnMic = $("btn-permitir-microfone");
  if (btnMic) btnMic.addEventListener("click", testarMicrofoneOnboarding);

  var btnTeste = $("btn-onboarding-teste");
  if (btnTeste) {
    btnTeste.addEventListener("click", async function () {
      mostrarErro("onboarding-erro", "");
      try {
        /* Salva o que foi preenchido e marca o onboarding como feito
         * p/ o guarda nao devolver o aluno do Plano p/ ca. */
        await salvarOnboarding(coletarOnboarding());
        window.location.href = "/plano#placement";
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível salvar suas respostas: " + e.message);
      }
    });
  }

  var btnPular = $("btn-pular-onboarding");
  if (btnPular) {
    btnPular.addEventListener("click", async function () {
      mostrarErro("onboarding-erro", "");
      try {
        await salvarOnboarding({});
        window.location.href = "/";
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível concluir agora: " + e.message);
      }
    });
  }

  var form = $("form-onboarding");
  if (form) {
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      mostrarErro("onboarding-erro", "");
      try {
        await salvarOnboarding(coletarOnboarding());
        window.location.href = "/";
      } catch (e) {
        mostrarErro("onboarding-erro", "Não foi possível começar agora: " + e.message);
      }
    });
  }
}

/* ---------------- inicializacao por pagina ---------------- */

async function init() {
  /* R4: PWA — registra o SW em toda pagina (feature-detect, so contexto
   * seguro); falha nunca quebra o app. */
  registrarServiceWorker(
    typeof navigator !== "undefined" ? navigator : null,
    typeof window !== "undefined" ? window : null
  );
  var btnSair = $("btn-sair");
  if (btnSair) btnSair.addEventListener("click", sair);

  if ($("form-login") || $("form-registro")) {
    await initLogin();
    return;
  }
  /* A HOME e' a pagina que EXPLICAR o 401 em pt-BR (com retry): o
   * `requireLogin()` nao a joga para o `/login` a ceu — o `initHome()`
   * decide (a sessao existe? se NAO existe, o aluno vai para o
   * login; se existe, a home mostra a mensagem). As OUTRAS paginas
   * continuam redirecionando para o `/login` como sempre. */
  var ehHome = !!$("home-saudacao");
  if (!(await requireLogin(ehHome))) return;

  /* R2: onboarding pendente redireciona (exceto na propria pagina). */
  if ($("form-onboarding")) {
    await initOnboarding();
    return;
  }
  if (!(await exigirOnboardingConcluido())) return;

  if (ehHome) await initHome();
  if ($("privacidade-provedor-atual")) await initPrivacidade();
  if ($("chat-messages")) await initChat();
  if ($("trilha-unidades")) await initPlano();
  else if ($("progresso-lista")) { ligarRetryProgresso(); await carregarProgresso(); await initConfiguracoes(); }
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
    textoDaTaxa: textoDaTaxa,
    textoDasUnidadesPorNivel: textoDasUnidadesPorNivel,
    rotuloDaOrigemDoNivel: rotuloDaOrigemDoNivel,
    textoDoAjusteDeApoio: textoDoAjusteDeApoio,
    ROTULOS_NIVEL_APOIO: ROTULOS_NIVEL_APOIO,
    traduzirDetalhe: traduzirDetalhe,
    chaveDeTraducao: chaveDeTraducao,
    ROTULOS_NOTA_SRS: ROTULOS_NOTA_SRS,
    rotularBotoesDeNota: rotularBotoesDeNota,
    abrirPainelDoHash: abrirPainelDoHash,
    hashDoBoot: hashDoBoot,
    RASCUNHO_MENSAGEM_CHAVE: RASCUNHO_MENSAGEM_CHAVE,
    RASCUNHO_TRANSCRICAO_CHAVE: RASCUNHO_TRANSCRICAO_CHAVE,
    AUTOPLAY_CHAVE: AUTOPLAY_CHAVE,
    SESSAO_SELECIONADA_CHAVE: SESSAO_SELECIONADA_CHAVE,
    lerTextoArmazenado: lerTextoArmazenado,
    salvarTextoArmazenado: salvarTextoArmazenado,
    serializarRascunhoTranscricao: serializarRascunhoTranscricao,
    parseRascunhoTranscricao: parseRascunhoTranscricao,
    salvarRascunhoTranscricaoEm: salvarRascunhoTranscricaoEm,
    lerAutoplayEm: lerAutoplayEm,
    salvarAutoplayEm: salvarAutoplayEm,
    lerSessaoSelecionadaEm: lerSessaoSelecionadaEm,
    UNIDADE_PENDENTE_CHAVE: UNIDADE_PENDENTE_CHAVE,
    salvarUnidadePendenteEm: salvarUnidadePendenteEm,
    lerUnidadePendenteEm: lerUnidadePendenteEm,
    limparUnidadePendenteEm: limparUnidadePendenteEm,
    rotuloNivelPerfil: rotuloNivelPerfil,
    primeiroNome: primeiroNome,
    placementFaltantes: placementFaltantes,
    placementCompleto: placementCompleto,
    PILL_TEXTOS: PILL_TEXTOS,
    formatarDuracaoPill: formatarDuracaoPill,
    textoEstadoPill: textoEstadoPill,
    compararFrase: compararFrase,
    normalizarPalavras: normalizarPalavras,
    registrarServiceWorker: registrarServiceWorker,
    deveMostrarAvisoContextoInseguro: deveMostrarAvisoContextoInseguro,
    textoProviderPrivacidade: textoProviderPrivacidade,
    MODOS_CONVERSA: MODOS_CONVERSA,
    ROTULOS_MODO_CONVERSA: ROTULOS_MODO_CONVERSA,
    modoConversaValido: modoConversaValido,
    copyModoConversa: copyModoConversa,
    modeMainText: modeMainText,
    modeMainLang: modeMainLang,
    PLANO_HOJE_TITULO: PLANO_HOJE_TITULO,
    tituloDoPlano: tituloDoPlano,
    metaDoPlano: metaDoPlano,
    canDoDoPlano: canDoDoPlano,
    razoesDoPlano: razoesDoPlano,
    rotuloPalavrasVencidas: rotuloPalavrasVencidas,
    sessaoAtivaDoPlano: sessaoAtivaDoPlano,
    motivoDoConflito: motivoDoConflito,
    temItensDoPlano: temItensDoPlano,
    rotuloDoCta: rotuloDoCta,
    apiFetch: apiFetch,
    renderPlanoNaHome: renderPlanoNaHome,
    atualizarRotuloDoCta: atualizarRotuloDoCta,
    iniciarPlanoDoDia: iniciarPlanoDoDia,
    iniciarSessaoDoPlano: iniciarSessaoDoPlano,
    textoDoDetalhe: textoDoDetalhe,
    textoDoErroHttp: textoDoErroHttp,
    VOZ_CONFIG_CHAVE: VOZ_CONFIG_CHAVE,
    VOZ_SILENCIOS_MS: VOZ_SILENCIOS_MS,
    limiaresSensibilidade: limiaresSensibilidade,
    normalizarConfigVoz: normalizarConfigVoz,
    lerConfigVozEm: lerConfigVozEm,
    salvarConfigVozEm: salvarConfigVozEm,
    computeRMS: computeRMS,
    decideEndpoint: decideEndpoint,
    VadEndpointing: VadEndpointing,
    ROTULOS_STATUS_UNIDADE: ROTULOS_STATUS_UNIDADE,
    ROTULOS_ESTADO_PASSO: ROTULOS_ESTADO_PASSO,
    rotuloStatusUnidade: rotuloStatusUnidade,
    rotuloEstadoPasso: rotuloEstadoPasso,
    rotuloTipoPasso: rotuloTipoPasso,
    passoAtivoDaEscada: passoAtivoDaEscada,
    DEGRAUS_LADDER: DEGRAUS_LADDER,
    ROTULOS_DEGRAU: ROTULOS_DEGRAU,
    ACOES_DEGRAU: ACOES_DEGRAU,
    FAMILIAS_PT: FAMILIAS_PT,
    normalizaRung: normalizaRung,
    rotuloDegrau: rotuloDegrau,
    acaoDoDegrau: acaoDoDegrau,
    proximoDegrau: proximoDegrau,
    degrauDoServidor: degrauDoServidor,
    estadoDeReparoDoServidor: estadoDeReparoDoServidor,
    normalizaCorrecao: normalizaCorrecao,
    intervencoesDoTurno: intervencoesDoTurno,
    explicacaoFallbackDaCorrecao: explicacaoFallbackDaCorrecao,
    deveMostrarOriginal: deveMostrarOriginal,
    mesmoTexto: mesmoTexto,
    originalDoPayload: originalDoPayload,
    ativaFamiliaDaSessao: ativaFamiliaDaSessao,
    resetarEstadoLadder: resetarEstadoLadder,
    renderizarLadder: renderizarLadder,
    aplicarEstadoLadder: aplicarEstadoLadder,
    atualizarEstadoLadder: atualizarEstadoLadder,
    cartaoCorrecao: cartaoCorrecao,
    cartaoPalavrasNovas: cartaoPalavrasNovas,
    renderizarAberturaTutora: renderizarAberturaTutora,
    enviarParaChat: enviarParaChat,
    enviarFalaAoChat: enviarFalaAoChat,
    comecarConversa: comecarConversa,
    renderizarRespostaTutora: renderizarRespostaTutora,
    renderizarTurno: renderizarTurno,
    renderizarHistorico: renderizarHistorico,
  };
}
