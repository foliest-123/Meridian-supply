import sys

from desk.client import ask_with_history
from desk.conversation import Conversation
from desk.display import build_footer_text, print_retry_notice
from desk.errors import DeskError
from desk.retry import call_with_retry

USER_PROMPT = "you> "
ASSISTANT_PROMPT = "desk> "
EXIT_COMMAND = "/exit"


def run_chat_loop(config, read_input_function=input, ask_function=ask_with_history):
    conversation = Conversation()
    print("Desk chat. Type " + EXIT_COMMAND + " to quit.")

    while True:
        try:
            user_text = read_input_function(USER_PROMPT)
        except (EOFError, KeyboardInterrupt):
            print()
            break

        user_text = user_text.strip()
        if user_text == "":
            continue
        if user_text == EXIT_COMMAND:
            break

        conversation.add_user_message(user_text)
        messages_to_send = conversation.get_messages()

        def make_one_request():
            return ask_function(config, messages_to_send)

        try:
            result = call_with_retry(make_one_request, notify_function=print_retry_notice)
        except DeskError as desk_error:
            print("Error: " + str(desk_error), file=sys.stderr)
            conversation.remove_last_message()
            continue

        conversation.add_assistant_message(result.answer_text)
        print(ASSISTANT_PROMPT + result.answer_text)
        print(build_footer_text(config, result), file=sys.stderr)