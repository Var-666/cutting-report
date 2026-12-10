"""Read model catalogs and publish model selection at operation boundaries."""
from __future__ import annotations

import json
import httpx
from pydantic import SecretStr

from app.config import Settings
from app.models.configuration_contracts import LlmCatalogRequest, LlmConfigurationRequest
from app.services.business_configuration_writer import BusinessConfigurationWriter


class ModelCatalogError(RuntimeError):
    pass


class LlmConfigurationService:
    def __init__(self, settings: Settings, writer: BusinessConfigurationWriter) -> None:
        self.settings = settings
        self.writer = writer

    @staticmethod
    def _projection(saved: Settings) -> LlmConfigurationRequest:
        return LlmConfigurationRequest(enabled=saved.llm_enabled, base_url=saved.llm_base_url,
                                       model=saved.llm_model, api_key=SecretStr(saved.llm_api_key))

    def _saved(self) -> LlmConfigurationRequest:
        return self._projection(self.writer.repository.read_verified_settings()[0])

    def _view(self, saved: LlmConfigurationRequest) -> dict:
        key = saved.api_key.get_secret_value() if saved.api_key is not None else ""
        current = self.settings
        try:
            active_url = LlmCatalogRequest(base_url=current.llm_base_url).base_url
        except ValueError:
            active_url = ''  # Never echo URL credentials/query parameters from an old import.
        return dict(
            enabled=saved.enabled, base_url=saved.base_url, model=saved.model,
            api_key_configured=bool(key), active_enabled=current.llm_enabled,
            active_base_url=active_url, active_model=current.llm_model,
            restart_required=(saved.enabled, saved.base_url, key) != (
                current.llm_enabled, current.llm_base_url.rstrip("/"), current.llm_api_key),
        )

    def configuration(self) -> dict:
        return self._view(self._saved())

    def save(self, payload: LlmConfigurationRequest, *, updated_by: str) -> dict:
        record = self.writer.save_llm(payload, updated_by=updated_by)
        return self._view(self._projection(record.configuration.to_settings(self.writer.repository.deployment)))

    def models(self, payload: LlmCatalogRequest) -> dict:
        if not payload.base_url:
            raise ValueError("请先填写模型接口地址")
        saved = self._saved()
        key = payload.api_key.get_secret_value() if payload.api_key is not None else ""
        if not key:
            if payload.base_url != saved.base_url:
                raise ValueError("读取新接口的模型列表时，请填写对应接口密钥")
            key = saved.api_key.get_secret_value() if saved.api_key is not None else ""
        if not key:
            raise ValueError("请先填写模型接口密钥")
        try:
            with (
                httpx.Client(timeout=15, follow_redirects=False) as client,
                client.stream("GET", payload.base_url + "/models", headers={"Authorization": "Bearer " + key}) as response,
            ):
                response.raise_for_status()
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > 1_048_576:
                        raise ModelCatalogError("模型列表超过容量限制，请手工输入模型 ID")
            body = json.loads(content)
            rows = body.get("data") if isinstance(body, dict) else None
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in rows
            ):
                raise ValueError("invalid catalog")
            models = {
                LlmConfigurationRequest.validate_model(row["id"]) for row in rows
                if row["id"].strip() and len(row["id"]) <= 256
            }
            return {"models": sorted(models)}
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in {401, 403}:
                message = "读取模型列表认证失败，请检查对应接口密钥和权限"
            elif status == 429:
                message = "模型接口限流，请稍后读取模型列表"
            elif status in {404, 405}:
                message = f"接口暂不支持读取模型列表（HTTP {status}），可手工输入模型 ID"
            else:
                message = f"读取模型列表失败（HTTP {status}），请稍后重试"
            raise ModelCatalogError(message) from None
        except httpx.TimeoutException:
            raise ModelCatalogError("读取模型列表超时，请稍后重试") from None
        except httpx.HTTPError:
            raise ModelCatalogError("无法连接模型接口，请检查接口地址和网络") from None
        except ValueError:
            raise ModelCatalogError("模型列表格式无法识别，可手工输入模型 ID") from None
