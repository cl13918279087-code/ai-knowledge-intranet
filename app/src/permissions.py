#!/usr/bin/env python3
"""
AI知识库 - 权限控制模块 v0.4.0
基于角色的访问控制 (RBAC)
"""
from typing import Optional, Callable, Any
from functools import wraps
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer

from auth import (
    TokenData,
    UserRole,
    ROLE_PERMISSIONS,
    get_current_user,
    require_auth,
    AuthConfig
)
from errors import ErrorCode, ForbiddenError, UnauthorizedError


# ============ 权限检查 ============
def require_permission(permission: str):
    """
    FastAPI 依赖：要求特定权限
    
    用法：
        @app.post("/upload", dependencies=[Depends(require_permission("can_upload"))])
    """
    async def checker(
        user: Optional[TokenData] = Depends(get_current_user)
    ):
        # 无用户 + 认证关闭 → 匿名用户（默认viewer权限）
        if user is None:
            if AuthConfig.is_auth_enabled():
                raise UnauthorizedError(message="请先登录")
            # 认证关闭时，检查匿名用户权限
            if not ROLE_PERMISSIONS[UserRole.VIEWER].get(permission, False):
                raise ForbiddenError(action=permission)
            return user
        
        # 检查权限
        role = UserRole(user.role.value)
        permissions = ROLE_PERMISSIONS.get(role, {})
        
        if not permissions.get(permission, False):
            raise ForbiddenError(action=permission)
        
        return user
    
    return checker


def require_any_permission(*permissions: str):
    """
    FastAPI 依赖：要求任意一个权限
    
    用法：
        @app.post("/delete", dependencies=[Depends(require_any_permission("can_delete", "can_manage_users"))])
    """
    async def checker(
        user: Optional[TokenData] = Depends(get_current_user)
    ):
        if user is None:
            if AuthConfig.is_auth_enabled():
                raise UnauthorizedError(message="请先登录")
            # 认证关闭时，允许匿名用户使用最低权限
            raise ForbiddenError(action=",".join(permissions))
        
        role = UserRole(user.role.value)
        role_perms = ROLE_PERMISSIONS.get(role, {})
        
        if not any(role_perms.get(p, False) for p in permissions):
            raise ForbiddenError(action=" or ".join(permissions))
        
        return user
    
    return checker


def require_all_permissions(*permissions: str):
    """
    FastAPI 依赖：要求所有权限
    
    用法：
        @app.post("/manage", dependencies=[Depends(require_all_permissions("can_delete", "can_manage_users"))])
    """
    async def checker(
        user: Optional[TokenData] = Depends(get_current_user)
    ):
        if user is None:
            if AuthConfig.is_auth_enabled():
                raise UnauthorizedError(message="请先登录")
            raise ForbiddenError(action=",".join(permissions))
        
        role = UserRole(user.role.value)
        role_perms = ROLE_PERMISSIONS.get(role, {})
        
        if not all(role_perms.get(p, False) for p in permissions):
            raise ForbiddenError(action=" and ".join(permissions))
        
        return user
    
    return checker


# ============ 角色检查 ============
def require_any_role(*allowed_roles: UserRole):
    """
    FastAPI 依赖：要求任意一个角色
    
    用法：
        @app.get("/admin", dependencies=[Depends(require_any_role(UserRole.ADMIN, UserRole.EDITOR))])
    """
    async def checker(
        user: Optional[TokenData] = Depends(get_current_user)
    ):
        if user is None:
            if AuthConfig.is_auth_enabled():
                raise UnauthorizedError(message="请先登录")
            # 认证关闭时不允许访问受保护端点
            raise ForbiddenError(action="admin_endpoint")
        
        if user.role not in allowed_roles:
            raise ForbiddenError(
                action=f"requires role: {[r.value for r in allowed_roles]}"
            )
        
        return user
    
    return checker


# ============ 便捷函数 ============
def has_permission(user: Optional[TokenData], permission: str) -> bool:
    """
    检查用户是否有特定权限（同步版本）
    """
    if user is None:
        return False
    
    if user.username == "anonymous":
        # 认证关闭时给匿名用户viewer权限
        if not AuthConfig.is_auth_enabled():
            return ROLE_PERMISSIONS[UserRole.VIEWER].get(permission, False)
        return False
    
    role = UserRole(user.role.value)
    return ROLE_PERMISSIONS.get(role, {}).get(permission, False)


def has_role(user: Optional[TokenData], role: UserRole) -> bool:
    """检查用户是否具有特定角色"""
    if user is None:
        return False
    return user.role == role


def is_admin(user: Optional[TokenData]) -> bool:
    """检查是否为管理员"""
    return has_role(user, UserRole.ADMIN)


