from fastapi import APIRouter, Depends, HTTPException, Response
from starlette import status
from app.db.database import get_db
from app.models import Clients, Permission
from sqlalchemy.orm import Session
from fastapi.security import OAuth2PasswordRequestForm
from app.schemas.auth import LoginResponse
from app.services.auth_service import (
  ACCESS_TOKEN_TTL,
  authenticate_user,
  clear_auth_cookie,
  create_token,
  set_auth_cookie,
)

router = APIRouter(
  prefix='/auth',
  tags=['Authentication']
)

@router.post("/token", response_model=LoginResponse)
async def get_login_token(
  response: Response,
  form_data: OAuth2PasswordRequestForm = Depends(),
  db: Session = Depends(get_db),
):
  """Authenticate and set the JWT in an httpOnly cookie. The token is not returned in the body."""
  user = authenticate_user(form_data.username, form_data.password, db)
  if not user: 
    raise HTTPException(
      status_code=status.HTTP_401_UNAUTHORIZED,
      detail='CUIT, correo electrónico o contraseña incorrectos.',
      headers={'WWW-Authenticate': 'Bearer'}
    )
  
  user_permission = db.query(Permission).filter(user.perm_id == Permission.id).first()
  if user_permission is None:
    raise HTTPException(
      status_code=status.HTTP_401_UNAUTHORIZED,
      detail='La cuenta no tiene un permiso válido.',
    )
  token = create_token(
      email=user.cuit if isinstance(user, Clients) else user.email,
      user_id=user.id,
      permission_level=user_permission.level,
      perm_id=user_permission.id,
      hierarchy=user_permission.hierarchy,
      entity_id=user.entity_id,
      account_type='client' if isinstance(user, Clients) else 'user',
      expires_delta=ACCESS_TOKEN_TTL,
      db=db
  )
  expires_in = int(ACCESS_TOKEN_TTL.total_seconds())
  set_auth_cookie(response, token, max_age=expires_in)
  return {'user_level': user_permission.level, 'expires_in': expires_in}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout():
  """Clear the auth cookie. Registered as a public route so an expired session can still log out."""
  response = Response(status_code=status.HTTP_204_NO_CONTENT)
  clear_auth_cookie(response)
  return response
