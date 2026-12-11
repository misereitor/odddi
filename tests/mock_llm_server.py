"""Mock LLM HTTP server (stdlib apenas) p/ testes do Todo 4 e QA live.

Sobe um `http.server` local (porta efemera em teste, porta fixa via CLI
no QA live) que imita o shape Ollama POST /api/chat:

    req:  {"model": ..., "messages": [{"role","content"}...], "stream": false}
    resp: {"model": ..., "message": {"role": "assistant",
           "content": "<JSON do tutor como string>"}, "done": true}

Modos (var `mode` do server / env MOCK_LLM_MODE / --mode):
- "valid": sempre JSON valido. Se a ultima mensagem do usuario contem
  "I go yesterday" (case-insensitive), correction.corrected contem
  "went" e explanation_pt menciona o passado; senao generico
  (correction null, reply EN simples). new_vocab sempre com 1 item
  (went/foi) p/ o teste de vocab automatico.
- "invalid_once": 1a resposta e lixo nao-JSON; a partir da 2a, valida.
- "invalid_always": sempre lixo nao-JSON ("THIS IS NOT JSON AT ALL {{{").

Log do ultimo prompt: cada request e gravada em `last_request` (dict) e,
se MOCK_LLM_LOG (env) ou `log_path` apontam p/ um arquivo, o corpo cru
da ultima request e escrito nesse arquivo (sobreescreve) — os testes
leem p/ assertar que o prompt enviado contem palavra SRS vencida.

Uso como script (QA live, sidecar na network do compose):
    python tests/mock_llm_server.py --port 11434 --mode valid \
        --log /tmp/mock_llm_last.json
"""

import argparse
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GARBAGE = "THIS IS NOT JSON AT ALL {{{"
VALID_MODES = ("valid", "invalid_once", "invalid_always")


def _last_user_text(messages):
    for msg in reversed(messages or []):
        if msg.get("role") == "user":
            return str(msg.get("content", ""))
    return ""


def valid_payload(messages):
    """Payload JSON do tutor (string nao; dict) p/ o modo valid."""
    user_text = _last_user_text(messages)
    new_vocab = [
        {"en": "went", "pt": "foi", "example_en": "I went to school yesterday."}
    ]
    if "i go yesterday" in user_text.lower():
        return {
            "reply_en": "Oh, you went to school yesterday! What did you study?",
            "correction": {
                "original": user_text.strip(),
                "corrected": "I went yesterday to school.",
                "explanation_pt": (
                    "Em português: quando falamos de ontem, o verbo go "
                    "está no passado e vira went; no passado, nada de "
                    "'go' no presente."
                ),
            },
            "repeat_en": "I went yesterday to school.",
            "new_vocab": new_vocab,
            "level_suggestion": "A1",
        }
    return {
        "reply_en": "Great! Tell me more about your day.",
        "correction": None,
        "repeat_en": None,
        "new_vocab": new_vocab,
        "level_suggestion": "A1",
    }


class _Handler(BaseHTTPRequestHandler):
    # silencia o log padrao do http.server (ruido nos testes)
    def log_message(self, *args):  # noqa: D102
        pass

    def do_POST(self):  # noqa: N802 (nome exigido pelo http.server)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        server = self.server  # MockLLMHTTPServer
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            body = {}
        server.record(body, raw)
        content = server.respond(body)
        payload = {
            "model": body.get("model", "mock"),
            "message": {"role": "assistant", "content": content},
            "done": True,
        }
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class MockLLMHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, mode="valid", log_path=None):
        super().__init__(address, _Handler)
        self.mode = mode
        self.log_path = log_path or os.environ.get("MOCK_LLM_LOG")
        self.last_request = None
        self.request_count = 0
        self._lock = threading.Lock()

    def set_mode(self, mode):
        if mode not in VALID_MODES:
            raise ValueError(f"modo invalido: {mode!r} (use {VALID_MODES})")
        with self._lock:
            self.mode = mode
            self.request_count = 0

    def record(self, body, raw):
        with self._lock:
            self.last_request = body
            self.request_count += 1
            count = self.request_count
        if self.log_path:
            try:
                with open(self.log_path, "wb") as fh:
                    fh.write(raw)
            except OSError:
                pass
        return count

    def respond(self, body):
        messages = body.get("messages") or []
        with self._lock:
            mode = self.mode
            count = self.request_count
        if mode == "invalid_always":
            return GARBAGE
        if mode == "invalid_once" and count <= 1:
            return GARBAGE
        return json.dumps(valid_payload(messages), ensure_ascii=False)


def start_mock_llm(mode="valid", log_path=None, host="127.0.0.1", port=0):
    """Sobe o mock em thread daemon; devolve (server, base_url)."""
    server = MockLLMHTTPServer((host, port), mode=mode, log_path=log_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    bound_host, bound_port = server.server_address[:2]
    url_host = "127.0.0.1" if bound_host in ("0.0.0.0", "") else bound_host
    return server, f"http://{url_host}:{bound_port}"


def main():
    parser = argparse.ArgumentParser(description="Mock LLM (Ollama shape) p/ tutor")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--mode", default=os.environ.get("MOCK_LLM_MODE", "valid"))
    parser.add_argument("--log", default=os.environ.get("MOCK_LLM_LOG"))
    args = parser.parse_args()
    server, _url = start_mock_llm(
        mode=args.mode, log_path=args.log, host=args.host, port=args.port
    )
    print(f"mock-llm ouvindo em {args.host}:{args.port} mode={args.mode}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
