import json
import math
import uuid
from itertools import pairwise

import h5py
import pytest

import entitysdk.staging.ion_channel_model as icm
from entitysdk import models, types
from entitysdk.models.ion_channel_model import IonChannelModel, NeuronBlock
from entitysdk.types import AssetLabel, ContentType


class DummyIonChannelModelEntity:
    def __init__(self, conductance_name, max_permeability_name):
        self.conductance_name = conductance_name
        self.max_permeability_name = max_permeability_name


def _mock_ic_asset_response(asset_id, name):
    """Mock response for ion channel model asset."""
    return {
        "id": str(asset_id),
        "path": f"{name}.mod",
        "full_path": f"{name}.mod",
        "is_directory": False,
        "label": AssetLabel.neuron_mechanisms,
        "content_type": ContentType.application_mod,
        "size": 100,
        "status": "created",
        "meta": {},
        "sha256_digest": "sha256_digest",
        "storage_type": "aws_s3_internal",
    }


def create_http_ic_mock(ic_id, name, httpx_mock, api_url, request_headers, with_conductance=True):
    calvast_asset_id = uuid.uuid4()
    hierarchy_id = uuid.uuid4()

    ic_model = IonChannelModel(
        id=ic_id,
        name=name,
        nmodl_suffix=name,
        description=f"{name} description",
        type="ion_channel_model",
        authorized_project_id=uuid.UUID("12341234-1234-1234-1234-123412341234"),
        subject=models.Subject(
            name="subject",
            description="",
            sex=types.Sex.male,
            species={"name": "foo", "taxonomy_id": "bar"},
        ),
        brain_region={
            "name": "foo",
            "annotation_value": 997,
            "acronym": "bar",
            "parent_structure_id": None,
            "hierarchy_id": str(hierarchy_id),
            "color_hex_triplet": "#FFFFFF",
        },
        is_temperature_dependent=False,
        temperature_celsius=34,
        neuron_block=NeuronBlock(range=[{f"g{name}bar": "S/cm2"}])
        if with_conductance
        else NeuronBlock(),
        conductance_name=f"g{name}bar" if with_conductance else None,
        max_permeability_name=None,
        assets=[_mock_ic_asset_response(calvast_asset_id, name)],
    )

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/ion-channel-model/{ic_id}",
        match_headers=request_headers,
        json=ic_model.model_dump(mode="json"),
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/ion-channel-model/{ic_id}/assets/{calvast_asset_id}",
        match_headers=request_headers,
        json=_mock_ic_asset_response(calvast_asset_id, name) | {"path": f"{name}.mod"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/ion-channel-model/{ic_id}/assets/{calvast_asset_id}/download",
        match_headers=request_headers,
        content=name,
    )


def test_create_simple_soma_morphology(tmp_path):
    (tmp_path / "morphologies").mkdir(parents=True, exist_ok=True)
    output_path = tmp_path / "morphologies" / "soma.asc"
    radius = 20.0
    icm.create_simple_soma_morphology(
        output_file=output_path,
        radius=radius,
    )
    lines = output_path.read_text().splitlines()
    assert lines[:3] == ['("CellBody"', "  (Color Red)", "  (CellBody)"]
    assert lines[-1] == ")"

    # the outline is a circle: evenly spaced points, all at the radius from the center
    points = [tuple(float(value) for value in line.split()[1:4]) for line in lines[3:-1]]
    assert len(points) == 100
    assert all(math.hypot(x, y) == pytest.approx(radius, abs=1e-5) for x, y, _ in points)
    assert all(z == 0 for *_, z in points)
    spacing = pytest.approx(2 * radius * math.sin(math.pi / 100), abs=1e-5)
    assert all(math.dist(a, b) == spacing for a, b in pairwise([*points, points[0]]))


def test_find_conductance_or_max_permeability_name():
    entity1 = DummyIonChannelModelEntity(conductance_name="gIhbar", max_permeability_name=None)
    assert icm.find_conductance_or_max_permeability_name(entity1) == "gIhbar"

    entity2 = DummyIonChannelModelEntity(conductance_name=None, max_permeability_name="pbar")
    assert icm.find_conductance_or_max_permeability_name(entity2) == "pbar"

    entity3 = DummyIonChannelModelEntity(conductance_name=None, max_permeability_name=None)
    assert icm.find_conductance_or_max_permeability_name(entity3) is None


