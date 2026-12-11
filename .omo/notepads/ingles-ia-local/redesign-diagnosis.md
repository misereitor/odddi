# Redesign diagnosis — ingles-ia-local (HEAD cd48961, 2026-12-11)

Method: stack already up on 127.0.0.1:3100 (`docker compose ps`, `/health` ok).
Real browser repro: Playwright + system Chrome headless, viewport 1280x720,
fresh UI-registered user `qa-diag-*@exemplo.local` (script /tmp/opencode/repro_diag.py,
screenshot /tmp/opencode/chat-1280x720.png). Chat 502 and mic-denied were
**stubbed** (Playwright route / getUserMedia override, labeled SIMULATED below);
placement submit, register, plano/progresso were REAL backend. API repro:
urllib cookie jar, fresh user id 42 (repro_api.py). Tests: `pytest tests/ -q`
(host) = **124 passed in 51.98s**. No product code edited; QA users residue in volume.

## Per-issue verdicts

### 1. Chat send: stuck-looking button, no response, text/session gone after reload — REPRODUCED (with nuance)
- Browser (SIMULATED 502 after 2.5s delay): at t=1s `send-btn.disabled=true`,
  text still "Enviar", `#chat-messages` children=0, `#chat-erro`="" — no pending
  bubble/spinner/label change. After 502: button re-enabled (`finally`,
  app.js:593), input preserved **in-page** (clear at app.js:590 is skipped on throw),
  error shown at #chat-erro (app.js:592). After reload: input="" , selector only
  "Nova conversa:".
- ROOT CAUSE (confirmed): no pre-send session, no optimistic/pending UI, no draft
  persistence. `enviarParaChat` omits `session_id` when null and adopts it only from
  the response (app/static/app.js:356-359); backend creates the learning_session
  **only after a valid LLM reply** and saves nothing on 502 (app/tutor.py:482-504,
  493-500; timeout 60s tutor.py:78,130). Grep: zero `localStorage/sessionStorage`
  in app/static. Frontend never uses SSE (`Accept: application/json`, app.js:135);
  backend SSE streams tokens only after the full reply is computed+persisted
  (tutor.py:552-561, 539-549), so nothing progressive can show.
- Selector-after-reload (confirmed, REAL persisted session 17): options
  ["Nova conversa:", "Hello, I go yesterday to school.:17"] but
  `select.value=""`, chat children=0 on load. `initChat` loads history only on
  manual select change (app.js:552-571; currentSessionId=null app.js:201);
  `carregarSessoes` (521-539) never auto-selects latest.
- Nuance: literal permanent stuck-disabled NOT reproduced — handled errors
  re-enable via finally. "Stuck" = 25-60s of opacity-only feedback
  (style.css:46 `button:disabled{opacity:.45}`), or reload/abort mid-flight
  silently discards the attempt (nothing persisted, no error ever rendered).
- SEVERITY P1. Fix: optimistic pending bubble + status text, draft persistence
  (sessionStorage), auto-load latest session on init, keep sessionless-first-send
  UX but surface "enviando…" and preserve text across reload.

### 2. Placement: pre-selected options, empty written submittable, scored B1=4 — REPRODUCED (real E2E)
- Browser: untouched selects = p1"is" p2"go" p3"do" p4"since" p5"will stay"
  p6"wrote", p7/p8=""; clicking Enviar with zero interaction →
  "Novo nível: B1 (pontuação 4)."
- ROOT CAUSE (confirmed): `montarPlacement` builds `<select>` with options only —
  no placeholder "Escolha…" option, no required validation (app.js:722-737);
  browser defaults to first option, which is the correct answer for p1/p3/p4/p5
  (curriculum answers app/curriculum.json:13,37,49,61) = 4 pts → B1 band
  (app/tutor.py:91-97). Backend is NOT the bug: curl `answers:[]` and all-empty
  strings both score 0/A1 (tutor.py:335-336 skip-empty confirmed by HTTP);
  frontend-defaults payload via curl also B1/4. `enviarPlacement` (app.js:740-755)
  collects `.value` unconditionally, submit button never disabled.
