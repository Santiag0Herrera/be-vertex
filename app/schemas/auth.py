from pydantic import BaseModel

class LoginResponse(BaseModel):
  user_level: str
  expires_in: int

class ReqUser:
  sub: str
  id: int
  perm: str
  perm_id: int
  hierarchy: int
  entity_id: int
  account_type: str
