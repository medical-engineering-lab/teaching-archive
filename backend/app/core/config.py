"""应用配置：所有敏感值只来自环境变量，禁止硬编码。"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_TEST_JWT_SECRET = "test-only-insecure-secret-please-override"

# 开发环境额外放行的本地来源（任意端口），用于 Origin 校验与 CORS 正则；生产环境不启用。
_DEV_ORIGIN_PATTERN = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"
_DEV_ORIGIN_RE = re.compile(_DEV_ORIGIN_PATTERN)


class Settings(BaseSettings):
    """集中管理环境变量，启动阶段完成校验。"""

    model_config = SettingsConfigDict(
        env_file=(".env",),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # 应用
    ENVIRONMENT: Literal["development", "test", "production"] = "development"
    DEBUG: bool = False
    APP_NAME: str = "TAMS"
    APP_VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = True

    # 数据库
    DATABASE_URL: str = "postgresql+asyncpg://tams:tams@localhost:5432/tams"
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0, le=200)
    DB_ECHO: bool = False

    # 缓存与队列
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_CONCURRENCY: int = Field(default=2, ge=1, le=32)

    # 认证
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "tams"
    JWT_AUDIENCE: str = "tams-web"
    ACCESS_TOKEN_EXPIRE: int = Field(default=1800, ge=60)
    REFRESH_TOKEN_EXPIRE: int = Field(default=1209600, ge=300)
    COOKIE_SECURE: bool = False
    #: 内网明文 HTTP 部署的**显式放行开关**（Phase 344，2026-12-07）。
    #:
    #: 生产环境默认要求 `COOKIE_SECURE=True`；但校内网交付常常没有证书、只能跑
    #: `http://<内网IP>` —— 此时 Secure Cookie 不会被浏览器回传，登录能过、
    #: 之后所有写请求（CSRF 双提交）全被拒，看起来像"登录后什么都没反应"。
    #: 与其让人去把 `ENVIRONMENT` 改成 development（那会连带放开 CORS 本机正则、
    #: 关掉生产校验），不如开一个**看得见、可审计**的开关：默认 False，
    #: 置 True 即表示"我知道这是明文 HTTP，接受会话 Cookie 可被嗅探的风险"。
    ALLOW_INSECURE_HTTP: bool = False

    # 跨域与安全
    CORS_ORIGINS: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost,http://127.0.0.1"
    )
    CSRF_ENABLED: bool = True

    # 文件存储
    STORAGE_BACKEND: Literal["local", "minio"] = "local"
    STORAGE_ROOT: str = "./storage"
    MAX_FILE_SIZE: int = Field(default=104857600, ge=1024)
    ALLOWED_EXTENSIONS: str = ".doc,.docx,.xls,.xlsx,.ppt,.pptx,.pdf,.jpg,.jpeg,.png,.gif,.txt,.zip"
    # libmagic MIME 二次校验：依赖系统 libmagic，导入失败或加载异常会直接终止进程，
    # 因此默认关闭，仅在确认部署环境 libmagic 稳定的情况下开启。
    MIME_SNIFF_ENABLED: bool = False

    # 对象存储
    MINIO_ENDPOINT: str | None = None
    MINIO_ACCESS_KEY: str | None = None
    MINIO_SECRET_KEY: str | None = None
    MINIO_BUCKET: str | None = None
    MINIO_SECURE: bool = False

    # 转换
    LIBREOFFICE_BIN: str = "libreoffice"
    CONVERSION_TIMEOUT: int = Field(default=180, ge=10, le=3600)
    CONVERSION_MAX_RETRIES: int = Field(default=3, ge=0, le=10)
    # 图片/文本转 PDF 的输出控制
    CONVERSION_MAX_PIXELS: int = Field(default=50_000_000, ge=1_000_000)
    CONVERSION_PDF_MIN_SIZE: int = Field(default=1024, ge=0)
    CONVERSION_PDF_MAX_SIZE: int = Field(default=209715200, ge=1024)
    CONVERSION_IMAGE_MAX_EDGE: int = Field(default=4000, ge=200)
    # Phase 155：文件材料在线预览的页数上限（超过即 422「请下载原件」）。
    # 不设默认 200 之上：soffice 单次 221MB / 5s，长文档会把并发闸占满。
    MATERIAL_PREVIEW_MAX_PAGES: int = Field(default=200, ge=1, le=5000)
    # 队列：测试与本地可切换为同步执行（eager），不依赖 Redis
    CELERY_TASK_ALWAYS_EAGER: bool = False

    # 业务
    BUSINESS_TIMEZONE: str = "Asia/Shanghai"
    INITIAL_ACADEMIC_YEAR: int | None = None

    # 初始化管理员
    INITIAL_ADMIN_USERNAME: str | None = None
    INITIAL_ADMIN_PASSWORD: str | None = None

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return _split_csv(self.CORS_ORIGINS)

    @property
    def cors_origin_regex(self) -> str | None:
        """开发环境额外放行本机任意端口的来源；生产只信任显式白名单。"""
        return None if self.is_production else _DEV_ORIGIN_PATTERN

    def is_allowed_origin(self, origin: str | None) -> bool:
        """Origin 白名单判定。

        - 无 Origin（同源或非浏览器请求）：放行，跨站防护由 CSRF 双提交令牌兜底。
        - 命中 `CORS_ORIGINS` 显式白名单：放行。
        - 非生产环境且为本机来源（localhost/127.0.0.1/[::1]，任意端口）：放行，避免 Vite 端口漂移。
        - 其余（含生产环境未列入白名单的来源）：拒绝。
        """
        if not origin:
            return True
        if origin in self.cors_origin_list:
            return True
        return not self.is_production and _DEV_ORIGIN_RE.match(origin) is not None

    @property
    def allowed_extension_list(self) -> list[str]:
        """规范化扩展名白名单：小写、去空白、统一带前导点。"""
        result: list[str] = []
        for raw in _split_csv(self.ALLOWED_EXTENSIONS):
            ext = raw.strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = f".{ext}"
            if ext not in result:
                result.append(ext)
        return result

    @property
    def storage_root_path(self) -> Path:
        """受控存储根目录的绝对路径；所有对象键都必须落在该目录内。"""
        return Path(self.STORAGE_ROOT).expanduser().resolve()

    @model_validator(mode="after")
    def _validate_secrets(self) -> Settings:
        if not self.JWT_SECRET:
            if self.ENVIRONMENT == "test":
                object.__setattr__(self, "JWT_SECRET", _TEST_JWT_SECRET)
            else:
                raise ValueError("JWT_SECRET 未设置，请在环境变量或 Secret Manager 中配置")
        if self.is_production:
            if len(self.JWT_SECRET) < 32:
                raise ValueError("生产环境 JWT_SECRET 至少需要 32 个字符")
            if self.JWT_SECRET == "replace-with-at-least-32-random-bytes":
                raise ValueError("生产环境不能使用样例 JWT_SECRET")
            if self.COOKIE_SECURE is False and not self.ALLOW_INSECURE_HTTP:
                raise ValueError(
                    "生产环境必须开启 COOKIE_SECURE（内网明文 HTTP 部署请显式设置 "
                    "ALLOW_INSECURE_HTTP=true，并自担会话 Cookie 可被嗅探的风险）"
                )
        return self


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    """进程内单例配置；测试通过 monkeypatch 环境变量后需清理缓存。"""
    return Settings()


def reload_settings() -> Settings:
    """重新读取环境变量，用于测试或运行时配置热更新。"""
    get_settings.cache_clear()
    os.environ.setdefault("ENVIRONMENT", "development")
    return get_settings()
