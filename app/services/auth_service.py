import os
import re

from app.models import Users, Entity, Clients, Permission
from typing import Annotated
from app.db.database import get_db
from sqlalchemy.orm import Session
from fastapi import Depends, HTTPException, Request, Response
from datetime import timedelta, datetime, timezone
from starlette import status
from jose import jwt, JWTError
from passlib.context import CryptContext
from fastapi.security import OAuth2PasswordBearer
ALGORITHM = 'HS256'
ACCESS_TOKEN_TTL = timedelta(hours=8)
MIN_SECRET_KEY_LENGTH = 32
DEFAULT_AUTH_COOKIE_NAME = 'vertex_access_token'
ALLOWED_SAMESITE_VALUES = {'strict', 'lax', 'none'}

bcrypt_context = CryptContext(schemes=['bcrypt'], deprecated='auto')
db_dependency = Annotated[Session, Depends(get_db)]
# auto_error=False: the token may come from the httpOnly cookie instead of the header.
oauth2_bearer = OAuth2PasswordBearer(tokenUrl='auth/token', auto_error=False)


def get_secret_key() -> str:
  """Return the JWT signing key. It is read only from JWT_SECRET_KEY; there is no fallback."""
  secret_key = os.getenv('JWT_SECRET_KEY')
  if not secret_key:
    raise RuntimeError('JWT_SECRET_KEY is required')
  environment = os.getenv('ENVIRONMENT', 'dev')
  if environment != 'dev' and len(secret_key) < MIN_SECRET_KEY_LENGTH:
    raise RuntimeError(
      f'JWT_SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters outside dev'
    )
  return secret_key


def _env_flag(name: str, default: bool) -> bool:
  value = os.getenv(name)
  if value is None or value.strip() == '':
    return default
  return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def get_auth_cookie_name() -> str:
  return os.getenv('AUTH_COOKIE_NAME') or DEFAULT_AUTH_COOKIE_NAME


def get_auth_cookie_settings() -> dict:
  samesite = (os.getenv('AUTH_COOKIE_SAMESITE') or 'strict').strip().lower()
  if samesite not in ALLOWED_SAMESITE_VALUES:
    raise RuntimeError('AUTH_COOKIE_SAMESITE must be strict, lax or none')
  secure = _env_flag('AUTH_COOKIE_SECURE', True)
  if samesite == 'none' and not secure:
    raise RuntimeError('AUTH_COOKIE_SAMESITE=none requires AUTH_COOKIE_SECURE=true')
  return {
    'httponly': True,
    'secure': secure,
    'samesite': samesite,
    'domain': os.getenv('AUTH_COOKIE_DOMAIN') or None,
    'path': '/',
  }


def set_auth_cookie(response: Response, token: str, max_age: int) -> None:
  response.set_cookie(
    key=get_auth_cookie_name(),
    value=token,
    max_age=max_age,
    **get_auth_cookie_settings(),
  )


def clear_auth_cookie(response: Response) -> None:
  settings = get_auth_cookie_settings()
  response.delete_cookie(
    key=get_auth_cookie_name(),
    path=settings['path'],
    domain=settings['domain'],
    secure=settings['secure'],
    httponly=True,
    samesite=settings['samesite'],
  )


def extract_request_token(request: Request) -> str | None:
  """Read the JWT from the Authorization header or, failing that, the auth cookie."""
  auth_header = request.headers.get('Authorization')
  if auth_header and auth_header.startswith('Bearer '):
    token = auth_header.removeprefix('Bearer ').strip()
    if token:
      return token
  token = request.cookies.get(get_auth_cookie_name())
  if token and token.strip():
    return token.strip()
  return None


async def get_request_token(
  request: Request,
  bearer_token: Annotated[str | None, Depends(oauth2_bearer)],
) -> str:
  token = bearer_token or extract_request_token(request)
  if not token:
    raise HTTPException(
      status_code=status.HTTP_401_UNAUTHORIZED,
      detail='Not authenticated',
      headers={'WWW-Authenticate': 'Bearer'},
    )
  return token


