import calendar
import datetime
import re

from desk.errors import DataError


def temporal_intent(question):
    lowered = question.casefold()
    comparison = re.search(r"changed|difference|original|older|compared|versus|both|two polic", lowered) is not None
    reference_date = datetime.date.today().isoformat()
    explicit_date = re.search(r"\b\d{4}-\d{2}-\d{2}\b", lowered)
    if explicit_date is not None:
        try:
            reference_date = datetime.date.fromisoformat(explicit_date.group()).isoformat()
        except ValueError as date_error:
            raise DataError("Invalid date in the question: " + str(date_error))
    else:
        for month_number in range(1, 13):
            month_name = calendar.month_name[month_number].casefold()
            month_match = re.search(r"\b" + month_name + r"\s+(\d{4})\b", lowered)
            if month_match is not None:
                try:
                    reference_date = datetime.date(int(month_match.group(1)), month_number, 1).isoformat()
                except ValueError as date_error:
                    raise DataError("Invalid date in the question: " + str(date_error))
                break
    return {"comparison": comparison, "date": reference_date}


def replacement_scope(chunk, question):
    section = chunk.get("section", "Full document").casefold()
    if "standard returns" in section:
        return "standard_returns"
    if section == "full document" and re.search(r"window|restocking|fee|bulk.*return|return.*bulk", question.casefold()) is not None:
        return "standard_returns"
    return None


def prefer_current_versions(candidates, all_chunks, question):
    intent = temporal_intent(question)
    eligible = []
    decisions = []
    for chunk in candidates:
        date = chunk.get("effective_date")
        if date is not None and date > intent["date"] and not intent["comparison"]:
            decisions.append({"id": chunk["id"], "reason": "not effective at reference date"})
            continue
        eligible.append(chunk)
    if intent["comparison"]:
        return {"chunks": eligible, "decisions": decisions, "intent": intent}
    results = []
    seen_ids = set()
    for chunk in eligible:
        replacement = chunk
        scope = replacement_scope(chunk, question)
        if chunk.get("family") == "returns" and scope == "standard_returns":
            for alternative in all_chunks:
                if alternative.get("family") != "returns" or replacement_scope(alternative, question) != scope:
                    continue
                date = alternative.get("effective_date")
                if date is not None and date <= intent["date"]:
                    replacement_date = replacement.get("effective_date")
                    if replacement_date is None or date > replacement_date:
                        replacement = dict(alternative)
                        replacement["metadata_preferred"] = True
            if replacement["id"] != chunk["id"]:
                decisions.append({"id": chunk["id"], "replacement": replacement["id"], "reason": "newer applicable standard-returns section"})
        if replacement["id"] not in seen_ids:
            results.append(replacement)
            seen_ids.add(replacement["id"])
    return {"chunks": results, "decisions": decisions, "intent": intent}
