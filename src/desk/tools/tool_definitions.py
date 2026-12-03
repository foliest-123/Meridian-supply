from desk.constants import TOOL_DESCRIPTIONS, CALCULATOR_EXPRESSION_LIMIT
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


def get_argument_models():
    return {
        "check_stock": StockArguments,
        "get_order": OrderArguments,
        "search_catalog": CatalogArguments,
        "calculate": CalculationArguments,
        "search_policies": PolicyArguments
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
