"""Public validation responses never include raw Pydantic input or context."""
from enum import Enum, auto
import logging

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.operations_logging import event


class Validation(Enum):
    SAFE_DETAIL = auto()
    CALLBACK = auto()
    CONFIGURATION = auto()
    LLM = auto()
    DATABASE_MONITOR = auto()
    PARAMETERS = auto()


_MESSAGES = {
    Validation.CONFIGURATION: '配置输入无效，请检查提交字段',
    Validation.LLM: '模型配置无效，请检查接口地址、模型 ID 和密钥',
    Validation.DATABASE_MONITOR: '请填写名称、有效的服务器 IP 地址和 1～65535 的整数端口',
    Validation.PARAMETERS: '请求参数无效，请检查日期、筛选或连接配置',
}


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    mode = getattr(request.state, 'validation', Validation.SAFE_DETAIL)
    if mode is Validation.CALLBACK:
        # Keep the original incident fingerprint.
        event(logging.getLogger('app.main'), logging.WARNING, '魔盒完成通知参数校验失败',
              error_code='CALLBACK_VALIDATION')
    if message := _MESSAGES.get(mode):
        return JSONResponse(status_code=422, content={
            'success': False, 'error': {'code': 'VALIDATION_ERROR', 'message': message},
        })
    errors = []
    for error in exc.errors():
        # Exceptions raised by field validators (e.g. strptime) can quote the input in msg.
        message = '字段值无效' if 'error' in error.get('ctx', {}) else error['msg']
        errors.append({'loc': error['loc'], 'msg': message, 'type': error['type']})
    return JSONResponse(status_code=422, content={'detail': errors})
