"""Generic task config model."""

from typing import Annotated, Any

from pydantic import Field

from entitysdk.mixin import NameDescriptionMixin
from entitysdk.models.entity import Entity
from entitysdk.types import ID, TaskConfigType
from entitysdk.utils.pydantic import OmitIfNone


class TaskConfig(NameDescriptionMixin, Entity):
    """Generic task config model."""

    task_config_type: TaskConfigType
    task_config_generator_id: ID | None = None
    meta: dict[str, Any]
    inputs: Annotated[
        list[Entity] | None,
        OmitIfNone,
        Field(description="List of input entities."),
    ] = None
