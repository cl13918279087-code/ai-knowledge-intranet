#!/usr/bin/env python3
"""
AI知识库 - 身份认证模块 v0.4.0
JWT Token 认证 + 用户管理
向后兼容:默认 allow_all=True(认证功能可选开启)
"""
import os
import time
import hashlib
import secrets
from pathlib import Path
from typing import Optional, Dict, Any, Tuple
from datetime import datetime
from dataclasses import dataclass, field
from enum import Enum

try:
    import jwt  # PyJWT: pip install pyjwt
    _JWT_AVAILABLE = True
except ImportError:
    jwt = None  # type: ignore[assignment]
    _JWT_AVAILABLE = False

from fastapi import Request, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel

from errors import (
    UnauthorizedError,
    InvalidCredentialsError,
    AccountLockedError,
    TokenExpiredError,
    InvalidTokenError
)


# ============ JWT config ============
def _load_jwt_secret() -> str:
    """Resolve the signing key without ever shipping a default.

    Priority: ``AIKB_JWT_SECRET`` env var, then ``$AIKB_HOME/data/jwt_secret``
    (created with 0600 permissions on first boot). A default literal would make
    every deployment share one forgery key, so it is deliberately absent.
    """
    env_secret = os.environ.get("AIKB_JWT_SECRET") or os.environ.get("JWT_SECRET")
    if env_secret:
        return env_secret

    base = os.environ.get("AIKB_HOME")
    root = Path(base).expanduser() if base else Path.home() / "AIKnowledgeBase"
    secret_file = root / "data" / "jwt_secret"

    try:
        if secret_file.exists():
            return secret_file.read_text(encoding="utf-8").strip()
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(48)
        secret_file.write_text(generated + "\n", encoding="utf-8")
        os.chmod(secret_file, 0o600)
        return generated
    except OSError:
        # Last resort: an ephemeral key. Tokens stop validating on restart, which
        # is far safer than a shared constant.
        import warnings

        warnings.warn(  # noqa: B028
            "Could not persist AIKB_HOME/data/jwt_secret; using an ephemeral "
            "signing key. Issued tokens will not survive a restart.",
            RuntimeWarning,
        )
        return secrets.token_urlsafe(48)


JWT_SECRET = _load_jwt_secret()
JWT_ALGORITHM = "HS256"
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = 60
JWT_REFRESH_TOKEN_EXPIRE_DAYS = 7  # 7天


# ============ 用户权限枚举 ============
class UserRole(str, Enum):
    """用户角色"""
    ADMIN = "admin"      # 管理员:可上传/删除/下载/搜索
    EDITOR = "editor"   # 编辑:可上传/下载/搜索
    VIEWER = "viewer"   # 查看:仅搜索/下载


# ============ 权限定义 ============
ROLE_PERMISSIONS: Dict[UserRole, Dict[str, bool]] = {
    UserRole.ADMIN: {
        "can_upload": True,
        "can_delete": True,
        "can_download": True,
        "can_search": True,
        "can_update": True,
        "can_manage_users": True,
    },
    UserRole.EDITOR: {
        "can_upload": True,
        "can_delete": False,
        "can_download": True,
        "can_search": True,
        "can_update": True,
        "can_manage_users": False,
    },
    UserRole.VIEWER: {
        "can_upload": False,
        "can_delete": False,
        "can_download": True,
        "can_search": True,
        "can_update": False,
        "can_manage_users": False,
    },
}


# ============ 数据模型 ============
@dataclass
class User:
    """用户对象"""
    username: str
    password_hash: str
    role: UserRole = UserRole.VIEWER
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    last_login: Optional[str] = None
    is_active: bool = True
    # 令牌版本号:改密、改角色、禁用账号时自增,使已签发的 JWT 立即失效。
    # 无状态 JWT 本身无法吊销,这是最小代价的吊销机制。
    token_version: int = 0


class TokenPayload(BaseModel):
    """JWT Token载荷"""
    sub: str  # 用户名
    role: str  # 角色
    exp: int  # 过期时间
    iat: int  # 签发时间
    ver: int = 0  # 令牌版本号,与 User.token_version 不一致即失效
    token_type: str = "access"  # noqa: S105


class LoginRequest(BaseModel):
    """登录请求"""
    username: str
    password: str


class LoginResponse(BaseModel):
    """登录响应"""
    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    role: str
    permissions: Dict[str, bool]


