"""
GridGuard — Production Grid Assets, Substations, Telemetry, Alerts & Work Orders Seeder

Idempotently seeds realistic Egyptian High-Voltage substation infrastructure:
  - 4 HV Substations (Cairo North 220kV, Alexandria West 132kV, Giza West 220kV, 10th of Ramadan 220kV)
  - 8 Feeders
  - 32 Electrical Grid Assets across all 5 types (Transformer, Switch, Cable, Meter, Pole)
    with GPS coordinates (PostGIS SRID 4326 + lat/lon) and OEMs matching ingested manuals
  - 32 Telemetry Readings (live sensor snapshot per asset)
  - 6 Active Telemetry Alerts (CRITICAL & WARNING)
  - 6 Maintenance Work Orders (Pending, Assigned, In Progress, Completed)

Safe to run multiple times without creating duplicates.
Usage inside production Docker container:
    docker compose -f docker-compose.prod.yml exec backend python -m backend.scripts.seed_grid_assets
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import text  # noqa: E402
from backend.src.database import Base, SessionLocal, engine  # noqa: E402
from backend.src.models import (  # noqa: E402
    Asset,
    Feeder,
    Location,
    Substation,
    TelemetryAlert,
    TelemetryReading,
    User,
    WorkOrder,
)


SUBSTATION_SPECS = [
    {
        "code": "SUB-CAI-01",
        "name": "Cairo North Primary",
        "location": "30.0644, 31.2457",
        "address": "Shubra El-Kheima HV Corridor, Cairo",
        "lat": 30.0644,
        "lon": 31.2457,
        "voltage_level_kv": 220.0,
        "status": "OPERATIONAL",
    },
    {
        "code": "SUB-ALX-02",
        "name": "Alexandria West Terminal",
        "location": "31.1951, 29.9097",
        "address": "El-Dekheila Coastal Substation, Alexandria",
        "lat": 31.1951,
        "lon": 29.9097,
        "voltage_level_kv": 132.0,
        "status": "OPERATIONAL",
    },
    {
        "code": "SUB-GIZ-03",
        "name": "Giza West 220kV Hub",
        "location": "30.0131, 31.1589",
        "address": "6th of October Transmission Ring, Giza",
        "lat": 30.0131,
        "lon": 31.1589,
        "voltage_level_kv": 220.0,
        "status": "OPERATIONAL",
    },
    {
        "code": "SUB-RAM-04",
        "name": "10th of Ramadan Industrial",
        "location": "30.2989, 31.7421",
        "address": "Heavy Industrial Zone B2, 10th of Ramadan",
        "lat": 30.2989,
        "lon": 31.7421,
        "voltage_level_kv": 220.0,
        "status": "OPERATIONAL",
    },
]


# (asset_id, name, asset_type, manufacturer, model, capacity_kva, voltage_kv, status, health, sub_code, dlat, dlon, temp_c, load_pct, sf6_bar, fail_prob)
ASSET_SPECS: List[Tuple] = [
    # --- Cairo North Primary (SUB-CAI-01) ---
    ("TR-CAI-001", "Cairo North Power Transformer T1", "Transformer", "Raychem RPG", "RRPL-25MVA-33/11", 25000.0, 33.0, "Fault", 41.0, "SUB-CAI-01", 0.0018, 0.0022, 92.4, 96.5, None, 0.84),
    ("TR-CAI-002", "Cairo North Distribution Transformer T2", "Transformer", "Raychem RPG", "RRPL-10MVA-22/0.4", 10000.0, 22.0, "Active", 91.5, "SUB-CAI-01", -0.0014, 0.0031, 58.2, 64.0, None, 0.14),
    ("TR-CAI-003", "Cairo North Auxiliary Transformer T3", "Transformer", "ABB", "ONAN-5MVA-11", 5000.0, 11.0, "Maintenance", 68.0, "SUB-CAI-01", 0.0027, -0.0019, 79.8, 84.5, None, 0.46),
    ("SW-CAI-001", "Cairo North 220kV GIS Bay 1", "Switch", "Siemens", "8DA10-GIS", 40000.0, 220.0, "Fault", 44.5, "SUB-CAI-01", 0.0009, -0.0026, 46.0, 81.0, 4.65, 0.79),
    ("SW-CAI-002", "Cairo North 33kV Ring Main Switch", "Switch", "Schneider Electric", "SM6-36", 15000.0, 33.0, "Active", 93.0, "SUB-CAI-01", -0.0022, -0.0011, 38.5, 58.0, 6.10, 0.09),
    ("CB-CAI-001", "Cairo North XLPE Feeder Cable F1", "Cable", "El Sewedy Electric", "XLPE-3x400-33kV", 18000.0, 33.0, "Active", 88.0, "SUB-CAI-01", 0.0041, 0.0015, 52.0, 71.0, None, 0.18),
    ("MT-CAI-001", "Cairo North Revenue Smart Meter M1", "Meter", "Schneider Electric", "ION9000", 500.0, 11.0, "Active", 96.0, "SUB-CAI-01", -0.0030, 0.0018, 34.0, 62.0, None, 0.05),
    ("PL-CAI-001", "Cairo North Lattice Tower P14", "Pole", "El Sewedy Electric", "HV-220-T14", 30000.0, 220.0, "Active", 90.0, "SUB-CAI-01", 0.0055, 0.0038, 36.2, 66.0, None, 0.11),

    # --- Alexandria West Terminal (SUB-ALX-02) ---
    ("TR-ALX-001", "Alexandria Coastal Transformer T1", "Transformer", "Raychem RPG", "RRPL-20MVA-33/11", 20000.0, 33.0, "Maintenance", 64.5, "SUB-ALX-02", 0.0021, 0.0016, 82.6, 88.2, None, 0.54),
    ("TR-ALX-002", "Alexandria Port Step-Down T2", "Transformer", "ABB", "ONAF-16MVA-132", 16000.0, 132.0, "Active", 89.0, "SUB-ALX-02", -0.0019, 0.0028, 61.0, 69.5, None, 0.17),
    ("SW-ALX-001", "Alexandria 132kV GIS Breaker B2", "Switch", "Siemens", "8DA10-GIS", 32000.0, 132.0, "Active", 92.0, "SUB-ALX-02", 0.0011, -0.0024, 39.2, 63.0, 6.05, 0.10),
    ("SW-ALX-002", "Alexandria Coastal RMU Isolator", "Switch", "Schneider Electric", "RM6-24kV", 12000.0, 22.0, "Maintenance", 70.0, "SUB-ALX-02", -0.0028, -0.0015, 44.5, 74.0, 5.12, 0.39),
    ("CB-ALX-001", "Alexandria Harbor Armored Cable C1", "Cable", "El Sewedy Electric", "XLPE-3x300-33kV", 14000.0, 33.0, "Fault", 46.0, "SUB-ALX-02", 0.0039, -0.0032, 74.5, 93.4, None, 0.76),
    ("CB-ALX-002", "Alexandria West Tie Cable C2", "Cable", "El Sewedy Electric", "XLPE-3x240-11kV", 9000.0, 11.0, "Active", 87.5, "SUB-ALX-02", -0.0035, 0.0020, 49.0, 61.0, None, 0.16),
    ("MT-ALX-001", "Alexandria Feeder PQ Meter M1", "Meter", "Siemens", "SICAM-Q200", 500.0, 11.0, "Active", 95.5, "SUB-ALX-02", 0.0005, 0.0039, 32.8, 55.0, None, 0.06),
    ("PL-ALX-001", "Alexandria Coastal Dead-End Tower P09", "Pole", "El Sewedy Electric", "HV-132-C09", 25000.0, 132.0, "Active", 86.0, "SUB-ALX-02", 0.0049, 0.0041, 33.5, 60.0, None, 0.15),

    # --- Giza West 220kV Hub (SUB-GIZ-03) ---
    ("TR-GIZ-001", "Giza West Autotransformer AT1", "Transformer", "Raychem RPG", "RRPL-40MVA-220/66", 40000.0, 220.0, "Active", 88.5, "SUB-GIZ-03", 0.0024, 0.0019, 63.4, 72.0, None, 0.19),
    ("TR-GIZ-002", "Giza West Distribution Unit T2", "Transformer", "Siemens", "GEAFOL-12MVA", 12000.0, 22.0, "Maintenance", 66.0, "SUB-GIZ-03", -0.0017, 0.0029, 81.2, 86.0, None, 0.49),
    ("SW-GIZ-001", "Giza West 220kV GIS Feeder Bay 3", "Switch", "Siemens", "8DA10-GIS", 45000.0, 220.0, "Active", 94.0, "SUB-GIZ-03", 0.0013, -0.0021, 37.8, 59.0, 6.20, 0.08),
    ("SW-GIZ-002", "Giza Ring Load Break Switch S4", "Switch", "ABB", "SafePlus-24", 12000.0, 22.0, "Active", 90.5, "SUB-GIZ-03", -0.0026, -0.0014, 40.1, 64.0, 5.95, 0.12),
    ("CB-GIZ-001", "Giza 6th October Underground Cable C1", "Cable", "El Sewedy Electric", "XLPE-3x500-66kV", 28000.0, 66.0, "Active", 89.5, "SUB-GIZ-03", 0.0044, -0.0027, 50.8, 68.0, None, 0.15),
    ("MT-GIZ-001", "Giza West Substation Telemetry Meter", "Meter", "Schneider Electric", "PM8000", 500.0, 22.0, "Active", 97.0, "SUB-GIZ-03", -0.0011, -0.0033, 33.0, 58.0, None, 0.04),
    ("PL-GIZ-001", "Giza Desert Corridor Tower P22", "Pole", "El Sewedy Electric", "HV-220-D22", 35000.0, 220.0, "Maintenance", 71.5, "SUB-GIZ-03", 0.0058, 0.0031, 43.0, 74.0, None, 0.34),
    ("PL-GIZ-002", "Giza Ring Suspension Pole P23", "Pole", "El Sewedy Electric", "MV-22-S23", 10000.0, 22.0, "Active", 91.0, "SUB-GIZ-03", -0.0042, 0.0014, 38.0, 54.0, None, 0.10),

    # --- 10th of Ramadan Industrial (SUB-RAM-04) ---
    ("TR-RAM-001", "10th Ramadan Heavy Furnace Transformer T1", "Transformer", "Raychem RPG", "RRPL-31.5MVA-33/11", 31500.0, 33.0, "Fault", 38.5, "SUB-RAM-04", 0.0019, 0.0025, 95.1, 98.2, None, 0.89),
    ("TR-RAM-002", "10th Ramadan Industrial Feeder T2", "Transformer", "ABB", "ONAF-20MVA-33", 20000.0, 33.0, "Active", 87.0, "SUB-RAM-04", -0.0021, 0.0030, 65.5, 76.0, None, 0.22),
    ("SW-RAM-001", "10th Ramadan 220kV GIS Bus Coupler", "Switch", "Siemens", "8DA10-GIS", 42000.0, 220.0, "Maintenance", 69.0, "SUB-RAM-04", 0.0012, -0.0025, 45.0, 82.0, 4.92, 0.48),
    ("SW-RAM-002", "10th Ramadan Zone B2 Switchgear S2", "Switch", "Schneider Electric", "SM6-24", 15000.0, 22.0, "Active", 91.5, "SUB-RAM-04", -0.0029, -0.0018, 40.4, 66.0, 6.08, 0.11),
    ("CB-RAM-001", "10th Ramadan Plant Express Cable C1", "Cable", "El Sewedy Electric", "XLPE-3x400-33kV", 22000.0, 33.0, "Maintenance", 72.0, "SUB-RAM-04", 0.0037, -0.0029, 64.2, 87.5, None, 0.37),
    ("CB-RAM-002", "10th Ramadan Tie Interconnector C2", "Cable", "El Sewedy Electric", "XLPE-3x300-22kV", 15000.0, 22.0, "Active", 88.5, "SUB-RAM-04", -0.0038, 0.0022, 51.5, 67.0, None, 0.16),
    ("MT-RAM-001", "10th Ramadan Industrial Harmonic Meter", "Meter", "ABB", "M4M-30", 500.0, 11.0, "Active", 95.0, "SUB-RAM-04", 0.0007, 0.0041, 35.1, 69.0, None, 0.07),
    ("PL-RAM-001", "10th Ramadan Steel Transmission Tower P04", "Pole", "El Sewedy Electric", "HV-220-R04", 32000.0, 220.0, "Active", 92.5, "SUB-RAM-04", 0.0052, 0.0036, 37.0, 62.0, None, 0.09),
]


def _is_postgres() -> bool:
    return engine.dialect.name.startswith("postgres")


def _sync_postgres_sequences(db) -> None:
    """Sync PostgreSQL SERIAL sequences after explicit-ID inserts (e.g. Substation id=1,2)."""
    if not _is_postgres():
        return
    for table in ("substations", "feeders", "locations", "assets", "telemetry_readings", "telemetry_alerts", "work_orders"):
        db.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table}), 1), "
                f"(SELECT COUNT(*) > 0 FROM {table}))"
            )
        )
    db.flush()


def _get_or_create_location(
    db,
    *,
    name: str,
    address: str,
    lat: float,
    lon: float,
) -> Location:
    existing = db.query(Location).filter(Location.name == name).first()
    if existing:
        return existing

    loc = Location(
        name=name,
        address=address,
        latitude=lat,
        longitude=lon,
        elevation_m=45.0,
        geom=f"SRID=4326;POINT({lon} {lat})" if _is_postgres() else None,
    )
    db.add(loc)
    db.flush()
    return loc


def seed_grid_assets() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    now = datetime.now(timezone.utc)

    try:
        print("--- Starting GridGuard Production Grid Assets Seeding ---")
        _sync_postgres_sequences(db)

        # 1. Resolve demo users for work-order ownership/assignment (auto-seed if missing)
        if db.query(User).count() == 0:
            from backend.scripts.seed_demo_users import seed_demo_users

            seed_demo_users()
        engineer = db.query(User).filter(User.email == "operator@gridguard.ai").first()
        technician = db.query(User).filter(User.email == "technician@gridguard.ai").first()
        admin = db.query(User).filter(User.email == "appsec@gridguard.ai").first()
        fallback_user = admin or engineer or technician or db.query(User).first()
        creator_id = fallback_user.id if fallback_user else None

        # 2. Upsert Substations & Feeders
        substations_by_code: Dict[str, Substation] = {}
        feeders_by_sub: Dict[str, List[Feeder]] = {}

        for spec in SUBSTATION_SPECS:
            sub = db.query(Substation).filter(Substation.code == spec["code"]).first()
            loc = _get_or_create_location(
                db,
                name=f"{spec['name']} Site",
                address=spec["address"],
                lat=spec["lat"],
                lon=spec["lon"],
            )
            if sub is None:
                sub = Substation(
                    name=spec["name"],
                    code=spec["code"],
                    location=spec["location"],
                    voltage_level_kv=spec["voltage_level_kv"],
                    status=spec["status"],
                    location_id=loc.id,
                    created_by_id=creator_id,
                )
                db.add(sub)
                db.flush()
                print(f" [+] Created substation: {sub.code} ({sub.name})")
            else:
                if sub.location_id is None:
                    sub.location_id = loc.id
                print(f" [=] Substation exists: {sub.code} ({sub.name})")
            substations_by_code[spec["code"]] = sub

            # Ensure 2 feeders per substation
            sub_feeders: List[Feeder] = []
            for f_idx in (1, 2):
                f_code = f"FDR-{spec['code'].split('-')[1]}-0{f_idx}"
                fdr = db.query(Feeder).filter(Feeder.code == f_code).first()
                if fdr is None:
                    fdr = Feeder(
                        name=f"{spec['name']} Feeder {f_idx}",
                        code=f_code,
                        voltage_level_kv=33.0 if f_idx == 1 else 11.0,
                        nominal_capacity_mva=40.0 if f_idx == 1 else 20.0,
                        status="OPERATIONAL",
                        substation_id=sub.id,
                    )
                    db.add(fdr)
                    db.flush()
                sub_feeders.append(fdr)
            feeders_by_sub[spec["code"]] = sub_feeders

        # 3. Upsert 32 Assets + Locations + Latest Telemetry
        assets_by_code: Dict[str, Asset] = {}
        readings_by_code: Dict[str, TelemetryReading] = {}
        created_assets = 0

        for idx, row in enumerate(ASSET_SPECS, start=1):
            (
                asset_id,
                name,
                asset_type,
                manufacturer,
                model_num,
                capacity_kva,
                voltage_kv,
                status_val,
                health_score,
                sub_code,
                dlat,
                dlon,
                temp_c,
                load_pct,
                sf6_bar,
                fail_prob,
            ) = row

            sub = substations_by_code[sub_code]
            sub_spec = next(s for s in SUBSTATION_SPECS if s["code"] == sub_code)
            lat = round(sub_spec["lat"] + dlat, 5)
            lon = round(sub_spec["lon"] + dlon, 5)

            loc = _get_or_create_location(
                db,
                name=f"{asset_id} Pad",
                address=f"{sub_spec['address']} ({asset_id})",
                lat=lat,
                lon=lon,
            )

            asset = db.query(Asset).filter(Asset.asset_id == asset_id).first()
            if asset is None:
                feeder = feeders_by_sub[sub_code][idx % 2]
                asset = Asset(
                    asset_id=asset_id,
                    name=name,
                    asset_type=asset_type,
                    manufacturer=manufacturer,
                    model_number=model_num,
                    serial_number=f"SN-{asset_id}-2024",
                    capacity_kva=capacity_kva,
                    voltage_rating_kv=voltage_kv,
                    status=status_val,
                    health_score=health_score,
                    substation_id=sub.id,
                    feeder_id=feeder.id,
                    location_id=loc.id,
                    installation_date=now - timedelta(days=365 * (4 + (idx % 9))),
                    last_inspection_date=now - timedelta(days=12 + (idx % 45)),
                )
                db.add(asset)
                db.flush()
                created_assets += 1
            assets_by_code[asset_id] = asset

            # Seed latest telemetry snapshot if none exists for this asset
            existing_tr = (
                db.query(TelemetryReading)
                .filter(TelemetryReading.asset_code == asset_id)
                .first()
            )
            if existing_tr is None:
                v_rms = round(230.0 if voltage_kv <= 33 else 234.5, 2)
                current_a = round((capacity_kva * (load_pct / 100.0)) / max(voltage_kv * 1.732, 1.0), 2)
                power_w = round(capacity_kva * (load_pct / 100.0) * 850.0, 1)
                tr = TelemetryReading(
                    asset_code=asset_id,
                    asset_pk=asset.id,
                    substation_id=sub.id,
                    asset_type=asset_type,
                    region="Egypt National Grid",
                    city=sub.name.split()[0],
                    voltage_rms=v_rms,
                    current_a=current_a,
                    power_w=power_w,
                    temperature_c=temp_c,
                    load_percent=load_pct,
                    frequency_hz=50.01,
                    power_factor=0.94 if status_val == "Active" else 0.87,
                    sf6_pressure_bar=sf6_bar,
                    health_score=health_score,
                    failure_probability=fail_prob,
                    synthetic_fault=(
                        "THERMAL_OVERLOAD"
                        if status_val == "Fault" and sf6_bar is None
                        else ("SF6_PRESSURE_DROP" if status_val == "Fault" else None)
                    ),
                    source="gridguard_seed",
                    recorded_at=now - timedelta(minutes=idx * 2),
                )
                db.add(tr)
                db.flush()
                readings_by_code[asset_id] = tr
            else:
                readings_by_code[asset_id] = existing_tr

        print(f" [+] Assets ready: {len(assets_by_code)} total ({created_assets} newly created)")

        # 4. Seed Active Telemetry Alerts for Fault & Warning assets
        alert_specs = [
            ("TR-CAI-001", "OIL_TEMP_HIGH", "CRITICAL", "Transformer Oil Overheating (>85°C)", "Top oil temperature reached 92.4°C at 96.5% load on Cairo North T1. Inspect cooling fans, radiator valves, and load tap changer.", "temperature_c", 92.4),
            ("SW-CAI-001", "SF6_PRESSURE_LOW", "CRITICAL", "SF6 Gas Density Lockout Warning (<5.0 bar)", "GIS Bay 1 SF6 compartment pressure dropped to 4.65 bar. Inspect gas density monitor and flange seals per Siemens 8DA10 manual.", "sf6_pressure_bar", 4.65),
            ("TR-RAM-001", "THERMAL_OVERLOAD", "CRITICAL", "Severe Thermal & Load Excursion (>90%)", "10th of Ramadan Furnace Transformer T1 at 95.1°C and 98.2% rated load. Immediate load shedding and Buchholz gas inspection advised.", "temperature_c", 95.1),
            ("CB-ALX-001", "FEEDER_OVERLOAD", "CRITICAL", "Feeder Cable Overload (>90%)", "Alexandria Harbor Cable C1 carrying 93.4% rated load with 74.5°C jacket temperature.", "load_percent", 93.4),
            ("TR-ALX-001", "OIL_TEMP_WARNING", "WARNING", "Elevated Transformer Winding Temperature", "Alexandria Coastal Transformer T1 operating at 82.6°C / 88.2% load; schedule breather desiccant and oil BDV check.", "temperature_c", 82.6),
            ("SW-RAM-001", "SF6_PRESSURE_LOW", "WARNING", "SF6 Pressure Approaching Alarm Threshold", "10th of Ramadan 220kV GIS Bus Coupler SF6 pressure at 4.92 bar.", "sf6_pressure_bar", 4.92),
        ]

        created_alerts = 0
        for code, rule, sev, title, msg, metric, mval in alert_specs:
            asset = assets_by_code[code]
            exists = (
                db.query(TelemetryAlert)
                .filter(TelemetryAlert.asset_code == code, TelemetryAlert.rule_code == rule)
                .first()
            )
            if exists is None:
                al = TelemetryAlert(
                    asset_code=code,
                    asset_pk=asset.id,
                    substation_id=asset.substation_id,
                    reading_id=readings_by_code[code].id,
                    rule_code=rule,
                    severity=sev,
                    title=title,
                    message=msg,
                    metric_name=metric,
                    metric_value=mval,
                    acknowledged=False,
                )
                db.add(al)
                created_alerts += 1

        print(f" [+] Alerts ready: {created_alerts} newly created")

        # 5. Seed Realistic Maintenance Work Orders
        wo_specs = [
            ("WO-2026-1001", "TR-CAI-001", "Emergency Oil Cooling & Buchholz Inspection", "Investigate 92.4°C top oil spike and check radiator valve position + dehydrating breather silica gel.", "Emergency", "In Progress", "Overheating", 4200),
            ("WO-2026-1002", "SW-CAI-001", "SF6 Leak Detection & Top-Up on 8DA10 Bay 1", "SF6 gas pressure fell to 4.65 bar. Perform ultrasonic leak check and verify density monitor alarm contacts.", "Emergency", "Assigned", "SF6 Leak", 6500),
            ("WO-2026-1003", "TR-RAM-001", "Emergency Load Transfer & IR Test on Furnace T1", "Transformer running at 98.2% load and 95.1°C. Transfer industrial load and run Section 4.02.05 IR test.", "Emergency", "Pending", "Overload", 3100),
            ("WO-2026-1004", "TR-ALX-001", "Quarterly Oil BDV & Bushing Cleaning", "Coastal salt contamination check on bushings + dielectric BDV sampling (>50kV rms at 2.5mm gap).", "High", "Assigned", "Preventive", 0),
            ("WO-2026-1005", "TR-GIZ-002", "Half-Yearly Earthing & Auxiliary Circuit Check", "Verify earth terminal resistance and auxiliary switching contacts per Section 6 maintenance schedule.", "Medium", "Pending", "Preventive", 0),
            ("WO-2026-1006", "SW-CAI-002", "Annual Switchgear Interlock & Contact Verification", "Completed annual inspection of SM6-36 switchgear; all measurements within OEM tolerances.", "Low", "Completed", "Preventive", 0),
        ]

        created_wos = 0
        for wo_num, code, title, desc, prio, st, cause, customers in wo_specs:
            exists = db.query(WorkOrder).filter(WorkOrder.work_order_number == wo_num).first()
            if exists is None:
                asset = assets_by_code[code]
                wo = WorkOrder(
                    work_order_number=wo_num,
                    title=title,
                    description=desc,
                    substation_id=asset.substation_id,
                    equipment_id=asset.asset_id,
                    asset_id=asset.id,
                    status=st,
                    priority=prio,
                    outage_cause=cause,
                    affected_customers_count=customers,
                    created_by_id=creator_id,
                    assigned_to_id=technician.id if technician and st in ("Assigned", "In Progress", "Completed") else None,
                )
                db.add(wo)
                created_wos += 1

        print(f" [+] Work orders ready: {created_wos} newly created")

        db.commit()
        print("--- GridGuard Production Grid Assets Seeding Completed Successfully ---")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed_grid_assets()
