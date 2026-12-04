"""Simulation model."""

from entitysdk.mixin import NameDescriptionMixin
from entitysdk.models.entity import Entity
from entitysdk.models.simulatable_extracellular_recording_array import (
    SimulatableExtracellularRecordingArray,
)
from entitysdk.types import ID


class Simulation(NameDescriptionMixin, Entity):
    """Simulation model."""

    simulation_campaign_id: ID
    entity_id: ID
    scan_parameters: dict
    number_neurons: int
    number_synapses: int = 0
    number_synapses_in_replay: int = 0
    number_spikes_in_replay: int = 0
    recording_arrays: list[SimulatableExtracellularRecordingArray] = []