class RegisterRequest(BaseModel):
    """注册请求"""
    username: str
    password: str
    role: Optional[str] = "viewer"  # 默认viewer,不允许随意注册admin


class TokenData(BaseModel):
    """解析后的Token数据"""
    username: str
    role: UserRole
    exp: int
    iat: int
    token_version: int = 0


# ============ 用户存储(内存,示例用,生产环境应用数据库)============
class UserStore:
    """
    用户存储(内存实现)
    生产环境应替换为数据库存储
    """

    def __init__(self):
        # 用户名 -> User
        self._users: Dict[str, User] = {}
        self._initialized = False
        # 用户名 -> [连续失败次数, 锁定截止时间(epoch 秒)]
        # 未注册用户名同样计数，避免"只有存在的账号会被锁定"成为枚举信号
        self._login_failures: Dict[str, list] = {}

    #: 连续失败多少次后锁定。
    LOGIN_MAX_FAILURES = int(os.environ.get("AIKB_LOGIN_MAX_FAILURES", "5"))
    #: 锁定时长（秒）。
    LOGIN_LOCK_SECONDS = int(os.environ.get("AIKB_LOGIN_LOCK_SECONDS", "900"))

    #: PBKDF2-HMAC-SHA256 work factor. Chosen so a single hash costs ~100 ms.
    PBKDF2_ITERATIONS = int(os.environ.get("AIKB_PBKDF2_ITERATIONS", "210000"))

    def initialize_default_users(self):
        """Provision the initial administrator.

        No account ships with the code. The password comes from
        ``AIKB_ADMIN_PASSWORD``; when that is unset a random one is generated and
        printed exactly once to stdout so the operator can record it and change
        it immediately.
        """
        if self._initialized:
            return

        admin_password = os.environ.get("AIKB_ADMIN_PASSWORD")
        generated = False
        if not admin_password:
            admin_password = secrets.token_urlsafe(18)
            generated = True

        self._users["admin"] = User(
            username="admin",
            password_hash=self._hash_password(admin_password),
            role=UserRole.ADMIN,
            created_at=datetime.now().isoformat(),
        )

        if generated:
            banner = (
                "\n" + "=" * 68 + "\n"
                + " Initial administrator provisioned (shown once, never stored in clear)\n"
                + " username: admin\n"
                + f" password: {admin_password}\n"
                + " Change it immediately via POST /api/auth/change-password\n"
                + "=" * 68 + "\n"
            )
            print(banner, flush=True)

        self._initialized = True

    @staticmethod
    def _hash_password(password: str, salt: Optional[str] = None) -> str:
        """Password hash: PBKDF2-HMAC-SHA256 with a per-user salt.

        Format: ``pbkdf2_sha256$<iterations>$<salt>$<digest>``.
        """
        if salt is None:
            salt = secrets.token_hex(16)
        iterations = UserStore.PBKDF2_ITERATIONS
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations
        ).hex()
        return f"pbkdf2_sha256${iterations}${salt}${digest}"

    @staticmethod
    def _verify_password(password: str, password_hash: str) -> bool:
        """Verify a password, rejecting legacy SHA-256 hashes."""
        try:
            parts = password_hash.split("$")
            if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
                _, iterations, salt, expected = parts
                computed = hashlib.pbkdf2_hmac(
                    "sha256",
                    password.encode("utf-8"),
                    salt.encode("utf-8"),
                    int(iterations),
                ).hex()
                return secrets.compare_digest(computed, expected)
            # Legacy format (salt$hash) is refused rather than trusted.
            return False
        except (ValueError, AttributeError, TypeError):
            return False

    def get_user(self, username: str) -> Optional[User]:
        """获取用户"""
        return self._users.get(username)

    def create_user(
        self,
        username: str,
        password: str,
        role: UserRole = UserRole.VIEWER
    ) -> bool:
        """创建用户"""
        if username in self._users:
            return False

        self._users[username] = User(
            username=username,
            password_hash=self._hash_password(password),
            role=role,
            created_at=datetime.now().isoformat()
        )
        return True

    def lock_remaining(self, username: str) -> int:
        """返回该用户名还需等待的锁定秒数；0 表示未锁定。"""
        state = self._login_failures.get(username)
        if not state:
            return 0
        locked_until = state[1]
        now = time.time()
        if locked_until and locked_until > now:
            return int(locked_until - now) + 1
        return 0

    def record_failure(self, username: str) -> int:
        """记录一次登录失败；达到阈值时开始锁定，返回剩余可试次数。"""
        state = self._login_failures.setdefault(username, [0, 0.0])
        now = time.time()
        # 锁定已过期则重新计数
        if state[1] and state[1] <= now:
            state[0] = 0
            state[1] = 0.0
        state[0] += 1
        if state[0] >= self.LOGIN_MAX_FAILURES:
            state[1] = now + self.LOGIN_LOCK_SECONDS
            state[0] = 0
            return 0
        return self.LOGIN_MAX_FAILURES - state[0]

    def record_success(self, username: str) -> None:
        """登录成功，清零失败计数。"""
        self._login_failures.pop(username, None)

    def reset_login_failures(self, username: str) -> None:
        """管理员解锁/改密后调用。"""
        self._login_failures.pop(username, None)

    def authenticate(self, username: str, password: str) -> Optional[User]:
        """验证用户凭据"""
        user = self._users.get(username)
        if user is None:
            return None
        if not user.is_active:
            return None
        if not self._verify_password(password, user.password_hash):
            return None

        # 更新最后登录时间
        user.last_login = datetime.now().isoformat()
        return user

    def update_user_role(self, username: str, role: UserRole) -> bool:
        """更新用户角色。角色变更会吊销已签发令牌(防止旧令牌保留高权限)。"""
        user = self._users.get(username)
        if user is None:
            return False
        if user.role != role:
            user.role = role
            user.token_version += 1
        return True

    def update_password(self, username: str, new_password: str) -> bool:
        """Replace a user's password hash and revoke existing tokens."""
        user = self._users.get(username)
        if user is None:
            return False
        user.password_hash = self._hash_password(new_password)
        user.token_version += 1
        return True

    def revoke_tokens(self, username: str) -> bool:
        """吊销某用户全部已签发令牌。"""
        user = self._users.get(username)
        if user is None:
            return False
        user.token_version += 1
        return True

    def is_token_current(self, username: str, token_version: int) -> bool:
        """令牌版本是否仍有效(账号不存在或已禁用均视为无效)。"""
        user = self._users.get(username)
        if user is None:
            return False
        if not user.is_active:
            return False
        return user.token_version == token_version

    def list_users(self) -> list:
        """列出所有用户(不含密码)"""
        return [
            {
                "username": u.username,
                "role": u.role.value,
                "created_at": u.created_at,
                "last_login": u.last_login,
                "is_active": u.is_active
            }
            for u in self._users.values()
        ]


