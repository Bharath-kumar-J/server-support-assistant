"""Create the made-up servers in data/servers.

Field names follow the Redfish standard that iLO uses, but every value is invented.
Run with: python -m assistant.demo_servers
"""
import json

from . import config

OK = {"State": "Enabled", "Health": "OK"}
WARNING = {"State": "Enabled", "Health": "Warning"}
CRITICAL = {"State": "Enabled", "Health": "Critical"}


def healthy_server(number: int, model: str, host: str) -> dict:
    return {
        "Id": f"SRV-{number:02}",
        "System": {
            "HostName": host,
            "Model": model,
            "SerialNumber": f"DEMO-{number:04}",
            "PowerState": "On",
            "BiosVersion": "DEMO v1.40",
            "MemorySummary": {"TotalSystemMemoryGiB": 128},
            "Status": {**OK, "HealthRollup": "OK"},
        },
        "Manager": {"Model": "iLO 6", "FirmwareVersion": "iLO 6 v1.64", "Status": dict(OK)},
        "Thermal": {
            "Fans": [
                {"Name": f"Fan {i}", "Reading": 28, "ReadingUnits": "Percent", "Status": dict(OK)} for i in range(1, 7)
            ],
            "Temperatures": [
                {"Name": "01-Inlet Ambient", "PhysicalContext": "Intake", "ReadingCelsius": 22,
                 "UpperThresholdCritical": 42, "UpperThresholdFatal": 47, "Status": dict(OK)},
                {"Name": "02-CPU 1", "PhysicalContext": "CPU", "ReadingCelsius": 45,
                 "UpperThresholdCritical": 70, "UpperThresholdFatal": None, "Status": dict(OK)},
                {"Name": "20-Exhaust", "PhysicalContext": "Exhaust", "ReadingCelsius": 34,
                 "UpperThresholdCritical": 75, "UpperThresholdFatal": 80, "Status": dict(OK)},
            ],
        },
        "Power": {
            "PowerSupplies": [
                {"MemberId": str(i), "Name": f"Power Supply {i + 1}", "LineInputVoltage": 230,
                 "LastPowerOutputWatts": 180, "Status": dict(OK)}
                for i in range(2)
            ],
            "Redundancy": [
                {"MemberId": "0", "Name": "Power Supply Redundancy Group", "MinNumNeeded": 1, "MaxNumSupported": 2,
                 "Status": dict(OK)}
            ],
        },
        "Drives": [
            {"Id": str(bay), "Name": f"Drive Bay {bay}", "MediaType": "SSD", "Protocol": "SAS",
             "CapacityBytes": 960_000_000_000, "FailurePredicted": False, "PredictedMediaLifeLeftPercent": 91,
             "Status": dict(OK)}
            for bay in range(1, 7)
        ],
        "Memory": [
            {"DeviceLocator": f"PROC 1 DIMM {slot}", "CapacityMiB": 32768, "MemoryDeviceType": "DDR5",
             "Status": dict(OK)}
            for slot in (1, 3, 10, 12)
        ],
    }


def build_servers() -> list[dict]:
    healthy = healthy_server(1, "ProLiant DL360 Gen11", "web-01")

    failed_drive = healthy_server(2, "ProLiant DL380 Gen11", "db-01")
    failed_drive["Drives"][2]["Status"] = dict(CRITICAL)

    failing_drive = healthy_server(3, "ProLiant DL380 Gen11", "files-01")
    failing_drive["Drives"][4].update(FailurePredicted=True, Status=dict(WARNING))

    failed_fan = healthy_server(4, "ProLiant DL360 Gen11", "web-02")
    failed_fan["Thermal"]["Fans"][3].update(Reading=0, Status=dict(CRITICAL))
    for fan in failed_fan["Thermal"]["Fans"]:
        if fan["Status"]["Health"] == "OK":
            fan["Reading"] = 55

    lost_power = healthy_server(5, "ProLiant DL380 Gen11", "app-01")
    lost_power["Power"]["PowerSupplies"][1].update(
        LineInputVoltage=0, LastPowerOutputWatts=0, Status={"State": "UnavailableOffline", "Health": "Critical"}
    )
    lost_power["Power"]["Redundancy"][0]["Status"] = dict(WARNING)

    hot = healthy_server(6, "ProLiant DL325 Gen11", "edge-01")
    hot["Thermal"]["Temperatures"][0].update(ReadingCelsius=43, Status=dict(WARNING))
    for fan in hot["Thermal"]["Fans"]:
        fan["Reading"] = 78

    memory_errors = healthy_server(7, "ProLiant DL380 Gen11", "vm-01")
    memory_errors["Memory"][2]["Status"] = dict(WARNING)

    old_firmware = healthy_server(8, "ProLiant DL360 Gen11", "backup-01")
    old_firmware["Manager"]["FirmwareVersion"] = "iLO 6 v1.30"
    old_firmware["Drives"][0].update(PredictedMediaLifeLeftPercent=4, Status=dict(WARNING))

    servers = [healthy, failed_drive, failing_drive, failed_fan, lost_power, hot, memory_errors, old_firmware]
    for server in servers:
        server["System"]["Status"]["HealthRollup"] = _worst_health(server)
    return servers


def _worst_health(server: dict) -> str:
    if any(p["Status"]["Health"] == "Critical" for p in server["Drives"] + server["Memory"]):
        return "Critical"
    # One failed fan or power supply counts as a warning while the others still carry the load.
    parts = (
        server["Thermal"]["Fans"] + server["Thermal"]["Temperatures"] + server["Power"]["PowerSupplies"]
        + server["Drives"] + server["Memory"]
    )
    return "OK" if all(p["Status"]["Health"] == "OK" for p in parts) else "Warning"

if __name__ == "__main__":
    config.SERVERS_DIR.mkdir(parents=True, exist_ok=True)
    for item in build_servers():
        path = config.SERVERS_DIR / f"{item['Id']}.json"
        path.write_text(json.dumps(item, indent=2), encoding="utf-8")
        print("Wrote", path.name, "-", item["System"]["Status"]["HealthRollup"])
