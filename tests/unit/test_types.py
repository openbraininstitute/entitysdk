import uuid

import pytest

from entitysdk.models.asset import Asset
from entitysdk.models.entity import Entity
from entitysdk.models.types import (
    ensure_id_is_none,
    ensure_id_is_set,
)
from entitysdk.types import (
    AssetLabel,
    ContentType,
    StorageType,
    TaskActivityType,
    TaskConfigType,
)
from tests.unit.util import MOCK_UUID


def _asset(*, asset_id: uuid.UUID | None = MOCK_UUID) -> Asset:
    return Asset(
        id=asset_id,
        path="path/to/asset",
        full_path="full/path/to/asset",
        storage_type=StorageType.aws_s3_internal,
        label=AssetLabel.morphology,
        is_directory=False,
        content_type=ContentType.text_plain,
        size=1,
    )


def test_ensure_id_is_none_accepts_entity_without_id():
    entity = Entity()
    assert ensure_id_is_none(entity) is entity


def test_ensure_id_is_none_rejects_entity_with_id():
    entity = Entity(id=MOCK_UUID)
    with pytest.raises(ValueError, match="Resource id must be None"):
        ensure_id_is_none(entity)


def test_ensure_id_is_none_accepts_asset_without_id():
    asset = _asset(asset_id=None)
    assert ensure_id_is_none(asset) is asset


def test_ensure_id_is_set_accepts_entity_with_id():
    entity = Entity(id=MOCK_UUID)
    assert ensure_id_is_set(entity) is entity


def test_ensure_id_is_set_rejects_entity_without_id():
    entity = Entity()
    with pytest.raises(ValueError, match="Resource must have an id"):
        ensure_id_is_set(entity)


def test_ensure_id_is_set_accepts_asset_with_id():
    asset = _asset()
    assert ensure_id_is_set(asset) is asset


def test_ensure_id_is_set_rejects_asset_without_id():
    asset = _asset(asset_id=None)
    with pytest.raises(ValueError, match="Resource must have an id"):
        ensure_id_is_set(asset)


def test_asset_label_includes_compartment_sets():
    assert AssetLabel.compartment_sets.value == "compartment_sets"


def test_task_types_include_circuit_single_build():
    assert TaskConfigType.circuit_single_build__campaign.value == ("circuit_single_build__campaign")
    assert TaskConfigType.circuit_single_build__config.value == "circuit_single_build__config"
    assert TaskActivityType.circuit_single_build__config_generation.value == (
        "circuit_single_build__config_generation"
    )
    assert TaskActivityType.circuit_single_build__execution.value == (
        "circuit_single_build__execution"
    )


def test_task_types_include_memodel_build():
    assert TaskConfigType.memodel_build__campaign.value == "memodel_build__campaign"
    assert TaskConfigType.memodel_build__config.value == "memodel_build__config"
    assert TaskActivityType.memodel_build__config_generation.value == (
        "memodel_build__config_generation"
    )
    assert TaskActivityType.memodel_build__execution.value == "memodel_build__execution"


def test_task_types_include_em_cell_mesh_conversion():
    assert TaskConfigType.em_cell_mesh_conversion__config.value == (
        "em_cell_mesh_conversion__config"
    )
    assert TaskActivityType.em_cell_mesh_conversion__execution.value == (
        "em_cell_mesh_conversion__execution"
    )


def test_task_types_include_memodel_validation():
    assert TaskConfigType.memodel_validation__campaign.value == "memodel_validation__campaign"
    assert TaskConfigType.memodel_validation__config.value == "memodel_validation__config"
    assert TaskActivityType.memodel_validation__config_generation.value == (
        "memodel_validation__config_generation"
    )
    assert TaskActivityType.memodel_validation__execution.value == "memodel_validation__execution"
