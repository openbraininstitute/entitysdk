"""Skeletonization campaign model."""

from typing import Annotated

from entitysdk.mixin import NameDescriptionMixin
from entitysdk.models.em_cell_mesh import EMCellMesh
from entitysdk.models.entity import Entity
from entitysdk.models.skeletonization_config import SkeletonizationConfig
from entitysdk.utils.pydantic import OmitIfNone


class SkeletonizationCampaign(NameDescriptionMixin, Entity):
    """SkeletonizationCampaign model."""

    scan_parameters: dict
    skeletonization_configs: list[SkeletonizationConfig] | None = None
    input_meshes: Annotated[list[EMCellMesh] | None, OmitIfNone] = None
