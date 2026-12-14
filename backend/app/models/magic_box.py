"""PostgreSQL-only dispatch settings and the administrator's redacted view."""
from ipaddress import IPv4Address
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictStr, field_validator


class MagicBoxAddress(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, hide_input_in_errors=True)
    gateway: StrictStr
    machine_ips: tuple[StrictStr, ...]

    @field_validator('gateway')
    @classmethod
    def validate_gateway(cls, value: str) -> str:
        value = value.strip()
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
                or parsed.path not in ('', '/') or parsed.port == 0 or any(c in value for c in '?#\\')
                or any(c.isspace() or not c.isprintable() for c in value)):
            raise ValueError('请填写不带路径和账号的 HTTP 或 HTTPS 地址')
        return value.rstrip('/')

    @field_validator('machine_ips')
    @classmethod
    def validate_ips(cls, ips: tuple[str, ...]) -> tuple[str, ...]:
        addresses = tuple(str(IPv4Address(ip.strip())) for ip in ips)
        if len(set(addresses)) != len(addresses):
            raise ValueError('机床地址不能重复')
        return addresses


class MagicBoxSettings(MagicBoxAddress):
    token: SecretStr
    secret: SecretStr

    @field_validator('token', 'secret')
    @classmethod
    def validate_credentials(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if not raw or raw.strip() != raw or not raw.isascii() or not raw.isprintable():
            raise ValueError('魔盒凭据格式无效')
        return value

    def to_storage(self) -> dict[str, object]:
        return {**self.model_dump(mode='json', exclude={'token', 'secret'}),
                'token': self.token.get_secret_value(), 'secret': self.secret.get_secret_value()}


class MagicBoxUpdate(MagicBoxAddress):
    revision: int = Field(ge=1)
    token: SecretStr | None = None
    secret: SecretStr | None = None


class MagicBoxView(BaseModel):
    revision: int
    gateway: str
    machine_ips: list[str]
    configured: bool
    can_import: bool
