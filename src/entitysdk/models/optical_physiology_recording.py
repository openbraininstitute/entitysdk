"""Optical physiology recording model."""

from typing import Annotated

from pydantic import Field

from entitysdk.mixin import NameDescriptionMixin
from entitysdk.models.scientific_artifact import ScientificArtifact
from entitysdk.types import ImagingModality, OpticalRecordingOrigin


class OpticalPhysiologyRecording(NameDescriptionMixin, ScientificArtifact):
    """Optical physiology recording, e.g. two-photon imaging, with its data in an NWB asset."""

    sampling_frequency: Annotated[
        float,
        Field(
            title="Sampling Frequency",
            description="Frame rate per imaging plane, in Hz. Use 0 if not available.",
            ge=0.0,
        ),
    ]
    duration: Annotated[
        float,
        Field(
            title="Duration",
            description="Duration of the recording, in seconds. Use 0 if not available.",
            ge=0.0,
        ),
    ]
    imaging_modality: Annotated[
        ImagingModality,
        Field(
            title="Imaging Modality",
            description="Imaging modality.",
        ),
    ]
    recording_origin: Annotated[
        OpticalRecordingOrigin,
        Field(
            title="Recording Origin",
            description="Recording origin.",
        ),
    ]