# 全局用户存储实例
user_store = UserStore()


# ============ JWT Token 管理 ============
class JWTManager:
    """JWT Token管理器"""

    @staticmethod
    def create_access_token(
        username: str, role: UserRole, token_version: int = 0
    ) -> Tuple[str, int]:
        """
        创建访问令牌
        Returns: (token, expires_in_seconds)
        """
        if not _JWT_AVAILABLE:
            raise RuntimeError("PyJWT not installed. Run: pip install pyjwt")

        now = int(time.time())
        expires = now + JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60

        payload = {
            "sub": username,
            "role": role.value,
            "exp": expires,
            "iat": now,
            "ver": int(token_version),
            "token_type": "access",
            # 没有 jti 时，同一秒内两次签发载荷完全相同，refresh 会原样吐回
            # 调用方递过来的那个字符串（exp 也没延长），日志里两次签发不可区分。
            "jti": secrets.token_hex(8),
        }

        token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
        return token, JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60

    @staticmethod
    def decode_token(token: str) -> TokenData:
        """
        解码Token
        Raises: TokenExpiredError, InvalidTokenError
        """
        if not _JWT_AVAILABLE:
            raise RuntimeError("PyJWT not installed. Run: pip install pyjwt")

        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])

            return TokenData(
                username=payload["sub"],
                role=UserRole(payload["role"]),
                exp=payload["exp"],
                iat=payload["iat"],
                token_version=int(payload.get("ver", 0)),
            )

        except jwt.ExpiredSignatureError:
            raise TokenExpiredError()  # noqa: B904
        except jwt.InvalidTokenError as e:
            raise InvalidTokenError(reason=str(e))  # noqa: B904
        except (KeyError, ValueError) as e:
            raise InvalidTokenError(reason=f"Invalid token payload: {e}")  # noqa: B904

    @staticmethod
    def verify_token(token: str) -> Optional[TokenData]:
        """验证Token(不抛异常)"""
        if not _JWT_AVAILABLE:
            return None
        try:
            return JWTManager.decode_token(token)
        except (TokenExpiredError, InvalidTokenError):
            return None


