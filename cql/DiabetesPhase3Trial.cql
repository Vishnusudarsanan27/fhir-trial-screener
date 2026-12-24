/*
 * HL7 Clinical Quality Language (CQL) Library
 * Protocol : Phase 3 Type 2 Diabetes Glycemic Control Trial
 * Standard : HL7 FHIR R4 (4.0.1) / CQL 1.5
 *
 * Cross-checked against Option A (FHIR REST Search + Python Set Intersection)
 * in Step 8 for clinical accuracy, concordance, and latency evaluation.
 */

library DiabetesPhase3Trial version '1.0.0'

using FHIR version '4.0.1'

codesystem "SNOMEDCT": 'http://snomed.info/sct'
codesystem "LOINC": 'http://loinc.org'
codesystem "RXNORM": 'http://www.nlm.nih.gov/research/umls/rxnorm'

code "Type 2 Diabetes": '44054006' from "SNOMEDCT" display 'Diabetes mellitus type 2'
code "HbA1c": '4548-4' from "LOINC" display 'Hemoglobin A1c/Hemoglobin.total in Blood'

code "CKD Stage 1": '431855005' from "SNOMEDCT"
code "CKD Stage 2": '431856006' from "SNOMEDCT"
code "CKD Stage 3": '431857002' from "SNOMEDCT"
code "CKD Stage 4": '433144002' from "SNOMEDCT"
code "CKD Stage 5": '433146000' from "SNOMEDCT"
code "CKD Unspecified": '709044004' from "SNOMEDCT"

code "Insulin Glargine": '847232' from "RXNORM"
code "Insulin Lispro": '311040' from "RXNORM"
code "Insulin Aspart": '311041' from "RXNORM"
code "Insulin Human": '106892' from "RXNORM"

parameter "Measurement Period" Interval<DateTime>
  default Interval[@2026-01-01T00:00:00.0, @2026-12-31T23:59:59.0]

context Patient

define "Is Living":
  Patient.deceased is null or (Patient.deceased as Boolean) = false

define "Age 40 to 75":
  AgeInYearsAt(Today()) >= 40 and AgeInYearsAt(Today()) <= 75

define "Initial Population":
  "Is Living" and "Age 40 to 75"

define "Has Active Type 2 Diabetes":
  exists (
    [Condition: "Type 2 Diabetes"] C
      where C.clinicalStatus.coding.code contains 'active'
  )

define "Latest HbA1c Observation":
  Last(
    [Observation: "HbA1c"] O
      where O.value is Quantity
      sort by (effective as DateTime)
  )

define "Latest HbA1c Elevated":
  ("Latest HbA1c Observation".value as Quantity) > 6.5 '%'

/* Temporal rule demonstrating CQL's native time-window expressiveness */
define "Latest HbA1c Within 180 Days":
  "Latest HbA1c Elevated"
    and ("Latest HbA1c Observation".effective as DateTime) >= Today() - 180 days

define "Has Active CKD":
  exists (
    [Condition] C
      where C.clinicalStatus.coding.code contains 'active'
        and (
          C.code ~ "CKD Stage 1"
          or C.code ~ "CKD Stage 2"
          or C.code ~ "CKD Stage 3"
          or C.code ~ "CKD Stage 4"
          or C.code ~ "CKD Stage 5"
          or C.code ~ "CKD Unspecified"
        )
  )

define "Has Active Insulin":
  exists (
    [MedicationRequest] M
      where M.status = 'active'
        and (
          M.medication ~ "Insulin Glargine"
          or M.medication ~ "Insulin Lispro"
          or M.medication ~ "Insulin Aspart"
          or M.medication ~ "Insulin Human"
        )
  )

define "Denominator Exclusions":
  "Has Active CKD" or "Has Active Insulin"

define "Eligible Cohort":
  "Initial Population"
    and "Has Active Type 2 Diabetes"
    and "Latest HbA1c Elevated"
    and not "Denominator Exclusions"