def decode_access_token(token: str) -> dict:
  try:
    return jwt.decode(token, get_secret_key(), algorithms=[ALGORITHM])
  except (JWTError, RuntimeError) as exc:
    raise HTTPException(
      status_code=status.HTTP_401_UNAUTHORIZED,
      detail='Invalid Credentials',
    ) from exc

def authenticate_user(identifier: str, password: str, db):
  normalized_identifier = identifier.strip().lower()
  normalized_cuit = re.sub(r"\D", "", normalized_identifier)
  user = None
  if len(normalized_cuit) == 11:
    user = db.query(Clients).filter(
      Clients.cuit == normalized_cuit,
      Clients.enabled == True
    ).first()
  if not user:
    user = db.query(Users).filter(
      Users.email == normalized_identifier,
      Users.enabled == True
    ).first()
  if not user:
    return False
  if not bcrypt_context.verify(password, user.hashed_password):
    return False
  return user


def create_token(email: str, user_id: int, permission_level: str, perm_id: int, hierarchy: int, entity_id: int, account_type: str, expires_delta: timedelta, db: db_dependency):
  entity = db.query(Entity).filter(Entity.id == entity_id).first()
  if entity is None or entity.status != 'enabled':
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Entity not enabled")
  
  encode = {
      'sub': email,
      'id': user_id,
      'perm': permission_level,
      'perm_id': perm_id,
      'hierarchy': hierarchy,
      'entity_id': entity_id,
      'account_type': account_type
  }
  expires = datetime.now(timezone.utc) + expires_delta
  encode.update({'exp': expires})
  return jwt.encode(encode, get_secret_key(), algorithm=ALGORITHM)


async def get_current_user(
  token: Annotated[str, Depends(get_request_token)],
  db: db_dependency,
):
  payload = decode_access_token(token)
  subject = payload.get('sub')
  user_id = payload.get('id')
  entity_id = payload.get('entity_id')
  account_type = payload.get('account_type')

  if not subject or not isinstance(user_id, int) or account_type not in {'user', 'client'}:
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Invalid Credentials')

  model = Clients if account_type == 'client' else Users
  actor = db.query(model).filter(
    model.id == user_id,
    model.enabled == True,
  ).first()
  if actor is None or actor.entity_id != entity_id:
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Invalid Credentials')

  entity = db.query(Entity).filter(
    Entity.id == actor.entity_id,
    Entity.status == 'enabled',
  ).first()
  permission = db.query(Permission).filter(Permission.id == actor.perm_id).first()
  expected_subject = actor.cuit if account_type == 'client' else actor.email

  if (
    entity is None
    or permission is None
    or expected_subject != subject
    or payload.get('perm_id') != permission.id
    or payload.get('perm') != permission.level
    or payload.get('hierarchy') != permission.hierarchy
  ):
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='Invalid Credentials')

  return {
    'email': subject,
    'id': actor.id,
    'user_perm': permission.level,
    'hierarchy': permission.hierarchy,
    'entity_id': actor.entity_id,
    'user_perm_id': permission.id,
    'account_type': account_type,
  }


async def require_internal_user(
  user: Annotated[dict, Depends(get_current_user)],
) -> dict:
  if user.get('account_type') != 'user':
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Internal user required')
  return user


async def require_client(
  user: Annotated[dict, Depends(get_current_user)],
) -> dict:
  if user.get('account_type') != 'client':
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Client account required')
  return user


async def require_admin_user(
  user: Annotated[dict, Depends(require_internal_user)],
) -> dict:
  if user.get('user_perm') not in {'admin', 'super'}:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Administrator required')
  return user


async def require_super_user(
  user: Annotated[dict, Depends(require_internal_user)],
) -> dict:
  if user.get('user_perm') != 'super':
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Super user required')
  return user
