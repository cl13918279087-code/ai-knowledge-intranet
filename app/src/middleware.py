#!/usr/bin/env python3
"""
AI知识库 - 限流中间件 v0.4.0
基于内存的滑动窗口限流实现
匿名用户：/api/search 10次/分钟，/api/qa 3次/分钟
认证用户：60次/分钟，20次/分钟
"""
import time
import asyncio
import hashlib
from typing import Dict, Callable, Tuple
from collections import defaultdict
from dataclasses import dataclass, field
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from errors import ErrorCode, ErrorResponse


# ============ 限流配置 ============
@dataclass
class RateLimitConfig:
    """限流配置"""
    anonymous_limit: int      # 匿名用户限制
    authenticated_limit: int  # 认证用户限制
    window_seconds: int       # 时间窗口（秒）
    key_prefix: str          # Redis/内存 key 前缀


# 端点限流配置
RATE_LIMITS: Dict[str, RateLimitConfig] = {
    "/api/search": RateLimitConfig(
        anonymous_limit=10,
        authenticated_limit=60,
        window_seconds=60,
        key_prefix="rl_search"
    ),
    "/api/qa": RateLimitConfig(
        anonymous_limit=3,
        authenticated_limit=20,
        window_seconds=60,
        key_prefix="rl_qa"
    ),
    "/api/summarize": RateLimitConfig(
        anonymous_limit=1,
        authenticated_limit=10,
        window_seconds=60,
        key_prefix="rl_summarize"
    ),
    "/api/synthesize": RateLimitConfig(
        anonymous_limit=3,
        authenticated_limit=10,
        window_seconds=60,
        key_prefix="rl_synthesize"
    ),
    "/api/chat": RateLimitConfig(
        anonymous_limit=5,
        authenticated_limit=30,
        window_seconds=60,
        key_prefix="rl_chat"
    ),
}


# ============ 滑动窗口计数器 ============
@dataclass
class RateLimitEntry:
    """限流条目"""
    timestamps: list = field(default_factory=list)  # 请求时间戳列表
    
    def add_request(self, current_time: float) -> None:
        """添加一次请求"""
        self.timestamps.append(current_time)
    
    def get_count(self, window_start: float) -> int:
        """获取时间窗口内的请求数"""
        self.timestamps = [ts for ts in self.timestamps if ts >= window_start]
        return len(self.timestamps)
    
    def is_allowed(self, limit: int, window_start: float) -> Tuple[bool, int]:
        """
        检查是否允许请求
        Returns: (is_allowed, remaining_requests)

        remaining 是**本次请求之后**还剩多少额度：放行时要减去这一次，
        否则响应头里的 X-RateLimit-Remaining 会一直多算 1，
        客户端按它退避会提前整整一轮再撞上 429。
        """
        current_count = self.get_count(window_start)
        if current_count < limit:
            return True, max(0, limit - current_count - 1)
        return False, 0


