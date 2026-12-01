import json
from pathlib import Path
import tempfile
import unittest

from gpt_g1.api import load_settings


class ApiConfigTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.key = "unit-test-secret-value"
        (self.home / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": self.key}))
        (self.home / "config.toml").write_text('model = "gt-6-as-a"\nmodel_provider = "custom"\n[model_providers.custom]\nbase_url = "https://example.test/v1"\nwire_api = "responses"\nrequires_openai_auth = true\n')

    def tearDown(self):
        self.temp.cleanup()

    def test_codex_api_key_without_environment_key(self):
        settings = load_settings(codex_home=self.home, environ={})
        self.assertEqual(settings.model, "gt-6-as-a")
        self.assertEqual(settings.api_key, self.key)
        self.assertNotIn(self.key, repr(settings))
        self.assertNotIn(self.key, json.dumps(settings.summary()))

    def test_missing_named_provider_never_falls_back(self):
        (self.home / "config.toml").write_text('model="gt-6-as-a"\nmodel_provider="missing"\n')
        with self.assertRaisesRegex(ValueError, "provider does not exist"):
            load_settings(codex_home=self.home, environ={})

    def test_missing_provider_env_key_does_not_use_other_credential(self):
        with (self.home / "config.toml").open("a") as f:
            f.write('env_key="CUSTOM_KEY"\n')
        with self.assertRaisesRegex(ValueError, "credential is missing"):
            load_settings(codex_home=self.home, environ={})

    def test_oauth_is_not_repurposed_as_api_key(self):
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"access_token": "test-oauth-token"}}))
        with self.assertRaisesRegex(ValueError, "no reusable API key"):
            load_settings(codex_home=self.home, environ={})

    def test_environment_source_is_explicit(self):
        settings = load_settings("env", environ={"OPENAI_API_KEY": self.key, "OPENAI_MODEL": "test-model", "OPENAI_BASE_URL": "https://api.example.test/v1"})
        self.assertEqual(settings.model, "test-model")
        self.assertEqual(settings.source, "environment")


if __name__ == "__main__":
    unittest.main()
