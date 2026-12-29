"""Decide what is wrong with a server. Plain rules, no language model.

Each rule reads Redfish fields and names the guide note that explains the fix.
"""
import json
import re
from dataclasses import dataclass

from . import config

SEVERITIES = ("critical", "warning", "notice")  # worst first
HOT_SPOT_MARGIN = 3  # HPE's Gen11 guide calls a sensor within 3°C of its caution level a hot spot
LOW_SSD_LIFE = 10  # percent; chosen for this demo


@dataclass(frozen=True)
class Finding:
    severity: str
    component: str  # drive, fan, temperature, power, memory, firmware or system
    message: str
    guide_id: str


def load_servers() -> dict[str, dict]:
    servers = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(config.SERVERS_DIR.glob("*.json"))]
    if not servers:
        raise RuntimeError("No servers found. Run: python -m assistant.demo_servers")
    return {s["Id"]: s for s in servers}


def _health(part: dict) -> str:
    return part.get("Status", {}).get("Health") or "Unknown"


def _installed(parts: list[dict]) -> list[dict]:
    return [p for p in parts if p.get("Status", {}).get("State") != "Absent"]


def _check_drives(server: dict) -> list[Finding]:
    found = []
    for drive in _installed(server["Drives"]):
        name, life = f"The drive in bay {drive['Id']}", drive.get("PredictedMediaLifeLeftPercent")
        if _health(drive) == "Critical":
            found.append(Finding("critical", "drive", f"{name} has failed.", "drive-failed"))
        elif drive.get("FailurePredicted"):
            found.append(Finding("warning", "drive", f"{name} is predicted to fail soon.", "drive-predicted"))
        elif life is not None and life <= LOW_SSD_LIFE:
            found.append(Finding("warning", "drive", f"{name} is worn out: {life}% of its life is left.", "ssd-wear"))
        elif _health(drive) != "OK":
            found.append(Finding("warning", "drive", f"{name} reports a problem.", "drive-failed"))
    return found


def _check_fans(server: dict) -> list[Finding]:
    bad = [f["Name"] for f in _installed(server["Thermal"]["Fans"]) if _health(f) != "OK"]
    if not bad:
        return []
    # On HPE's health light, one failed fan is amber and two or more are red.
    severity = "critical" if len(bad) > 1 else "warning"
    verb = "have" if len(bad) > 1 else "has"
    return [Finding(severity, "fan", f"{' and '.join(bad)} {verb} failed.", "fan-failed")]


def _check_temperatures(server: dict) -> list[Finding]:
    found = []
    for sensor in _installed(server["Thermal"]["Temperatures"]):
        reading, caution, critical = (
            sensor.get(k) for k in ("ReadingCelsius", "UpperThresholdCritical", "UpperThresholdFatal")
        )
        if reading is None:
            continue
        name = f"Sensor {sensor['Name']} reads {reading}°C"
        if critical is not None and reading >= critical:
            found.append(Finding("critical", "temperature", f"{name}, at or above its critical level of {critical}°C.", "overheating"))
        elif caution is not None and reading >= caution:
            found.append(Finding("warning", "temperature", f"{name}, at or above its caution level of {caution}°C.", "overheating"))
        elif caution is not None and reading >= caution - HOT_SPOT_MARGIN:
            found.append(Finding("warning", "temperature", f"{name}, close to its caution level of {caution}°C.", "overheating"))
    return found


def _check_power(server: dict) -> list[Finding]:
    supplies = _installed(server["Power"]["PowerSupplies"])
    bad = [s for s in supplies if _health(s) != "OK"]
    if bad:
        names = " and ".join(s["Name"] for s in bad)
        no_input = all(s.get("LineInputVoltage") == 0 for s in bad)
        reason = "has no input power" if no_input else "has a fault"
        if len(bad) == len(supplies):
            return [Finding("critical", "power", f"{names} {reason}. No healthy power supply is left.", "power-supply-failed")]
        return [Finding("warning", "power", f"{names} {reason}. The server has no backup power supply.", "power-redundancy")]
    if any(_health(group) != "OK" for group in server["Power"].get("Redundancy", [])):
        return [Finding("warning", "power", "Power supply redundancy is lost.", "power-redundancy")]
    return []


def _check_memory(server: dict) -> list[Finding]:
    found = []
    for dimm in _installed(server["Memory"]):
        if _health(dimm) == "Critical":
            found.append(Finding("critical", "memory", f"Memory module {dimm['DeviceLocator']} has failed.", "memory-uncorrectable"))
        elif _health(dimm) != "OK":
            found.append(Finding("warning", "memory", f"Memory module {dimm['DeviceLocator']} may fail soon.", "memory-correctable"))
    return found


def _version(text: str) -> tuple[int, ...]:
    match = re.search(r"(\d+(?:\.\d+)+)", text)
    return tuple(int(n) for n in match.group(1).split(".")) if match else ()


def _check_firmware(server: dict) -> list[Finding]:
    installed = server["Manager"]["FirmwareVersion"]
    if _version(installed) >= _version(config.MINIMUM_ILO_VERSION):
        return []
    message = f"The firmware is old: {installed}. This demo expects v{config.MINIMUM_ILO_VERSION} or newer."
    return [Finding("notice", "firmware", message, "firmware-update")]


def check(server: dict) -> list[Finding]:
    """Every problem found, worst first."""
    found = [
        finding
        for rule in (_check_drives, _check_fans, _check_temperatures, _check_power, _check_memory, _check_firmware)
        for finding in rule(server)
    ]
    rollup = server["System"]["Status"].get("HealthRollup", "OK")
    reported = {"OK": None, "Warning": "warning"}.get(rollup, "critical")
    if reported and all(SEVERITIES.index(f.severity) > SEVERITIES.index(reported) for f in found):
        # Never make a server sound healthier than it says it is.
        message = f"The server reports {rollup.lower()} health, but these checks didn't find the cause."
        found.append(Finding(reported, "system", message, "remote-diagnosis"))
    return sorted(found, key=lambda f: SEVERITIES.index(f.severity))


def overall(findings: list[Finding]) -> str:
    return findings[0].severity if findings else "healthy"