class InMemoryRateLimiter:
    """
    基于内存的滑动窗口限流器
    适用于单进程部署
    """
    
    def __init__(self, cleanup_interval: int = 300):
        """
        初始化限流器
        
        Args:
            cleanup_interval: 清理过期key的间隔（秒）
        """
        self._store: Dict[str, RateLimitEntry] = defaultdict(RateLimitEntry)
        self._last_cleanup = time.time()
        self._cleanup_interval = cleanup_interval
        self._lock = asyncio.Lock()
    
    def _make_key(self, identifier: str, endpoint: str) -> str:
        """生成限流key"""
        # 使用SHA256哈希保护隐私
        hashed_id = hashlib.sha256(identifier.encode()).hexdigest()[:16]
        return f"{endpoint}:{hashed_id}"
    
    def _cleanup_expired(self) -> None:
        """清理过期条目"""
        current_time = time.time()
        # 清理1小时前的所有key
        cutoff = current_time - 3600
        
        expired_keys = [
            key for key, entry in self._store.items()
            if entry.timestamps and min(entry.timestamps) < cutoff
        ]
        for key in expired_keys:
            del self._store[key]
    
    @staticmethod
    def _reset_time(entry, current_time: float, window_seconds: int) -> int:
        """额度真正恢复的时刻：窗口里最早那次请求滑出窗口的时间。

        旧实现返回 window_start + window_seconds，而 window_start = now - window，
        算出来就是"此刻"——等于告诉客户端马上重试，重试必然再吃一个 429。
        """
        if entry.timestamps:
            return int(min(entry.timestamps) + window_seconds)
        return int(current_time + window_seconds)

    async def check_rate_limit(
        self,
        identifier: str,
        endpoint: str,
        config: RateLimitConfig
    ) -> Tuple[bool, int, int]:
        """
        检查限流
        Returns: (is_allowed, remaining, reset_time)
        """
        # 定期清理
        current_time = time.time()
        if current_time - self._last_cleanup > self._cleanup_interval:
            self._cleanup_expired()
            self._last_cleanup = current_time
        
        key = self._make_key(identifier, config.key_prefix)
        window_start = current_time - config.window_seconds
        
        entry = self._store[key]
        is_allowed, remaining = entry.is_allowed(
            config.anonymous_limit,  # 默认匿名限制
            window_start
        )
        
        if is_allowed:
            entry.add_request(current_time)
        
        reset_time = self._reset_time(entry, current_time, config.window_seconds)
        
        return is_allowed, remaining, reset_time
    
    async def check_rate_limit_authenticated(
        self,
        identifier: str,
        endpoint: str,
        config: RateLimitConfig,
        is_authenticated: bool = False
    ) -> Tuple[bool, int, int]:
        """
        检查限流（区分认证/匿名用户）
        Returns: (is_allowed, remaining, reset_time)
        """
        current_time = time.time()
        
        # 定期清理
        if current_time - self._last_cleanup > self._cleanup_interval:
            self._cleanup_expired()
            self._last_cleanup = current_time
        
        key = self._make_key(identifier, config.key_prefix)
        window_start = current_time - config.window_seconds
        
        entry = self._store[key]
        
        # 根据是否认证选择不同限制
        limit = config.authenticated_limit if is_authenticated else config.anonymous_limit
        is_allowed, remaining = entry.is_allowed(limit, window_start)
        
        if is_allowed:
            entry.add_request(current_time)
        
        reset_time = self._reset_time(entry, current_time, config.window_seconds)
        
        return is_allowed, remaining, reset_time


# ============ 全局限流器实例 ============
rate_limiter = InMemoryRateLimiter()


# ============ IP/标识符提取工具 ============
def get_client_identifier(request: Request) -> str:
    """
    获取客户端标识符（用于限流key）
    优先级：X-Forwarded-For > X-Real-IP > client.host
    """
    # 优先从代理头获取真实IP
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        # 取第一个IP（最原始的客户端IP）
        return forwarded.split(",")[0].strip()
    
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()
    
    # 回退到连接IP
    if request.client:
        return request.client.host
    
    return "unknown"


