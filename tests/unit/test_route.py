import pytest

from entitysdk import route as test_module
from entitysdk.exception import RouteNotFoundError
from entitysdk.models.entity import Entity


def test_get_route_name():
    res = test_module.get_route_name(Entity)
    assert res == "entity"


def test_get_route_name__raises():
    with pytest.raises(RouteNotFoundError):
        test_module.get_route_name(int)


def test_get_entities_endpoint(api_url):
    res = test_module.get_entities_endpoint(api_url=api_url, entity_type=Entity)
    assert res == f"{api_url}/entity"

    res = test_module.get_entities_endpoint(api_url=api_url, entity_type=Entity, admin=False)
    assert res == f"{api_url}/entity"

    res = test_module.get_entities_endpoint(api_url=api_url, entity_type=Entity, admin=True)
    assert res == f"{api_url}/admin/entity"


def test_get_entities_endpoint__with_entity_id(api_url):
    res = test_module.get_entities_endpoint(api_url=api_url, entity_type=Entity, entity_id="1")
    assert res == f"{api_url}/entity/1"


def test_get_assets_endpoint(api_url):
    res = test_module.get_assets_endpoint(api_url=api_url, entity_type=Entity, entity_id="1")
    assert res == f"{api_url}/entity/1/assets"

    res = test_module.get_assets_endpoint(
        api_url=api_url, entity_type=Entity, entity_id="1", asset_id="2"
    )
    assert res == f"{api_url}/entity/1/assets/2"


def test_get_entity_derivations_endpoint(api_url):
    res = test_module.get_entity_derivations_endpoint(
        api_url=api_url, entity_type=Entity, entity_id="1", admin=False
    )
    assert res == f"{api_url}/entity/1/derived-from"

    res = test_module.get_entity_derivations_endpoint(
        api_url=api_url, entity_type=Entity, entity_id="1", admin=True
    )
    assert res == f"{api_url}/admin/entity/1/derived-from"


def test_add_files_endpoint_directory(api_url):
    res = test_module.add_files_endpoint_directory(
        api_url=api_url, entity_type=Entity, entity_id="1", asset_id="2"
    )
    assert res == f"{api_url}/entity/1/assets/2/directory/add"
