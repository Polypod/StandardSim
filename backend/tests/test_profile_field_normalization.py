"""Profile field normalization (ported from upstream MiroFish 9f80ad6, adapted to the backend split)."""

import csv
import json

import pytest

from app.utils.profile_fields import coerce_to_str, coerce_to_str_list
from app.services._backends.graphiti import oasis_profile as graphiti_profile
from app.services._backends.zep import oasis_profile as zep_profile

BACKENDS = [graphiti_profile, zep_profile]


def test_text_coercion_handles_none_nested_objects_and_lists():
    assert coerce_to_str(None) == ""
    assert coerce_to_str({"text": {"value": "alpha"}}) == "alpha"
    assert coerce_to_str([None, {"description": "alpha"}, ["beta"]]) == "alpha, beta"
    assert coerce_to_str({"unexpected": None}) == '{"unexpected": null}'


def test_list_coercion_flattens_nested_values_and_drops_missing_items():
    assert coerce_to_str_list(["AI", ["policy", None], {"name": "society"}, 4]) == ["AI", "policy", "society", "4"]
    assert coerce_to_str_list(None) == []


@pytest.mark.parametrize("mod", BACKENDS)
def test_profile_construction_normalizes(mod):
    profile = mod.OasisAgentProfile(
        user_id=1, user_name="agent", name="Agent Name", bio=None,
        persona={"text": {"value": "detailed persona"}}, gender=["female"], mbti={"value": "INTJ"},
        country={"name": "Norway"}, profession={"description": "researcher"},
        interested_topics=["AI", ["policy", None], {"name": "society"}],
    )
    assert profile.bio == "Agent Name"
    assert profile.persona == "detailed persona"
    assert (profile.gender, profile.mbti, profile.country, profile.profession) == ("female", "INTJ", "Norway", "researcher")
    assert profile.interested_topics == ["AI", "policy", "society"]


@pytest.mark.parametrize("mod", BACKENDS)
def test_normalized_profile_serializes_to_twitter_and_reddit(mod, tmp_path):
    profile = mod.OasisAgentProfile(
        user_id=1, user_name="agent", name="Agent Name", bio={"summary": "public bio"},
        persona=["detailed", "persona"], mbti={"text": "ENFP"}, interested_topics=["AI", ["policy"]],
    )
    generator = object.__new__(mod.OasisProfileGenerator)
    tw, rd = tmp_path / "twitter_profiles.csv", tmp_path / "reddit_profiles.json"
    generator._save_twitter_csv([profile], str(tw))
    generator._save_reddit_json([profile], str(rd))
    with tw.open(encoding="utf-8") as fh:
        twitter = next(csv.DictReader(fh))
    reddit = json.loads(rd.read_text(encoding="utf-8"))[0]
    assert twitter["description"] == "public bio"
    assert twitter["user_char"] == "public bio detailed, persona"
    assert (reddit["bio"], reddit["persona"], reddit["mbti"]) == ("public bio", "detailed, persona", "ENFP")
    assert reddit["interested_topics"] == ["AI", "policy"]
