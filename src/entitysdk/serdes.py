"""Serialization and deserialization of entities."""

from typing import Any, TypeVar

from pydantic import BaseModel as PydanticBaseModel
from pydantic import TypeAdapter

from entitysdk.config import settings
from entitysdk.models.activity import Activity
from entitysdk.models.base import BaseModel

SERIALIZATION_EXCLUDE_KEYS = {
    "assets",
    "creation_date",
    "id",
    "update_date",
    "generated_from_derivations",
    "generated_by_derivations",
}

TBaseModel = TypeVar("TBaseModel", bound=BaseModel)


def deserialize_model(json_data: dict, entity_type: type[TBaseModel]) -> TBaseModel:
    """Deserialize json into entity.

    The presence of extra fields can be tolerated only during the deserialization
    and not in the model itself, accordingly to settings.deserialize_model_extra.
    """
    return entity_type.model_validate(json_data, extra=settings.deserialize_model_extra)


def deserialize_model_json(json: str | bytes, entity_type: type[TBaseModel]) -> TBaseModel:
    """Deserialize a JSON document into an entity."""
    return entity_type.model_validate_json(json, extra=settings.deserialize_model_extra)


def serialize_model_create(model: BaseModel) -> dict:
    """Serialize a model into a create (POST) payload.

    Fields that are ``None`` only because they were never set are omitted, also in
    nested models, so the server applies its defaults. A ``None`` set explicitly is
    sent as ``null`` (entitycore has required fields that accept ``null``). Values
    inside free-form dict fields are kept as they are.
    """
    exclude = dict.fromkeys(SERIALIZATION_EXCLUDE_KEYS, True) | _unset_none_fields(model)
    return _serialize(model, exclude=exclude, exclude_unset=False)


def serialize_model_update(model: BaseModel) -> dict:
    """Serialize a model into an update (PATCH) payload.

    Only fields explicitly set on the model are sent (via the constructor,
    assignment, ``model_copy(update=...)``, or returned by the server). An
    explicitly set ``None`` is kept, so nullable fields can be cleared.
    """
    return _serialize(model, exclude=SERIALIZATION_EXCLUDE_KEYS, exclude_unset=True)


def serialize_model(model: BaseModel) -> dict:
    """Serialize a model into a create payload (alias of ``serialize_model_create``)."""
    return serialize_model_create(model)


def _serialize(model: BaseModel, *, exclude: set[str] | dict, exclude_unset: bool) -> dict:
    data = model.model_dump(mode="json", exclude=exclude, exclude_unset=exclude_unset)
    if isinstance(model, Activity):
        data = _convert_activity_entities_to_ids(data)
    return _convert_identifiables_to_ids(data)


def _unset_none_fields(model: PydanticBaseModel) -> dict:
    """Build a ``model_dump`` exclude spec for fields that are ``None`` and were never set."""
    exclude: dict = {}
    for name in type(model).model_fields:
        value = getattr(model, name)
        if value is None:
            if name not in model.model_fields_set:
                exclude[name] = True
        elif nested := _nested_unset_none_fields(value):
            exclude[name] = nested
    return exclude


def _nested_unset_none_fields(value: Any) -> dict:
    if isinstance(value, PydanticBaseModel):
        return _unset_none_fields(value)
    if isinstance(value, list | tuple):
        items = enumerate(value)
    elif isinstance(value, dict):
        items = value.items()
    else:
        return {}
    return {key: spec for key, item in items if (spec := _nested_unset_none_fields(item))}


def serialize_dict(data: dict) -> dict:
    """Serialize a model dictionary into json."""
    processed = _convert_identifiables_to_ids(data)
    json_data = TypeAdapter(dict).dump_python(
        processed,
        mode="json",
    )
    return json_data


def _convert_identifiables_to_ids(data: dict) -> dict:
    result = {}

    for key, value in data.items():
        if isinstance(value, dict):
            if "id" in value:
                new_key = f"{key}_id"
                result[new_key] = value["id"]
            else:
                result[key] = _convert_identifiables_to_ids(value)

        elif isinstance(value, list) and all(
            isinstance(item, dict) and "id" in item for item in value
        ):
            result[key] = [{"id": item["id"]} for item in value]

        else:
            result[key] = value

    return result


def _convert_activity_entities_to_ids(data: dict) -> dict:
    if (used := data.pop("used", None)) is not None:
        data["used_ids"] = [u["id"] for u in used]

    if (generated := data.pop("generated", None)) is not None:
        data["generated_ids"] = [g["id"] for g in generated]

    return data