def is_editor_or_above(user: Optional[TokenData]) -> bool:
    """检查是否为编辑或更高角色"""
    if user is None:
        return False
    return user.role in (UserRole.ADMIN, UserRole.EDITOR)


# ============ 权限注解（函数装饰器）============
def permission_required(permission: str):
    """
    函数装饰器：要求特定权限
    
    注意：装饰器不能直接用于 async def，这里提供基于依赖的写法
    建议直接使用 FastAPI 的 Depends() 方式
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # 从 kwargs 中获取 user 参数（通常由 Depends 注入）
            user = kwargs.get("user")
            if not has_permission(user, permission):
                raise ForbiddenError(action=permission)
            return await func(*args, **kwargs)
        return wrapper
    return decorator


# ============ API 端点权限映射 ============
# 用于动态权限检查和审计日志
ENDPOINT_PERMISSIONS = {
    # 认证
    "POST /api/auth/login": [],
    "POST /api/auth/register": [],
    "GET /api/auth/me": ["can_search"],
    "GET /api/auth/users": ["can_manage_users"],
    
    # 文档操作
    "GET /api/documents/list": ["can_search"],
    "GET /api/documents/download/{filename}": ["can_download"],
    "POST /api/documents/upload": ["can_upload"],
    "POST /api/documents/update": ["can_update"],
    "DELETE /api/documents/delete": ["can_delete"],
    
    # 检索
    "POST /api/search": ["can_search"],
    "POST /api/qa": ["can_search"],
    "POST /api/trace": ["can_search"],
    
    # 内容生成
    "POST /api/summarize": ["can_search"],
    "POST /api/synthesize": ["can_search"],
    "POST /api/chat": ["can_search"],
    "POST /api/chat/stream": ["can_search"],
    
    # 管理
    "GET /api/health": [],
    "GET /api/collection/info": [],
    "GET /api/status": [],
}


def get_required_permissions(method: str, path: str) -> list:
    """
    获取端点所需权限列表
    
    优先级：
    1. 精确匹配：method + path（如 POST /api/auth/login）
    2. 前缀匹配：method + path前缀（如 DELETE /api/documents/*）
    3. 默认：无权限要求
    """
    # 1. 精确匹配
    key = f"{method} {path}"
    if key in ENDPOINT_PERMISSIONS:
        return ENDPOINT_PERMISSIONS[key]
    
    # 2. 前缀匹配（处理路径参数）
    parts = path.split("/")
    for i in range(len(parts), 0, -1):
        prefix = "/".join(parts[:i])
        prefix_key = f"{method} {prefix}"
        if prefix_key in ENDPOINT_PERMISSIONS:
            return ENDPOINT_PERMISSIONS[prefix_key]
    
    # 3. 默认无权限要求
    return []


# ============ 审计日志辅助 ============
async def log_action(
    user: Optional[TokenData],
    action: str,
    resource: str,
    details: Optional[dict] = None,
    success: bool = True
):
    """
    记录操作审计日志
    
    Args:
        user: 执行操作的用户（可为None）
        action: 操作类型（如 upload, delete, search）
        resource: 资源标识（如文件名、文档ID）
        details: 附加详情
        success: 是否成功
    """
    import logging
    from datetime import datetime
    
    logger = logging.getLogger("audit")
    
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "user": user.username if user else "anonymous",
        "role": user.role.value if user else "anonymous",
        "action": action,
        "resource": resource,
        "success": success,
        "details": details or {}
    }
    
    if success:
        logger.info(f"AUDIT: {log_entry}")
    else:
        logger.warning(f"AUDIT_FAILED: {log_entry}")


# ============ 权限检查中间件（可选，用于全局权限拦截）============
class PermissionGuard:
    """
    权限守卫
    可用于在中间件层面拦截无权限请求
    """
    
    @staticmethod
    def check_endpoint_permission(
        method: str,
        path: str,
        user: Optional[TokenData]
    ) -> tuple[bool, Optional[str]]:
        """
        检查端点权限
        Returns: (is_allowed, denied_reason)
        """
        required_perms = get_required_permissions(method, path)
        
        # 无权限要求
        if not required_perms:
            return True, None
        
        # 无用户
        if user is None:
            if AuthConfig.is_auth_enabled():
                return False, "UNAUTHORIZED"
            # 认证关闭时给匿名viewer权限
            return any(
                ROLE_PERMISSIONS[UserRole.VIEWER].get(p, False)
                for p in required_perms
            ), None
        
        # 检查权限
        role = UserRole(user.role.value)
        role_perms = ROLE_PERMISSIONS.get(role, {})
        
        for perm in required_perms:
            if not role_perms.get(perm, False):
                return False, f"FORBIDDEN:{perm}"
        
        return True, None
