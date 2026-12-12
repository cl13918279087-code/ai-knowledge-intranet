#!/usr/bin/env python3
"""
AI知识库 - 错误处理模块 v0.4.0
统一错误码定义、异常类和响应格式
"""
from enum import Enum
from typing import Optional, Dict, Any
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


# ============ 错误码枚举 ============
class ErrorCode(str, Enum):
    """统一错误码定义"""
    # 服务级错误 (5xx)
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"  # 503 - 服务不可用
    MODEL_LOADING = "MODEL_LOADING"              # 503 - 模型加载中
    QDRANT_UNAVAILABLE = "QDRANT_UNAVAILABLE"   # 503 - 向量服务不可用
    OLLAMA_UNAVAILABLE = "OLLAMA_UNAVAILABLE"    # 503 - LLM服务不可用
    EMBEDDING_UNAVAILABLE = "EMBEDDING_UNAVAILABLE"  # 503 - 向量化服务不可用

    # 认证授权错误 (4xx)
    UNAUTHORIZED = "UNAUTHORIZED"                # 401 - 未认证
    TOKEN_EXPIRED = "TOKEN_EXPIRED"              # 401 - Token过期  # noqa: S105
    INVALID_TOKEN = "INVALID_TOKEN"              # 401 - 无效Token  # noqa: S105
    FORBIDDEN = "FORBIDDEN"                      # 403 - 无权限
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"  # 401 - 认证失败
    ACCOUNT_LOCKED = "ACCOUNT_LOCKED"            # 429 - 连续失败锁定

    # 请求错误 (4xx)
    RATE_LIMITED = "RATE_LIMITED"                # 429 - 请求过于频繁
    QUERY_TOO_SHORT = "QUERY_TOO_SHORT"          # 400 - 查询过短
    INVALID_REQUEST = "INVALID_REQUEST"           # 400 - 请求格式错误
    NOT_FOUND = "NOT_FOUND"                      # 404 - 资源不存在

    # 业务错误 (2xx/4xx)
    NO_RESULTS = "NO_RESULTS"                    # 200 - 检索无结果
    PARTIAL_RESULTS = "PARTIAL_RESULTS"          # 206 - 部分成功

    # 内部错误 (5xx)
    INTERNAL_ERROR = "INTERNAL_ERROR"            # 500 - 内部错误


# ============ 错误消息映射 ============
ERROR_MESSAGES: Dict[ErrorCode, str] = {
    ErrorCode.SERVICE_UNAVAILABLE: "服务维护中，请稍后重试",
    ErrorCode.MODEL_LOADING: "AI模型正在加载中，请稍后重试",
    ErrorCode.QDRANT_UNAVAILABLE: "向量检索服务维护中，请稍后重试",
    ErrorCode.OLLAMA_UNAVAILABLE: "AI生成服务维护中，请稍后重试",
    ErrorCode.EMBEDDING_UNAVAILABLE: "向量化服务维护中，请稍后重试",
    ErrorCode.UNAUTHORIZED: "请先登录后再操作",
    ErrorCode.TOKEN_EXPIRED: "登录已过期，请重新登录",
    ErrorCode.INVALID_TOKEN: "无效的访问凭证，请重新登录",
    ErrorCode.FORBIDDEN: "您没有权限执行此操作",
    ErrorCode.INVALID_CREDENTIALS: "用户名或密码错误",
    ErrorCode.ACCOUNT_LOCKED: "连续登录失败次数过多，账号已临时锁定",
    ErrorCode.RATE_LIMITED: "操作太频繁，请稍后重试",
    ErrorCode.QUERY_TOO_SHORT: "请输入更完整的查询内容",
    ErrorCode.INVALID_REQUEST: "请求参数格式错误",
    ErrorCode.NOT_FOUND: "请求的资源不存在",
    ErrorCode.NO_RESULTS: "未找到相关文档，建议更换关键词",
    ErrorCode.PARTIAL_RESULTS: "部分操作成功，请检查详情",
    ErrorCode.INTERNAL_ERROR: "系统异常，详细信息已记录",
}