# ============ 限流中间件 ============
class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    限流中间件
    支持端点级别限流 + 认证状态区分
    """
    
    def __init__(self, app, enabled: bool = True):
        super().__init__(app)
        self.enabled = enabled
        self._limiter = rate_limiter
    
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        """中间件分发"""
        if not self.enabled:
            return await call_next(request)
        
        # 只对指定端点限流
        path = request.url.path
        matched_config = None
        
        for endpoint, config in RATE_LIMITS.items():
            if path.startswith(endpoint):
                matched_config = config
                break
        
        if matched_config is None:
            return await call_next(request)
        
        # 获取客户端标识符
        identifier = get_client_identifier(request)
        
        # 检查是否认证（通过header或cookie）
        is_authenticated = self._check_authenticated(request)
        
        # 执行限流检查
        is_allowed, remaining, reset_time = await self._limiter.check_rate_limit_authenticated(
            identifier=identifier,
            endpoint=path,
            config=matched_config,
            is_authenticated=is_authenticated
        )
        
        if not is_allowed:
            # 返回限流响应
            # 重试提示用真实的等待秒数：remaining 在被限流时恒为 0，
            # 写成"请0秒后重试"等于告诉用户"立刻再来一次"。
            retry_after = max(1, reset_time - int(time.time()))
            response = ErrorResponse.http_response(
                code=ErrorCode.RATE_LIMITED,
                message=f"操作太频繁，请{retry_after}秒后重试",
                details={
                    "endpoint": path,
                    "limit": matched_config.authenticated_limit if is_authenticated 
                             else matched_config.anonymous_limit,
                    "window_seconds": matched_config.window_seconds,
                    "retry_after": retry_after
                }
            )
            response.headers["X-RateLimit-Limit"] = str(
                matched_config.authenticated_limit if is_authenticated 
                else matched_config.anonymous_limit
            )
            response.headers["X-RateLimit-Remaining"] = "0"
            response.headers["X-RateLimit-Reset"] = str(reset_time)
            response.headers["Retry-After"] = str(retry_after)
            return response
        
        # 执行请求
        response = await call_next(request)
        
        # 添加限流响应头
        limit = (matched_config.authenticated_limit if is_authenticated 
                 else matched_config.anonymous_limit)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_time)
        
        return response
    
    def _check_authenticated(self, request: Request) -> bool:
        """检查请求是否已认证"""
        # 检查 Authorization header
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            return True
        
        # 检查其他认证相关header
        if request.headers.get("X-User-Id") or request.headers.get("X-User-Role"):
            return True
        
        return False


# ============ 依赖注入形式的限流检查 ============
class RateLimitChecker:
    """
    限流检查器（用于FastAPI依赖注入）
    提供端点级别的细粒度限流控制
    """
    
    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        self.config = RATE_LIMITS.get(endpoint)
    
    async def __call__(
        self,
        request: Request,
        is_authenticated: bool = False
    ) -> Tuple[bool, int, int]:
        """
        执行限流检查
        Returns: (is_allowed, remaining, reset_time)
        """
        if self.config is None:
            return True, -1, 0
        
        identifier = get_client_identifier(request)
        
        return await rate_limiter.check_rate_limit_authenticated(
            identifier=identifier,
            endpoint=self.endpoint,
            config=self.config,
            is_authenticated=is_authenticated
        )


# ============ 便捷函数 ============
def get_rate_limit_headers(
    endpoint: str,
    remaining: int,
    reset_time: int,
    is_authenticated: bool = False
) -> Dict[str, str]:
    """生成限流响应头"""
    config = RATE_LIMITS.get(endpoint)
    if not config:
        return {}
    
    limit = config.authenticated_limit if is_authenticated else config.anonymous_limit
    
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(reset_time)
    }


def check_rate_limit_sync(
    identifier: str,
    endpoint: str,
    is_authenticated: bool = False
) -> Tuple[bool, int, int]:
    """
    同步版限流检查（用于非异步场景）
    """
    config = RATE_LIMITS.get(endpoint)
    if config is None:
        return True, -1, 0
    
    current_time = time.time()
    window_start = current_time - config.window_seconds
    key = f"{config.key_prefix}:{hashlib.sha256(identifier.encode()).hexdigest()[:16]}"
    
    entry = rate_limiter._store[key]
    limit = config.authenticated_limit if is_authenticated else config.anonymous_limit
    is_allowed, remaining = entry.is_allowed(limit, window_start)
    
    if is_allowed:
        entry.add_request(current_time)
    
    return is_allowed, remaining, InMemoryRateLimiter._reset_time(
        entry, current_time, config.window_seconds
    )
