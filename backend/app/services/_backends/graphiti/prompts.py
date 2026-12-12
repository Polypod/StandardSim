"""
Prompt overrides for Graphiti.

Graphiti 0.32's entity extraction prompt is tuned for chat memory: it forbids abstract
concepts and says "when in doubt, do NOT extract" and "could this have its own Wikipedia
article?". On technical documents (3GPP contributions, reports) that drops the mechanisms,
procedures and parameters the documents are about (measured on RAN2#136: window stalling,
fake ACK, blind retransmission, Tx/Rx RLC entity, discard timer were no longer nodes).
Graphiti 0.11 extracted "significant entities, concepts, or actors".

This override keeps that recall and keeps 0.32's filters against junk nodes (pronouns,
generic nouns, sentence fragments). It also stops the model from inventing expansions of
abbreviations: the old "avoid abbreviations" rule made it guess (in RAN2 text "SN" =
sequence number became "Secondary Node", "Shared Network", "Single Network Slice").
The response schema and context keys are Graphiti's own.
"""

from typing import Any

from graphiti_core.prompts.lib import create_prompt_library
from graphiti_core.prompts.models import ChatPrompt, Message


def extract_text(context: dict[str, Any]) -> ChatPrompt:
    sys_prompt = (
        'You are an entity extraction specialist for documents. Extract the significant actors, '
        'named things and domain concepts a reader would want to look up in a knowledge graph.'
    )

    user_prompt = f"""
Extract entities from the TEXT that are explicitly mentioned.
For each entity, classify it using the ENTITY TYPES below. An entity that fits no type keeps the default type.

<ENTITY TYPES>
{context['entity_types']}
</ENTITY TYPES>

<TEXT>
{context['episode_content']}
</TEXT>

EXTRACT:
- Actors: people, companies, organizations, groups, bodies, meetings, documents and their identifiers.
- Named or domain-specific things and concepts: protocols, layers, entities, mechanisms, procedures,
  features, functions, modes, messages, data units, headers, timers, parameters, metrics, requirements,
  architectures, proposals, problems and solutions that the text discusses (for example "RLC AM mode",
  "PDCP SDU discard", "window stalling", "t-RxDiscard timer", "split bearer").

NEVER extract:
- Pronouns (you, me, he, she, they, it, them, we, us, this, that, those)
- Generic common nouns that carry no domain meaning on their own (day, people, work, things, time,
  result, issue, aspect, way, part, case)
- Feelings or vague qualities (joy, growth, importance, benefit)
- Sentence fragments or whole clauses as entity names
- Dates, times or years (they belong to relationships)
- Relationships or actions as nodes (create the entities they connect instead)

Guidelines:
1. Use the most specific form the text uses ("RLC SDU discard", not "discard"), and make the name
   meaningful when read alone later.
2. Keep abbreviations as the text writes them. Expand an abbreviation only when the text itself
   defines it; NEVER guess what an abbreviation stands for.
3. One entity per real thing: do not list the same thing twice under different spellings.
4. Numbered items that exist in many documents (Proposal 1, Observation 2, Option A, Figure 3) are
   different things in each document: name them with their document identifier when the TEXT or the
   context gives it ("R2-2608128 Proposal 1"); without an identifier, do not extract them.

{context['custom_extraction_instructions']}
"""
    return ChatPrompt.from_messages([
        Message(role='system', content=sys_prompt),
        Message(role='user', content=user_prompt),
    ])


def build_prompt_library():
    """Graphiti's default prompts with the document-oriented entity extraction."""
    return create_prompt_library({'extract_nodes': {'extract_text': extract_text}})
