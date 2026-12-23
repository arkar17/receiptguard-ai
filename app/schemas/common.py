"""Shared validation policy for immutable, closed records."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )


def _visible(value: str) -> str:
    if not value.strip():
        raise PydanticCustomError("blank_text", "blank text")
    return value


# Single-line text. Keep combining marks, joiners and original spacing.
Text = Annotated[
    str,
    Field(min_length=1, pattern=r"^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$"),
    AfterValidator(_visible),
]
Description = Annotated[Text, Field(max_length=512)]
Limitations = Annotated[tuple[Description, ...], Field(max_length=12)]
