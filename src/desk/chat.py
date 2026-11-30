import sys
import time

from desk.client import stream_chat
from desk.constants import CHAT_ASSISTANT_PROMPT, CHAT_EXIT_COMMAND, CHAT_HELP, \
                           CHAT_USER_PROMPT, MAXIMUM_ATTEMPTS
from desk.conversation import Conversation
from desk.display import build_footer_text, print_retry_notice
from desk.errors import DeskError
from desk.retry import calculate_wait_seconds, is_retryable
from desk.sessions import load_session, save_session



def handle_session_command(user_text, conversation):
    command_parts = user_text.split(maxsplit=1)
    command = command_parts[0]

    if command == "/reset":
        if len(command_parts) > 1:
            print("Usage: /reset")
            return

        conversation.reset()
        print("Conversation and token totals reset.")
        return

    if command not in ["/save", "/load"]:
        print(CHAT_HELP)
        return

    if len(command_parts) < 2:
        print("Usage: " + command + " <name>")
        return

    session_name = command_parts[1].strip()

    if command == "/save":
        output_path = save_session(session_name, conversation)

        print("Saved session to " + output_path)
        return

    session = load_session(session_name)

    conversation.messages = session["messages"]
    conversation.input_tokens = session["input_tokens"]
    conversation.output_tokens = session["output_tokens"]

    print(
        "Loaded session " + session_name
        + ". History will be trimmed to the token limit before the next request."
    )



def read_chat_response(config, messages, stream_function):
    for attempt_number in range(1, MAXIMUM_ATTEMPTS + 1):
        result = None
        started_output = False
        last_text = ""

        events = stream_function(config, messages)

        try:
            for event in events:
                if event["type"] == "text":
                    text = event["text"]

                    if not text:
                        continue

                    if not started_output:
                        print(CHAT_ASSISTANT_PROMPT, end="", flush=True)

                    started_output = True
                    last_text = text

                    print(text, end="", flush=True)

                elif event["type"] == "result":
                    result = event["result"]

            if result is None:
                raise DeskError(
                    "The response did not complete with a nonempty answer."
                )

            if not result.answer_text.strip():
                raise DeskError(
                    "The response did not complete with a nonempty answer."
                )

        except DeskError as error:
            if started_output:
                print()

                raise DeskError(
                    "Response interrupted; partial output was not saved. "
                    + str(error)
                )

            if not is_retryable(error):
                raise

            if attempt_number == MAXIMUM_ATTEMPTS:
                raise

            wait_seconds = calculate_wait_seconds(attempt_number, error)

            print_retry_notice(attempt_number, wait_seconds, error)

            time.sleep(wait_seconds)
            continue

        finally:
            events.close()

        if started_output and not last_text.endswith("\n"):
            print()

        return result



def print_token_totals(conversation, result):
    turn_tokens = result.input_tokens + result.output_tokens
    session_tokens = conversation.input_tokens + conversation.output_tokens
    print(
        "Turn tokens: " + str(turn_tokens)
        + " | session input: " + str(conversation.input_tokens)
        + " | session output: " + str(conversation.output_tokens)
        + " | session total: " + str(session_tokens),
        file=sys.stderr,
    )


def run_chat_loop(config, stream_function=stream_chat):
    conversation = Conversation()
    print(CHAT_HELP)
    while True:
        try:
            user_text = input(CHAT_USER_PROMPT).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if user_text == "":
            continue
        if user_text == CHAT_EXIT_COMMAND:
            break
        if user_text.startswith("/"):
            try:
                handle_session_command(user_text, conversation)
            except DeskError as command_error:
                print("Error: " + str(command_error), file=sys.stderr)
            continue
        candidate = Conversation()
        candidate.messages = conversation.get_messages()
        candidate.input_tokens = conversation.input_tokens
        candidate.output_tokens = conversation.output_tokens
        candidate.add_user_message(user_text)
        try:
            removed_turns = candidate.trim_history()
            if removed_turns > 0:
                print("Dropped " + str(removed_turns) + " oldest turns from request history.", file=sys.stderr)
            result = read_chat_response(config, candidate.get_messages(), stream_function)
        except KeyboardInterrupt:
            print("\nResponse cancelled; partial output was not saved.", file=sys.stderr)
            break
        except DeskError as request_error:
            print("Error: " + str(request_error), file=sys.stderr)
            print("Token totals include completed responses only; usage for this failed request is unavailable.", file=sys.stderr)
            continue
        candidate.add_assistant_message(result.answer_text)
        candidate.record_usage(result)
        removed_turns = candidate.trim_history()
        if removed_turns > 0:
            print("Dropped " + str(removed_turns) + " oldest turns from retained history.", file=sys.stderr)
        conversation = candidate
        print(build_footer_text(config, result), file=sys.stderr)
        print_token_totals(conversation, result)
