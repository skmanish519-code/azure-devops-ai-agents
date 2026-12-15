"""Plain calculations over cost records and the resource inventory."""

from __future__ import annotations

import datetime as dt
import statistics
from collections import defaultdict
from typing import Any

from devops_agents.azure_cost.backends import CostRecord

DEFAULT_REQUIRED_TAGS = ("environment", "owner", "cost_center")
SNAPSHOT_MAX_AGE_DAYS = 90


def _key(resource_id: str) -> str:
    return resource_id.lower()


def _end(records: list[CostRecord]) -> dt.date:
    return max(r.date for r in records)


def _sum_by(records: list[CostRecord], attr: str) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for r in records:
        totals[getattr(r, attr)] += r.cost
    return dict(sorted(totals.items(), key=lambda kv: -kv[1]))


def _last(records: list[CostRecord], days: int, offset: int = 0) -> list[CostRecord]:
    end = _end(records) - dt.timedelta(days=offset)
    start = end - dt.timedelta(days=days - 1)
    return [r for r in records if start <= r.date <= end]


def run_rate(records: list[CostRecord]) -> dict[str, float]:
    """Monthly run-rate per resource from the last 7 days."""
    week = _last(records, 7)
    days = len({r.date for r in week}) or 1
    rates: dict[str, float] = defaultdict(float)
    for r in week:
        rates[_key(r.resource_id)] += r.cost
    return {k: round(v / days * 30, 2) for k, v in rates.items()}


def summary(records: list[CostRecord]) -> dict[str, Any]:
    if not records:
        return {"total": 0, "note": "no cost data in the period"}
    days = len({r.date for r in records})
    total = sum(r.cost for r in records)
    return {
        "currency": records[0].currency,
        "period": f"{min(r.date for r in records)} to {_end(records)} ({days} days)",
        "total": round(total, 2),
        "daily_average": round(total / days, 2),
        "monthly_run_rate": round(sum(r.cost for r in _last(records, 7)) / 7 * 30, 2),
        "by_service": {k: round(v, 2) for k, v in _sum_by(records, "service").items()},
        "by_resource_group": {
            k: round(v, 2) for k, v in list(_sum_by(records, "resource_group").items())[:10]
        },
    }


def trend(records: list[CostRecord]) -> dict[str, Any]:
    this_week = _sum_by(_last(records, 7), "service")
    last_week = _sum_by(_last(records, 7, offset=7), "service")
    rows = []
    for service in sorted(set(this_week) | set(last_week)):
        now, before = this_week.get(service, 0.0), last_week.get(service, 0.0)
        change = now - before
        rows.append(
            {
                "service": service,
                "this_week": round(now, 2),
                "last_week": round(before, 2),
                "change": round(change, 2),
                "change_pct": round(change / before * 100, 1) if before else None,
            }
        )
    rows.sort(key=lambda r: -abs(r["change"]))
    total_now, total_before = sum(this_week.values()), sum(last_week.values())
    return {
        "this_week_total": round(total_now, 2),
        "last_week_total": round(total_before, 2),
        "change_pct": round((total_now - total_before) / total_before * 100, 1)
        if total_before
        else None,
        "by_service": rows,
    }


def daily(records: list[CostRecord]) -> list[dict[str, Any]]:
    """Spend per day, with the split by service, oldest first."""
    days: dict[dt.date, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in records:
        days[r.date][r.service] += r.cost
    return [
        {
            "date": str(day),
            "total": round(sum(services.values()), 2),
            "by_service": {k: round(v, 2) for k, v in sorted(services.items())},
        }
        for day, services in sorted(days.items())
    ]


def top_resources(records: list[CostRecord], limit: int) -> list[dict[str, Any]]:
    totals: dict[str, float] = defaultdict(float)
    names: dict[str, str] = {}
    for r in records:
        totals[_key(r.resource_id)] += r.cost
        names[_key(r.resource_id)] = r.resource_id
    rates = run_rate(records)
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])[: max(1, min(limit, 50))]
    return [
        {
            "resource": names[k].rsplit("/", 1)[-1],
            "resource_id": names[k],
            "period_cost": round(v, 2),
            "monthly_run_rate": rates.get(k, 0.0),
        }
        for k, v in ranked
    ]


def _age_days(timestamp: str | None, today: dt.date) -> int | None:
    if not timestamp:
        return None
    return (today - dt.date.fromisoformat(timestamp[:10])).days


def _power_state(item: dict[str, Any]) -> str:
    props = item.get("properties") or {}
    return (((props.get("extended") or {}).get("instanceView") or {}).get("powerState") or {}).get(
        "code", ""
    )


