from desk.constants import TOOL_DESCRIPTIONS, CALCULATOR_EXPRESSION_LIMIT, AGENT_DRAFT_BODY_LIMIT, AGENT_ORDER_PAGE_SIZE
from pydantic import BaseModel, ConfigDict, Field


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class StockArguments(ToolArguments):
    sku: str = Field(min_length=1, max_length=100)


class OrderArguments(ToolArguments):
    order_id: str = Field(min_length=1, max_length=100)


class CatalogFilters(ToolArguments):
    category: str | None = None
    minimum_price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    maximum_price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    in_stock: bool | None = None


class CatalogArguments(ToolArguments):
    query: str = Field(min_length=1, max_length=500)
    filters: CatalogFilters = Field(default_factory=CatalogFilters)


class CalculationArguments(ToolArguments):
    expression: str = Field(min_length=1, max_length=CALCULATOR_EXPRESSION_LIMIT)


class PolicyArguments(ToolArguments):
    query: str = Field(min_length=1, max_length=1000)


class OrderSearchArguments(ToolArguments):
    customer: str = Field(min_length=1, max_length=200)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=AGENT_ORDER_PAGE_SIZE, ge=1, le=20)
    include_closed: bool = False
    delay_more_than_days: int | None = Field(default=None, ge=0, le=3650)
    dispatch_target_business_days: int | None = Field(default=None, ge=0, le=365)
    reference_date: str | None = None


class EmailDraftArguments(ToolArguments):
    to: str = Field(min_length=1, max_length=320)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=AGENT_DRAFT_BODY_LIMIT)


def get_argument_models():
    return {
        "check_stock": StockArguments,
        "get_order": OrderArguments,
        "search_catalog": CatalogArguments,
        "calculate": CalculationArguments,
        "search_policies": PolicyArguments,
        "search_orders": OrderSearchArguments,
        "draft_email": EmailDraftArguments
    }

def describe_tools():
    descriptions = []
    argument_models = get_argument_models()
    for name in argument_models:
        descriptions.append({
            "name": name,
            "description": TOOL_DESCRIPTIONS[name],
            "parameters": argument_models[name].model_json_schema()
        })
    return descriptions
