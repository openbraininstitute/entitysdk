import os
import uuid
from types import SimpleNamespace

import pytest

from entitysdk.downloaders.memodel import download_memodel
from entitysdk.exception import StagingError
from entitysdk.models.cell_morphology import CellMorphology
from entitysdk.models.cell_morphology_protocol import CellMorphologyProtocol
from entitysdk.models.emodel import EModel
from entitysdk.models.memodel import MEModel
from entitysdk.types import AssetLabel, CellMorphologyGenerationType, ContentType, ValidationStatus


def _mock_morph_asset_response(asset_id):
    """Mock response for morphology asset."""
    return {
        "id": str(asset_id),
        "path": "foo.asc",
        "full_path": "foo.asc",
        "is_directory": False,
        "label": AssetLabel.morphology,
        "content_type": ContentType.application_asc,
        "size": 100,
        "status": "created",
        "meta": {},
        "sha256_digest": "sha256_digest",
        "storage_type": "aws_s3_internal",
    }


def _mock_ic_asset_response(asset_id):
    """Mock response for ion channel model asset."""
    return {
        "id": str(asset_id),
        "path": "foo.mod",
        "full_path": "foo.mod",
        "is_directory": False,
        "label": AssetLabel.neuron_mechanisms,
        "content_type": ContentType.application_mod,
        "size": 100,
        "status": "created",
        "meta": {},
        "sha256_digest": "sha256_digest",
        "storage_type": "aws_s3_internal",
    }


