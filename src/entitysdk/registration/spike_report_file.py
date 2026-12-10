"""Module for registering spike report files.

Reading the file needs ``h5py``, installed with the ``staging`` extra.
"""

import logging
from pathlib import Path

import h5py
import numpy as np

from entitysdk.client import Client
from entitysdk.models import NodePopulationSpikes, SpikeReportFile
from entitysdk.types import ID, AssetLabel, ContentType

L = logging.getLogger(__name__)

CHUNK_SIZE = 10_000_000


def _spike_datasets(name: str, group: object) -> tuple[h5py.Dataset, h5py.Dataset]:
    """Return the node_ids and timestamps datasets of a population group."""
    if isinstance(group, h5py.Group):
        node_ids, timestamps = group.get("node_ids"), group.get("timestamps")
        if isinstance(node_ids, h5py.Dataset) and isinstance(timestamps, h5py.Dataset):
            return node_ids, timestamps
    msg = f"Population {name!r} must have 'node_ids' and 'timestamps' datasets"
    raise TypeError(msg)


def read_spike_report_metadata(spike_file: Path) -> dict:
    """Read the metadata of a SONATA spike file.

    Each population is read in chunks, once, so that large files don't need to fit in memory.

    Args:
        spike_file: Path to the SONATA spike file.

    Returns:
        The fields ``node_populations``, ``t_start``, ``t_end`` and ``number_spikes`` of a
        ``SpikeReportFile``.
    """
    node_populations: list[NodePopulationSpikes] = []
    t_start, t_end = np.inf, -np.inf
    with h5py.File(spike_file, "r") as f:
        spikes = f["spikes"]
        if not isinstance(spikes, h5py.Group):
            msg = f"Spike file {spike_file} has no 'spikes' group"
            raise TypeError(msg)
        for name, group in spikes.items():
            node_ids, timestamps = _spike_datasets(name, group)
            if len(node_ids) != len(timestamps):
                msg = (
                    f"Population {name!r} has {len(node_ids)} node ids and {len(timestamps)} times"
                )
                raise ValueError(msg)
            spiking_nodes = np.empty(0, dtype=node_ids.dtype)
            for start in range(0, len(timestamps), CHUNK_SIZE):
                times = timestamps[start : start + CHUNK_SIZE]
                t_start, t_end = min(t_start, times.min()), max(t_end, times.max())
                spiking_nodes = np.union1d(spiking_nodes, node_ids[start : start + CHUNK_SIZE])
            node_populations.append(
                NodePopulationSpikes(
                    name=name,
                    number_spikes=len(timestamps),
                    number_spiking_nodes=len(spiking_nodes),
                )
            )
    number_spikes = sum(population["number_spikes"] for population in node_populations)
    if number_spikes == 0:
        msg = f"Spike file {spike_file} has no spikes"
        raise ValueError(msg)
    return {
        "node_populations": node_populations,
        "t_start": float(t_start),
        "t_end": float(t_end),
        "number_spikes": number_spikes,
    }


def register_spike_report_file(
    *,
    client: Client,
    spike_file: Path,
    circuit_id: ID,
    name: str,
    description: str,
    authorized_public: bool = False,
) -> SpikeReportFile:
    """Register a SONATA spike file of a circuit, with its metadata read from the file.

    Args:
        client: The client to register with.
        spike_file: Path to the SONATA spike file.
        circuit_id: The circuit whose node populations the spikes belong to.
        name: Name of the spike report file.
        description: Description of the spike report file.
        authorized_public: Whether the spike report file is public.

    Returns:
        The registered spike report file.
    """
    spike_report_file = client.register_entity(
        SpikeReportFile(
            name=name,
            description=description,
            circuit_id=circuit_id,
            authorized_public=authorized_public,
            **read_spike_report_metadata(spike_file),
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
