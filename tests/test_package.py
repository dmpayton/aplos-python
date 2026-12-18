from importlib.metadata import version

import aplos


def test_version_matches_distribution_metadata() -> None:
    assert aplos.__version__ == version("aplos-python")


def test_public_names_are_importable() -> None:
    for name in aplos.__all__:
        assert hasattr(aplos, name), name
