import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from desk.constants import CANONICAL_UNITS, ISO_DATE_PATTERN


Intent = Literal["order", "status", "complaint", "return", "other"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Customer(StrictModel):
    name: str | None
    email: str | None
    company: str | None

    @field_validator("name", "email", "company")
    @classmethod
    def reject_blank_text(cls, value):
        if value is not None and value.strip() == "":
            raise ValueError("Use null for unknown customer details")
        return value


class LineItem(StrictModel):
    sku: str | None
    description: str | None
    quantity: float = Field(description="Positive numeric quantity; a dozen means 12.")
    unit: str | None = Field(description="Lowercase singular canonical unit, or null if unknown.")

    @field_validator("quantity")
    @classmethod
    def require_positive_quantity(cls, value):
        if value <= 0:
            raise ValueError("Quantity must be greater than zero")
        return value

    @field_validator("unit")
    @classmethod
    def require_canonical_unit(cls, value):
        if value is not None and value not in CANONICAL_UNITS:
            raise ValueError("Unit must be null or one of: " + ", ".join(CANONICAL_UNITS))
        return value

    @model_validator(mode="after")
    def require_product_identity(self):
        if self.sku is not None and self.sku.strip() == "":
            raise ValueError("Use null instead of a blank SKU")
        if self.description is not None and self.description.strip() == "":
            raise ValueError("Use null instead of a blank description")
        if self.sku is None and self.description is None:
            raise ValueError("A line item needs a SKU or description")
        return self


class OrderRequest(StrictModel):
    customer: Customer
    intent: Intent = Field(description="Primary intent: the action the sender asks for first.")
    secondary_intents: list[Intent] = Field(
        description="Additional intents, without duplicates or the primary intent."
    )
    line_items: list[LineItem]
    requested_date: str | None = Field(
        description="YYYY-MM-DD; relative dates need an explicit sent date, otherwise null."
    )
    urgency: Literal["low", "normal", "high", "urgent"]
    confidence: float = Field(description="Confidence in the complete extraction from 0 to 1.")

    @field_validator("requested_date")
    @classmethod
    def require_iso_date(cls, value):
        if value is not None:
            if re.fullmatch(ISO_DATE_PATTERN, value) is None:
                raise ValueError("Date must use YYYY-MM-DD")
            datetime.date.fromisoformat(value)
        return value

    @field_validator("confidence")
    @classmethod
    def require_confidence_range(cls, value):
        if value < 0 or value > 1:
            raise ValueError("Confidence must be between 0 and 1")
        return value

    @model_validator(mode="after")
    def require_distinct_intents(self):
        seen_intents = [self.intent]
        for secondary_intent in self.secondary_intents:
            if secondary_intent in seen_intents:
                raise ValueError("Secondary intents must be unique and exclude the primary intent")
            seen_intents.append(secondary_intent)
        return self
