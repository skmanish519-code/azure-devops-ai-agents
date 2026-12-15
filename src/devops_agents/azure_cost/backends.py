"""Cost and inventory data: a Cost Management export file, or the Azure REST APIs.

Live mode only reads. It calls the Cost Management Query API and Azure
Resource Graph with DefaultAzureCredential (workload identity / OIDC in CI,
`az login` on a laptop). Give the identity the built-in "Cost Management
Reader" and "Reader" roles and nothing more.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

ARM = "https://management.azure.com"
COST_API = "2023-11-01"
GRAPH_API = "2022-10-01"

IDLE_TYPES = (
    "microsoft.compute/disks",
    "microsoft.compute/snapshots",
    "microsoft.compute/virtualmachines",
    "microsoft.compute/virtualmachinescalesets",
    "microsoft.network/publicipaddresses",
    "microsoft.web/serverfarms",
)
INVENTORY_QUERY = (
    "Resources | project id, name, type, resourceGroup, location, sku, tags, "
    "properties = iff(type in~ ({types}), properties, dynamic(null))"
).format(types=", ".join(f"'{t}'" for t in IDLE_TYPES))


@dataclass(frozen=True)
class CostRecord:
    date: dt.date
    resource_id: str
    resource_group: str
    service: str
    cost: float
    currency: str


class CostBackend(Protocol):
    def records(self, days: int) -> list[CostRecord]: ...

    def inventory(self) -> list[dict[str, Any]]: ...


_ALIASES = {
    "date": ("date", "usagedate", "usage_date"),
    "resource_id": ("resourceid", "instanceid", "instancename"),
    "resource_group": ("resourcegroup", "resourcegroupname"),
    "service": ("metercategory", "servicename", "consumedservice"),
    "cost": ("costinbillingcurrency", "cost", "pretaxcost", "costusd"),
    "currency": ("billingcurrency", "billingcurrencycode", "currency"),
}


def _parse_date(value: str | int) -> dt.date:
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y%m%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(text[:19], fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date {value!r}")


def _pick(row: dict[str, Any], field: str, default: Any = None) -> Any:
    lowered = {k.lower().replace(" ", ""): v for k, v in row.items()}
    for alias in _ALIASES[field]:
        if alias in lowered and lowered[alias] not in (None, ""):
            return lowered[alias]
    return default


def _record(row: dict[str, Any]) -> CostRecord:
    rid = str(_pick(row, "resource_id", "") or "")
    rg = _pick(row, "resource_group") or (rid.split("/")[4] if rid.count("/") >= 4 else "")
    return CostRecord(
        date=_parse_date(_pick(row, "date")),
        resource_id=rid,
        resource_group=str(rg),
        service=str(_pick(row, "service", "Other")),
        cost=float(_pick(row, "cost", 0) or 0),
        currency=str(_pick(row, "currency", "USD")),
    )


def _window(records: list[CostRecord], days: int) -> list[CostRecord]:
    if not records:
        return []
    end = max(r.date for r in records)
    start = end - dt.timedelta(days=days - 1)
    return [r for r in records if r.date >= start]


class CostExportBackend:
    """Reads a Cost Management CSV export and a Resource Graph JSON dump."""

    def __init__(self, cost_csv: str | Path, inventory_json: str | Path | None = None):
        self.cost_csv = Path(cost_csv)
        self.inventory_json = Path(inventory_json) if inventory_json else None

    def records(self, days: int) -> list[CostRecord]:
        with self.cost_csv.open(encoding="utf-8-sig", newline="") as f:
            rows = [_record(row) for row in csv.DictReader(f)]
        return _window(rows, days)

    def inventory(self) -> list[dict[str, Any]]:
        if not self.inventory_json:
            return []
        return json.loads(self.inventory_json.read_text(encoding="utf-8"))


class AzureRestBackend:
    """Live, read-only: Cost Management Query + Resource Graph over HTTPS."""

    def __init__(self, subscription_id: str, credential: Any = None, opener: Any = None):
        self.subscription_id = subscription_id
        if credential is None:
            from azure.identity import DefaultAzureCredential  # optional extra: [azure]

            credential = DefaultAzureCredential()
        self.credential = credential
        self.opener = opener or urllib.request.urlopen

    def _post(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        token = self.credential.get_token(f"{ARM}/.default").token
        request = urllib.request.Request(  # noqa: S310 - fixed https ARM endpoint
            url,
            data=json.dumps(body).encode(),
            method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        with self.opener(request, timeout=60) as response:
            return json.loads(response.read().decode())

    def records(self, days: int) -> list[CostRecord]:
        end = dt.date.today() - dt.timedelta(days=1)
        start = end - dt.timedelta(days=days - 1)
        body = {
            "type": "ActualCost",
            "timeframe": "Custom",
            "timePeriod": {"from": f"{start}T00:00:00Z", "to": f"{end}T23:59:59Z"},
            "dataset": {
                "granularity": "Daily",
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
                "grouping": [
                    {"type": "Dimension", "name": "ResourceId"},
                    {"type": "Dimension", "name": "ResourceGroupName"},
                    {"type": "Dimension", "name": "MeterCategory"},
                ],
            },
        }
        url = (
            f"{ARM}/subscriptions/{self.subscription_id}/providers/"
            f"Microsoft.CostManagement/query?api-version={COST_API}"
        )
        records: list[CostRecord] = []
        while url:
            page = self._post(url, body)
            props = page.get("properties", {})
            names = [c["name"] for c in props.get("columns", [])]
            for row in props.get("rows", []):
                records.append(_record(dict(zip(names, row, strict=False))))
            url = props.get("nextLink") or ""
        return records

    def inventory(self) -> list[dict[str, Any]]:
        url = f"{ARM}/providers/Microsoft.ResourceGraph/resources?api-version={GRAPH_API}"
        items: list[dict[str, Any]] = []
        options: dict[str, Any] = {"resultFormat": "objectArray", "$top": 1000}
        while True:
            body = {
                "subscriptions": [self.subscription_id],
                "query": INVENTORY_QUERY,
                "options": options,
            }
            page = self._post(url, body)
            items.extend(page.get("data", []))
            token = page.get("$skipToken")
            if not token:
                return items
            options = {**options, "$skipToken": token}
