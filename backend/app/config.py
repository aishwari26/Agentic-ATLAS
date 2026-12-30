from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application configuration loaded strictly from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Core application
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    SECRET_KEY: str = Field(..., min_length=8)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=720, gt=0)
    ALLOW_REGISTRATION: bool = False
    CORS_ORIGINS: str = "http://localhost:3000"

    # Data stores
    DATABASE_URL: str = Field(...)
    REDIS_URL: str = Field(...)

    # Model providers
    LARGE_MODEL_API_KEY: str = ""
    LARGE_MODEL_BASE_URL: str = ""
    LARGE_MODEL_NAME: str = ""
    SMALL_MODEL_API_KEY: str = ""
    SMALL_MODEL_BASE_URL: str = ""
    SMALL_MODEL_NAME: str = ""

    # Embeddings
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_BASE_URL: str = ""
    EMBEDDING_MODEL_NAME: str = "text-embedding-3-small"
    EMBEDDING_DIMENSION: int = Field(default=1536, gt=0)

    # External call timeouts & retries
    LLM_TIMEOUT_SECONDS: int = Field(default=30, gt=0)
    LLM_MAX_RETRIES: int = Field(default=2, ge=0, le=5)

    # Pricing (USD per 1K tokens)
    PRICE_SMALL_PER_1K_INPUT: float = Field(default=0.00015, ge=0.0)
    PRICE_SMALL_PER_1K_OUTPUT: float = Field(default=0.0006, ge=0.0)
    PRICE_LARGE_PER_1K_INPUT: float = Field(default=0.0025, ge=0.0)
    PRICE_LARGE_PER_1K_OUTPUT: float = Field(default=0.01, ge=0.0)

    # Chunking & retrieval
    CHUNK_SIZE_TOKENS: int = Field(default=650, gt=0)
    CHUNK_OVERLAP_TOKENS: int = Field(default=100, ge=0)
    MAX_RETRIEVAL_CHUNKS: int = Field(default=20, gt=0)
    TOP_K_RERANK: int = Field(default=5, gt=0)
    RETRIEVAL_MIN_CONFIDENCE: float = Field(default=0.35, ge=0.0, le=1.0)
    SMALL_MODEL_MIN_CONFIDENCE: float = Field(default=0.6, ge=0.0, le=1.0)
    ENABLE_RERANKER: bool = True

    # Semantic cache
    CACHE_ENABLED: bool = True
    CACHE_SIMILARITY_THRESHOLD: float = Field(default=0.95, ge=0.0, le=1.0)
    CACHE_TTL_SECONDS: int = Field(default=86400, gt=0)

    # Security, privacy & approvals
    PII_ENTITIES: str = (
        "PERSON,EMAIL_ADDRESS,PHONE_NUMBER,CREDIT_CARD,IBAN_CODE,IP_ADDRESS,LOCATION"
    )
    INJECTION_BLOCK_SEVERITY: Literal["low", "medium", "high"] = "high"
    REDACTION_MODE: Literal["tokenize", "mask"] = "tokenize"
    INJECTION_USE_LLM_CLASSIFIER: bool = False
    PII_KNOWN_NAMES: str = ""
    MAX_VERIFICATION_RETRIES: int = Field(default=2, ge=0)
    APPROVAL_EXPIRY_DAYS: int = Field(default=7, gt=0)
    CHAT_RATE_LIMIT_PER_MINUTE: int = Field(default=30, gt=0)
    UNCACHED_RATE_LIMIT_PER_DAY: int = Field(default=5, ge=0)
    RATE_LIMIT_BYPASS_KEY: str = ""
    DEMO_LOGIN_ENABLED: bool = False
    DEMO_ADMIN_LOGIN_ENABLED: bool = False
    DEMO_EMPLOYEE_EMAIL: str = "employee1@acme-demo.com"
    DEMO_ADMIN_EMAIL: str = "admin@acme-demo.com"

    # Optional seed controls (read by app/db/seed.py)
    RUN_SEED: bool = False
    SEED_EMPLOYEE_PASSWORD: str = ""
    SEED_HR_PASSWORD: str = ""
    SEED_ADMIN_PASSWORD: str = ""

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("SECRET_KEY must not be blank.")
        return value

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def pii_entities_list(self) -> list[str]:
        return [entity.strip().upper() for entity in self.PII_ENTITIES.split(",") if entity.strip()]

    def validate_runtime_security(self) -> None:
        if self.APP_ENV == "production" and self.SECRET_KEY == "change-me":
            raise ValueError("SECRET_KEY must be changed from 'change-me' in production.")
        if self.CHUNK_OVERLAP_TOKENS >= self.CHUNK_SIZE_TOKENS:
            raise ValueError("CHUNK_OVERLAP_TOKENS must be less than CHUNK_SIZE_TOKENS.")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_runtime_security()
    return settings
