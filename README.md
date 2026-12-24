# FHIR-Native Clinical Trial Eligibility & Screen-Fail Analyzer

A vertical-slice Health Informatics & Healthcare DevSecOps project built in 9 steps.

## Folder Structure (Step 1)
```text
fhir-trial-screener/
├── docker-compose.yml           # Runs PostgreSQL + HAPI FHIR R4 locally
├── scripts/
│   ├── generate_synthea.sh      # Generates 100 synthetic FHIR R4 patients (via Docker)
│   └── load_patients.py         # Loads hospitals -> practitioners -> patients & verifies count
└── data/                        # Created automatically (ignored by git)
```

---

## Step 1: Run HAPI FHIR + PostgreSQL & Load 100 Synthea Patients

Make sure **Docker Desktop** is open on your Mac, then open your terminal in this folder:

### 1. Start PostgreSQL + HAPI FHIR
```bash
docker compose up -d
```
Wait ~30–60 seconds the first time while HAPI FHIR starts up. You can watch progress with:
```bash
docker compose logs -f hapi-fhir
```
*(Press `Ctrl+C` once you see `Started Application`.)*

### 2. Generate 100 Synthetic Patients with Synthea
```bash
bash scripts/generate_synthea.sh 100
```
*(Note: Synthea generates 100 living patients plus any patients who died during simulation, so you may see slightly more than 100 JSON files—we'll check living vs. deceased in Step 2!)*

### 3. Load All Patients into HAPI FHIR
```bash
python3 scripts/load_patients.py
```

### 4. Verify Persistence Across a Restart ("Done" Check)
```bash
docker compose restart
curl -s "http://127.0.0.1:8080/fhir/Patient?_summary=count" | grep total
```
If the patient count is still there after restarting Docker, **Step 1 is 100% complete!**
