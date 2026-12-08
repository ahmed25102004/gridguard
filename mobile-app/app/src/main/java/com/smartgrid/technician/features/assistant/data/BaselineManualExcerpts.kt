package com.smartgrid.technician.features.assistant.data

import com.smartgrid.technician.features.assistant.domain.ManualExcerpt

/**
 * Baseline OEM technical manual excerpts cached locally in encrypted SQLCipher storage
 * for offline field technician reference and verified citation chip navigation.
 */
object BaselineManualExcerpts {

    val initialList: List<ManualExcerpt> = listOf(
        ManualExcerpt(
            id = "man_oem_trf_p12",
            sourceTitle = "OEM Power Transformer Manual",
            pageNumber = 12,
            sectionTitle = "High Oil & Winding Temperature Diagnostics",
            keywords = listOf("transformer", "temp", "temperature", "high", "oil", "cooling", "fan", "buchholz", "overheat"),
            content = """
                ## High Transformer Temperature Diagnostics

                **Safety Warning:** Verify **PPE arc-flash clearance** and check the SCADA load current before approaching the cooling bank.

                ### Step-by-Step Inspection Procedure
                1. **Verify Top-Oil & Winding Gauges:** Compare local dial thermometer readings against SCADA telemetry (`OTI` / `WTI`).
                2. **Inspect Cooling Fans & Oil Pumps:** Confirm all ONAF cooling stage breakers (`FC-1`, `FC-2`) are closed and fans rotate freely.
                3. **Check Radiator Valves:** Ensure upper and lower radiator butterfly valves are fully **OPEN** and locked.
                4. **Inspect Silica Gel Breather & Oil Level:** Confirm conservator oil level matches ambient temperature curve.

                ### Temperature Threshold Table
                | Parameter | Normal Range | Alarm (Stage 1) | Trip (Stage 2) |
                | --- | --- | --- | --- |
                | Top Oil Temp (OTI) | 45°C - 75°C | 85°C | 95°C |
                | Winding Temp (WTI) | 55°C - 85°C | 95°C | 110°C |
                | Cooling Bank Load | < 70% | >= 75% Auto-On | Forced Trip |

                - If top oil exceeds **85°C** with cooling fans inactive, inspect thermal switch `TS-1` and contactor coil `K1`.
                - Record thermal delta across radiator inlet/outlet pipes using an IR camera.
            """.trimIndent()
        ),
        ManualExcerpt(
            id = "man_oem_sf6_p27",
            sourceTitle = "OEM SF6 Circuit Breaker Manual",
            pageNumber = 27,
            sectionTitle = "SF6 Gas Low-Pressure Alarm & Refill Troubleshooting",
            keywords = listOf("sf6", "refill", "gas", "pressure", "breaker", "circuit", "leak", "density", "troubleshooting"),
            content = """
                ## SF6 Refill & Low-Pressure Troubleshooting

                **Critical Interlock:** Never operate the breaker under **Stage-2 Lockout** (`< 0.50 MPa` at 20°C). Mechanical tripping is blocked to prevent arc-chute failure.

                ### Diagnostic & Refill Steps
                1. **Normalize Pressure for Ambient Temp:** Read density monitor gauge and correct pressure to **20°C reference curve**.
                2. **Perform Leak Detection:** Scan flange O-rings, density monitor port, and Dilo fill valve using an **SF6 sniffer** (`<= 1e-6 mbar·l/s`).
                3. **Purge Filling Hose:** Flush regulator and hose with dry SF6 gas before coupling to the breaker fill port to avoid **moisture contamination**.
                4. **Top Up Slowly:** Open cylinder valve gradually until pressure stabilizes at **0.65 MPa** (at 20°C).

                ### SF6 Pressure & Density Limits (20°C Reference)
                | Operating State | Pressure (MPa) | Relay Contact | Required Action |
                | --- | --- | --- | --- |
                | Nominal Fill | 0.65 MPa | Closed (Normal) | No action required |
                | Stage 1 Alarm | 0.58 MPa | Alarm Active | Schedule leak check & refill |
                | Stage 2 Lockout | 0.50 MPa | Trip/Close Blocked | Isolate bay before refill |

                - Do not exceed **0.68 MPa** during refill; allow 15 minutes for gas temperature equalization.
                - Log cylinder serial number and final mass added in the Work Log.
            """.trimIndent()
        ),
        ManualExcerpt(
            id = "man_ieee_prot_p45",
            sourceTitle = "Substation Protection Guide",
            pageNumber = 45,
            sectionTitle = "Buchholz Relay & Gas Accumulation Verification",
            keywords = listOf("buchholz", "relay", "gas", "transformer", "trip", "oil", "alarm"),
            content = """
                ## Buchholz Relay Inspection & Gas Sampling

                **Do NOT re-energize** a transformer after a Buchholz trip until dissolved gas or air pocket testing is completed.

                - Bleed accumulated gas through the upper petcock into a syringe or field gas tester.
                - **Colorless / Odorless Gas:** Indicates trapped air after oil filtration or low oil level.
                - **Flammable / Acrid Gas:** Indicates internal insulation or core fault — escalate for DGA lab testing immediately.
            """.trimIndent()
        )
    )
}
