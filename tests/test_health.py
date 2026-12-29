import copy

import pytest

from assistant.demo_servers import build_servers, healthy_server
from assistant.guides import load_notes
from assistant.health import check, load_servers, overall

EXPECTED = {
    "SRV-01": [],
    "SRV-02": [("critical", "drive")],
    "SRV-03": [("warning", "drive")],
    "SRV-04": [("warning", "fan")],
    "SRV-05": [("warning", "power")],
    "SRV-06": [("warning", "temperature")],
    "SRV-07": [("warning", "memory")],
    "SRV-08": [("warning", "drive"), ("notice", "firmware")],
}


@pytest.fixture
def server():
    return healthy_server(99, "ProLiant DL380 Gen11", "test")


def found(server):
    return [(f.severity, f.component) for f in check(server)]


@pytest.mark.parametrize("item", build_servers(), ids=lambda s: s["Id"])
def test_demo_servers(item):
    assert found(item) == EXPECTED[item["Id"]]


def test_saved_servers_match_the_generator():
    assert load_servers() == {s["Id"]: s for s in build_servers()}


def test_every_finding_has_a_guide_note():
    notes = load_notes()
    assert all(f.guide_id in notes for s in build_servers() for f in check(s))


def test_two_failed_fans_are_critical(server):
    for fan in server["Thermal"]["Fans"][:2]:
        fan["Status"]["Health"] = "Critical"
    assert found(server) == [("critical", "fan")]


@pytest.mark.parametrize("reading, expected", [
    (38, []), (39, ["warning"]), (42, ["warning"]), (46, ["warning"]), (47, ["critical"]),
])
def test_temperature_limits(server, reading, expected):
    server["Thermal"]["Temperatures"][0]["ReadingCelsius"] = reading
    assert [f.severity for f in check(server)] == expected


def test_no_working_power_supply_is_critical(server):
    for supply in server["Power"]["PowerSupplies"]:
        supply["Status"]["Health"] = "Critical"
    assert found(server) == [("critical", "power")]


def test_lost_redundancy_without_a_failed_supply(server):
    server["Power"]["Redundancy"][0]["Status"]["Health"] = "Warning"
    assert found(server) == [("warning", "power")]


def test_empty_slots_are_ignored(server):
    server["Memory"][0]["Status"] = {"State": "Absent", "Health": None}
    server["Drives"][0]["Status"] = {"State": "Absent", "Health": None}
    assert check(server) == []


def test_missing_health_is_never_treated_as_healthy(server):
    server["Drives"][0]["Status"] = {"State": "Enabled"}
    server["Memory"][0]["Status"] = {"State": "Enabled", "Health": None}
    assert found(server) == [("warning", "drive"), ("warning", "memory")]


@pytest.mark.parametrize("version, old", [
    ("iLO 6 v1.59", True), ("iLO 6 v1.60", False), ("iLO 6 v1.100", False), ("iLO 6 v2.05", False), ("unknown", True),
])
def test_firmware_versions_are_compared_as_numbers(server, version, old):
    server["Manager"]["FirmwareVersion"] = version
    assert bool(check(server)) == old


def test_a_server_never_sounds_healthier_than_it_reports(server):
    server["System"]["Status"]["HealthRollup"] = "Critical"
    assert found(server) == [("critical", "system")]
    server["Thermal"]["Fans"][0]["Status"]["Health"] = "Warning"
    assert overall(check(server)) == "critical"


def test_worst_problem_comes_first(server):
    server["Manager"]["FirmwareVersion"] = "iLO 6 v1.10"
    server["Memory"][0]["Status"]["Health"] = "Critical"
    server["Thermal"]["Fans"][0]["Status"]["Health"] = "Critical"
    before = copy.deepcopy(server)
    assert [f.severity for f in check(server)] == ["critical", "warning", "notice"]
    assert server == before
