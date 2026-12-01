
import json
import re

from desk.constants import CHAT_ANSWERABLE_PATTERN, CHAT_CLAIMS_ARRAY_PATTERN
from desk.errors import DeskError


def skip_whitespace(text, position):
    while position < len(text):
        if not text[position].isspace():
            break

        position = position + 1

    return position


def read_string_prefix(text, start):
    position = start + 1
    complete = False

    while position < len(text):
        character = text[position]

        if character == '"':
            complete = True
            break

        if character == "\\":
            if position + 1 >= len(text):
                break

            escape_length = 2

            if text[position + 1] == "u":
                escape_length = 6

            if position + escape_length > len(text):
                break

            position = position + escape_length
        else:
            position = position + 1

    try:
        value = json.loads('"' + text[start + 1:position] + '"')
    except ValueError as error:
        raise DeskError("Invalid streamed claim string: " + str(error))

    if value and 0xD800 <= ord(value[-1]) <= 0xDBFF:
        value = value[:-1]

    end_position = position

    if complete:
        end_position = end_position + 1

    return {
        "value": value,
        "complete": complete,
        "end": end_position
    }


def read_claim_prefix(text):
    values = {}
    position = 1
    decoder = json.JSONDecoder()

    while position < len(text):
        position = skip_whitespace(text, position)

        if position >= len(text):
            break

        if text[position] == "}":
            return {
                "values": values,
                "complete": True,
                "end": position + 1
            }

        try:
            decoded_key = decoder.raw_decode(text, position)
        except ValueError:
            break

        field_name = decoded_key[0]

        if not isinstance(field_name, str):
            raise DeskError("A streamed claim field name was not text.")

        position = skip_whitespace(text, decoded_key[1])

        if position >= len(text):
            break

        if text[position] != ":":
            raise DeskError("A streamed claim field was missing a colon.")

        position = skip_whitespace(text, position + 1)

        if position >= len(text):
            break

        if text[position] != '"':
            raise DeskError("Streamed claim values must be strings.")

        parsed_string = read_string_prefix(text, position)

        if parsed_string["complete"] or field_name == "text":
            values[field_name] = parsed_string["value"]

        if not parsed_string["complete"]:
            break

        position = skip_whitespace(text, parsed_string["end"])

        if position >= len(text):
            break

        if text[position] == ",":
            position = position + 1
        elif text[position] != "}":
            raise DeskError("A streamed claim contains invalid JSON.")

    return {
        "values": values,
        "complete": False,
        "end": position
    }


class ClaimStream(object):

    def __init__(self):
        self.buffer = ""
        self.position = None

    def feed(self, delta_text):
        self.buffer = self.buffer + delta_text
        updates = []

        if self.position is None:
            answerable_match = re.search(CHAT_ANSWERABLE_PATTERN, self.buffer)

            if answerable_match is None:
                return updates

            array_match = re.search(CHAT_CLAIMS_ARRAY_PATTERN, self.buffer)

            if array_match is None:
                return updates

            self.position = array_match.end()

        while self.position < len(self.buffer):

            while self.position < len(self.buffer):
                if self.buffer[self.position] not in " ,\n\r\t":
                    break

                self.position = self.position + 1

            if self.position >= len(self.buffer):
                break

            if self.buffer[self.position] == "]":
                break

            if self.buffer[self.position] != "{":
                raise DeskError("The streamed claims array is invalid.")

            claim_text = self.buffer[self.position:]
            parsed_claim = read_claim_prefix(claim_text)

            updates.append(parsed_claim)

            if not parsed_claim["complete"]:
                break

            self.position = self.position + parsed_claim["end"]

        return updates
