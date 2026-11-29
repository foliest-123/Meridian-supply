
import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from desk.constants import CANONICAL_UNITS, ISO_DATE_PATTERN


Intent = Literal["order", "status", "complaint", "return", "other"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


def validate_non_blank_text(value, field_name):
    if value is not None and value.strip() == "":
        raise ValueError(f"Use null instead of a blank {field_name}")

    return value


def validate_positive_quantity(quantity):
    if quantity <= 0:
        raise ValueError("Quantity must be greater than zero")

    return quantity


def validate_canonical_unit(unit):
    if unit is not None and unit not in CANONICAL_UNITS:
        allowed_units = ", ".join(CANONICAL_UNITS)
        raise ValueError(f"Unit must be null or one of: {allowed_units}")

    return unit


def validate_product_identity(sku, description):
    if sku is None and description is None:
        raise ValueError("A line item needs a SKU or description")


def validate_iso_date(date_value):
    if date_value is None:
        return date_value

    if re.fullmatch(ISO_DATE_PATTERN, date_value) is None:
        raise ValueError("Date must use YYYY-MM-DD")

    datetime.date.fromisoformat(date_value)

    return date_value


def validate_confidence(confidence):
    if confidence < 0 or confidence > 1:
        raise ValueError("Confidence must be between 0 and 1")

    return confidence


def validate_distinct_intents(primary_intent, secondary_intents):
    seen_intents = [primary_intent]

    for secondary_intent in secondary_intents:
        if secondary_intent in seen_intents:
            raise ValueError("Secondary intents must be unique and exclude the primary intent")

        seen_intents.append(secondary_intent)


class Customer(StrictModel):
    name: str | None
    email: str | None
    company: str | None

    @field_validator("name", "email", "company")
    @classmethod
    def validate_customer_details(cls, value):
        return validate_non_blank_text(value, "customer detail")


class LineItem(StrictModel):
    sku: str | None = Field(
        description="Product SKU explicitly supplied in the email, otherwise null. Never an order, RMA, quote number, or description."
    )
    description: str | None
    quantity: float = Field(
        description="Positive numeric quantity; a dozen means 12."
    )
    unit: str | None = Field(
        description="Lowercase singular canonical unit, or null if unknown."
    )

    @field_validator("quantity")
    @classmethod
    def validate_quantity(cls, value):
        return validate_positive_quantity(value)

    @field_validator("unit")
    @classmethod
    def validate_unit(cls, value):
        return validate_canonical_unit(value)

    @model_validator(mode="after")
    def validate_line_item(self):
        validate_non_blank_text(self.sku, "SKU")
        validate_non_blank_text(self.description, "description")

        validate_product_identity(
            self.sku,
            self.description
        )

        return self


class OrderRequest(StrictModel):
    customer: Customer

    intent: Intent = Field(description="Primary intent: the action the sender asks for first.")

    secondary_intents: list[Intent] = Field(description="Additional intents, " \
                                            "without duplicates or the primary intent.")

    line_items: list[LineItem]
    requested_date: str | None = Field(description="YYYY-MM-DD; relative dates need an explicit sent date," \
                                       "otherwise null.")
    urgency: Literal["low", "normal", "high", "urgent"]
    confidence: float = Field(description="Confidence in the complete extraction from 0 to 1.")

    @field_validator("requested_date")
    @classmethod
    def validate_requested_date(cls, value):
        return validate_iso_date(value)

    @field_validator("confidence")
    @classmethod
    def validate_confidence_score(cls, value):
        return validate_confidence(value)

    @model_validator(mode="after")
    def validate_intents(self):
        validate_distinct_intents(self.intent, self.secondary_intents)
        return self


def make_provider_schema(schema_node=None):

    if schema_node is None:
        schema_node = OrderRequest.model_json_schema()

    if isinstance(schema_node, list):
        converted_items = []

        for item in schema_node:
            converted_items.append(make_provider_schema(item))

        return converted_items

    if not isinstance(schema_node, dict):
        return schema_node

    converted_schema = {}

    ignored_keywords = ["title", "default", "minimum", "maximum",
                        "exclusiveMinimum", "exclusiveMaximum", "format",
                        "pattern"]

    for keyword, keyword_value in schema_node.items():

        if keyword in ignored_keywords:
            continue

        converted_schema[keyword] = make_provider_schema(keyword_value)

    if converted_schema.get("type") == "object":

        converted_schema["additionalProperties"] = False

        properties = converted_schema.get("properties", {})

        # Require every property because the provider expects all fields.
        converted_schema["required"] = list(properties.keys())

    return converted_schema
