class Conversation(object):
    def __init__(self):
        self.messages = []

    def add_user_message(self, message_text):
        self.messages.append({"role": "user", "content": message_text})

    def add_assistant_message(self, message_text):
        self.messages.append({"role": "assistant", "content": message_text})

    def remove_last_message(self):
        if len(self.messages) > 0:
            self.messages.pop()

    def reset(self):
        self.messages = []

    def get_messages(self):
        copied_messages = []
        for message in self.messages:
            copied_messages.append(message)
        return copied_messages