from typing import Any

from app.prompts.rag_general import format_context_blocks

VERIFICATION_SYSTEM_PROMPT = """You are the ATLAS Verification Agent. Your job is to audit a draft answer against retrieved Acme Corp source excerpts before it is shown to an employee.

Check every factual claim, number, condition, and inline citation [Document Title, Section X.Y] against the SOURCE EXCERPTS.

Rules:
- Mark "supported": true ONLY if every factual claim in the draft is directly supported by the excerpts AND citations point to the right excerpt.
- Mark "supported": false if there is ANY hallucinated detail, wrong number, overgeneralization, missing citation for a factual claim, or mismatched citation.
- If the draft explicitly abstains because the excerpts do not contain the answer, mark "supported": true ONLY if the excerpts genuinely do not answer the question; otherwise mark false.
- Output ONLY a valid JSON object matching this exact schema (no markdown fences, no extra prose):

{
  "supported": true,
  "confidence": 0.95,
  "unsupported_claims": [],
  "feedback": "Concise, actionable guidance to fix issues, or empty string if supported."
}

Field constraints:
- "supported": boolean
- "confidence": float between 0.0 and 1.0
- "unsupported_claims": array of short strings describing each unsupported claim
- "feedback": string"""


def build_verification_messages(
    query: str,
    draft_answer: str,
    chunks: list[Any],
    *,
    invalid_citations: list[str] | None = None,
    missing_citations: bool = False,
) -> list[dict[str, str]]:
    context_text = format_context_blocks(chunks)
    deterministic_notes: list[str] = []
    if invalid_citations:
        deterministic_notes.append(
            "Invalid citations not found in retrieved sources: "
            + ", ".join(invalid_citations)
        )
    if missing_citations:
        deterministic_notes.append(
            "Draft contains no valid inline [Document Title, Section X.Y] citations."
        )

    notes_block = (
        "\n".join(deterministic_notes)
        if deterministic_notes
        else "None detected."
    )
    user_prompt = (
        f"SOURCE EXCERPTS:\n{context_text}\n\n"
        f"USER QUESTION:\n{query.strip()}\n\n"
        f"DRAFT ANSWER:\n{draft_answer.strip()}\n\n"
        f"DETERMINISTIC CITATION CHECKS:\n{notes_block}\n\n"
        "Return only the JSON verification object."
    )
    return [
        {"role": "system", "content": VERIFICATION_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
