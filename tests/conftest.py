"""모든 테스트에서 실제 네트워크 호출을 막는다. 테스트는 가짜 transport 만 쓴다."""

import urllib.request

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("테스트에서 실제 네트워크를 부르지 않습니다.")

    monkeypatch.setattr(urllib.request, "urlopen", blocked)
