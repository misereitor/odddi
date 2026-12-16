"""Auth local: usuarios + sessoes opacas isoladas por conta (Todo 3).

Decisoes (plano D4):
- Senha: hashlib.pbkdf2_hmac('sha256', salt 16B aleatorio, 600_000
  iteracoes) da stdlib — sem dependencia nativa (bcrypt) na imagem.
  Formato gravado: pbkdf2_sha256$<iter>$<salt_hex>$<hash_hex>.
  Verificacao com hmac.compare_digest. Senha em claro nunca e
  logada nem gravada.
- Sessao opaca (sem JWT): token = secrets.token_urlsafe(32); o banco
  guarda SO sha256(token). Expiracao 30 dias checada a cada auth
  (expirada e apagada). Cookie HttpOnly, SameSite=Lax, Path=/, SEM
  Secure: escopo declarado e LAN confiavel sobre HTTP; fora da LAN
  exige HTTPS futuro (fora de escopo).

get_current_user e a dependencia padrao dos endpoints protegidos:
le o cookie -> busca token_hash -> usuario ou 401. Toda query de
tabela com dono (Todos 4/5) deve filtrar user_id a partir deste
usuario da sessao, nunca de payload do cliente.
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from app import db

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "session"
SESSION_DAYS = 30
PBKDF2_ITERATIONS = 600_000

# Hash dummy bem-formado (mesmo algoritmo/iteracoes) p/ o caminho de
# email inexistente rodar o mesmo pbkdf2 do caminho de senha errada:
# trabalho constante, sem vazar por timing qual dos dois falhou.
_DUMMY_PASSWORD_HASH = (
    f"pbkdf2_sha256${PBKDF2_ITERATIONS}${'00' * 16}${'0' * 64}"
)

# Rate-limit de login em memoria: 10 falhas/15min/IP -> 429.
RATE_LIMIT_MAX_FAILURES = 10
RATE_LIMIT_WINDOW_SECONDS = 15 * 60
_failed_logins: dict[str, list[float]] = {}


def reset_rate_limits() -> None:
    """Limpa o estado do rate-limit (uso em testes p/ isolamento)."""
    _failed_logins.clear()


def _prune_failures(ip: str, now: float) -> list[float]:
    kept = [t for t in _failed_logins.get(ip, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
    if kept:
        _failed_logins[ip] = kept
    else:
        _failed_logins.pop(ip, None)
    return kept


def _is_rate_limited(ip: str) -> bool:
    return len(_prune_failures(ip, monotonic())) >= RATE_LIMIT_MAX_FAILURES


def _record_failure(ip: str) -> None:
    now = monotonic()
    kept = _prune_failures(ip, now)
    kept.append(now)
    _failed_logins[ip] = kept


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def hash_password(senha: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", senha.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(senha: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, hash_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            senha.encode("utf-8"),
            bytes.fromhex(salt_hex),
            int(iterations),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), hash_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _valid_email(value: str) -> str:
    value = value.strip()
    local, sep, domain = value.partition("@")
    if not sep or not local or not domain:
        raise ValueError("email inválido")
    return value


class RegisterRequest(BaseModel):
    nome: str = Field(min_length=1)
    email: str
    senha: str = Field(min_length=8)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return _valid_email(v)

    @field_validator("nome")
    @classmethod
    def check_nome(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("nome está vazio")
        return v


class LoginRequest(BaseModel):
    email: str
    senha: str = Field(min_length=1)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return _valid_email(v)


def _public_user(user) -> dict:
    return {"id": user["id"], "nome": user["nome"], "email": user["email"]}


def _registration_open() -> bool:
    # ALLOW_REGISTRATION=0 fecha registros novos, EXCETO bootstrap
    # quando users=0 (primeiro usuario sempre pode ser criado).
    if os.environ.get("ALLOW_REGISTRATION", "1") == "0":
        return db.count_users() == 0
    return True


def _start_session(response: Response, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    db.create_session(_token_hash(token), user_id, expires.isoformat())
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_DAYS * 24 * 60 * 60,
        path="/",
        httponly=True,
        samesite="lax",
        secure=False,  # escopo LAN confiavel sobre HTTP (ver docstring)
    )


def get_current_user(request: Request) -> dict:
    """Usuario da sessao ou 401. Filtrar user_id das queries a partir daqui."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Não autenticado")
    token_hash = _token_hash(token)
    session = db.get_session(token_hash)
    if session is None:
        raise HTTPException(status_code=401, detail="Não autenticado")
    if db.is_expired(session["expira_em"]):
        db.delete_session(token_hash)
        raise HTTPException(status_code=401, detail="Sessão expirada")
    user = db.get_user_by_id(session["user_id"])
    if user is None:
        raise HTTPException(status_code=401, detail="Não autenticado")
    return _public_user(user)


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, response: Response):
    if not _registration_open():
        raise HTTPException(status_code=403, detail="O registro está desabilitado.")
    try:
        user_id = db.create_user(
            payload.nome, payload.email, hash_password(payload.senha)
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="E-mail já cadastrado")
    _start_session(response, user_id)
    return {"id": user_id, "nome": payload.nome, "email": payload.email}


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    ip = _client_ip(request)
    if _is_rate_limited(ip):
        raise HTTPException(status_code=429, detail="Muitas tentativas. Tente de novo após um instante.")
    user = db.get_user_by_email(payload.email)
    # 401 generico: nunca revelar se falhou o email ou a senha.
    # Trabalho constante: verify roda sempre (dummy se email nao existe).
    password_ok = verify_password(
        payload.senha,
        user["senha_hash"] if user is not None else _DUMMY_PASSWORD_HASH,
    )
    if user is None or not password_ok:
        _record_failure(ip)
        raise HTTPException(status_code=401, detail="Credenciais inválidas")
    _start_session(response, user["id"])
    return _public_user(user)


@router.post("/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        db.delete_session(_token_hash(token))
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax")
    return {"status": "ok"}


@router.get("/me")
def me(current_user: dict = Depends(get_current_user)):
    return current_user
