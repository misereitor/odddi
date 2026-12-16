"""(e) o CONTRATO DE VOZ (regra 16) no caminho do PLANO, num item de
PRODUCAO (o `s3` — producao aberta, onde a prova decide entre `praticada`
e `desconhecida`).

Cada caso usa um usuario NOVO (o cursor avanca a cada submissao).
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import uuid as _uuid

sys.path.insert(0, "/tmp/opencode/f3qa")
from qa_common import api, cookie_from, log, db_q, attempts  # noqa: E402

BASE = "http://127.0.0.1:3100"
EVID = []


def ev(item, verdict, linha):
    EVID.append(f"{item} | {verdict} | {linha}")
    log(f"### {item} | {verdict} | {linha}")


def wav_bytes():
    caminho = "/tmp/opencode/f3qa/audio.wav"
    if not os.path.exists(caminho):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", "anullsrc=r=16000:cl=mono", "-t", "1",
                        "-ac", "1", "-ar", "16000", caminho], check=True)
    with open(caminho, "rb") as fh:
        return fh.read()


def post_stt(cookie, wav, client_turn_id=None, session_id=None):
    boundary = "----qaF3boundary"
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="lang"\r\n\r\nen\r\n'
    body += f"--{boundary}\r\n".encode()
    body += (b'Content-Disposition: form-data; name="file"; filename="a.wav"\r\n')
    body += b"Content-Type: audio/wav\r\n\r\n"
    body += wav + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    query = "lang=en"
    if client_turn_id:
        query += "&client_turn_id=" + client_turn_id
    if session_id is not None:
        query += "&session_id=" + str(session_id)
    req = urllib.request.Request(BASE + "/api/stt?" + query, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


sys.path.insert(0, "/opt/odddi-wt/fv-F3")
from app import curriculum  # noqa: E402


def chave(item_id):
    it = curriculum.get_item(item_id)
    if not it:
        return None
    if it.get("item_type") == "multiple_choice":
        return it.get("answer_key")
    if it.get("item_type") == "keyword_set":
        return " ".join(it.get("keywords") or [])
    return None


def cenario(sufixo, ate_producao=True):
    """Usuario novo + sessao de plano; avanca ate o item de PRODUCAO."""
    email = f"qa_{sufixo}_{_uuid.uuid4().hex[:8]}@example.com"
    r = api("/api/auth/register", "POST", {"nome": "QA", "email": email,
                                           "senha": "SenhaForte123"})
    cookie = cookie_from(r)
    uid = db_q("SELECT id FROM users WHERE email=?", (email,))[0]["id"]
    api("/api/learning/onboarding", "POST",
        {"display_name": "QA", "goal": "trabalho"}, cookie=cookie)
    api("/api/learning/level", "PATCH", {"nivel": "A1"}, cookie=cookie)
    plano = api("/api/learning/plan/today", cookie=cookie).json
    api("/api/learning/plan/start", "POST", {"plan_id": plano["plan_id"]},
        cookie=cookie)
    cur = api("/api/learning/plan/current", cookie=cookie).json
    if ate_producao:
        for _ in range(8):
            item = cur.get("item_ativo")
            if not item:
                break
            resp = chave(item["item_id"])
            if resp is None:
                break
            api("/api/learning/attempts/v2", "POST", {
                "session_id": cur["session_id"],
                "occurrence_id": item["occurrence_id"],
                "item_id": item["item_id"],
                "response": resp,
                "submission_id": str(_uuid.uuid4()),
                "action": "texto",
            }, cookie=cookie)
            cur = api("/api/learning/plan/current", cookie=cookie).json
    return uid, cookie, cur


def submit(cookie, cur, response, action, proof_id=None, submission_id=None):
    item = cur["item_ativo"]
    payload = {
        "session_id": cur["session_id"],
        "occurrence_id": item["occurrence_id"],
        "item_id": item["item_id"],
        "response": response,
        "submission_id": submission_id or str(_uuid.uuid4()),
        "action": action,
    }
    if proof_id:
        payload["stt_proof_id"] = proof_id
    return api("/api/learning/attempts/v2", "POST", payload, cookie=cookie)


def main():
    wav = wav_bytes()

    # ---------- E-d: PROVA INVALIDA -> 422 e nada gravado -------------
    uid, cookie, cur = cenario("vozd")
    item = cur["item_ativo"]
    log(f"[E-d] item de producao: {item['item_id']} ({item['step_id']})")
    antes = len(attempts(uid))
    r = submit(cookie, cur, "Hello, my name is Ana.", "transcricao",
               proof_id="stt-proof-inexistente")
    d = attempts(uid)
    ev("(e-d) prova STT INVALIDA (inexistente) -> 422 e NADA gravado",
       "PASS" if (r.status == 422 and len(d) == antes) else "FAIL",
       f"item '{item['step_id']}'; POST /api/learning/attempts/v2 com "
       f"stt_proof_id inexistente -> HTTP {r.status} ({r.body[:140]}); "
       f"tentativas antes={antes} depois={len(d)} (nada gravado)")

    # ---------- E-c: PROVA AUSENTE -> desconhecida --------------------
    uid, cookie, cur = cenario("vozc")
    antes = len(attempts(uid))
    r = submit(cookie, cur, "Hello, my name is Ana.", "transcricao")
    d = attempts(uid)
    ult = d[-1] if d else {}
    det = json.loads(ult.get("details_json") or "{}")
    ev("(e-c) voz SEM PROVA (action='transcricao' sem stt_proof_id) -> "
       "'desconhecida' (o servidor nao sabe a origem)",
       "PASS" if (r.status == 200 and ult.get("evidence_state") == "desconhecida") else "FAIL",
       f"HTTP {r.status}; evidence_state='{ult.get('evidence_state')}' "
       f"kind='{ult.get('kind')}' step_id='{ult.get('step_id')}' "
       f"action='{det.get('action')}' (tentativas {antes} -> {len(d)})")

    # ---------- E-a: PROVA VALIDA + texto INTACTO -> praticada --------
    uid, cookie, cur = cenario("voza")
    item = cur["item_ativo"]
    turn = "qa-turn-ea-" + _uuid.uuid4().hex[:8]
    st, corpo = post_stt(cookie, wav, client_turn_id=turn,
                          session_id=cur["session_id"])
    prova = json.loads(corpo)
    log(f"[E-a] POST /api/stt -> HTTP {st}: {corpo[:190]}")
    antes = len(attempts(uid))
    r = submit(cookie, cur, prova.get("transcript", ""), "transcricao",
               proof_id=prova.get("stt_proof_id"), submission_id=turn)
    d = attempts(uid)
    ult = d[-1] if d else {}
    det = json.loads(ult.get("details_json") or "{}")
    ok = (r.status == 200 and ult.get("evidence_state") == "praticada"
          and det.get("origin") == "fala")
    ev("(e-a) voz com PROVA VALIDA e texto INTACTO -> 'praticada' (origin='fala')",
       "PASS" if ok else "FAIL",
       f"item de producao '{ult.get('step_id')}'; POST /api/stt (prova valida, "
       f"confidence={prova.get('confidence')}) -> stt_proof_id="
       f"{prova.get('stt_proof_id')}; submissao com o MESMO texto intacto -> "
       f"HTTP {r.status}; evidence_state='{ult.get('evidence_state')}' "
       f"kind='{ult.get('kind')}' origin='{det.get('origin')}' "
       f"acertos={ult.get('acertos')} total={ult.get('total')} (sem nota) "
       f"(tentativas {antes} -> {len(d)})")

    # ---------- E-b: PROVA VALIDA + texto EDITADO -> desconhecida -----
    uid, cookie, cur = cenario("vozb")
    turn2 = "qa-turn-eb-" + _uuid.uuid4().hex[:8]
    st, corpo = post_stt(cookie, wav, client_turn_id=turn2,
                          session_id=cur["session_id"])
    prova2 = json.loads(corpo)
    antes = len(attempts(uid))
    r = submit(cookie, cur, prova2.get("transcript", "") + " EDITADO",
               "transcricao", proof_id=prova2.get("stt_proof_id"),
               submission_id=turn2)
    d = attempts(uid)
    ult = d[-1] if d else {}
    det = json.loads(ult.get("details_json") or "{}")
    ok = (r.status == 200 and ult.get("evidence_state") == "desconhecida"
          and det.get("edited") is True)
    ev("(e-b) voz com PROVA VALIDA mas texto EDITADO -> 'desconhecida' + edited=true",
       "PASS" if ok else "FAIL",
       f"texto editado (o hash do texto enviado difere do hash do "
       f"reconhecido) -> HTTP {r.status} ({r.body[:100]}); evidence_state="
       f"'{ult.get('evidence_state')}' edited={det.get('edited')} "
       f"origin={det.get('origin')} (tentativas {antes} -> {len(d)})")

    # ---------- E-f: action='texto' COM prova -> 422 ------------------
    uid, cookie, cur = cenario("vozf")
    turn3 = "qa-turn-ef-" + _uuid.uuid4().hex[:8]
    st, corpo = post_stt(cookie, wav, client_turn_id=turn3,
                          session_id=cur["session_id"])
    prova3 = json.loads(corpo)
    antes = len(attempts(uid))
    r = submit(cookie, cur, "texto digitado", "texto",
               proof_id=prova3.get("stt_proof_id"))
    d = attempts(uid)
    ev("(e-f) action='texto' COM prova -> 422 (texto digitado nao pode "
       "alegar origem vocal)",
       "PASS" if (r.status == 422 and len(d) == antes) else "FAIL",
       f"HTTP {r.status} ({r.body[:130]}); tentativas antes={antes} "
       f"depois={len(d)}")

    # ---------- E-e: CANAL TEXTUAL -> praticada -----------------------
    uid, cookie, cur = cenario("voze")
    antes = len(attempts(uid))
    r = submit(cookie, cur,
               "Hello, my name is Ana and I am fine, thank you.", "texto")
    d = attempts(uid)
    ult = d[-1] if d else {}
    det = json.loads(ult.get("details_json") or "{}")
    ok = (r.status == 200 and ult.get("evidence_state") == "praticada"
          and "origin" not in det)
    ev("(e-e) CANAL TEXTUAL (digitado, sem /api/stt) -> 'praticada' "
       "(o servidor nao trata digitacao como fala, mas tambem nao a descarta)",
       "PASS" if ok else "FAIL",
       f"item de producao '{ult.get('step_id')}'; submissao action='texto' -> "
       f"HTTP {r.status}; evidence_state='{ult.get('evidence_state')}' "
       f"kind='{ult.get('kind')}' sem alegacao de origem vocal "
       f"(origin ausente={('origin' not in det)}); acertos={ult.get('acertos')} "
       f"total={ult.get('total')} (sem nota) (tentativas {antes} -> {len(d)})")

    # ---------- E-g: (contraste) prova VALIDA num item FECHADO --------
    uid, cookie, cur = cenario("vozg", ate_producao=False)
    item = cur["item_ativo"]
    turn4 = "qa-turn-eg-" + _uuid.uuid4().hex[:8]
    st, corpo = post_stt(cookie, wav, client_turn_id=turn4,
                          session_id=cur["session_id"])
    prova4 = json.loads(corpo)
    # o texto enviado e' o TRANSCRITO (intacto) -> a prova e' valida
    r = submit(cookie, cur, prova4.get("transcript", ""), "transcricao",
               proof_id=prova4.get("stt_proof_id"), submission_id=turn4)
    d = attempts(uid)
    ult = d[-1] if d else {}
    det = json.loads(ult.get("details_json") or "{}")
    ok = (r.status == 200 and ult.get("evidence_state") == "verificada"
          and det.get("origin") == "fala")
    ev("(e-g) (contraste) prova VALIDA num item FECHADO continua 'verificada' "
       "(a prova nao impoe 'praticada' — regra 16 P3)",
       "PASS" if ok else "FAIL",
       f"item fechado '{ult.get('step_id')}' com prova valida e texto intacto -> "
       f"HTTP {r.status}; evidence_state='{ult.get('evidence_state')}' "
       f"kind='{ult.get('kind')}' origin='{det.get('origin')}' "
       f"acertos={ult.get('acertos')} total={ult.get('total')}")

    with open("/tmp/opencode/f3qa/evid_voz.json", "w") as fh:
        json.dump(EVID, fh, ensure_ascii=False, indent=1)
    log("OK (voz/regra 16)")


if __name__ == "__main__":
    main()