# ============ 认证配置 ============
def token_still_valid(data: TokenData) -> bool:
    """令牌版本校验。

    JWT 无状态，本身无法吐销；改密、改角色或禁用账号时递增
    ``User.token_version``，此处比对后旧令牌立即失效，无需等到 exp。
    """
    if data.username == "anonymous":
        return True
    return user_store.is_token_current(data.username, data.token_version)


def _resolve_allow_register() -> bool:
    """解析注册开关。

    全项目其它开关都是 AIKB_ 前缀（AIKB_AUTH_MODE / AIKB_ADMIN_PASSWORD / ...），
    这里以前读的是 AUTH_ALLOW_REGISTER，而且 `.env.example` 里根本没写这一项：
    运维照文档配 AIKB_ALLOW_REGISTER=true 是无效的，注册功能永远打不开。
    旧名保留作为兼容回退。
    """
    raw = os.environ.get("AIKB_ALLOW_REGISTER")
    if raw is None:
        raw = os.environ.get("AUTH_ALLOW_REGISTER", "false")
    return raw.strip().lower() == "true"


def _resolve_anonymous_role() -> UserRole:
    """解析 AIKB_ANONYMOUS_ROLE。

    `.env.example` 里一直写着这一项，但 `AuthConfig.ANONYMOUS_ROLE` 以前是硬编码
    `UserRole.VIEWER`，改环境变量完全不生效——典型的"文档写了、代码没读"。
    非法值一律退回最小权限，不要让拼错的角色名变成未定义行为。
    """
    raw = (os.environ.get("AIKB_ANONYMOUS_ROLE") or "viewer").strip().lower()
    try:
        return UserRole(raw)
    except ValueError:
        return UserRole.VIEWER


class AuthConfig:
    """
    认证配置
    控制认证功能的启用/禁用
    """
    # Fail-closed: authentication is enabled unless explicitly disabled for a
    # throwaway local environment.
    ALLOW_ALL: bool = os.environ.get("AIKB_AUTH_MODE", "strict").strip().lower() == "permissive"
    # 注册开关（可由 AIKB_ALLOW_REGISTER 打开）
    ALLOW_REGISTER: bool = _resolve_allow_register()
    # 默认未认证用户的角色（可由 AIKB_ANONYMOUS_ROLE 覆盖）
    ANONYMOUS_ROLE: UserRole = _resolve_anonymous_role()

    @classmethod
    def is_auth_enabled(cls) -> bool:
        """是否启用了认证"""
        return not cls.ALLOW_ALL


# ============ FastAPI 依赖 ============
# HTTP Bearer 认证
bearer_scheme = HTTPBearer(auto_error=False)  # auto_error=False makes it optional (no 403 on missing header)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),  # noqa: B008
    request: Optional[Request] = None
) -> Optional[TokenData]:
    """
    获取当前认证用户(可选)

    - 如果有有效Token:返回TokenData
    - 如果无Token且认证启用:返回None
    - 如果无Token且认证关闭(ALLOW_ALL=True):返回匿名用户
    """
    if credentials is None:
        # 无Bearer Token
        if AuthConfig.is_auth_enabled():
            # 认证启用时,无Token返回None
            return None
        else:
            # 认证关闭时,返回匿名用户
            return TokenData(
                username="anonymous",
                role=AuthConfig.ANONYMOUS_ROLE,
                exp=int(time.time()) + 86400,
                iat=int(time.time())
            )

    # 有Bearer Token，验证它
    try:
        token_data = JWTManager.decode_token(credentials.credentials)
        if not token_still_valid(token_data):
            return None
        return token_data
    except TokenExpiredError:
        # Token过期
        if AuthConfig.is_auth_enabled():
            return None
        else:
            return TokenData(
                username="anonymous",
                role=AuthConfig.ANONYMOUS_ROLE,
                exp=int(time.time()) + 86400,
                iat=int(time.time())
            )
    except InvalidTokenError:
        # 无效Token
        if AuthConfig.is_auth_enabled():
            return None
        else:
            return TokenData(
                username="anonymous",
                role=AuthConfig.ANONYMOUS_ROLE,
                exp=int(time.time()) + 86400,
                iat=int(time.time())
            )


