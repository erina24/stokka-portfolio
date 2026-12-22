"""環境変数を読む。実際の値をエラーやログに含めない。"""

import os


def require_env(name: str) -> str:
    value = os.getenv(name)
    if value is None or not value.strip():
        raise RuntimeError(f"{name} を環境変数に設定してください")
    return value
