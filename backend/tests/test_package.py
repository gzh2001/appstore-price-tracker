from appstore_tracker import __version__


def test_version_is_a_pep440_public_version() -> None:
    parts = __version__.split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)
