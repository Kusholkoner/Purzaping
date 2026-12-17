"""Image -> IdentifiedPart. The model separates what is VISIBLE from what is merely GUESSED;
an exact model is only trusted if it is printed in the image, and even then confirmation is cheap."""
from app.schemas import IdentifiedPart
from app.services.llm import LLM
from app.schemas import IdentifiedPart, build_lenient

_PROMPT = """You identify industrial spare parts from a photo for a purchasing assistant.
Return ONLY JSON: component_name, category, visible_markings (list of text actually printed/engraved and legible),
possible_model (string or null), model_visible_in_image (true ONLY if the model number is legibly printed in the image),
specifications (object string->string; only characteristics you can see or read), confidence (0..1), notes.
Rules: never invent a model number from appearance alone - if it is not legible, set model_visible_in_image=false and
you may offer a likely type in possible_model. Lower confidence when the image is blurry, partial or ambiguous.
{hint}"""


async def identify_part(llm: LLM, image: bytes, mime: str, hint: str | None = None) -> IdentifiedPart:
    data = await llm.json(_PROMPT.format(hint=...), image=(image, mime))
    data.pop("requires_confirmation", None)
    part = build_lenient(IdentifiedPart, data)
    part.requires_confirmation = not (part.model_visible_in_image and part.confidence >= 0.9 and part.component_name)
    return part
