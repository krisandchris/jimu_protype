"""Model-independent selection of authored observation instructions."""

from collections.abc import Mapping

from pydantic import JsonValue


def observation_guidance(
    observation_definition: str,
    prompt: Mapping[str, JsonValue],
    *,
    include_text: bool = False,
) -> list[str]:
    texts = [observation_definition]
    keys = ("task", "instruction", "instructions", "sections", "uncertainty")
    for key in (*keys, "text") if include_text else keys:
        value = prompt.get(key)
        candidates = value if isinstance(value, list) else [value]
        for candidate in candidates:
            if isinstance(candidate, dict) and key == "sections":
                candidate = candidate.get("text")
            if isinstance(candidate, str):
                texts.append(candidate)
    return list(dict.fromkeys(text.strip() for text in texts if text.strip()))
