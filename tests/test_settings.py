import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desk.cli import build_argument_parser
from desk.config import load_config
from desk.errors import ConfigError
from desk.settings import read_settings_file, run_init_command, write_settings_file
from desk.constants import SETTING_NAMES_IN_FILE_ORDER


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.settings_path = str(Path(self.temporary_directory.name) / "settings.env")
        environment_patch = patch.dict(os.environ, {"DESK_SETTINGS_FILE": self.settings_path}, clear=True)
        environment_patch.start()
        self.addCleanup(environment_patch.stop)

    def run_setup(self, answers, api_key=""):
        with patch("builtins.input", side_effect=answers), patch(
            "desk.settings.getpass.getpass", return_value=api_key
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            run_init_command()
        return output.getvalue()

    def test_default_ollama_setup_and_load(self):
        self.assertEqual(build_argument_parser().parse_args(["init"]).command, "init")
        self.run_setup(["", "", ""])
        configuration = load_config()
        self.assertEqual(configuration.provider, "ollama")
        self.assertEqual(configuration.model_name, "llama3.2")

    def test_azure_required_values_and_precedence(self):
        output = self.run_setup(["invalid", "azure", "my-model", "", "https://example.test"], "secret")
        self.assertNotIn("secret", output)
        configuration = load_config()
        self.assertEqual(configuration.api_key, "secret")
        self.assertEqual(configuration.base_url, "https://example.test")
        with patch.dict(os.environ, {"DESK_MODEL": "environment-model"}):
            self.assertEqual(load_config().model_name, "environment-model")
            self.assertEqual(load_config(model_override="flag-model").model_name, "flag-model")

    def test_bedrock_setup(self):
        self.run_setup(["bedrock", "custom-model", "ap-south-1"])
        configuration = load_config()
        self.assertEqual(configuration.aws_region, "ap-south-1")
        self.assertEqual(configuration.model_name, "custom-model")

    def test_declining_replacement_keeps_file(self):
        self.run_setup(["", "", ""])
        original_content = Path(self.settings_path).read_bytes()
        self.run_setup(["n"])
        self.assertEqual(Path(self.settings_path).read_bytes(), original_content)

    def test_switching_provider_drops_old_credentials(self):
        self.run_setup(["azure", "azure-model", "https://example.test"], "secret")
        self.run_setup(["y", "ollama", "", ""])
        configuration = load_config()
        self.assertEqual(configuration.model_name, "llama3.2")
        self.assertEqual(configuration.api_key, "")
        self.assertEqual(configuration.base_url, "http://localhost:11434")

    def test_provider_override_does_not_reuse_saved_azure_url(self):
        self.run_setup(["azure", "azure-model", "https://example.test"], "secret")
        configuration = load_config(provider_override="ollama")
        self.assertIsNone(configuration.base_url)
        self.assertEqual(configuration.model_name, "llama3.2")
        self.assertEqual(configuration.api_key, "")
        with patch.dict(os.environ, {"DESK_PROVIDER": "ollama"}):
            self.assertIsNone(load_config().base_url)

    def test_ollama_init_displays_local_default_after_azure(self):
        self.run_setup(["azure", "azure-model", "https://example.test"], "secret")
        with patch("builtins.input", side_effect=["y", "ollama", "", ""]) as read_input, contextlib.redirect_stdout(io.StringIO()):
            run_init_command()
        self.assertEqual(read_input.call_args.args[0], "Base URL [http://localhost:11434]: ")
        self.assertEqual(load_config().base_url, "http://localhost:11434")

    def test_azure_environment_url_with_ollama_reports_configuration_error(self):
        self.run_setup(["", "", ""])
        with patch.dict(os.environ, {"DESK_BASE_URL": "https://example.services.ai.azure.com/openai/v1"}):
            with self.assertRaisesRegex(ConfigError, "Ollama is selected"):
                load_config()

    def test_custom_ollama_environment_url_is_supported(self):
        with patch.dict(os.environ, {"DESK_BASE_URL": "http://ollama-server:11434"}):
            self.assertEqual(load_config().base_url, "http://ollama-server:11434")

    def test_round_trip_and_reject_multiline_before_overwrite(self):
        settings = {"DESK_MODEL": 'model=with#characters"'}
        write_settings_file(self.settings_path, settings, SETTING_NAMES_IN_FILE_ORDER)
        self.assertEqual(read_settings_file(self.settings_path), settings)
        with self.assertRaises(ConfigError):
            write_settings_file(self.settings_path, {"DESK_MODEL": "bad\nvalue"}, SETTING_NAMES_IN_FILE_ORDER)
        self.assertEqual(read_settings_file(self.settings_path), settings)

    def test_missing_file_uses_defaults(self):
        self.assertEqual(load_config().provider, "ollama")


if __name__ == "__main__":
    unittest.main()
