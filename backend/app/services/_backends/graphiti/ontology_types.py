"""Turn a generated ontology into Graphiti entity types.

Graphiti classifies each extracted entity against the ``entity_types`` passed to
``add_episode``: the type name becomes the node's label (next to ``Entity``) and
the model's fields become extracted attributes. Without them every node is a
plain ``Entity`` and ``filter_defined_entities`` finds nothing to simulate.
"""

import keyword
import re
from typing import Any, Dict, Optional, Type

from graphiti_core.nodes import EntityNode
from pydantic import BaseModel, Field, create_model

from ....utils.ontology import normalize_ontology_attribute
from ....utils.logger import get_logger

logger = get_logger('mirofish.graphiti.ontology')

# Field names Graphiti refuses on an entity type (validate_entity_types).
_RESERVED = set(EntityNode.model_fields.keys())
# Graphiti's extractor sees only the type descriptions, not the ontology prompt's
# "actors only" rule; without this a place or a technology gets an actor type
# and becomes a simulated agent.
ACTOR_ONLY_NOTE = (
    " Only for an actor that can speak or act on social media (a person or an organization). "
    "Places, technologies, products, standards, documents, events and concepts are never this type: "
    "classify them as Entity."
)
_LABEL_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]*$')


def _safe_attr_name(name: str) -> Optional[str]:
    cleaned = re.sub(r'\W+', '_', name.strip()).strip('_')
    if not cleaned:
        return None
    if cleaned[0].isdigit():
        cleaned = f"attr_{cleaned}"
    if cleaned.lower() in _RESERVED or keyword.iskeyword(cleaned) or cleaned.startswith('model_'):
        cleaned = f"entity_{cleaned}"
    return cleaned


def build_entity_types(ontology: Optional[Dict[str, Any]]) -> Optional[Dict[str, Type[BaseModel]]]:
    """Return ``{type_name: model}`` for Graphiti, or ``None`` when there is nothing usable."""
    if not ontology:
        return None

    entity_types: Dict[str, Type[BaseModel]] = {}
    for entity_def in ontology.get("entity_types") or []:
        if not isinstance(entity_def, dict):
            continue
        name = entity_def.get("name")
        if not isinstance(name, str) or not _LABEL_RE.match(name) or name in ("Entity", "Episodic"):
            logger.warning(f"Skipping entity type with unusable name: {name!r}")
            continue
        if name in entity_types:
            continue

        fields: Dict[str, Any] = {}
        for attr_def in entity_def.get("attributes") or []:
            normalized = normalize_ontology_attribute(attr_def)
            if normalized is None:
                continue
            attr_name = _safe_attr_name(normalized["name"])
            if attr_name is None or attr_name in fields:
                continue
            fields[attr_name] = (Optional[str], Field(default=None, description=normalized["description"]))

        model = create_model(name, __base__=BaseModel, **fields)
        model.__doc__ = (entity_def.get("description") or f"A {name} entity.").rstrip() + ACTOR_ONLY_NOTE
        entity_types[name] = model

    return entity_types or None
