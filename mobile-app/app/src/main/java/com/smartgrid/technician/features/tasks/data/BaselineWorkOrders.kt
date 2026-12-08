package com.smartgrid.technician.features.tasks.data

import com.smartgrid.technician.features.tasks.domain.WorkOrder
import com.smartgrid.technician.features.tasks.domain.WorkOrderPriority
import com.smartgrid.technician.features.tasks.domain.WorkOrderStatus

/**
 * Initial local baseline work orders seeded into encrypted SQLCipher storage
 * when the local work order table is empty, ensuring full offline operation.
 */
object BaselineWorkOrders {

    val initialList: List<WorkOrder> = listOf(
        WorkOrder(
            id = "WO-2026-001",
            title = "Main Power Transformer Oil Temp Alarm",
            assetId = "asset_trf_101",
            assetName = "Main Power Transformer T1",
            assetSerialNumber = "TRF-101-A",
            kvaRating = 25000.0,
            voltageClass = "132 kV / 33 kV",
            substationLocation = "North Cairo Substation — Bay 1",
            issueDescription = "Top oil temperature exceeded 85°C threshold during peak load. Inspect cooling fans, Buchholz relay, and oil circulation pumps.",
            priority = WorkOrderPriority.EMERGENCY,
            status = WorkOrderStatus.ASSIGNED,
            scheduledDueDate = "2026-12-01",
            assignedTechnicianId = "tech_field_01"
        ),
        WorkOrder(
            id = "WO-2026-002",
            title = "SF6 Breaker Low Gas Pressure Warning",
            assetId = "asset_cb_204",
            assetName = "Feeder SF6 Circuit Breaker CB-204",
            assetSerialNumber = "CB-204-HV",
            kvaRating = 15000.0,
            voltageClass = "66 kV",
            substationLocation = "East Delta Substation — Feeder 4",
            issueDescription = "SF6 gas density monitor triggered stage-1 low pressure alarm (0.58 MPa). Perform leak check and top up gas if required.",
            priority = WorkOrderPriority.HIGH,
            status = WorkOrderStatus.ASSIGNED,
            scheduledDueDate = "2026-12-02",
            assignedTechnicianId = "tech_field_01"
        ),
        WorkOrder(
            id = "WO-2026-003",
            title = "XLPE Cable Termination Thermal Inspection",
            assetId = "asset_cab_309",
            assetName = "Underground XLPE Feeder Cable C3",
            assetSerialNumber = "CBL-309-MV",
            kvaRating = 5000.0,
            voltageClass = "33 kV",
            substationLocation = "Giza Industrial Park — Trench B",
            issueDescription = "Infrared thermography showed 12°C delta on Phase B outdoor termination lug. Clean, re-torque lugs, and verify insulation resistance.",
            priority = WorkOrderPriority.MEDIUM,
            status = WorkOrderStatus.ACKNOWLEDGED,
            scheduledDueDate = "2026-12-04",
            assignedTechnicianId = "tech_field_01"
        ),
        WorkOrder(
            id = "WO-2026-004",
            title = "Distribution Transformer Bushing Inspection",
            assetId = "asset_trf_118",
            assetName = "Auxiliary Station Transformer T4",
            assetSerialNumber = "TRF-118-AUX",
            kvaRating = 1000.0,
            voltageClass = "11 kV / 0.4 kV",
            substationLocation = "Helwan Grid Station — Yard C",
            issueDescription = "Scheduled quarterly preventive maintenance: inspect porcelain bushings for hairline cracks, clean silica gel breather, and record tap position.",
            priority = WorkOrderPriority.LOW,
            status = WorkOrderStatus.IN_PROGRESS,
            scheduledDueDate = "2026-12-07",
            assignedTechnicianId = "tech_field_01"
        )
    )
}
