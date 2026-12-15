package com.smartgrid.technician.features.alerts.data

/**
 * Baseline grid anomaly alerts seeded into encrypted local SQLCipher storage
 * when no alerts exist yet, enabling immediate offline review and testing.
 */
object BaselineAlerts {

    val initialList: List<AlertEntity> = listOf(
        AlertEntity(
            alertId = "ALT-2026-001",
            assetId = "TRF-101-A",
            assetName = "Main Power Transformer T1",
            substationLocation = "North Cairo Substation — Bay 1",
            anomalyType = "Top-Oil Over-Temperature",
            shortDescription = "Top-oil temperature spiked to 96.4°C, exceeding Stage-2 trip threshold.",
            telemetryValue = "96.4°C",
            expectedThreshold = "<= 85.0°C (Alarm) / 95.0°C (Trip)",
            priority = AlertPriority.EMERGENCY,
            detectedAt = System.currentTimeMillis() - 5 * 60_000L,
            aiRecommendation = "1. Verify OTI/WTI gauge against SCADA telemetry.\n" +
                "2. Inspect ONAF cooling fan breakers (FC-1, FC-2) and oil circulation pumps.\n" +
                "3. Confirm upper/lower radiator butterfly valves are fully OPEN.\n" +
                "4. Perform IR thermal scan across radiator inlet/outlet headers.",
            status = AlertStatus.ACTIVE,
            notified = false,
            manualSourceTitle = "OEM Power Transformer Manual",
            manualPageNumber = 12
        ),
        AlertEntity(
            alertId = "ALT-2026-002",
            assetId = "CB-204-HV",
            assetName = "Feeder SF6 Circuit Breaker CB-204",
            substationLocation = "East Delta Substation — Feeder 4",
            anomalyType = "SF6 Gas Low Pressure",
            shortDescription = "SF6 density monitor dropped to 0.57 MPa at 20°C reference.",
            telemetryValue = "0.57 MPa",
            expectedThreshold = "0.65 MPa Nominal (0.58 MPa Alarm)",
            priority = AlertPriority.ROUTINE,
            detectedAt = System.currentTimeMillis() - 25 * 60_000L,
            aiRecommendation = "1. Normalize pressure reading to 20°C reference curve.\n" +
                "2. Scan flange O-rings and Dilo fill valve with SF6 leak detector.\n" +
                "3. Purge filling hose with dry SF6 and top up slowly to 0.65 MPa.",
            status = AlertStatus.ACTIVE,
            notified = false,
            manualSourceTitle = "OEM SF6 Circuit Breaker Manual",
            manualPageNumber = 27
        )
    )
}
