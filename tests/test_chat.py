import contextlib
import io
import unittest
from unittest.mock import Mock, patch

from desk.chat import run_chat_loop
from desk.cli import build_argument_parser, main
from desk.client import Result, ask_model, ask_with_history
from desk.config import Config
from desk.errors import ApiError


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.configuration = Config("ollama", "test-model")
        self.result = Result("answer", 1, 2, 0.1)

    def run_conversation(self, inputs, request):
        output = io.StringIO()
        errors = io.StringIO()
        def stream_response(configuration, messages):
            result = request(configuration, messages)
            yield {"type": "text", "text": result.answer_text}
            yield {"type": "result", "result": result}
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            with patch("builtins.input", side_effect=inputs), patch("desk.conversation.count_message_tokens", return_value=0):
                run_chat_loop(self.configuration, stream_function=stream_response)
        return output.getvalue(), errors.getvalue()

    def test_history_contains_previous_questions_and_answers(self):
        request = Mock(return_value=self.result)
        output, errors = self.run_conversation(["first", "second", "/exit"], request)
        self.assertEqual(request.call_args_list[0].args[1], [
            {"role": "user", "content": "first"},
        ])
        self.assertEqual(request.call_args_list[1].args[1], [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": "second"},
        ])
        self.assertIn("desk> answer", output)
        self.assertIn("input tokens: 1", errors)

    def test_failed_question_is_removed_and_chat_continues(self):
        request = Mock(side_effect=[self.result, ApiError("denied", status_code=400), self.result])
        output, errors = self.run_conversation(["first", "failed", "next", "/exit"], request)
        self.assertEqual(request.call_args_list[2].args[1], [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": "next"},
        ])
        self.assertIn("Error: denied", errors)

    def test_blank_input_and_clean_exit(self):
        for exit_input in ["/exit", EOFError(), KeyboardInterrupt()]:
            request = Mock()
            self.run_conversation(["  ", exit_input], request)
            request.assert_not_called()

    def test_chat_cli_loads_settings_and_options(self):
        arguments = build_argument_parser().parse_args(["chat", "--temperature", "0.4"])
        self.assertEqual(arguments.temperature, 0.4)
        with patch("sys.argv", ["desk", "chat", "--model", "test-model"]), patch(
            "desk.cli.load_config", return_value=self.configuration
        ) as load_configuration, patch("desk.cli.run_chat_loop") as chat_loop:
            main()
        load_configuration.assert_called_once_with(
            model_override="test-model", provider_override=None, temperature_override=None
        )
        chat_loop.assert_called_once()
        self.assertIs(chat_loop.call_args.args[0], self.configuration)
        self.assertTrue(callable(chat_loop.call_args.kwargs["stream_function"]))

    def test_ask_still_sends_only_one_question(self):
        with patch("desk.client.ask_with_history", return_value=self.result) as request:
            self.assertIs(ask_model(self.configuration, "hello"), self.result)
        request.assert_called_once_with(self.configuration, [{"role": "user", "content": "hello"}])

    def test_each_provider_receives_conversation_history(self):
        messages = [{"role": "user", "content": "first"},
                    {"role": "assistant", "content": "answer"},
                    {"role": "user", "content": "second"}]
        for provider in ["ollama", "azure", "bedrock"]:
            configuration = Config(provider, "test-model", api_key="test", base_url="https://example.test")
            if provider == "bedrock":
                with patch("desk.client.ask_bedrock", return_value=self.result) as request:
                    ask_with_history(configuration, messages)
                request.assert_called_once_with(configuration, messages)
            else:
                with patch("desk.client.send_request") as request:
                    request.return_value.status_code = 200
                    request.return_value.json.return_value = {}
                    ask_with_history(configuration, messages)
                request_body = request.call_args.args[1].body
                if provider == "ollama":
                    self.assertEqual(request_body["messages"][1:], messages)
                else:
                    self.assertEqual(request_body["input"], messages)


if __name__ == "__main__":
    unittest.main()
