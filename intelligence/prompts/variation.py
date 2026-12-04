IMAGE_VARIATION_PROMPT_V1 = """Create a new ad image variation.

You are provided two reference images:
1. Original ad image - use for style, composition, and creative inspiration only
2. Product image - this is the hero; feature it prominently in the output

Creative Direction:
{inspiration_text}{content_instructions}

Generate a polished ad image where the product is the clear focal point, styled with the creative energy drawn from the original ad."""

PROMPTS = {
    "v1": IMAGE_VARIATION_PROMPT_V1,
}


def build_image_variation_prompt(
    inspiration_text: str,
    content_instructions: str | None = None,
    version: str = "v1",
) -> str:
    template = PROMPTS[version]
    formatted_instructions = (
        f"\n\nContent instructions: {content_instructions}" if content_instructions else ""
    )
    return template.format(
        inspiration_text=inspiration_text,
        content_instructions=formatted_instructions,
    )
