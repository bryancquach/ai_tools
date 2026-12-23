import pytest


@pytest.fixture
def service():
    from minipkg.service import Service
    return Service()