def test_create_hoc_file(client, tmp_path, httpx_mock, api_url, request_headers):
    ion_channel_model_data = {
        "Ca_LVAst": {
            "id": uuid.uuid4(),
            "conductance": 0.011,
        },
        # ion channel with no conductance case
        "CaDynamics_DC0": {
            "id": uuid.uuid4(),
        },
    }
    create_http_ic_mock(
        ion_channel_model_data["Ca_LVAst"]["id"], "Ca_LVAst", httpx_mock, api_url, request_headers
    )
    create_http_ic_mock(
        ion_channel_model_data["CaDynamics_DC0"]["id"],
        "CaDynamics_DC0",
        httpx_mock,
        api_url,
        request_headers,
        with_conductance=False,
    )

    (tmp_path / "hocs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "mechanisms").mkdir(parents=True, exist_ok=True)
    hoc_dst = icm.create_hoc_file(
        client=client,
        ion_channel_model_data=ion_channel_model_data,
        subdir_mech=tmp_path / "mechanisms",
        subdir_hoc=tmp_path / "hocs",
    )
    assert hoc_dst == tmp_path / "hocs" / "cell.hoc"
    assert (tmp_path / "hocs" / "cell.hoc").exists()
    assert (tmp_path / "mechanisms" / "Ca_LVAst.mod").exists()
    with open(tmp_path / "hocs" / "cell.hoc") as f:
        hoc_content = f.read()
        assert "gCa_LVAstbar_Ca_LVAst = 0.011" in hoc_content
        assert "insert Ca_LVAst" in hoc_content
        assert "insert CaDynamics_DC0" in hoc_content


def test_create_hoc_file_logs_warning_when_conductance_name_missing(
    client, tmp_path, httpx_mock, api_url, request_headers, caplog
):
    ion_channel_model_data = {
        "CaDynamics_DC0": {
            "id": uuid.uuid4(),
            "conductance": 0.123,
        },
    }
    create_http_ic_mock(
        ion_channel_model_data["CaDynamics_DC0"]["id"],
        "CaDynamics_DC0",
        httpx_mock,
        api_url,
        request_headers,
        with_conductance=False,
    )

    (tmp_path / "hocs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "mechanisms").mkdir(parents=True, exist_ok=True)

    hoc_dst = icm.create_hoc_file(
        client=client,
        ion_channel_model_data=ion_channel_model_data,
        subdir_mech=tmp_path / "mechanisms",
        subdir_hoc=tmp_path / "hocs",
    )

    assert hoc_dst == tmp_path / "hocs" / "cell.hoc"
    assert "Could not find conductance parameter name for ion channel model" in caplog.text


def test_stage_sonata_from_config(client, tmp_path, httpx_mock, api_url, request_headers):
    ion_channel_model_data = {
        "Ca_LVAst": {
            "id": uuid.uuid4(),
            "conductance": 0.011,
        },
    }
    create_http_ic_mock(
        ion_channel_model_data["Ca_LVAst"]["id"], "Ca_LVAst", httpx_mock, api_url, request_headers
    )

    config_path = icm.stage_sonata_from_config(
        client=client,
        ion_channel_model_data=ion_channel_model_data,
        output_dir=tmp_path,
    )

    assert config_path == tmp_path / "circuit_config.json"
    assert (tmp_path / "morphologies" / "soma.asc").exists()
    assert (tmp_path / "mechanisms" / "Ca_LVAst.mod").exists()
    assert (tmp_path / "hocs" / "cell.hoc").exists()
    assert (tmp_path / "network" / "nodes.h5").exists()
    assert (tmp_path / "circuit_config.json").exists()
    assert (tmp_path / "node_sets.json").exists()
    config = json.loads(config_path.read_text())
    assert config["node_sets_file"] == "$BASE_DIR/node_sets.json"
    assert config["networks"]["nodes"][0]["nodes_file"] == "$BASE_DIR/network/nodes.h5"
    population = config["networks"]["nodes"][0]["populations"]["All"]
    assert "morphologies_dir" not in population
    assert population["biophysical_neuron_models_dir"] == "$BASE_DIR/hocs"
    assert population["alternate_morphologies"]["neurolucida-asc"] == "$BASE_DIR/morphologies"
    with h5py.File(tmp_path / "network" / "nodes.h5") as h5:
        group = h5["nodes/All/0"]
        assert group["mtype"][0].decode() == "GEN_mtype"
        assert group["etype"][0].decode() == "GEN_etype"
