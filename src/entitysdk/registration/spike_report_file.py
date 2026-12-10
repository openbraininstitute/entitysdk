"""Module for registering spike report files."""

import logging
from pathlib import Path

from entitysdk.client import Client
from entitysdk.models import NodePopulationSpikes, SpikeReportFile
from entitysdk.types import ID, AssetLabel, ContentType

L = logging.getLogger(__name__)


def register_spike_report_file(
    *,
    client: Client,
    spike_file: Path,
    circuit_id: ID,
    name: str,
    description: str,
    node_populations: list[NodePopulationSpikes],
    t_start: float,
    t_end: float,
    number_spikes: int,
    authorized_public: bool = False,
) -> SpikeReportFile:
    """Register a SONATA spike file of a circuit.

    The metadata describes the whole file. It must not undercount, as clients use it as an upper
    bound for the spikes a simulation replays.

    Args:
        client: The client to register with.
        spike_file: Path to the SONATA spike file.
        circuit_id: The circuit whose node populations the spikes belong to.
        name: Name of the spike report file.
        description: Description of the spike report file.
        node_populations: Number of spikes and of spiking nodes of each population in the file.
        t_start: Time of the first spike, in ms.
        t_end: Time of the last spike, in ms.
        number_spikes: Number of spikes in the file, over all populations.
        authorized_public: Whether the spike report file is public.

    Returns:
        The registered spike report file.
    """
    spike_report_file = client.register_entity(
        SpikeReportFile(
            name=name,
            description=description,
            circuit_id=circuit_id,
            node_populations=node_populations,
            t_start=t_start,
            t_end=t_end,
            number_spikes=number_spikes,
            authorized_public=authorized_public,
        )
    )
    L.info("Registered SpikeReportFile(id=%s, name=%s)", spike_report_file.id, name)
    asset = client.upload_file(
        entity_id=spike_report_file.id,
        entity_type=SpikeReportFile,
        file_path=spike_file,
        file_content_type=ContentType.application_x_hdf5,
        asset_label=AssetLabel.spike_report,
    )
    L.info("Registered SpikeReportFile Asset(id=%s, path=%s)", asset.id, asset.path)
    return spike_report_file
