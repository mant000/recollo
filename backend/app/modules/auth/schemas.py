from datetime import datetime

from pydantic import BaseModel
from pydantic import Field

from app.modules.users.schemas import UserRead


class InitStatusResponse(BaseModel):
    initialized: bool


class InitRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(min_length=1, max_length=100)
    data_dir: str | None = None
    model_configuration: dict | None = Field(default=None, alias="model_config")


class InitResponse(BaseModel):
    user: UserRead
    initialized: bool


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)


class LoginResponse(BaseModel):
    user: UserRead
    expires_at: datetime


class LogoutResponse(BaseModel):
    logged_out: bool


class MeResponse(BaseModel):
    user: UserRead
