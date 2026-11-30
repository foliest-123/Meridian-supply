
import json

from desk.errors import DataError
from desk.rag.policy_retrieval import retrieve_chunks


def load_retrieval_questions(file_path):
    try:
        with open(file_path, "r", encoding="utf-8") as questions_file:
            questions = json.load(questions_file)

    except (OSError, ValueError) as error:
        raise DataError("Could not read retrieval questions: " + str(error))

    if not isinstance(questions, list) or len(questions) == 0:
        raise DataError("Retrieval questions must be a nonempty list")

    seen_ids = set()

    for question in questions:
        if not isinstance(question, dict):
            raise DataError("Each retrieval question must be an object")

        question_id = question.get("id")

        if not isinstance(question_id, str):
            raise DataError("Retrieval question IDs must be unique strings")

        if question_id in seen_ids:
            raise DataError("Retrieval question IDs must be unique strings")

        seen_ids.add(question_id)

        question_text = question.get("question")

        if not isinstance(question_text, str) or question_text.strip() == "":
            raise DataError("Each retrieval question needs question text")

        expected_ids = question.get("expected_chunks")

        if not isinstance(expected_ids, list):
            raise DataError("Expected chunks must be a list")

        for expected_id in expected_ids:
            if not isinstance(expected_id, str):
                raise DataError("Expected chunk IDs must be strings")

        if len(expected_ids) != len(set(expected_ids)):
            raise DataError("Expected chunk IDs must not repeat")

    return questions


def evaluate_retrieval(questions, index_folder):
    measured_questions = 0
    successful_questions = 0

    recall_sum = 0.0
    reciprocal_rank_sum = 0.0

    details = []

    for question in questions:
        retrieved_chunks = retrieve_chunks(question["question"], index_folder)

        retrieved_ids = []

        for chunk in retrieved_chunks:
            retrieved_ids.append(chunk["id"])

        expected_ids = set(question["expected_chunks"])

        detail = {
            "id": question["id"],
            "question": question["question"],
            "expected_chunks": question["expected_chunks"],
            "retrieved_chunks": retrieved_ids,
            "recall_at_4": None,
            "reciprocal_rank": None
        }

        if "conversation_context" in question:
            detail["conversation_context"] = question["conversation_context"]

        if len(expected_ids) > 0:
            measured_questions = measured_questions + 1

            found_count = len(expected_ids.intersection(retrieved_ids))

            recall = found_count / len(expected_ids)
            detail["recall_at_4"] = recall

            reciprocal_rank = 0.0
            rank = 1

            for retrieved_id in retrieved_ids:
                if retrieved_id in expected_ids:
                    reciprocal_rank = 1 / rank
                    successful_questions = successful_questions + 1
                    break

                rank = rank + 1

            detail["reciprocal_rank"] = reciprocal_rank

            recall_sum = recall_sum + recall
            reciprocal_rank_sum = reciprocal_rank_sum + reciprocal_rank

        details.append(detail)

    if measured_questions == 0:
        raise DataError(
            "At least one question needs a known relevant chunk to measure recall"
        )

    hit_at_4 = successful_questions / measured_questions
    mean_recall_at_4 = recall_sum / measured_questions
    mean_reciprocal_rank_at_4 = reciprocal_rank_sum / measured_questions

    return {
        "answerable_questions": measured_questions,
        "hit_at_4": hit_at_4,
        "mean_recall_at_4": mean_recall_at_4,
        "mean_reciprocal_rank_at_4": mean_reciprocal_rank_at_4,
        "details": details
    }
