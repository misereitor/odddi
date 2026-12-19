(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var path = $("carreira-trilha"), status = $("carreira-status");
  var panel = $("carreira-aula"), feedback = $("carreira-feedback");
  var activeLesson = null, replay = false, generation = 0, audio = null, audioUrl = null;
  var recorder = null, stream = null, recordTimer = null;

  function apiPath(pathname) {
    return typeof appUrl === "function" ? appUrl(pathname) : pathname;
  }
  async function request(pathname, data, audioResponse) {
    var options = { credentials: "same-origin" };
    if (data !== undefined) {
      options.method = "POST";
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(data);
    }
    var response = await fetch(apiPath(pathname), options);
    if (!response.ok) {
      var problem = await response.json().catch(function () { return {}; });
      if (response.status === 401) throw new Error("Sua sessão expirou. Entre novamente para continuar.");
      throw new Error(typeof problem.detail === "string" ? problem.detail : "Não foi possível carregar. Tente novamente.");
    }
    return audioResponse ? response.blob() : response.json();
  }
  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function stopAudio() {
    if (audio) { audio.pause(); audio = null; }
    if (audioUrl) { URL.revokeObjectURL(audioUrl); audioUrl = null; }
  }
  function closeLesson() {
    generation++;
    activeLesson = null;
    replay = false;
    stopRecording();
    stopAudio();
    document.body.classList.remove("em-aula");
    panel.hidden = true;
    path.hidden = false;
    feedback.textContent = "";
    $("carreira-retomar").hidden = true;
  }
  function renderPath(lessons) {
    path.textContent = "";
    var summary = $("carreira-resumo");
    summary.hidden = !lessons.length;
    if (!lessons.length) {
      status.textContent = "Sua trilha ainda não tem aulas publicadas.";
      return;
    }
    status.textContent = "";
    var completed = lessons.filter(function (lesson) { return lesson.status === "completed"; }).length;
    var percent = Math.round(completed / lessons.length * 100);
    $("carreira-contagem").textContent = completed + " de " + lessons.length + " aulas";
    $("carreira-barra-preenchimento").style.width = percent + "%";
    summary.querySelector('[role="progressbar"]').setAttribute("aria-valuenow", String(percent));
    var lastGroup = null, list;
    lessons.forEach(function (lesson) {
      var group = lesson.level_id + "\u0000" + lesson.unit_id;
      if (group !== lastGroup) {
        var section = el("section", undefined, "carreira-unidade");
        section.appendChild(el("h3", lesson.level_title + " · " + lesson.unit_title));
        list = el("ol", undefined, "carreira-passos");
        section.appendChild(list); path.appendChild(section); lastGroup = group;
      }
      var row = el("li", undefined, "carreira-passo");
      row.dataset.status = lesson.status;
      var button = el("button");
      button.type = "button";
      button.disabled = lesson.status === "locked";
      var state = lesson.status === "completed" ? "Concluída — repetir aula" :
        lesson.status === "locked" ? "Bloqueada — conclua as aulas anteriores" :
        lesson.activity_index !== null ? "Continuar aula" : "Começar aula";
      var icon = el("span", lesson.status === "completed" ? "✓" : lesson.status === "locked" ? "🔒" : "★", "carreira-marco");
      icon.setAttribute("aria-hidden", "true");
      var description = el("span", undefined, "carreira-descricao");
      description.appendChild(el("strong", lesson.title));
      description.appendChild(el("small", state));
      button.appendChild(icon); button.appendChild(description); row.appendChild(button); list.appendChild(row);
      button.addEventListener("click", function () { openLesson(lesson); });
    });
  }
  async function loadPath() {
    $("carreira-tentar").hidden = true;
    status.textContent = "Carregando sua trilha…";
    try {
      var data = await request("/api/career");
      renderPath(data.lessons);
    } catch (error) {
      status.textContent = error.message;
      $("carreira-tentar").hidden = false;
    }
  }
  async function openLesson(lesson) {
    stopAudio();
    var call = ++generation;
    activeLesson = lesson;
    replay = lesson.status === "completed";
    document.body.classList.add("em-aula");
    path.hidden = true; panel.hidden = false;
    $("carreira-aula-titulo").textContent = lesson.title;
    $("carreira-aula-titulo").focus();
    $("carreira-atividade").textContent = "";
    $("carreira-progresso").textContent = "";
    $("aula-progresso-preenchimento").style.width = "0%";
    panel.querySelector('[aria-label="Progresso da aula"]').setAttribute("aria-valuenow", "0");
    $("carreira-retomar").hidden = true;
    feedback.dataset.state = "";
    feedback.textContent = "Carregando aula…";
    try {
      var state = await request("/api/career/lessons/" + encodeURIComponent(lesson.id) + "/start" + (replay ? "?replay=true" : ""), {});
      if (call === generation) renderActivity(state);
    } catch (error) {
      if (call === generation) { feedback.textContent = error.message; $("carreira-retomar").hidden = false; }
    }
  }
  function renderActivity(state) {
    stopRecording();
    stopAudio();
    var area = $("carreira-atividade");
    area.textContent = "";
    feedback.textContent = "";
    feedback.dataset.state = "";
    $("carreira-retomar").hidden = true;
    if (state.completed) {
      $("carreira-progresso").textContent = "Aula concluída!";
      $("aula-progresso-preenchimento").style.width = "100%";
      panel.querySelector('[aria-label="Progresso da aula"]').setAttribute("aria-valuenow", "100");
      var completed = el("div", undefined, "aula-concluida");
      var star = el("span", "✦", "aula-concluida-estrela");
      star.setAttribute("aria-hidden", "true");
      completed.appendChild(star);
      completed.appendChild(el("h4", "Muito bem!"));
      completed.appendChild(el("p", "Parabéns! Seu progresso foi salvo. Volte à trilha para continuar."));
      var finish = el("button", "Finalizar aula", "aula-finalizar");
      finish.type = "button";
      finish.addEventListener("click", function () { closeLesson(); loadPath(); });
      completed.appendChild(finish);
      area.appendChild(completed);
      loadPath();
      return;
    }
    $("carreira-progresso").textContent = "Atividade " + (state.activity_index + 1) + " de " + state.total;
    var percent = Math.round(state.activity_index / state.total * 100);
    $("aula-progresso-preenchimento").style.width = percent + "%";
    panel.querySelector('[aria-label="Progresso da aula"]').setAttribute("aria-valuenow", String(percent));
    var activity = state.activity, form = el("form"), answer;
    var types = {choice: "ESCOLHA", type: "DIGITAÇÃO", listen: "ESCUTA", speak: "FALA", write: "ESCRITA"};
    form.appendChild(el("p", types[activity.type] || "ATIVIDADE", "aula-tipo"));
    form.appendChild(el("p", activity.prompt, "aula-pergunta"));
    if (activity.type === "speak") {
      form.appendChild(el("p", "Grave sua fala. A transcrição será enviada ao assistente de IA configurado para orientação sobre o texto; a pronúncia não é avaliada.", "aula-ajuda"));
      var record = el("button", "🎙️ Começar gravação");
      record.type = "button";
      record.addEventListener("click", function () { recordSpeech(state, record); });
      form.appendChild(record); area.appendChild(form);
      return;
    }
    if (activity.type === "write") {
      form.appendChild(el("p", "Sua escrita será enviada ao assistente de IA configurado para receber orientação.", "aula-ajuda"));
    }
    if (activity.type === "listen") {
      var audioControls = el("div", undefined, "aula-audio-controles");
      var listen = el("button", "🔊 Ouvir novamente", "secundario");
      listen.type = "button";
      listen.addEventListener("click", function () { playAudio(state.activity_index, listen, false); });
      var slow = el("button", "🐢 Ouvir mais devagar", "secundario");
      slow.type = "button";
      slow.addEventListener("click", function () { playAudio(state.activity_index, slow, true); });
      audioControls.appendChild(listen); audioControls.appendChild(slow);
      form.appendChild(audioControls);
    }
    if (activity.type === "choice") {
      var fieldset = el("fieldset", undefined, "carreira-opcoes");
      fieldset.appendChild(el("legend", "Escolha uma resposta"));
      activity.options.forEach(function (optionText, index) {
        var label = el("label"), input = el("input");
        input.type = "radio"; input.name = "carreira-resposta"; input.value = optionText; input.required = true;
        input.setAttribute("aria-label", optionText);
        var letter = el("span", String.fromCharCode(65 + index), "aula-opcao-letra");
        var check = el("span", "✓", "aula-opcao-check");
        letter.setAttribute("aria-hidden", "true"); check.setAttribute("aria-hidden", "true");
        label.appendChild(input); label.appendChild(letter);
        label.appendChild(el("span", optionText, "aula-opcao-texto")); label.appendChild(check);
        input.addEventListener("change", function () {
          fieldset.querySelectorAll(".aula-opcao-erro").forEach(function (item) { item.classList.remove("aula-opcao-erro"); });
          fieldset.querySelectorAll(".aula-opcao-check").forEach(function (item) { item.textContent = "✓"; });
          if (feedback.dataset.state === "error") { feedback.textContent = ""; feedback.dataset.state = ""; }
          help.hidden = true; help.textContent = "";
        });
        fieldset.appendChild(label);
      });
      form.appendChild(fieldset);
    } else {
      var label = el("label", "Sua resposta");
      answer = el(activity.type === "write" ? "textarea" : "input");
      if (activity.type !== "write") answer.type = "text";
      answer.required = true; answer.maxLength = 4000;
      label.appendChild(answer); form.appendChild(label);
      answer.addEventListener("input", function () {
        help.hidden = true; help.textContent = "";
        if (feedback.dataset.state === "error") { feedback.textContent = ""; feedback.dataset.state = ""; }
      });
    }
    var submit = el("button", activity.type === "write" ? "Salvar prática" : "Verificar");
    var help = el("div", undefined, "aula-ajuda-erro");
    help.hidden = true;
    form.appendChild(help);
    submit.type = "submit"; form.appendChild(submit); area.appendChild(form);
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      var selected = answer || form.querySelector('input[name="carreira-resposta"]:checked');
      if (!selected || !selected.value.trim() || submit.disabled) return;
      var call = generation;
      var submittedAnswer = selected.value;
      submit.disabled = true; feedback.textContent = activity.type === "write" ? "Preparando orientação…" : "Verificando…";
      try {
        var result = await request("/api/career/lessons/" + encodeURIComponent(activeLesson.id) + "/answer" + (replay ? "?replay=true" : ""),
          { activity_index: state.activity_index, answer: submittedAnswer });
        if (call !== generation) return;
        if (!result.correct) {
          if (selected.value !== submittedAnswer) {
            feedback.textContent = ""; feedback.dataset.state = ""; submit.disabled = false;
            return;
          }
          feedback.textContent = "Ainda não. Tente novamente.";
          feedback.dataset.state = "error";
          if (selected.type === "radio") {
            selected.closest("label").classList.add("aula-opcao-erro");
            selected.closest("label").querySelector(".aula-opcao-check").textContent = "×";
          }
          help.textContent = "";
          help.hidden = false;
          help.appendChild(el("p", result.hint || "Ouça ou releia a pergunta e tente novamente.", "aula-dica"));
          if (activity.type === "type" || activity.type === "listen" || activity.type === "choice") {
            var diagnose = el("button", "Onde estou errando?", "secundario");
            diagnose.type = "button";
            help.appendChild(diagnose);
            help.appendChild(el("p", "Se não houver orientação pronta ou a resposta for mais complexa, a pergunta e sua resposta podem ser enviadas ao assistente de IA configurado.", "aula-ajuda"));
            diagnose.addEventListener("click", async function () {
              diagnose.disabled = true; diagnose.textContent = "Analisando sua resposta…";
              try {
                var analysis = await request("/api/career/lessons/" + encodeURIComponent(activeLesson.id) + "/diagnose" + (replay ? "?replay=true" : ""),
                  { activity_index: state.activity_index, answer: submittedAnswer });
                if (call !== generation || !diagnose.isConnected) return;
                var explanation = el("div", undefined, "aula-solucao");
                if (analysis.feedback) {
                  explanation.appendChild(el("p", analysis.feedback));
                  if (analysis.feedback_source === "ai") explanation.appendChild(el("p", "Orientação gerada por IA; pode conter erros.", "aula-ajuda"));
                } else {
                  explanation.appendChild(el("strong", "Resposta esperada: " + analysis.answer));
                  if (analysis.reference_explanation) explanation.appendChild(el("p", analysis.reference_explanation));
                  else {
                    var details = el("ul");
                    analysis.details.forEach(function (detail) { details.appendChild(el("li", detail)); });
                    explanation.appendChild(details);
                  }
                  explanation.appendChild(el("p", "A análise por IA está indisponível; esta é a orientação cadastrada ou uma comparação simples.", "aula-ajuda"));
                }
                diagnose.replaceWith(explanation);
              } catch (error) {
                if (call === generation && diagnose.isConnected) { feedback.textContent = error.message; diagnose.disabled = false; diagnose.textContent = "Onde estou errando?"; }
              }
            });
          }
          var reveal = el("button", "Ver resposta e explicação", "secundario");
          reveal.type = "button";
          help.appendChild(reveal);
          reveal.addEventListener("click", async function () {
            reveal.disabled = true;
            try {
              var support = await request("/api/career/lessons/" + encodeURIComponent(activeLesson.id) + "/help" + (replay ? "?replay=true" : ""),
                { activity_index: state.activity_index });
              if (call !== generation || !reveal.isConnected) return;
              var solution = el("div", undefined, "aula-solucao");
              solution.appendChild(el("strong", "Resposta: " + support.answer));
              if (support.explanation) solution.appendChild(el("p", support.explanation));
              solution.appendChild(el("p", "Agora tente responder novamente para continuar."));
              reveal.replaceWith(solution);
            } catch (error) {
              if (call === generation && reveal.isConnected) { feedback.textContent = error.message; reveal.disabled = false; }
            }
          });
          submit.disabled = false;
        } else {
          if (result.evaluation === "practice") {
            renderPracticeReview(result, false);
          } else if (result.explanation) {
            area.textContent = "";
            feedback.textContent = "";
            feedback.dataset.state = "";
            var review = el("div", undefined, "aula-explicacao");
            review.appendChild(el("p", "✓ Resposta correta", "aula-explicacao-acerto"));
            review.appendChild(el("h4", "Entenda a resposta"));
            review.appendChild(el("p", result.explanation));
            var next = el("button", "Continuar");
            next.type = "button";
            next.addEventListener("click", function () { renderActivity(result); });
            review.appendChild(next); area.appendChild(review);
            next.focus();
          } else {
            renderActivity(result);
            if (!result.completed) { feedback.textContent = "Muito bem! Vamos para a próxima."; feedback.dataset.state = "success"; }
          }
        }
      } catch (error) {
        if (call === generation) {
          feedback.textContent = error.message;
          submit.disabled = false;
          $("carreira-retomar").hidden = false;
        }
      }
    });
  }
  function renderPracticeReview(result, speech, speechState) {
    var area = $("carreira-atividade");
    area.textContent = ""; feedback.textContent = ""; feedback.dataset.state = "";
    var review = el("div", undefined, "aula-explicacao");
    review.appendChild(el("h4", speech ? "Vamos conferir sua fala" : "Vamos conferir sua escrita"));
    review.appendChild(el("p", (speech ? "Transcrição: " : "Sua resposta: ") + (speech ? result.transcript : result.practice_answer)));
    review.appendChild(el("p", result.feedback || "Não foi possível gerar uma orientação agora. Sua prática foi registrada."));
    review.appendChild(el("p", speech
      ? "A transcrição pode conter erros. A IA analisa apenas o texto; pronúncia não avaliada."
      : "A orientação por IA pode conter erros."));
    if (speech) {
      review.appendChild(el("p", "Confira o que foi ouvido. Se estiver diferente do que você quis dizer, tente novamente."));
      var retry = el("button", "Tentar novamente", "secundario");
      retry.type = "button";
      retry.addEventListener("click", function () { renderActivity(speechState); });
      review.appendChild(retry);
      var exampleButton = el("button", "Ver exemplo de resposta", "secundario");
      exampleButton.type = "button";
      exampleButton.addEventListener("click", async function () {
        exampleButton.disabled = true;
        try {
          var call = generation, base = "/api/career/lessons/" + encodeURIComponent(activeLesson.id) + "/speak/example";
          var params = replay ? "?replay=true" : "";
          var example = await request(base + params, {activity_index: speechState.activity_index});
          if (call !== generation || !exampleButton.isConnected) return;
          var box = el("div", undefined, "aula-solucao");
          box.appendChild(el("p", "Exemplo: " + example.example));
          box.appendChild(el("p", "Exemplo gerado por IA; outras respostas também podem estar corretas.", "aula-ajuda"));
          var hear = el("button", "🔊 Ouvir exemplo", "secundario");
          hear.type = "button";
          hear.addEventListener("click", async function () {
            hear.disabled = true;
            try {
              var blob = await request(base + (replay ? "?replay=true&audio=true" : "?audio=true"), {activity_index: speechState.activity_index}, true);
              if (call !== generation || !hear.isConnected) return;
              stopAudio(); audioUrl = URL.createObjectURL(blob); audio = new Audio(audioUrl);
              await audio.play();
            } catch (error) { feedback.textContent = "Não foi possível reproduzir o exemplo."; }
            finally { hear.disabled = false; }
          });
          box.appendChild(hear); exampleButton.replaceWith(box);
        } catch (error) { feedback.textContent = error.message; exampleButton.disabled = false; }
      });
      review.appendChild(exampleButton);
    }
    var next = el("button", "Continuar");
    next.type = "button";
    next.addEventListener("click", async function () {
      if (!speech) { renderActivity(result); return; }
      next.disabled = true;
      try {
        var confirmed = await request("/api/career/lessons/" + encodeURIComponent(activeLesson.id) + "/speak/confirm" + (replay ? "?replay=true" : ""),
          { activity_index: speechState.activity_index, answer: result.transcript, revision_id: result.revision_id, run_id: result.run_id });
        renderActivity(confirmed);
      } catch (error) {
        feedback.textContent = error.message;
        next.disabled = false;
      }
    });
    review.appendChild(next); area.appendChild(review); next.focus();
  }
  function stopRecording() {
    if (recordTimer) { clearTimeout(recordTimer); recordTimer = null; }
    if (recorder && recorder.state !== "inactive") recorder.stop();
    recorder = null;
    if (stream) { stream.getTracks().forEach(function (track) { track.stop(); }); stream = null; }
  }
  async function recordSpeech(state, button) {
    var index = state.activity_index;
    if (recorder && recorder.state === "recording") {
      recorder.stop();
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      feedback.textContent = "Microfone indisponível neste navegador.";
      return;
    }
    var call = generation, lessonId = activeLesson.id;
    button.disabled = true;
    try {
      var microphone = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (call !== generation || !button.isConnected) {
        microphone.getTracks().forEach(function (track) { track.stop(); });
        return;
      }
      stream = microphone;
      var mime = "";
      ["audio/webm", "audio/ogg"].some(function (candidate) {
        if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(candidate)) { mime = candidate; return true; }
        return false;
      });
      recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      var chunks = [], localRecorder = recorder;
      localRecorder.ondataavailable = function (event) { if (event.data.size) chunks.push(event.data); };
      localRecorder.onstop = async function () {
        if (recorder === localRecorder) stopRecording();
        if (call !== generation || !button.isConnected) return;
        button.disabled = true; feedback.textContent = "Transcrevendo e preparando orientação…";
        try {
          var formData = new FormData();
          formData.append("activity_index", String(index));
          formData.append("preview", "true");
          if (replay) formData.append("replay", "true");
          var type = localRecorder.mimeType || mime || "audio/webm";
          formData.append("file", new Blob(chunks, { type: type }), type.indexOf("ogg") >= 0 ? "audio.ogg" : "audio.webm");
          var response = await fetch(apiPath("/api/career/lessons/" + encodeURIComponent(lessonId) + "/speak"),
            { method: "POST", credentials: "same-origin", body: formData });
          var result = await response.json().catch(function () { return {}; });
          if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Não foi possível transcrever.");
          if (call !== generation) return;
          renderPracticeReview(result, true, state);
        } catch (error) {
          if (call === generation) { feedback.textContent = error.message; button.disabled = false; button.textContent = "🎙️ Gravar novamente"; }
        }
      };
      localRecorder.start();
      button.disabled = false; button.textContent = "⏹️ Parar e enviar gravação";
      feedback.textContent = "Gravando… Limite de 60 segundos.";
      recordTimer = setTimeout(function () { if (localRecorder.state === "recording") localRecorder.stop(); }, 60000);
    } catch (error) {
      stopRecording();
      if (call === generation) { feedback.textContent = "Não foi possível acessar o microfone. Verifique a permissão."; button.disabled = false; }
    }
  }
  async function playAudio(index, button, slow) {
    if (button.disabled || !activeLesson) return;
    var call = generation;
    button.disabled = true; feedback.textContent = "Preparando áudio…";
    try {
      var blob = await request("/api/career/lessons/" + encodeURIComponent(activeLesson.id) + "/audio" + (replay ? "?replay=true" : ""),
        { activity_index: index }, true);
      if (call !== generation || !button.isConnected) return;
      stopAudio(); audioUrl = URL.createObjectURL(blob); audio = new Audio(audioUrl);
      audio.playbackRate = slow ? 0.75 : 1;
      await audio.play();
      if (call === generation) feedback.textContent = "";
    } catch (error) {
      if (call === generation) feedback.textContent = "Não foi possível reproduzir o áudio. Tente novamente.";
    } finally {
      button.disabled = false;
    }
  }
  $("carreira-voltar").addEventListener("click", function () { closeLesson(); loadPath(); });
  $("carreira-tentar").addEventListener("click", loadPath);
  $("carreira-retomar").addEventListener("click", function () { if (activeLesson) openLesson(activeLesson); });
  loadPath();
})();