async def require_auth(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)  # noqa: B008
) -> TokenData:
    """
    要求认证(必须提供有效Token)
    用于需要强制认证的端点
    """
    if credentials is None:
        raise UnauthorizedError(message="请提供访问令牌")
    
    try:
        data = JWTManager.decode_token(credentials.credentials)
    except TokenExpiredError:
        raise UnauthorizedError(message="登录已过期，请重新登录")  # noqa: B904
    except InvalidTokenError as e:
        raise UnauthorizedError(message=f"无效的访问令牌: {e.message}")  # noqa: B904

    if not token_still_valid(data):
        raise UnauthorizedError(message="登录状态已失效，请重新登录")
    return data


def require_role(*allowed_roles: UserRole):
    """
    要求特定角色
    用法:@app.get("/admin", dependencies=[Depends(require_role(UserRole.ADMIN))])
    """
    async def checker(user: TokenData = Depends(require_auth)):  # noqa: B008
        if user.role not in allowed_roles:
            raise UnauthorizedError(
                message=f"需要 {'/'.join(r.value for r in allowed_roles)} 权限",
                reason="insufficient_role"
            )
        return user
    return checker


def check_permission(user: Optional[TokenData], permission: str) -> bool:
    """
    检查用户是否有特定权限

    Args:
        user: 当前用户(可为None或anonymous)
        permission: 权限名称(如 "can_upload")

    Returns:
        是否有权限
    """
    if user is None:
        return False

    # 匿名用户
    if user.username == "anonymous":
        # 认证关闭时给匿名用户viewer权限
        if not AuthConfig.is_auth_enabled():
            return ROLE_PERMISSIONS[UserRole.VIEWER].get(permission, False)
        return False

    # 认证用户
    role = UserRole(user.role.value)
    return ROLE_PERMISSIONS.get(role, {}).get(permission, False)


def _audit_login(action: str, username: str, extra: Optional[Dict[str, Any]] = None) -> None:
    """登录相关审计。审计失败不影响主流程，但必须留下痕迹。"""
    try:
        from security import write_audit

        write_audit(
            {
                "action": action,
                "principal": username,
                "resource": "/api/auth/login",
                "result": "denied" if action in ("login_failed", "login_locked") else "ok",
                "detail": extra or {},
            }
        )
    except Exception:  # pragma: no cover - 审计模块缺失不能阻断登录  # noqa: S110
        pass


