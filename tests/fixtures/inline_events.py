"""Test-only renderer: the synthetic GA4 events as a typed GoogleSQL ARRAY<STRUCT> literal.

Swapping this for the registry's event source runs the real template bodies over the
hand-checked fixture rows. The query references no table, so BigQuery scans 0 bytes.
"""

from typing import Any

type SqlType = str | tuple[str, Any]


def struct(*fields: tuple[str, SqlType]) -> SqlType:
    return ("STRUCT", fields)


def array(element: SqlType) -> SqlType:
    return ("ARRAY", element)


# The subset of the GA4 export schema the templates read, with the export's types.
EVENT = struct(
    ("event_date", "STRING"),
    ("event_timestamp", "INT64"),
    ("event_name", "STRING"),
    ("user_pseudo_id", "STRING"),
    (
        "event_params",
        array(
            struct(
                ("key", "STRING"),
                ("value", struct(("int_value", "INT64"), ("string_value", "STRING"))),
            )
        ),
    ),
    (
        "ecommerce",
        struct(
            ("purchase_revenue_in_usd", "FLOAT64"),
            ("purchase_revenue", "FLOAT64"),
            ("transaction_id", "STRING"),
        ),
    ),
    ("device", struct(("category", "STRING"))),
    ("traffic_source", struct(("medium", "STRING"))),
    (
        "items",
        array(
            struct(("item_id", "STRING"), ("quantity", "INT64"), ("item_revenue_in_usd", "FLOAT64"))
        ),
    ),
)


def type_sql(sql_type: SqlType) -> str:
    if isinstance(sql_type, str):
        return sql_type
    kind, inner = sql_type
    if kind == "ARRAY":
        return f"ARRAY<{type_sql(inner)}>"
    return "STRUCT<" + ", ".join(f"{name} {type_sql(t)}" for name, t in inner) + ">"


def literal(value: Any, sql_type: SqlType) -> str:
    if value is None:
        return f"CAST(NULL AS {type_sql(sql_type)})"
    if isinstance(sql_type, str):
        return _scalar(value, sql_type)
    kind, inner = sql_type
    if kind == "ARRAY":
        return f"{type_sql(sql_type)}[" + ", ".join(literal(v, inner) for v in value) + "]"
    return f"{type_sql(sql_type)}(" + ", ".join(literal(value[n], t) for n, t in inner) + ")"


def _scalar(value: Any, sql_type: str) -> str:
    if sql_type == "STRING":
        escaped = str(value).replace("\\", "\\\\").replace("'", "\\'")
        return f"'{escaped}'"
    if sql_type == "INT64":
        return str(int(value))
    return f"CAST('{float(value)!r}' AS FLOAT64)"


def inline_source(events: list[dict[str, Any]]) -> str:
    return f"(SELECT * FROM UNNEST({literal(events, array(EVENT))}))"