def _mock_emodel_asset_response(asset_id):
    """Mock response for emodel asset."""
    return {
        "id": str(asset_id),
        "path": "foo.hoc",
        "full_path": "foo.hoc",
        "is_directory": False,
        "label": AssetLabel.neuron_hoc,
        "content_type": ContentType.application_hoc,
        "size": 100,
        "status": "created",
        "meta": {},
        "sha256_digest": "sha256_digest",
        "storage_type": "aws_s3_internal",
    }


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_download_memodel(
    tmp_path,
    client,
    httpx_mock,
    api_url,
    request_headers,
    max_concurrent,
):
    """Test downloading all memodel-related files from an MEModel entity."""
    memodel_id = uuid.uuid4()
    morph_id = uuid.uuid4()
    emodel_id = uuid.uuid4()
    ic_model_id = uuid.uuid4()
    morph_asset_id = uuid.uuid4()
    emodel_asset_id = uuid.uuid4()
    ic_asset_id = uuid.uuid4()
    hierarchy_id = uuid.uuid4()

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/cell-morphology/{morph_id}/assets/{morph_asset_id}",
        match_headers=request_headers,
        json=_mock_morph_asset_response(morph_asset_id) | {"path": "foo.asc"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/cell-morphology/{morph_id}/assets/{morph_asset_id}/download",
        match_headers=request_headers,
        content="foo",
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/emodel/{emodel_id}/assets/{emodel_asset_id}",
        match_headers=request_headers,
        json=_mock_emodel_asset_response(emodel_asset_id) | {"path": "foo.hoc"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/emodel/{emodel_id}/assets/{emodel_asset_id}/download",
        match_headers=request_headers,
        content="foo",
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/ion-channel-model/{ic_model_id}/assets/{ic_asset_id}",
        match_headers=request_headers,
        json=_mock_ic_asset_response(ic_asset_id) | {"path": "foo.mod"},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/ion-channel-model/{ic_model_id}/assets/{ic_asset_id}/download",
        match_headers=request_headers,
        content="foo",
    )

    httpx_mock.add_response(
        method="GET",
        url=f"{api_url}/emodel/{emodel_id}",
        match_headers=request_headers,
        json={
            "id": str(emodel_id),
            "name": "foo",
            "description": "",
            "type": "emodel",
            "authorized_project_id": str(uuid.UUID("12341234-1234-1234-1234-123412341234")),
            "species": {"name": "foo", "taxonomy_id": "bar"},
            "brain_region": {
                "name": "foo",
                "annotation_value": 997,
                "acronym": "bar",
                "parent_structure_id": None,
                "hierarchy_id": str(hierarchy_id),
                "color_hex_triplet": "#FFFFFF",
            },
            "iteration": "foofoo",
            "score": 42,
            "seed": 0,
            "ion_channel_models": [
                {
                    "id": str(ic_model_id),
                    "name": "foo",
                    "nmodl_suffix": "Ca_HVA",
                    "description": "foo description",
                    "type": "ion_channel_model",
                    "authorized_project_id": str(uuid.UUID("12341234-1234-1234-1234-123412341234")),
                    "subject": {
                        "name": "subject",
                        "description": "",
                        "sex": "male",
                        "species": {"name": "foo", "taxonomy_id": "bar"},
                    },
                    "brain_region": {
                        "name": "foo",
                        "annotation_value": 997,
                        "acronym": "bar",
                        "parent_structure_id": None,
                        "hierarchy_id": str(hierarchy_id),
                        "color_hex_triplet": "#FFFFFF",
                    },
                    "is_temperature_dependent": False,
                    "temperature_celsius": 34,
                    "neuron_block": {},
                    "assets": [_mock_ic_asset_response(ic_asset_id)],
                }
            ],
            "assets": [_mock_emodel_asset_response(emodel_asset_id)],
        },
    )

    cell_morphology_protocol = CellMorphologyProtocol(
        name="protocol", description="", generation_type=CellMorphologyGenerationType.placeholder
    )
    memodel = MEModel(
        id=memodel_id,
        name="foo",
        description="",
        species={"name": "foo", "taxonomy_id": "bar"},
        brain_region={
            "name": "foo",
            "annotation_value": 997,
            "acronym": "bar",
            "parent_structure_id": None,
            "hierarchy_id": str(hierarchy_id),
            "color_hex_triplet": "#FFFFFF",
        },
        validation_status=ValidationStatus.done,
        morphology=CellMorphology(
            location=None,
            id=morph_id,
            name="foo",
            description="",
            cell_morphology_protocol=cell_morphology_protocol,
            assets=[_mock_morph_asset_response(morph_asset_id)],
        ),
        emodel=EModel(
            id=emodel_id,
            name="foo",
            description="",
            species={"name": "foo", "taxonomy_id": "bar"},
            brain_region={
                "name": "foo",
                "annotation_value": 997,
                "acronym": "bar",
                "parent_structure_id": None,
                "hierarchy_id": str(hierarchy_id),
                "color_hex_triplet": "#FFFFFF",
            },
            iteration="foofoo",
            score=42,
            seed=0,
            # assets=[
            #     _mock_emodel_asset_response(emodel_asset_id)
            # ]
        ),
    )

    downloaded_memodel = download_memodel(
        client=client,
        memodel=memodel,
        output_dir=tmp_path,
        max_concurrent=max_concurrent,
    )
    assert downloaded_memodel.hoc_path.is_file()
    assert downloaded_memodel.morphology_paths
    assert all(p.is_file() for p in downloaded_memodel.morphology_paths)
    assert downloaded_memodel.mechanisms_dir.is_dir()
    assert len(os.listdir(downloaded_memodel.mechanisms_dir)) == 1


class DummyClient:
    def get_entity(self, entity_id, entity_type):
        class DummyEModel:
            ion_channel_models = []
            id = "dummy_id"

        return DummyEModel()


def _dummy_morphology(*content_types):
    """A stand-in morphology carrying one asset per given content type.

    The set of morphology formats staged is read from these assets, so a test controls
    availability by choosing which content types the morphology carries.
    """
    return SimpleNamespace(
        assets=[SimpleNamespace(content_type=content_type) for content_type in content_types]
    )


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_download_memodel_hoc_missing(tmp_path, max_concurrent, monkeypatch):
    class DummyMEModel:
        emodel = type("EModel", (), {"id": "dummy_id"})()
        morphology = _dummy_morphology(ContentType.application_asc)

    def dummy_download_hoc(client, emodel, path):
        return tmp_path / "nonexistent_hoc_file.hoc"

    def dummy_download_morphology(client, morphology, path, fmt):
        morph_file = path / "dummy.asc"
        morph_file.parent.mkdir(parents=True, exist_ok=True)
        morph_file.write_text("asc")
        return morph_file

    import entitysdk.downloaders.memodel as memodel_mod

    monkeypatch.setattr(memodel_mod, "download_hoc", dummy_download_hoc)
    monkeypatch.setattr(memodel_mod, "download_morphology", dummy_download_morphology)
    with pytest.raises(StagingError) as excinfo:
        download_memodel(DummyClient(), DummyMEModel(), tmp_path, max_concurrent=max_concurrent)
    assert "HOC file does not exist" in str(excinfo.value)


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_download_memodel_stages_every_available_format(tmp_path, max_concurrent, monkeypatch):
    """Every format the morphology carries is staged; a format it lacks is simply not staged."""

    class DummyMEModel:
        emodel = type("EModel", (), {"id": "dummy_id"})()
        # Carries swc and asc but not h5, so only those two are staged.
        morphology = _dummy_morphology(ContentType.application_swc, ContentType.application_asc)

    def dummy_download_hoc(client, emodel, path):
        hoc_file = tmp_path / "dummy.hoc"
        hoc_file.write_text("hoc")
        return hoc_file

    def dummy_download_morphology(client, morphology, path, fmt):
        morph_file = path / f"dummy.{fmt}"
        morph_file.parent.mkdir(parents=True, exist_ok=True)
        morph_file.write_text(fmt)
        return morph_file

    import entitysdk.downloaders.memodel as memodel_mod

    monkeypatch.setattr(memodel_mod, "download_hoc", dummy_download_hoc)
    monkeypatch.setattr(memodel_mod, "download_morphology", dummy_download_morphology)
    result = download_memodel(
        DummyClient(), DummyMEModel(), tmp_path, max_concurrent=max_concurrent
    )
    assert {p.name for p in result.morphology_paths} == {"dummy.swc", "dummy.asc"}


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_download_memodel_raises_when_no_morphology_format_available(
    tmp_path, max_concurrent, monkeypatch
):
    class DummyMEModel:
        id = "dummy_id"
        emodel = type("EModel", (), {"id": "dummy_id"})()
        # No morphology assets at all: nothing to stage.
        morphology = _dummy_morphology()

    def dummy_download_hoc(client, emodel, path):
        hoc_file = tmp_path / "dummy.hoc"
        hoc_file.write_text("hoc")
        return hoc_file

    def dummy_download_morphology(client, morphology, path, fmt):
        morph_file = path / f"dummy.{fmt}"
        morph_file.parent.mkdir(parents=True, exist_ok=True)
        morph_file.write_text(fmt)
        return morph_file

    import entitysdk.downloaders.memodel as memodel_mod

    monkeypatch.setattr(memodel_mod, "download_hoc", dummy_download_hoc)
    monkeypatch.setattr(memodel_mod, "download_morphology", dummy_download_morphology)
    with pytest.raises(StagingError, match="No morphology file found"):
        download_memodel(DummyClient(), DummyMEModel(), tmp_path, max_concurrent=max_concurrent)
