"""Normalize agent profile fields that LLMs return as dicts, lists or nulls instead of plain text.

Ported from upstream MiroFish (41fc932, 9f80ad6). Used once, at profile construction (OasisAgentProfile.__post_init__),
so every writer (Twitter CSV, Reddit JSON, API) sees plain strings.
"""

import json
from typing import Any, List

_TEXT_KEYS = ('text', 'value', 'description', 'content', 'summary', 'name')


def coerce_to_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in _TEXT_KEYS:
            if key in value:
                candidate = coerce_to_str(value[key])
                if candidate:
                    return candidate
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return ', '.join(item for item in (coerce_to_str(v) for v in value) if item)
    return str(value)


def coerce_to_str_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        result: List[str] = []
        for item in value:
            if isinstance(item, (list, tuple)):
                result.extend(coerce_to_str_list(item))
            else:
                text = coerce_to_str(item)
                if text:
                    result.append(text)
        return result
    text = coerce_to_str(value)
    return [text] if text else []
