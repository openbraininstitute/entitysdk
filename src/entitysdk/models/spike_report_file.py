"""Spike report file model."""

from entitysdk.compat import TypedDict
from entitysdk.mixin import NameDescriptionMixin
from entitysdk.models.entity import Entity
from entitysdk.types import ID


class NodePopulationSpikes(TypedDict):
    """The spikes of one node population of a spike report file."""

    name: str
    number_spikes: int
    number_spiking_nodes: int


class SpikeReportFile(NameDescriptionMixin, Entity):
    """SONATA spike file of a circuit, e.g. to replay its spikes in a simulation.

    The file is uploaded as an asset with label `spike_report`. The metadata describes the whole
    file, so it is an upper bound for any part of it that a simulation replays.
    """

    circuit_id: ID
    node_populations: list[NodePopulationSpikes]
    t_start: float
    t_end: float
    number_spikes: int