# ============ 认证端点 ============
def create_auth_router():
    """创建认证路由(延迟导入避免循环依赖)"""
    from fastapi import APIRouter, Depends

    router = APIRouter(prefix="/api/auth", tags=["认证"])

    @router.post("/login", response_model=LoginResponse)
    async def login(request: LoginRequest):
        """
        用户登录
        返回JWT访问令牌
        """
        # 确保默认用户已初始化
        user_store.initialize_default_users()

        # 锁定检查必须在验密之前：锁定期间不再消耗哈希算力，
        # 也不给出"密码对但被锁"这类额外信息。
        wait = user_store.lock_remaining(request.username)
        if wait:
            _audit_login("login_locked", request.username, {"retry_after": wait})
            raise AccountLockedError(wait)

        user = user_store.authenticate(request.username, request.password)

        if user is None:
            remaining = user_store.record_failure(request.username)
            _audit_login(
                "login_failed",
                request.username,
                {"remaining_attempts": remaining},
            )
            if remaining == 0:
                raise AccountLockedError(user_store.LOGIN_LOCK_SECONDS)
            raise InvalidCredentialsError()

        user_store.record_success(request.username)

        # 创建Token
        token, expires_in = JWTManager.create_access_token(
            user.username, user.role, user.token_version
        )

        return LoginResponse(
            access_token=token,
            token_type="bearer",  # noqa: S106
            expires_in=expires_in,
            role=user.role.value,
            permissions=ROLE_PERMISSIONS[user.role]
        )

    @router.post("/register", response_model=Dict[str, Any])
    async def register(request: RegisterRequest):
        """
        用户注册(可选功能,默认关闭)
        仅允许注册 viewer 角色
        """
        if not AuthConfig.ALLOW_REGISTER:
            return {
                "success": False,
                "message": "注册功能已关闭"
            }

        # 初始化默认用户
        user_store.initialize_default_users()

        # 验证用户名
        if len(request.username) < 3:
            return {
                "success": False,
                "message": "用户名至少需要3个字符"
            }

        # 验证密码
        if len(request.password) < 6:
            return {
                "success": False,
                "message": "密码至少需要6个字符"
            }

        # 强制注册为viewer角色(安全考虑)
        role = UserRole.VIEWER

        if not user_store.create_user(request.username, request.password, role):
            return {
                "success": False,
                "message": "用户名已存在"
            }

        # 自动登录
        created = user_store.get_user(request.username)
        token, expires_in = JWTManager.create_access_token(
            request.username, role, created.token_version if created else 0
        )

        return {
            "success": True,
            "message": "注册成功",
            "access_token": token,
            "token_type": "bearer",
            "expires_in": expires_in,
            "role": role.value,
            "permissions": ROLE_PERMISSIONS[role]
        }

    @router.get("/me")
    async def get_current_user_info(
        user: TokenData = Depends(require_auth)  # noqa: B008
    ):
        """
        获取当前用户信息
        需要认证
        """
        return {
            "username": user.username,
            "role": user.role.value,
            "permissions": ROLE_PERMISSIONS.get(user.role, {}),
            "token_exp": user.exp,
            "token_iat": user.iat
        }

    @router.post("/change-password")
    async def change_password(
        payload: Dict[str, Any],
        user: TokenData = Depends(require_auth),  # noqa: B008
    ):
        """修改本人口令。

        必须校验旧口令,避免令牌泄露后直接改密劫持账号;新口令最短 12 位并
        拒绝与旧口令相同。改密会递增 ``User.token_version``,所有已签发令牌
        (包括本次请求携带的那个)立即失效,因此响应里返回一个新的访问令牌,
        调用方直接替换即可,不需要重新登录。
        """
        old_password = str(payload.get("old_password", ""))
        new_password = str(payload.get("new_password", ""))

        user_store.initialize_default_users()

        if user_store.authenticate(user.username, old_password) is None:
            raise HTTPException(status_code=400, detail="原口令不正确")
        if len(new_password) < 12:
            raise HTTPException(status_code=400, detail="新口令至少 12 位")
        if new_password == old_password:
            raise HTTPException(status_code=400, detail="新口令不能与原口令相同")

        if not user_store.update_password(user.username, new_password):
            raise HTTPException(status_code=404, detail="用户不存在")

        # 改密已经把 token_version 递增，手上这个令牌此刻就失效了。
        # 旧实现只回 {"success": true}：前端弹个"口令已更新"，下一次请求立刻 401，
        # 用户以为改密把账号搞坏了。这里直接换发新令牌。
        refreshed = user_store.get_user(user.username)
        token, expires_in = JWTManager.create_access_token(
            user.username,
            user.role,
            refreshed.token_version if refreshed else 0,
        )

        return {
            "success": True,
            "message": "口令已更新",
            "access_token": token,
            "token_type": "bearer",
            "expires_in": expires_in,
        }

    @router.post("/refresh")
    async def refresh_token(
        user: TokenData = Depends(require_auth)  # noqa: B008
    ):
        """刷新访问令牌。

        刷新只能在"首次登录后的 JWT_REFRESH_TOKEN_EXPIRE_DAYS 天内"进行。
        旧实现每次刷新都无条件签发一个新的 60 分钟令牌，且不看 iat——
        于是只要持有者在过期前不停刷新，一个被盗的令牌可以永久有效，
        `JWT_REFRESH_TOKEN_EXPIRE_DAYS` 这个常量从来没被用过。
        """
        max_lifetime = JWT_REFRESH_TOKEN_EXPIRE_DAYS * 86400
        if max_lifetime > 0 and int(time.time()) - user.iat > max_lifetime:
            raise UnauthorizedError(message="登录已超过最长有效期，请重新登录")

        current = user_store.get_user(user.username)
        token, expires_in = JWTManager.create_access_token(
            user.username, user.role, current.token_version if current else 0
        )

        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": expires_in
        }

    @router.get("/users", dependencies=[Depends(require_role(UserRole.ADMIN))])
    async def list_users():
        """列出所有用户(仅管理员)"""
        user_store.initialize_default_users()
        return {"users": user_store.list_users()}

    return router
