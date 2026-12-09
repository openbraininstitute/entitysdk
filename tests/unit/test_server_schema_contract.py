"""Contract checks between SDK models and entitycore ``*Create`` schemas.

The snapshot ``data/entitycore_create_schemas.json`` is refreshed by
``tox -e generate-server-schemas``.
"""

import inspect
import json
import types
import typing
from pathlib import Path

import pytest
from pydantic import BaseModel

import entitysdk.models
from entitysdk.serdes import SERIALIZATION_EXCLUDE_KEYS, serialize_model

SNAPSHOT = json.loads(
    (Path(__file__).parent / "data" / "entitycore_create_schemas.json").read_text()
)

# Popped by the activity serializer when falsy, so None is never sent.
SERIALIZER_HANDLED = {"used", "generated"}


def _sdk_models_with_create_schema():
    for name, cls in sorted(vars(entitysdk.models).items()):
        if inspect.isclass(cls) and issubclass(cls, BaseModel) and f"{name}Create" in SNAPSHOT:
            yield pytest.param(cls, SNAPSHOT[f"{name}Create"], id=name)


def _allows_none(annotation) -> bool:
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        return _allows_none(typing.get_args(annotation)[0])
    if origin in (typing.Union, types.UnionType):
        return type(None) in typing.get_args(annotation)
    return annotation is type(None)


def _create_property(field_name: str, properties: dict) -> str | None:
    for key in (field_name, f"{field_name}_id", f"{field_name}_ids"):
        if key in properties:
            return key
    return None


@pytest.mark.parametrize(("model", "properties"), _sdk_models_with_create_schema())
def test_optional_non_nullable_create_fields_are_not_sent_as_null(model, properties):
    """A field the SDK allows to be None must not serialize ``null`` where entitycore
    has a non-nullable default (the server would reject it instead of applying the default).
    """
    offending = []
    for field_name, field in model.model_fields.items():
        if field_name in SERIALIZATION_EXCLUDE_KEYS | SERIALIZER_HANDLED:
            continue
        key = _create_property(field_name, properties)
        if key is None:
            continue
        prop = properties[key]
        if prop["required"] or prop["nullable"] or not prop["has_default"]:
            continue
        if _allows_none(field.annotation) and field.exclude_if is None:
            offending.append(f"{field_name} -> {key}")
    assert not offending, (
        f"{model.__name__}: fields may serialize as null but entitycore Create is "
        f"non-nullable with a default; use the server default or OmitIfNone: {offending}"
    )


def test_omit_if_none_drops_key_on_serialize():
    model = entitysdk.models.SkeletonizationCampaign(
        name="campaign",
        description="description",
        scan_parameters={},
    )
    assert "input_meshes" not in serialize_model(model)

    model = model.model_copy(update={"input_meshes": []})
    assert serialize_model(model)["input_meshes"] == []
