"""Proxy local que emula o "DevTools -> Offline" do navegador.

O modo offline do DevTools derruba a pilha de rede do navegador INTEIRO
(inclusive as requisicoes feitas pelo SERVICE WORKER). O
`Network.emulateNetworkConditions` do CDP so afeta o alvo da pagina, por
isso o QA usa este proxy: ele encaminha tudo para a app local (o servidor
continua DE PE) e, no modo offline, FECHA a conexao sem responder — o que
faz o `fetch()` do service worker falhar como no DevTools offline real.

    python3 qa_proxy.py <porta> <upstream_host> <upstream_porta> <flag_offline>
"""
import socket
import sys
import threading
import http.server
import socketserver
import urllib.request

PORT = int(sys.argv[1])
UP_HOST = sys.argv[2]
UP_PORT = int(sys.argv[3])
FLAG = sys.argv[4]

HOP = {"host": UP_HOST, "port": UP_PORT}


def offline():
    try:
        with open(FLAG) as fh:
            return fh.read().strip() == "1"
    except OSError:
        return False


class Proxy(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _proxy(self):
        if offline():
            # Simula a rede caída: fecha a conexão sem responder.
            try:
                self.connection.close()
            except OSError:
                pass
            self.close_connection = True
            return
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else None
        url = f"http://{UP_HOST}:{UP_PORT}{self.path}"
        req = urllib.request.Request(url, data=body, method=self.command)
        for k, v in self.headers.items():
            if k.lower() in ("host", "connection", "content-length"):
                continue
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                self.send_response(resp.status)
                for k, v in resp.headers.items():
                    if k.lower() in ("transfer-encoding", "connection",
                                     "content-length"):
                        continue
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        except Exception as exc:  # noqa: BLE001
            try:
                self.send_response(502)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except OSError:
                pass

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = do_PATCH = _proxy


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    with Server(("127.0.0.1", PORT), Proxy) as srv:
        print(f"proxy em 127.0.0.1:{PORT} -> {UP_HOST}:{UP_PORT} "
              f"(flag offline: {FLAG})", flush=True)
        srv.serve_forever()
