import ast
import csv
import json
import sqlite3
from decimal import Decimal, localcontext
from pathlib import Path

from desk.constants import CALCULATOR_EXPRESSION_LIMIT, CALCULATOR_NODE_LIMIT, \
                           CALCULATOR_PRECISION, CALCULATOR_MAXIMUM_VALUE, ORDERS_DATABASE_PARTS, \
                           CATALOG_RESULT_LIMIT, RAG_CATALOG_FILE_PARTS

from desk.rag.retrieval.search_pipeline import retrieve_with_details


def read_products():
    products = []

    with open(Path(*RAG_CATALOG_FILE_PARTS), encoding="utf-8-sig", newline="") as catalog_file:
        for row in csv.DictReader(catalog_file):
            products.append({
                "sku": row["sku"].strip(),
                "name": row["name"].strip(),
                "category": row["category"].strip(),
                "unit_price": str(Decimal(row["unit_price"])),
                "stock": int(row["stock"]),
                "specs": row["specs"].strip()
            })

    return products


def check_stock(sku):
    for product in read_products():
        if product["sku"] == sku.strip():
            return {
                "source": str(Path(*RAG_CATALOG_FILE_PARTS)),
                "stock_type": "local catalog snapshot",
                "product": product
            }

    raise LookupError("Unknown product SKU: " + sku)


def get_order(order_id):
    connection = sqlite3.connect(Path(*ORDERS_DATABASE_PARTS).resolve().as_uri() + "?mode=ro", 
                                 uri=True)
    
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute("SELECT * FROM orders WHERE id = ?",(order_id.strip(),)).fetchone()
        print(row)
        if row is None:
            raise LookupError("Unknown order ID: " + order_id)

        order = dict(row)
        order["line_items"] = json.loads(order["line_items"])

        return {
            "source": "data/orders.db",
            "order": order
        }

    finally:
        connection.close()


def search_catalog(query, filters):
    if filters.minimum_price is not None and filters.maximum_price is not None:
        if filters.minimum_price > filters.maximum_price:
            raise ValueError("minimum_price must not exceed maximum_price")

    terms = query.casefold().split()
    matches = []
    total_matches = 0

    for product in read_products():
        searchable = (
            product["sku"] + " " +
            product["name"] + " " +
            product["specs"]
        ).casefold()

        matches_query = True

        if query.strip() != "*":
            for term in terms:
                if term not in searchable:
                    matches_query = False

        if not matches_query:
            continue

        if filters.category is not None:
            if filters.category.casefold() != product["category"].casefold():
                continue

        price = Decimal(product["unit_price"])

        if filters.minimum_price is not None:
            if price < Decimal(str(filters.minimum_price)):
                continue

        if filters.maximum_price is not None:
            if price > Decimal(str(filters.maximum_price)):
                continue

        if filters.in_stock is not None:
            if (product["stock"] > 0) != filters.in_stock:
                continue

        total_matches = total_matches + 1

        if len(matches) < CATALOG_RESULT_LIMIT:
            matches.append(product)

    return {
        "source": str(Path(*RAG_CATALOG_FILE_PARTS)),
        "stock_type": "local catalog snapshot",
        "products": matches,
        "total_matches": total_matches,
        "truncated": total_matches > len(matches)
    }


def search_policies(query, index_folder, history, rerank):
    retrieval = retrieve_with_details(query, index_folder, history=history, rerank=rerank)

    chunks = []

    for chunk in retrieval["chunks"]:
        if chunk.get("kind", "policy") == "policy":
            chunks.append(chunk)

    return {
        "chunks": chunks,
        "trace": retrieval["trace"]
    }


def evaluate_node(node, expression):
    if isinstance(node, ast.Constant):
        if type(node.value) not in (int, float):
            raise ValueError("Only decimal numbers are allowed")

        result = Decimal(ast.get_source_segment(expression, node))

    elif isinstance(node, ast.UnaryOp):
        operand = evaluate_node(node.operand, expression)

        if isinstance(node.op, ast.UAdd):
            result = operand
        elif isinstance(node.op, ast.USub):
            result = -operand
        else:
            raise ValueError("Unsupported unary operator")

    elif isinstance(node, ast.BinOp):
        left = evaluate_node(node.left, expression)
        right = evaluate_node(node.right, expression)

        if isinstance(node.op, ast.Add):
            result = left + right

        elif isinstance(node.op, ast.Sub):
            result = left - right

        elif isinstance(node.op, ast.Mult):
            result = left * right

        elif isinstance(node.op, ast.Div):
            if right == 0:
                raise ValueError("Cannot divide by zero")

            result = left / right

        else:
            raise ValueError("Only +, -, * and / are allowed")

    else:
        raise ValueError("Only numbers and arithmetic operators are allowed")

    if not result.is_finite():
        raise ValueError("Calculation exceeds the supported numeric range")

    if abs(result) > Decimal(CALCULATOR_MAXIMUM_VALUE):
        raise ValueError("Calculation exceeds the supported numeric range")

    return result


def calculate(expression):
    expression = expression.strip()
    if len(expression) == 0 or len(expression) > CALCULATOR_EXPRESSION_LIMIT:
        raise ValueError("Expression must contain between 1 and " + str(CALCULATOR_EXPRESSION_LIMIT) + " characters")

    tree = ast.parse(expression, mode="eval")

    node_count = 0

    for node in ast.walk(tree):
        node_count = node_count + 1

    if node_count > CALCULATOR_NODE_LIMIT:
        raise ValueError("Expression is too complex")

    with localcontext() as context:
        context.prec = CALCULATOR_PRECISION

        result = evaluate_node(tree.body, expression)

    return {
        "expression": expression,
        "value": format(result, "f"),
        "precision": CALCULATOR_PRECISION
    }
