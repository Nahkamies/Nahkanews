from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from pipeline.settings import Settings


class SettingsTests(unittest.TestCase):
    def test_defaults_use_deepseek_flash_without_thinking_mode(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env()
        self.assertEqual(settings.base_url, "https://api.deepseek.com")
        self.assertEqual(settings.model, "deepseek-flash")
        self.assertEqual(settings.api_key, "")

    def test_reads_deepseek_secret_and_generic_overrides(self) -> None:
        with patch.dict(
            os.environ,
            {
                "DEEPSEEK_API_KEY": "sk-test",
                "NAHKANEWS_MODEL": "deepseek-v4-pro",
                "NAHKANEWS_API_BASE": "https://gateway.example/v1",
            },
            clear=True,
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.api_key, "sk-test")
        self.assertEqual(settings.model, "deepseek-v4-pro")
        self.assertEqual(settings.base_url, "https://gateway.example/v1")

    def test_generic_api_key_wins_over_provider_aliases(self) -> None:
        with patch.dict(
            os.environ,
            {
                "NAHKANEWS_API_KEY": "generic-key",
                "DEEPSEEK_API_KEY": "deepseek-key",
                "NVIDIA_API_KEY": "nvidia-key",
            },
            clear=True,
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.api_key, "generic-key")

    def test_legacy_nvidia_variables_still_work(self) -> None:
        with patch.dict(
            os.environ,
            {
                "NVIDIA_API_KEY": "nvidia-key",
                "NIM_MODEL": "z-ai/glm-5.3-flash",
                "NIM_BASE_URL": "https://integrate.api.nvidia.com/v1",
            },
            clear=True,
        ):
            settings = Settings.from_env()
        self.assertEqual(settings.api_key, "nvidia-key")
        self.assertEqual(settings.model, "z-ai/glm-5.3-flash")
        self.assertEqual(settings.base_url, "https://integrate.api.nvidia.com/v1")


if __name__ == "__main__":
    unittest.main()
