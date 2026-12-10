"""Tests for SpikeReportFile registration."""

import json
import uuid

import h5py
import httpx
import numpy as np
import pytest

from entitysdk.models import SpikeReportFile
from entitysdk.registration import spike_report_file as test_module
from entitysdk.types import AssetLabel, ContentType

from .conftest import load_extracted_json, mock_asset_json


def _write_spike_file(path, spikes_by_population):
    with h5py.File(path, "w") as f:
        for population, (node_ids, timestamps) in spikes_by_population.items():
            group = f.create_group(f"spikes/{population}")
            group.create_dataset("node_ids", data=np.array(node_ids, dtype=np.uint64))
            group.create_dataset("timestamps", data=np.array(timestamps, dtype=np.float64))
    return path


@pytest.fixture
def spike_file(tmp_path):
    return _write_spike_file(
        tmp_path / "spikes.h5",
        {
            "thalamus": ([3, 1, 3, 2, 1], [5.0, 1.5, 9.0, 2.0, 7.5]),
            "cortex": ([0, 0], [0.5, 20.0]),
        },
    )


@pytest.mark.parametrize("chunk_size", [2, 10_000_000])
def test_read_spike_report_metadata(spike_file, monkeypatch, chunk_size):
    monkeypatch.setattr(test_module, "CHUNK_SIZE", chunk_size)

    metadata = test_module.read_spike_report_metadata(spike_file)

    assert metadata == {
        "node_populations": [
            {"name": "cortex", "number_spikes": 2, "number_spiking_nodes": 1},
            {"name": "thalamus", "number_spikes": 5, "number_spiking_nodes": 3},
        ],
        "t_start": 0.5,
        "t_end": 20.0,
        "number_spikes": 7,
    }


def test_read_spike_report_metadata_empty_population(tmp_path):
    spike_file = _write_spike_file(
        tmp_path / "spikes.h5", {"thalamus": ([1], [2.0]), "cortex": ([], [])}
    )

    metadata = test_module.read_spike_report_metadata(spike_file)

    assert metadata["node_populations"][0] == {
        "name": "cortex",
        "number_spikes": 0,
        "number_spiking_nodes": 0,
    }
    assert (metadata["t_start"], metadata["t_end"]) == (2.0, 2.0)


def test_read_spike_report_metadata_no_spikes(tmp_path):
    spike_file = _write_spike_file(tmp_path / "spikes.h5", {"thalamus": ([], [])})

    with pytest.raises(ValueError, match="has no spikes"):
        test_module.read_spike_report_metadata(spike_file)


def test_read_spike_report_metadata_mismatched_lengths(tmp_path):
    spike_file = _write_spike_file(tmp_path / "spikes.h5", {"thalamus": ([1, 2], [2.0])})

    with pytest.raises(ValueError, match="2 node ids and 1 times"):
        test_module.read_spike_report_metadata(spike_file)


def test_register_spike_report_file(client, httpx_mock, api_url, spike_file):
    circuit_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    template = load_extracted_json("simulatable-extracellular-recording-array")
    template.pop("electrode_type")
    requests = {}

    def register_callback(request):
        requests["register"] = json.loads(request.content)
        return httpx.Response(
            200,
            json=template
            | requests["register"]
            | {"id": str(entity_id), "type": "spike_report_file"},
        )

    def upload_callback(request):
        requests["upload"] = request
        return httpx.Response(200, json=mock_asset_json(label=AssetLabel.spike_report))

    httpx_mock.add_callback(register_callback, method="POST", url=f"{api_url}/spike-report-file")
    httpx_mock.add_callback(
        upload_callback, method="POST", url=f"{api_url}/spike-report-file/{entity_id}/assets"
    )

    registered = test_module.register_spike_report_file(
        client=client,
        spike_file=spike_file,
        circuit_id=circuit_id,
        name="my-spikes",
        description="my-description",
    )

    assert isinstance(registered, SpikeReportFile)
    assert registered.id == entity_id
    assert requests["register"]["circuit_id"] == str(circuit_id)
    assert requests["register"]["number_spikes"] == 7
    assert requests["register"]["authorized_public"] is False
    upload_content = requests["upload"].read()
    assert f'name="label"\r\n\r\n{AssetLabel.spike_report}'.encode() in upload_content
    assert ContentType.application_x_hdf5.encode() in upload_content


def test_read_spike_report_metadata_not_a_spike_file(tmp_path):
    spike_file = tmp_path / "spikes.h5"
    with h5py.File(spike_file, "w") as f:
        f.create_dataset("spikes", data=[1, 2])

    with pytest.raises(TypeError, match="has no 'spikes' group"):
        test_module.read_spike_report_metadata(spike_file)


@pytest.mark.parametrize("population_is_group", [True, False])
def test_read_spike_report_metadata_missing_dataset(tmp_path, population_is_group):
    spike_file = tmp_path / "spikes.h5"
    with h5py.File(spike_file, "w") as f:
        if population_is_group:
            f.create_group("spikes/thalamus").create_dataset("node_ids", data=[1])
        else:
            f.create_group("spikes").create_dataset("thalamus", data=[1])

    with pytest.raises(TypeError, match="must have 'node_ids' and 'timestamps' datasets"):
        test_module.read_spike_report_metadata(spike_file)
