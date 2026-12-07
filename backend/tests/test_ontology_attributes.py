"""Ontology attribute normalization (ported from upstream MiroFish 9506e6f, adapted to the backend split)."""

from app.services.ontology_generator import OntologyGenerator
from app.services._backends.zep.graph_builder import GraphBuilderService as ZepGraphBuilder
from app.utils.ontology import normalize_ontology_attribute


def test_normalize_string_attribute():
    assert normalize_ontology_attribute("role") == {"name": "role", "type": "text", "description": "role"}


def test_preserve_valid_dictionary_attribute():
    original = {"name": "role", "type": "text", "description": "Public role"}
    assert normalize_ontology_attribute(original) == original
    assert normalize_ontology_attribute(original) is not original


def test_reject_unusable_attribute_shapes():
    for value in (None, 7, [], {}, {"name": None}, {"name": ""}, "   "):
        assert normalize_ontology_attribute(value) is None


def test_generator_normalizes_attributes_and_drops_nameless_types():
    result = OntologyGenerator(llm_client=object())._validate_and_process({
        "entity_types": [{"name": "Speaker", "attributes": ["role", None]}, {"description": "no name"}, "junk"],
        "edge_types": [{"name": "QUOTES", "attributes": ["source_url", {}]}, {"name": "LINKS", "attributes": "oops"}],
    })
    speaker = next(e for e in result["entity_types"] if e["name"] == "Speaker")
    assert speaker["attributes"] == [{"name": "role", "type": "text", "description": "role"}]
    assert all(isinstance(e, dict) and e.get("name") for e in result["entity_types"])
    quotes = next(e for e in result["edge_types"] if e["name"] == "QUOTES")
    assert quotes["attributes"] == [{"name": "source_url", "type": "text", "description": "source_url"}]
    assert next(e for e in result["edge_types"] if e["name"] == "LINKS")["attributes"] == []


def test_zep_graph_builder_accepts_strings_and_skips_invalid_values():
    captured = {}

    class GraphApi:
        def set_ontology(self, **kwargs):
            captured.update(kwargs)

    class Client:
        graph = GraphApi()

    builder = object.__new__(ZepGraphBuilder)
    builder.client = Client()
    builder.set_ontology("graph-id", {
        "entity_types": [{"name": "Speaker", "attributes": ["role", None, {"name": "summary"}]}],
        "edge_types": [],
    })
    assert set(captured["entities"]["Speaker"].__annotations__) == {"role", "entity_summary"}