# ============ HTTP状态码映射 ============
ERROR_STATUS_CODES: Dict[ErrorCode, int] = {
    ErrorCode.SERVICE_UNAVAILABLE: 503,
    ErrorCode.MODEL_LOADING: 503,
    ErrorCode.QDRANT_UNAVAILABLE: 503,
    ErrorCode.OLLAMA_UNAVAILABLE: 503,
    ErrorCode.EMBEDDING_UNAVAILABLE: 503,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.TOKEN_EXPIRED: 401,
    ErrorCode.INVALID_TOKEN: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.ACCOUNT_LOCKED: 429,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.QUERY_TOO_SHORT: 400,
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.NO_RESULTS: 200,
    ErrorCode.PARTIAL_RESULTS: 206,
    ErrorCode.INTERNAL_ERROR: 500,
}


# ============ 统一错误响应模型 ============
class ErrorResponse:
    """统一错误响应格式"""
    
    @staticmethod
    def build(
        code: ErrorCode,
        message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        status_code: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        构建统一错误响应
        
        Args:
            code: 错误码
            message: 自定义错误消息（可选，默认使用预定义消息）
            details: 附加详细信息（可选）
            status_code: HTTP状态码（可选，默认从ERROR_STATUS_CODES获取）
        
        Returns:
            统一格式的错误响应字典
        """
        return {
            "error": {
                "code": code.value,
                "message": message or ERROR_MESSAGES.get(code, "未知错误"),
                "details": details or {}
            }
        }
    
    @staticmethod
    def http_response(
        code: ErrorCode,
        message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None
    ) -> JSONResponse:
        """创建FastAPI JSONResponse错误响应"""
        status_code = ERROR_STATUS_CODES.get(code, 500)
        return JSONResponse(
            status_code=status_code,
            content=ErrorResponse.build(code, message, details)
        )


# ============ 自定义异常类 ============
class APIError(Exception):
    """基础API异常类"""
    
    def __init__(
        self,
        code: ErrorCode,
        message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None
    ):
        self.code = code
        self.message = message or ERROR_MESSAGES.get(code, "未知错误")
        self.details = details or {}
        self.status_code = ERROR_STATUS_CODES.get(code, 500)
        super().__init__(self.message)
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return ErrorResponse.build(self.code, self.message, self.details)
    
    def to_http_exception(self) -> HTTPException:
        """转换为FastAPI HTTPException"""
        return HTTPException(
            status_code=self.status_code,
            detail=self.to_dict()
        )


class ServiceUnavailableError(APIError):
    """服务不可用异常"""
    def __init__(self, service: str = "服务", message: Optional[str] = None):
        code = ErrorCode.SERVICE_UNAVAILABLE
        details = {"service": service}
        super().__init__(
            code=code,
            message=message or f"{service}维护中，请稍后重试",
            details=details
        )


class QdrantUnavailableError(APIError):
    """Qdrant向量服务不可用"""
    def __init__(self, message: Optional[str] = None):
        super().__init__(
            code=ErrorCode.QDRANT_UNAVAILABLE,
            message=message,
            details={"component": "Qdrant"}
        )


class OllamaUnavailableError(APIError):
    """Ollama LLM服务不可用（降级模式时使用）"""
    def __init__(self, message: Optional[str] = None):
        super().__init__(
            code=ErrorCode.OLLAMA_UNAVAILABLE,
            message=message or "AI生成服务暂时不可用",
            details={"component": "Ollama", "degraded_mode": True}
        )


class RateLimitedError(APIError):
    """请求频率超限异常"""
    def __init__(
        self,
        endpoint: Optional[str] = None,
        limit: Optional[int] = None,
        window: Optional[str] = None
    ):
        details: Dict[str, Any] = {}
        if endpoint:
            details["endpoint"] = endpoint
        if limit:
            details["limit"] = limit
        if window:
            details["window"] = window
        super().__init__(
            code=ErrorCode.RATE_LIMITED,
            message=ERROR_MESSAGES[ErrorCode.RATE_LIMITED],
            details=details
        )


class UnauthorizedError(APIError):
    """未认证异常"""
    def __init__(self, message: Optional[str] = None, reason: Optional[str] = None):
        details = {}
        if reason:
            details["reason"] = reason
        super().__init__(
            code=ErrorCode.UNAUTHORIZED,
            message=message or ERROR_MESSAGES[ErrorCode.UNAUTHORIZED],
            details=details
        )


class ForbiddenError(APIError):
    """无权限异常"""
    def __init__(self, action: Optional[str] = None, resource: Optional[str] = None):
        details = {}
        if action:
            details["action"] = action
        if resource:
            details["resource"] = resource
        super().__init__(
            code=ErrorCode.FORBIDDEN,
            message=ERROR_MESSAGES[ErrorCode.FORBIDDEN],
            details=details
        )


class InvalidCredentialsError(APIError):
    """认证失败异常"""
    def __init__(self):
        super().__init__(
            code=ErrorCode.INVALID_CREDENTIALS,
            message=ERROR_MESSAGES[ErrorCode.INVALID_CREDENTIALS]
        )


class TokenExpiredError(APIError):
    """Token过期异常"""
    def __init__(self):
        super().__init__(
            code=ErrorCode.TOKEN_EXPIRED,
            message=ERROR_MESSAGES[ErrorCode.TOKEN_EXPIRED]
        )


class InvalidTokenError(APIError):
    """无效Token异常"""
    def __init__(self, reason: Optional[str] = None):
        details = {}
        if reason:
            details["reason"] = reason
        super().__init__(
            code=ErrorCode.INVALID_TOKEN,
            message=ERROR_MESSAGES[ErrorCode.INVALID_TOKEN],
            details=details
        )


# ============ 异常转HTTP响应处理器 ============
async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
    """FastAPI异常处理器 - 将APIError转换为JSONResponse"""
    response = ErrorResponse.http_response(
        code=exc.code,
        message=exc.message,
        details=exc.details
    )
    # 锁定类错误带 Retry-After，客户端才能按标准退避而不是盲目重试
    retry_after = getattr(exc, "retry_after", None)
    if retry_after:
        response.headers["Retry-After"] = str(int(retry_after))
    return response


async def generic_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """通用异常处理器 - 捕获未处理异常并返回统一格式"""
    import traceback
    import logging
    
    logger = logging.getLogger(__name__)
    logger.error(f"Unhandled exception: {exc}\n{traceback.format_exc()}")
    
    return ErrorResponse.http_response(
        code=ErrorCode.INTERNAL_ERROR,
        message=ERROR_MESSAGES[ErrorCode.INTERNAL_ERROR],
        details={"path": str(request.url)} if request else {}
    )


# ============ 服务降级辅助函数 ============
class DegradedMode:
    """服务降级状态管理器"""
    
    _ollama_available: bool = True
    _embedding_available: bool = True
    _qdrant_available: bool = True
    
    @classmethod
    def set_ollama_status(cls, available: bool):
        cls._ollama_available = available
    
    @classmethod
    def is_ollama_available(cls) -> bool:
        return cls._ollama_available
    
    @classmethod
    def set_embedding_status(cls, available: bool):
        cls._embedding_available = available
    
    @classmethod
    def is_embedding_available(cls) -> bool:
        return cls._embedding_available
    
    @classmethod
    def set_qdrant_status(cls, available: bool):
        cls._qdrant_available = available
    
    @classmethod
    def is_qdrant_available(cls) -> bool:
        return cls._qdrant_available
    
    @classmethod
    def get_status(cls) -> Dict[str, str]:
        """获取各服务状态"""
        return {
            "ollama": "available" if cls._ollama_available else "degraded",
            "embedding": "available" if cls._embedding_available else "degraded",
            "qdrant": "available" if cls._qdrant_available else "unavailable"
        }
    
    @classmethod
    def is_degraded(cls) -> bool:
        """是否有任何服务处于降级状态"""
        return not (cls._ollama_available and cls._embedding_available and cls._qdrant_available)


class AccountLockedError(APIError):
    """连续登录失败导致的临时锁定。"""

    def __init__(self, retry_after: int):
        retry_after = max(1, int(retry_after))
        super().__init__(
            code=ErrorCode.ACCOUNT_LOCKED,
            details={"retry_after_seconds": retry_after},
        )
        self.retry_after = retry_after
