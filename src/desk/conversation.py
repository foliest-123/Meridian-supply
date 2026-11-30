from desk.constants import CHAT_HISTORY_TOKEN_LIMIT
from desk.errors import ConfigError
from desk.tokenization import count_message_tokens


class Conversation(object):
    def __init__(self):
        self.messages = []
        self.input_tokens = 0
        self.output_tokens = 0

    def add_user_message(self, message_text):
        self.messages.append({"role": "user", "content": message_text})

    def add_assistant_message(self, message_text):
        self.messages.append({"role": "assistant", "content": message_text})

    def remove_last_message(self):
        if len(self.messages) > 0:
            self.messages.pop()

    def reset(self):
        self.messages = []
        self.input_tokens = 0
        self.output_tokens = 0

    def get_messages(self):
        copied_messages = []
        for message in self.messages:
            copied_messages.append(dict(message))
        return copied_messages

    def trim_history(self):
        removed_turns = 0
        while count_message_tokens(self.messages) > CHAT_HISTORY_TOKEN_LIMIT:
            if len(self.messages) <= 1:
                raise ConfigError("Your latest message exceeds the chat history token limit. Please shorten it.")
            self.messages = self.messages[2:]
            removed_turns = removed_turns + 1
        return removed_turns

    def record_usage(self, result):
        self.input_tokens = self.input_tokens + result.input_tokens
        self.output_tokens = self.output_tokens + result.output_tokens