- SEVERITY P1 (invalid level assignment by default). Fix: placeholder empty
  option + required on every task (choice and written), block submit until all answered.

### 3. "Sua fala transcrita" panel visible/empty before recording — REPRODUCED
- Browser 1280x720: `#painel-transcricao` visible, y=321..582 (h=261px),
  transcript-box="" before any recording.
- ROOT CAUSE: section rendered unhidden in app/static/index.html:32-48;
  `renderTranscriptState` (app.js:375-402) only toggles badge/confirm/send,
  never the panel; `limparTranscricao` (404-411) doesn't hide it either.
  Adjacent: `initChat` never calls `renderTranscriptState()` on load, so
  "Enviar transcrição" starts **enabled** (measured disabled=false) until first input.
- SEVERITY P2 (space waste, compounds #4). Fix: panel starts `oculto`, shown on
  first recording/transcript; call renderTranscriptState() in initChat.

### 4. Desktop 1280x720: record/send below fold with no messages — REPRODUCED (measured)
- Browser: `#mic-btn` and `#send-btn` top y=716, bottom 760 (viewport 720) —
  4px visible; document scrollHeight 957. Transcript panel alone ends at 582.
- ROOT CAUSE: normal document flow, no sticky/fixed composer, no bounded scroll
  region: `main` plain block (style.css:34), `.composer` flex only (style.css:84),
  `#chat-messages` no max-height/overflow (style.css:70). Header(~64)+title/intro+
  session row+always-visible transcript card (261px, #3) push composer past fold;
  any message bubble pushes it further.
- SEVERITY P1/P2. Fix: sticky bottom composer, transcript panel collapsible/
  hidden-until-recording, chat region scrolls internally.

### 5. Register lands on empty chat, no onboarding/first action — REPRODUCED
- Browser: register submit → `http://127.0.0.1:3100/`, chat children=0, only
  generic "Conversa em inglês / Escreva ou grave sua fala…" (index.html:20-21).
- ROOT CAUSE: register success blindly redirects to "/" (app.js:186-191);
  `init()` (869-882) checks only login, never placement/onboarding state.
  Fresh-user signals exist but are unused for routing: GET /api/progress
  `nivel:null`, /api/sessions `[]` (measured). No suggested first phrase/unit CTA.
- SEVERITY P2. Fix: post-register (or first-login) gate: placement or explicit
  "começar em A1" choice + first-action card (start recording / unit 1).

### 6. New user (A1 default) offered "Refazer teste de nível" — REPRODUCED
- Browser pre-placement: button visible "Refazer teste de nível", `#nivel-atual`
  already reads "A1" (from /api/learning/path default), despite never placed.
- ROOT CAUSE: button is unconditional static HTML (app/static/plano.html:27);
  `initPlano` only adds its click listener, never hides it (app.js:823-830).
  No placement_taken signal exists: `user_learning` absence = never placed
  (app/db.py:542-556), /api/progress returns nivel null (db.py:663) but
  `pickProgress` masks null → "A1" (app.js:87) and `_user_nivel` defaults A1
  (tutor.py:312-317). "Refazer" presupposes a test never taken.
- SEVERITY P2. Fix: expose `placement_taken`/source in progress or user_learning
  (v6 column), label button "Fazer teste de nível" until taken, "Refazer…" after.

### 7. Current unit is text only, no start/continue button — REPRODUCED
- Browser: 8 trilha items, first = "Cumprimentos e apresentações — …Em andamento",
  buttons/links inside trilha = 0.
- ROOT CAUSE: `renderTrilha` creates only spans (app.js:682-696); GET
  /api/learning/path returns id/titulo/can_do/status (tutor.py:426-434);
  backend chat accepts `lesson_unit_id` (tutor.py:375-377,475-480) but frontend
  never sends it (grep: 0 hits in app/static) and parses no URL param.
  Deeper: `db.record_attempt` (db.py:529) has **no caller in app/** (tests only),
  so "concluida" status is unreachable in product — first unit stays
  "em_andamento" forever.
- SEVERITY P2. Fix: unit card CTA → chat with lesson_unit_id (and persist
  unit on session); wire an attempt/completion path or drop fake status.

### 8. Autoplay toggle checked but copy says off; jargon "(decisão registrada)" — REPRODUCED
- Browser on plain load (no message sent): checkbox checked=true AND
  `#autoplay-decision` = "Ouvir tutor automaticamente: desligado após texto
  (decisão registrada)."
- ROOT CAUSE (confirmed logic, node + browser): toggle is a global-looking
  on/off (index.html:68 `checked` "Ouvir tutor automaticamente"), but
  `shouldAutoplayTutor` returns true only for voice origins (app.js:47-60);
  `registrarDecisaoAutoplay("text")` runs at initChat (app.js:555) and after
  every text send (362), overwriting the static span (index.html:70) with
  `autoplayDecisionText` (app.js:62-75). No change-listener on the toggle
  (grep: only read at app.js:338), checkbox state never synced to per-turn copy.
- Exact contradictory/jargon strings:
  - app.js:70 "Ouvir tutor automaticamente: desligado pelo botão."
  - app.js:72 "Ouvir tutor automaticamente: ligado (turno de voz)."
  - app.js:74 "Ouvir tutor automaticamente: desligado após texto (decisão registrada)."
  - index.html:70 (static, pre-JS) "Ouvir tutor: ligado após turno de voz; desligado após texto."
- SEVERITY P2/P3 (by-design per-turn rule, incomprehensible presentation).
  Fix: copy like "Som após turno de voz: ligado/desligado" driven by toggle,
  update on toggle change, drop internal "decisão registrada/turno" jargon.

### 9. Plano/Progresso dashes/empty areas, no loading/empty/error distinction — REPRODUCED
- Browser (route-delayed /api/progress 3s): all 5 dd values = "—" during load,
  real values after. Static placeholders plano.html:24,79-83 + progresso.html:25-29.
- ROOT CAUSE: zero loading UI anywhere (grep Carregando/aria-busy/spinner = 0 hits
  in app/static). On fetch failure, catch writes a small `<p class=erro>`
  (app.js:665-675,702-711) but dashes remain and `#trilha-unidades` stays an
  empty `<ul>` (plano.html:51) — loading, error, and genuine-zero are
  indistinguishable except a red line. `pickProgress` defaults (app.js:86-92)
  further mask null nivel as A1.
- SEVERITY P2/P3. Fix: skeleton/"Carregando…" state, explicit empty states,
  error state replacing placeholders (not alongside).

### 10. Record button: no visible change on inspection — REPRODUCED (denied path; success path code-only)
- Browser (SIMULATED denial): click → `#stt-erro` =
  "Não consegui acessar o microfone: Permission denied", button text unchanged
  "🎤 Gravar" — but #stt-erro bbox y=831..854 in a 720 viewport (below fold,
  scrollHeight 957): error invisible without scrolling. On 127.0.0.1:
  `mediaDevices` object + getUserMedia function, isSecureContext=true (measured).
- ROOT CAUSE (confirmed code): (a) no pending-permission state — button only
  changes after getUserMedia resolves + recording starts (app.js:476-504), so a
  slow/ignored permission prompt looks like a dead button; (b) all mic errors go
  to #stt-erro at the very bottom of the composer (index.html:72), below fold
  per #4; (c) insecure contexts: guard at app.js:472-474 ("Este navegador não
  permite gravar áudio aqui…") fires when `navigator.mediaDevices` is undefined —
  the case on `http://<LAN-IP>` (runbook exposes LAN only via HTTP,
  docs/runbook.md:66-69; browser-tested here only on 127.0.0.1, LAN case =
  spec-confirmed, not device-reproduced).
- Success feedback exists in code: "⏹ Parar e transcrever" + `.gravando` red
  (app.js:501-504, style.css:100) + cancel unhidden. Live STT success not
  reproduced (avoided loading whisper model/GPU; fake-device flag was set but
  denial stub used). Hypothesis: prompt-dismissed/pending states are the
  "no change" reports.
- SEVERITY P1 for LAN/Android voice use. Fix: visible "pedindo permissão…"
  state on click, errors adjacent to mic button (aria-live), document/gate
  HTTPS-or-localhost requirement in UI when mediaDevices undefined.

## Latency facts (real, 1 try)
- Warm /api/chat: **25.09s → 200** (real gemma4:12b; `ollama ps` before call:
  model resident 8.4GB 100% GPU). Session 17 created, new_vocab persisted.
- Cold chat: NOT forced (would require unloading the shared model). Code bound:
  60s per LLM call (tutor.py:78,130); connection error → immediate 502
  (tutor.py:493-500); invalid-JSON retry (tutor.py:249-263) can double worst case.
  Prior notes (cold >60s → 502) consistent with code, not re-measured here.
- All other probed endpoints (register/progress/path/sessions/placement) <0.1s.

## Architecture map
- Pages (server-guarded 302 to /login, app/main.py:38-66):
  "/" index.html (chat), "/login" login.html, "/plano" plano.html,
  "/progresso" progresso.html. Single app/static/app.js, `init()` dispatches
  by DOM element presence (app.js:869-882); module-var state only
  (currentSessionId, transcriptState, mediaRecorder…), no storage/router.
- Routes: /api/auth/{register:201,login,logout,me} (auth.py:192-234);
  /api/chat, /api/learning/{placement,level(PATCH),path} (tutor.py:388-562);
  /api/sessions[/{id}/messages], /api/vocab/due, /api/vocab/{id}/review,
  /api/progress (learning.py:51-87); /api/stt[/config] (stt.py:522,534);
  /api/tts, /api/tts/reply, /api/tts/audio/{filename} (tts.py:325-396);
  /health (main.py:69).
- Chat/session flow: frontend (session_id only if previously returned) →
  POST /api/chat (Accept JSON; SSE only if caller asks) → backend validates
  session/unit → LLM (stream:false, 60s) → **then** create learning_session
  (title=first 40 chars) + save user/assistant msgs + upsert new_vocab →
  frontend renders turn, reloads session list, applies autoplay rule.
  History: last 10 msgs (EN) + ≤10 due SRS words injected into prompt.
- Placement flow: PLACEMENT_TASKS duplicated in app.js:97-106 (no answers) ↔
  app/curriculum.json:2-96 (server answers/keywords) → montarPlacement selects →
  enviarPlacement collects values → POST → score_placement bands →
  set_user_learning upsert → reload path+progress. No GET-tasks endpoint.
- TTS autoplay flow: after chat response, registrarDecisaoAutoplay(origin)
  reads toggle; plays tutor TTS only if toggle on AND origin=voice
  (app.js:337-371); manual ▶ buttons bypass the rule per bubble.

## Schema / redesign risks (top 3)
1. **Session model vs pending-first-send (schema v5, `SCHEMA_USER_VERSION=5`
   app/db.py:41).** learning_sessions (db.py:89-96) has no unit_id/status;
   messages FK-require a session. Current post-LLM creation deliberately avoids
   orphan sessions on 502 (tutor.py:482-484) — any "create session upfront /
   persist pending user msg / draft" redesign must re-decide orphan cleanup.
   Extension pain: init_db only CREATE-IF-NOT-EXISTS (db.py:227-234) — new
   *tables* are easy, new *columns on existing tables* (e.g. session.unit_id,
   user_learning.placement_taken_at/source) need a new v6 ALTER migration;
   the overload-dispatch `create_session/get_session` (db.py:345-374) is fragile.
2. **Streaming/latency illusion.** SSE is post-completion token-splitting of a
   finished reply (tutor.py:539-561) over a non-streaming LLM (`stream:false`,
   tutor.py:121); frontend doesn't even request it. A "voice-call" redesign
   needs real LLM streaming + a persistence-before/during-stream decision, or
   honest async-pending UX; warm floor is already ~25s.
3. **Placement/unit truth is unwired.** No placement_taken marker (placement
   and manual PATCH write the same user_learning row, db.py:559-586);
   `attempts` table exists but no route calls record_attempt (db.py:529), so
   unit completion/status is decorative; PLACEMENT_TASKS duplication
   (app.js vs curriculum.json) will drift unless single-sourced (new public
   GET tasks endpoint or generated JS). Additive v6 table for placement
   events is low-pain; backfilling "taken" for existing users is impossible
   (indistinguishable from manual level sets) — treat null-row users as not-taken.