def idle_resources(records: list[CostRecord], inventory: list[dict[str, Any]]) -> list[dict]:
    rates = run_rate(records) if records else {}
    today = _end(records) + dt.timedelta(days=1) if records else dt.date.today()
    found = []

    def add(item: dict[str, Any], issue: str, action: str, risk: str) -> None:
        found.append(
            {
                "resource": item["name"],
                "resource_id": item["id"],
                "type": item["type"],
                "resource_group": item.get("resourceGroup"),
                "issue": issue,
                "suggested_action": action,
                "risk": risk,
                "monthly_saving_estimate": rates.get(_key(item["id"]), 0.0),
            }
        )

    for item in inventory:
        kind = item.get("type", "").lower()
        props = item.get("properties") or {}
        if kind == "microsoft.compute/disks" and props.get("diskState") == "Unattached":
            add(
                item,
                f"Managed disk ({props.get('diskSizeGB')} GB) is not attached to any VM.",
                "Snapshot if needed, then delete.",
                "low after a snapshot",
            )
        elif kind == "microsoft.compute/snapshots":
            age = _age_days(props.get("timeCreated"), today)
            if age is not None and age > SNAPSHOT_MAX_AGE_DAYS:
                add(
                    item,
                    f"Snapshot is {age} days old.",
                    "Delete if past its retention need, or move to a backup policy.",
                    "low",
                )
        elif (
            kind == "microsoft.network/publicipaddresses"
            and not props.get("ipConfiguration")
            and not props.get("natGateway")
        ):
            add(item, "Public IP is not associated with anything.", "Delete it.", "low")
        elif kind == "microsoft.compute/virtualmachines":
            if _power_state(item) == "PowerState/stopped":
                add(
                    item,
                    "VM is stopped but not deallocated, so compute is still billed.",
                    "Deallocate it (az vm deallocate) or delete it.",
                    "none",
                )
        elif kind == "microsoft.web/serverfarms" and props.get("numberOfSites") == 0:
            add(item, "App Service plan hosts no apps.", "Delete the plan.", "low")
    found.sort(key=lambda f: -f["monthly_saving_estimate"])
    return found


def reservation_candidates(records: list[CostRecord], inventory: list[dict[str, Any]]) -> list:
    """Compute that ran every day at a steady cost: fits a reservation or savings plan."""
    types = {i["id"].lower(): i.get("type", "").lower() for i in inventory}
    not_running = {
        i["id"].lower()
        for i in inventory
        if i.get("type", "").lower() == "microsoft.compute/virtualmachines"
        and _power_state(i) not in ("", "PowerState/running")
    }
    daily: dict[str, dict[dt.date, float]] = defaultdict(lambda: defaultdict(float))
    for r in records:
        if r.service == "Virtual Machines":
            daily[_key(r.resource_id)][r.date] += r.cost
    days = len({r.date for r in records})
    rates = run_rate(records)
    out = []
    for rid, by_day in daily.items():
        if rid in not_running:
            continue  # stopped VMs belong in the idle list, not in a commitment
        values = list(by_day.values())
        if len(values) < max(14, days - 1) or statistics.mean(values) == 0:
            continue
        variation = statistics.pstdev(values) / statistics.mean(values)
        monthly = rates.get(rid, 0.0)
        if variation < 0.1 and monthly >= 100:
            out.append(
                {
                    "resource": rid.rsplit("/", 1)[-1],
                    "type": types.get(rid, "compute"),
                    "monthly_run_rate": monthly,
                    "days_running": len(values),
                    "daily_cost_variation_pct": round(variation * 100, 1),
                    "note": "Steady 24x7 usage. A 1-year reservation or compute savings plan "
                    "typically saves 30-40%; confirm with Azure Advisor.",
                }
            )
    out.sort(key=lambda c: -c["monthly_run_rate"])
    return out


def tagging(
    records: list[CostRecord],
    inventory: list[dict[str, Any]],
    required: tuple[str, ...] = DEFAULT_REQUIRED_TAGS,
) -> dict[str, Any]:
    cost_by_id = _sum_by(records, "resource_id")
    cost_by_key = {k.lower(): v for k, v in cost_by_id.items()}
    total = sum(cost_by_id.values()) or 1
    missing = []
    for item in inventory:
        tags = {k.lower() for k in (item.get("tags") or {})}
        gaps = [t for t in required if t.lower() not in tags]
        if gaps:
            missing.append(
                {
                    "resource": item["name"],
                    "missing": gaps,
                    "period_cost": round(cost_by_key.get(item["id"].lower(), 0.0), 2),
                }
            )
    missing.sort(key=lambda m: -m["period_cost"])
    untagged_cost = sum(m["period_cost"] for m in missing)
    return {
        "required_tags": list(required),
        "resources_missing_tags": len(missing),
        "share_of_spend_pct": round(untagged_cost / total * 100, 1),
        "worst": missing[:10],
    }
