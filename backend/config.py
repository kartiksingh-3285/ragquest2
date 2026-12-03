"""Environment-driven configuration for the RAG backend."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

PROVIDER_DEFAULTS: dict[str, tuple[str, str]] = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-2.5-pro"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
}


def _detect_default_provider() -> str:
    explicit = os.getenv("LLM_PROVIDER", "").strip().lower()
    if explicit in PROVIDER_DEFAULTS:
        return explicit
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    if os.getenv("GROQ_API_KEY"):
        return "groq"
    if os.getenv("OPENROUTER_API_KEY"):
        return "openrouter"
    return "openai"


@dataclass
class Settings:
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    upload_dir: Path = field(init=False)
    index_dir: Path = field(init=False)
    sample_dataset_dir: Path = field(init=False)
    active_dataset_dir: Path = field(init=False)
    max_upload_mb: int = field(init=False)
    cors_origins: list[str] = field(init=False)
    default_provider: str = field(init=False)
    default_base_url: str = field(init=False)
    default_model: str = field(init=False)

    def __post_init__(self) -> None:
        self.upload_dir = self._resolve_path(os.getenv("RAG_UPLOAD_DIR", "./uploads"))
        self.index_dir = self._resolve_path(os.getenv("RAG_INDEX_DIR", "./rag_storage"))
        self.sample_dataset_dir = self._resolve_path(
            os.getenv("RAG_SAMPLE_DATASET_DIR", "./mwi_dataset-main")
        )
        default_ds = os.getenv("RAG_DATASET_DIR", "").strip()
        if default_ds:
            self.active_dataset_dir = self._resolve_path(default_ds)
        else:
            self.active_dataset_dir = self.upload_dir

        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.index_dir.mkdir(parents=True, exist_ok=True)

        try:
            self.max_upload_mb = max(1, int(os.getenv("RAG_MAX_UPLOAD_MB", "25")))
        except ValueError:
            self.max_upload_mb = 25

        raw_origins = os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000",
        )
        self.cors_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]

        self.default_provider = _detect_default_provider()
        preset_url, preset_model = PROVIDER_DEFAULTS[self.default_provider]
        self.default_base_url = os.getenv("LLM_BASE_URL", "").strip() or preset_url
        self.default_model = os.getenv("LLM_MODEL", "").strip() or preset_model

    def _resolve_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = self.root_dir / candidate
        return candidate.resolve()

    def resolve_api_key(self, override_key: str | None = None, provider: str | None = None) -> str:
        if override_key and override_key.strip():
            return override_key.strip()

        prov = (provider or self.default_provider).strip().lower()
        provider_env_map = {
            "openai": "OPENAI_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "groq": "GROQ_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
        }
        specific_var = provider_env_map.get(prov)
        if specific_var and os.getenv(specific_var, "").strip():
            return os.getenv(specific_var, "").strip()

        for env_name in (
            "LLM_API_KEY",
            "OPENAI_API_KEY",
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "OPENROUTER_API_KEY",
        ):
            val = os.getenv(env_name, "").strip()
            if val:
                return val
        return ""

    def has_env_api_key(self) -> bool:
        return bool(self.resolve_api_key())
