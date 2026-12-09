import uuid
from datetime import datetime, timezone

import pytest

from entitysdk import serdes as test_module
from entitysdk.models.activity import Activity
from entitysdk.models.core import Identifiable, Struct
from entitysdk.models.entity import Entity

from .util import MOCK_UUID

UTC = timezone.utc


class E1(Struct):
    a: str
    b: int


class E2(Identifiable):
    a: str
    b: int


class E3(Identifiable):
    a: E1
    b: E2


@pytest.mark.parametrize(
    "entity, expected",
    [
        (
            E1(a="foo", b=1),
            {"a": "foo", "b": 1},
        ),
        (
            E2(id=MOCK_UUID, a="foo", b=1),
            {"a": "foo", "b": 1},
        ),
        (
            E3(
                id=MOCK_UUID,
                a=E1(a="foo", b=1),
                b=E2(id=MOCK_UUID, a="foo", b=1),
            ),
            {
                "a": {"a": "foo", "b": 1},
                "b_id": str(MOCK_UUID),
            },
        ),
    ],
)
def test_serialize_model_create(entity, expected):
    assert test_module.serialize_model_create(entity) == expected
    assert test_module.serialize_model(entity) == expected


def test_deserialization():
    pass


def test_serialize_activity():
    e1 = Entity(id=uuid.uuid4())
    e2 = Entity(id=uuid.uuid4())
    activity = Activity(
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        used=[e1],
        generated=[e2],
        status="running",
    )

    data = test_module.serialize_model_create(activity)

    assert data["used_ids"] == [str(e1.id)]
    assert data["generated_ids"] == [str(e2.id)]
    assert data["start_time"] is not None
    assert data["end_time"] is not None

    activity = Activity(
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        status="running",
    )

    data = test_module.serialize_model_create(activity)

    assert "used_ids" not in data
    assert "generated_ids" not in data


class E4(Identifiable):
    a: str | None = None
    b: E1 | None = None
    c: dict | None = None
    d: int = 1


class E5(Identifiable):
    a: str | None = None


def test_serialize_model_create__omits_unset_none():
    entity = E4(c={"k": None})
    assert test_module.serialize_model_create(entity) == {"c": {"k": None}, "d": 1}


def test_serialize_model_create__keeps_explicit_none():
    entity = E4(a=None, b=None)
    assert test_module.serialize_model_create(entity) == {"a": None, "b": None, "d": 1}

    entity = E4.model_validate({"a": None})
    assert test_module.serialize_model_create(entity) == {"a": None, "d": 1}


def test_serialize_model_create__required_nullable_field():
    class RequiredNullable(Struct):
        a: int | None

    assert test_module.serialize_model_create(RequiredNullable(a=None)) == {"a": None}


def test_serialize_model_create__omits_none_in_nested_models():
    class Nested(Struct):
        x: int | None = None
        y: int = 2

    class Parent(Struct):
        nested: Nested

    assert test_module.serialize_model_create(Parent(nested=Nested())) == {"nested": {"y": 2}}
    assert test_module.serialize_model_create(Parent(nested=Nested(x=None))) == {
        "nested": {"x": None, "y": 2}
    }

    class ParentList(Struct):
        items: list[Nested]
        mapping: dict[str, Nested]

    entity = ParentList(items=[Nested(), Nested(x=None)], mapping={"k": Nested()})
    assert test_module.serialize_model_create(entity) == {
        "items": [{"y": 2}, {"x": None, "y": 2}],
        "mapping": {"k": {"y": 2}},
    }


def test_serialize_model_update__sends_only_set_fields():
    entity = E4(a="foo")
    assert test_module.serialize_model_update(entity) == {"a": "foo"}


def test_serialize_model_update__keeps_explicit_none():
    entity = E4(a=None, b=None)
    assert test_module.serialize_model_update(entity) == {"a": None, "b": None}

    entity = E5(a="foo").evolve(a=None)
    assert test_module.serialize_model_update(entity) == {"a": None}


def test_serialize_model_update__converts_identifiables_to_ids():
    entity = E3(a=E1(a="foo", b=1), b=E2(id=MOCK_UUID, a="foo", b=1))
    assert test_module.serialize_model_update(entity) == {
        "a": {"a": "foo", "b": 1},
        "b_id": str(MOCK_UUID),
    }


def test_serialize_model_update__activity():
    e1 = Entity(id=uuid.uuid4())
    start_time = datetime(2025, 1, 1, tzinfo=UTC)

    data = test_module.serialize_model_update(Activity(start_time=start_time, used=[e1]))
    assert data == {"start_time": "2025-01-01T00:00:00Z", "used_ids": [str(e1.id)]}

    data = test_module.serialize_model_update(
        Activity(start_time=start_time, used=[], end_time=None)
    )
    assert data == {"start_time": "2025-01-01T00:00:00Z", "used_ids": [], "end_time": None}


def test_serialize_dict__keeps_none():
    assert test_module.serialize_dict({"a": None, "b": 1}) == {"a": None, "b": 1}


def test_deserialize_activity__null_start_time():
    from entitysdk.models import SimulationExecution, TaskActivity

    data = {"id": str(MOCK_UUID), "start_time": None, "used": [], "generated": []}

    assert test_module.deserialize_model(data, SimulationExecution).start_time is None
    activity = test_module.deserialize_model({**data, "task_activity_type": None}, TaskActivity)
    assert activity.start_time is None
    assert activity.task_activity_type is None
