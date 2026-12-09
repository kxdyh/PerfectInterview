from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PerfectInterview API"
    app_host: str = "0.0.0.0"
    app_port: int = 3001
    app_allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000,null"
    app_allowed_origin_regex: str = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^null$"
    dashscope_api_key: str = ""
    dashscope_workspace_id: str = Field(default="", pattern=r"^[a-zA-Z0-9-]*$")
    dashscope_base_url: str = ""
    dashscope_chat_model: str = "qwen-plus"
    dashscope_evaluation_model: str = "qwen3.7-plus"
    dashscope_ocr_model: str = "qwen3.5-ocr"
    dashscope_realtime_url: str = ""
    dashscope_realtime_model: str = "qwen-audio-3.1-realtime-plus"
    dashscope_realtime_voice: str = ""
    interview_bank_path: Path = PROJECT_ROOT / "data" / "interview-bank.sqlite3"
    interview_session_path: Path = PROJECT_ROOT / "data" / "interview-sessions.sqlite3"

    @property
    def dashscope_host(self) -> str:
        if self.dashscope_workspace_id:
            return f"{self.dashscope_workspace_id}.cn-beijing.maas.aliyuncs.com"
        return "dashscope.aliyuncs.com"

    @property
    def chat_endpoint(self) -> str:
        return self.dashscope_base_url or f"https://{self.dashscope_host}/compatible-mode/v1"

    @property
    def realtime_endpoint(self) -> str:
        return self.dashscope_realtime_url or f"wss://{self.dashscope_host}/api-ws/v1/realtime"

    @property
    def realtime_voice(self) -> str:
        if self.dashscope_realtime_voice:
            return self.dashscope_realtime_voice
        if self.dashscope_realtime_model.startswith("qwen-audio-3.1-"):
            return "longanqian_v3.1"
        if self.dashscope_realtime_model.startswith("qwen-audio-"):
            return "longanqian"
        return "Ethan"


settings = Settings()
