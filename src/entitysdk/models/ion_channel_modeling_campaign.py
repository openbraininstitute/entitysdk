"""Ion channel modeling campaign model."""

from typing import Annotated

from entitysdk.mixin import NameDescriptionMixin
from entitysdk.models.entity import Entity
from entitysdk.models.ion_channel_modeling_config import IonChannelModelingConfig
from entitysdk.models.ion_channel_recording import IonChannelRecording
from entitysdk.utils.pydantic import OmitIfNone


class IonChannelModelingCampaign(NameDescriptionMixin, Entity):
    """IonChannelModelingCampaign model."""

    scan_parameters: dict
    ion_channel_modeling_configs: list[IonChannelModelingConfig] | None = None
    input_recordings: Annotated[list[IonChannelRecording] | None, OmitIfNone] = None
