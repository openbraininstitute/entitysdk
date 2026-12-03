from entitysdk import config as test_module


def test_settings_without_env(monkeypatch):
    monkeypatch.delenv("ENTITYSDK_PAGE_SIZE", raising=False)
    settings = test_module.Settings()
    assert settings.page_size is None


def test_settings_with_env(monkeypatch):
    monkeypatch.setenv("ENTITYSDK_PAGE_SIZE", "123")
    settings = test_module.Settings()
    assert settings.page_size == 123


def test_entitycore_limits_default_to_the_server_values(monkeypatch):
    monkeypatch.delenv("ENTITYSDK_ASSET_POST_MAX_SIZE", raising=False)
    monkeypatch.delenv("ENTITYSDK_DIRECTORY_ADD_FILES_MAX", raising=False)
    settings = test_module.Settings()
    assert settings.asset_post_max_size == 150 * 1024**2
    assert settings.directory_add_files_max == 10


def test_entitycore_limits_follow_the_environment(monkeypatch):
    monkeypatch.setenv("ENTITYSDK_ASSET_POST_MAX_SIZE", "1024")
    monkeypatch.setenv("ENTITYSDK_DIRECTORY_ADD_FILES_MAX", "25")
    settings = test_module.Settings()
    assert settings.asset_post_max_size == 1024
    assert settings.directory_add_files_max == 25


def test_single_put_limit_is_not_a_setting():
    assert test_module.S3_SINGLE_PUT_MAX_SIZE == 5 * 1024**3
    assert not hasattr(test_module.Settings(), "s3_single_put_max_size")
