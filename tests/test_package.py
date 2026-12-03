import kstock


def test_version_is_string():
    assert isinstance(kstock.__version__, str)
    assert kstock.__version__
