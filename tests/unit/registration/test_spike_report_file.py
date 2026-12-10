"""Tests for SpikeReportFile registration."""

import json
import uuid

import httpx
import pytest

from entitysdk.models import SpikeReportFile
from entitysdk.registration import spike_report_file as test_module
from entitysdk.types import AssetLabel, ContentType

from .conftest import load_extracted_json, mock_asset_json


@pytest.fixture
def spike_file(tmp_path):
    path = tmp_path / "spikes.h5"
    path.write_bytes(b"spikes")
    return path


def test_register_spike_report_file(client, httpx_mock, api_url, spike_file):
    circuit_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    template = load_extracted_json("spike-report-file")
    requests = {}

    def register_callback(request):
        requests["register"] = json.loads(request.content)
        return httpx.Response(
            200,
            json=template | requests["register"] | {"id": str(entity_id)},
        )

    def upload_callback(request):
        requests["upload"] = request
        return httpx.Response(200, json=mock_asset_json(label=AssetLabel.spike_report))

    httpx_mock.add_callback(register_callback, method="POST", url=f"{api_url}/spike-report-file")
    httpx_mock.add_callback(
        upload_callback, method="POST", url=f"{api_url}/spike-report-file/{entity_id}/assets"
    )

    node_populations = [{"name": "thalamus", "number_spikes": 7, "number_spiking_nodes": 3}]

    registered = test_module.register_spike_report_file(
        client=client,
        spike_file=spike_file,
        circuit_id=circuit_id,
        name="my-spikes",
        description="my-description",
        node_populations=node_populations,
        t_start=0.5,
        t_end=20.0,
        number_spikes=7,
    )

    assert isinstance(registered, SpikeReportFile)
    assert registered.id == entity_id
    assert requests["register"]["circuit_id"] == str(circuit_id)
    assert requests["register"]["node_populations"] == node_populations
    assert (requests["register"]["t_start"], requests["register"]["t_end"]) == (0.5, 20.0)
    assert requests["register"]["number_spikes"] == 7
    assert requests["register"]["authorized_public"] is False
    upload_content = requests["upload"].read()
    assert f'name="label"\r\n\r\n{AssetLabel.spike_report}'.encode() in upload_content
    assert ContentType.application_x_hdf5.encode() in upload_content
