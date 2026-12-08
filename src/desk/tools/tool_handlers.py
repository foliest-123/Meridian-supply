import ast
import csv
import datetime
import json
import sqlite3
import uuid
from decimal import Decimal, localcontext
from pathlib import Path

from desk.constants import CALCULATOR_EXPRESSION_LIMIT, CALCULATOR_NODE_LIMIT, \
                           CALCULATOR_PRECISION, CALCULATOR_MAXIMUM_VALUE, ORDERS_DATABASE_PARTS, \
                           CATALOG_RESULT_LIMIT, RAG_CATALOG_FILE_PARTS
from desk.constants import OUTBOX_FOLDER_PARTS

from desk.rag.retrieval.search_pipeline import retrieve_with_details


def business_path(parts, data_root=None):
    root = Path.cwd()
    if data_root is not None:
        root = Path(data_root)
    return root.joinpath(*parts)


def read_products(data_root=None):
    products = []

    with open(business_path(RAG_CATALOG_FILE_PARTS, data_root), encoding="utf-8-sig", newline="") as catalog_file:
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


def check_stock(sku, data_root=None):
    for product in read_products(data_root):
        if product["sku"] == sku.strip():
            return {
                "source": str(Path(*RAG_CATALOG_FILE_PARTS)),
                "stock_type": "local catalog snapshot",
                "product": product
            }

    raise LookupError("Unknown product SKU: " + sku)


def get_order(order_id, data_root=None):
    connection = sqlite3.connect(business_path(ORDERS_DATABASE_PARTS, data_root).resolve().as_uri() + "?mode=ro", 
                                 uri=True)
    
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute("SELECT * FROM orders WHERE id = ?",(order_id.strip(),)).fetchone()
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


def search_catalog(query, filters, data_root=None):
    if filters.minimum_price is not None and filters.maximum_price is not None:
        if filters.minimum_price > filters.maximum_price:
            raise ValueError("minimum_price must not exceed maximum_price")

    terms = query.casefold().split()
    matches = []
    total_matches = 0

    for product in read_products(data_root):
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
    print("inside calculate....................")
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



def dispatch_due_date(order_date, business_days):
    due_date = datetime.date.fromisoformat(order_date)
    elapsed_days = 0

    while elapsed_days < business_days:
        due_date = due_date + datetime.timedelta(days=1)

        if due_date.weekday() < 5:
            elapsed_days += 1

    return due_date


def search_orders(arguments, data_root=None):
    has_delay_days = arguments.delay_more_than_days is not None
    has_dispatch_target = arguments.dispatch_target_business_days is not None

    if has_delay_days != has_dispatch_target:
        raise ValueError(
            "Delay filtering needs both delay_more_than_days and "
            "dispatch_target_business_days from a stated policy or user assumption"
        )

    reference_date = datetime.date.today()

    if arguments.reference_date is not None:
        reference_date = datetime.date.fromisoformat(arguments.reference_date)

    database_path = business_path(ORDERS_DATABASE_PARTS, data_root).resolve()
    connection = sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row

    try:
        rows = connection.execute(
            """
            SELECT *
            FROM orders
            WHERE customer = ? COLLATE NOCASE
            ORDER BY order_date, id
            """,
            (arguments.customer,)
        ).fetchall()
    finally:
        connection.close()

    matches = []

    for row in rows:
        order = dict(row)

        closed_statuses = ["delivered", "returned", "cancelled", "canceled"]

        is_closed = order["status"].casefold() in closed_statuses

        if not arguments.include_closed and is_closed:
            continue

        order_date = datetime.date.fromisoformat(order["order_date"])

        if order_date > reference_date:
            continue

        order["line_items"] = json.loads(order["line_items"])

        if has_delay_days:
            due_date = dispatch_due_date(order["order_date"], 
                                         arguments.dispatch_target_business_days)

            end_date = reference_date

            if order["ship_date"] is not None:
                shipping_date = datetime.date.fromisoformat(order["ship_date"])
                end_date = min(end_date, shipping_date)

            estimated_delay = max(0, (end_date - due_date).days)

            if estimated_delay <= arguments.delay_more_than_days:
                continue

            order["estimated_dispatch_delay_days"] = estimated_delay
            order["estimated_dispatch_due_date"] = due_date.isoformat()

        matches.append(order)

    end = arguments.offset + arguments.limit
    next_offset = None

    if end < len(matches):
        next_offset = end

    return {
        "source": str(Path(*ORDERS_DATABASE_PARTS)),
        "customer": arguments.customer,
        "orders": matches[arguments.offset:end],
        "total_matches": len(matches),
        "next_offset": next_offset,
        "reference_date": reference_date.isoformat(),
        "delay_basis": (
            "Estimated calendar days past the supplied business-day dispatch "
            "target; not a promised delivery delay. Weekends excluded from "
            "target, public holidays not modeled."
        ),
        "limitations": (
            "No promised delivery dates, stock-at-order-time history, "
            "recipient emails or carrier events are available. Any "
            "stock-conditional dispatch target is an assumption, not a "
            "verified breach. Current statuses are not historical snapshots."
        )
    }


def draft_email(to, subject, body, data_root=None):
    has_newline = "\n" in to or "\r" in to
    has_subject_newline = "\n" in subject or "\r" in subject

    if has_newline or has_subject_newline:
        raise ValueError("Recipient and subject must each be a single line")

    outbox = business_path(OUTBOX_FOLDER_PARTS, data_root)
    outbox.mkdir(parents=True, exist_ok=True)

    draft_id = uuid.uuid4().hex
    draft_path = outbox / (draft_id + ".json")

    needs_recipient_email = "@" not in to

    draft = {
        "draft_id": draft_id,
        "to": to,
        "subject": subject,
        "body": body,
        "sent": False,
        "needs_recipient_email": needs_recipient_email,
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat()
    }

    with open(draft_path, "x", encoding="utf-8") as draft_file:
        json.dump(draft, draft_file, ensure_ascii=False, indent=2)

    return {
        "path": str(draft_path),
        "to": to,
        "subject": subject,
        "sent": False,
        "needs_recipient_email": needs_recipient_email,
        "body_characters": len(body)
    }