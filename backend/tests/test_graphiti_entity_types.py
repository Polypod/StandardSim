from graphiti_core.utils.ontology_utils.entity_types_utils import validate_entity_types

from app.services._backends.graphiti.ontology_types import build_entity_types


def test_builds_types_graphiti_accepts():
    ontology = {
        "entity_types": [
            {
                "name": "Company",
                "description": "A business organisation.",
                "attributes": [
                    {"name": "name", "description": "clashes with EntityNode"},
                    {"name": "summary", "description": "clashes too"},
                    {"name": "founded year", "description": "Year founded"},
                    "sector",
                    {"bad": "no name"},
                ],
            },
            {"name": "Person", "description": "A human."},
        ]
    }
    types = build_entity_types(ontology)
    assert set(types) == {"Company", "Person"}
    assert validate_entity_types(types)
    company = types["Company"]
    assert company.__doc__.startswith("A business organisation. Only for an actor")
    assert set(company.model_fields) == {"entity_name", "entity_summary", "founded_year", "sector"}
    assert company.model_fields["founded_year"].description == "Year founded"
    assert company().founded_year is None


def test_skips_unusable_type_names():
    ontology = {"entity_types": [{"name": "Entity"}, {"name": "has space"}, {"name": None}, "x", {"name": "Org"}, {"name": "Org"}]}
    assert list(build_entity_types(ontology)) == ["Org"]


def test_empty_ontology_gives_none():
    assert build_entity_types(None) is None
    assert build_entity_types({"entity_types": []}) is None
