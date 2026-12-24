"use client";

import React, { useEffect, useState } from "react";
import { onAuthStateChanged, type User } from "firebase/auth";
import {
  getAuthHeaders,
  getFirebaseAuth,
  isFirebaseConfigured,
  loginWithGoogle,
  logoutFirebase,
} from "../lib/firebase";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8088";

type CriterionSpec = {
  label: string;
  resource: string;
  operator?: string;
  value?: number;
  unit?: string;
};

type ProtocolSpec = {
  name: string;
  inclusions: string[];
  exclusions: string[];
};

type FunnelStep = {
  key: string;
  role: string;
  label: string;
  remaining: number;
  dropped: number;
  drop_pct: number;
};

type ScreenResult = {
  protocol_name: string;
  eligible_count: number;
  gender_breakdown: Record<string, number>;
  steps: FunnelStep[];
  elapsed_seconds: number;
};

type AuditEvent = {
  timestamp: string;
  uid: string;
  email: string;
  action: string;
  metadata: Record<string, unknown>;
};

export default function DashboardPage() {
  const [tab, setTab] = useState<"screener" | "airlock" | "audit">("screener");
  const [user, setUser] = useState<User | null>(null);

  const [health, setHealth] = useState<{
    status: string;
    hapi_fhir_connected: boolean;
    clamav_ready: boolean;
  } | null>(null);

  const [criteria, setCriteria] = useState<Record<string, CriterionSpec>>({});
  const [protocols, setProtocols] = useState<Record<string, ProtocolSpec>>({});

  const [protocolName, setProtocolName] = useState("Phase 3 Type 2 Diabetes Glycemic Control Trial");
  const [inclusions, setInclusions] = useState<string[]>([
    "age_40_75",
    "type2_diabetes",
    "hba1c_elevated",
  ]);
  const [exclusions, setExclusions] = useState<string[]>([
    "chronic_kidney_disease",
    "on_insulin",
  ]);
  const [overrides, setOverrides] = useState<Record<string, number>>({});

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ScreenResult | null>(null);

  // Airlock state
  const [scanLoading, setScanLoading] = useState(false);
  const [scanResult, setScanResult] = useState<{
    ok: boolean;
    data: Record<string, unknown>;
  } | null>(null);

  // Audit state
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);

  useEffect(() => {
    const auth = getFirebaseAuth();
    if (!auth) return;
    return onAuthStateChanged(auth, (u) => setUser(u));
  }, []);

  useEffect(() => {
    async function loadInitial() {
      try {
        const headers = await getAuthHeaders();
        const [hRes, cRes, pRes] = await Promise.all([
          fetch(`${API_BASE}/api/health`),
          fetch(`${API_BASE}/api/criteria`, { headers }),
          fetch(`${API_BASE}/api/protocols`, { headers }),
        ]);
        if (hRes.ok) setHealth(await hRes.json());
        if (cRes.ok) {
          const cd = await cRes.json();
          setCriteria(cd.criteria || {});
        }
        if (pRes.ok) {
          const pd = await pRes.json();
          setProtocols(pd.protocols || {});
        }
      } catch (e) {
        setError(`Cannot connect to FastAPI at ${API_BASE}. Is Docker running? (${String(e)})`);
      }
    }
    loadInitial();
  }, [user]);

  async function runScreen(
    inc = inclusions,
    exc = exclusions,
    ovr = overrides,
    name = protocolName
  ) {
    setLoading(true);
    setError(null);
    try {
      const headers = {
        "Content-Type": "application/json",
        ...(await getAuthHeaders()),
      };
      const resp = await fetch(`${API_BASE}/api/screen`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          protocol_name: name,
          inclusions: inc,
          exclusions: exc,
          overrides: ovr,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Screening failed");
      setResult(data);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }

  function applyProtocol(key: string) {
    const proto = protocols[key];
    if (!proto) return;
    setProtocolName(proto.name);
    setInclusions(proto.inclusions);
    setExclusions(proto.exclusions);
    setOverrides({});
    runScreen(proto.inclusions, proto.exclusions, {}, proto.name);
  }

  function setCriterionRole(key: string, role: "off" | "inc" | "exc") {
    const nextInc = inclusions.filter((k) => k !== key);
    const nextExc = exclusions.filter((k) => k !== key);
    if (role === "inc") nextInc.push(key);
    if (role === "exc") nextExc.push(key);
    setInclusions(nextInc);
    setExclusions(nextExc);
  }

  async function scanBlob(filename: string, blob: Blob) {
    setScanLoading(true);
    setScanResult(null);
    try {
      const form = new FormData();
      form.append("file", blob, filename);
      const headers = await getAuthHeaders();
      const resp = await fetch(`${API_BASE}/api/upload-scan`, {
        method: "POST",
        headers,
        body: form,
      });
      const json = await resp.json();
      setScanResult({ ok: resp.ok, data: resp.ok ? json : json.detail || json });
    } catch (e) {
      setScanResult({ ok: false, data: { message: String(e) } });
    } finally {
      setScanLoading(false);
    }
  }

  async function runDemoCleanScan() {
    const doc = {
      resourceType: "DocumentReference",
      status: "current",
      content: [
        {
          attachment: {
            contentType: "text/plain",
            data: btoa("Clean clinical trial protocol PDF summary."),
          },
        },
      ],
    };
    await scanBlob("clean_fhir_protocol.json", new Blob([JSON.stringify(doc)], { type: "application/json" }));
  }

  async function runDemoStealthMalwareScan() {
    const eicar =
      "X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*";
    const stealthDoc = {
      resourceType: "DocumentReference",
      status: "current",
      content: [
        {
          attachment: {
            contentType: "application/pdf",
            data: btoa(eicar),
          },
        },
      ],
    };
    await scanBlob(
      "stealth_infected_fhir_doc.json",
      new Blob([JSON.stringify(stealthDoc)], { type: "application/json" })
    );
  }

  async function loadAuditLogs() {
    try {
      const headers = await getAuthHeaders();
      const resp = await fetch(`${API_BASE}/api/audit?limit=30`, { headers });
      if (resp.ok) {
        const data = await resp.json();
        setAuditEvents(data.events || []);
      }
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    if (tab === "audit") loadAuditLogs();
  }, [tab]);

  const activeNumericKeys = [...inclusions, ...exclusions].filter(
    (k) => criteria[k]?.resource === "Observation" && typeof criteria[k]?.value === "number"
  );

  const baselineCount = result?.steps?.[0]?.remaining || 1;
  const totalGender = Object.values(result?.gender_breakdown || {}).reduce((a, b) => a + b, 0);

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Top Header */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div>
            <h1 className="text-xl font-bold text-slate-900">
              FHIR Clinical Trial Eligibility &amp; DevSecOps Screener
            </h1>
            <p className="text-xs text-slate-500">
              HL7 FHIR R4 • Synthea Cohort • Screen-Fail Waterfall • ClamAV Deep Base64 Airlock
            </p>
          </div>

          <div className="flex items-center gap-3 text-xs">
            <span
              className={`rounded-full px-3 py-1 font-medium ${
                health?.hapi_fhir_connected
                  ? "bg-emerald-50 text-emerald-700"
                  : "bg-rose-50 text-rose-700"
              }`}
            >
              HAPI FHIR: {health?.hapi_fhir_connected ? "Connected" : "Offline"}
            </span>
            <span
              className={`rounded-full px-3 py-1 font-medium ${
                health?.clamav_ready
                  ? "bg-emerald-50 text-emerald-700"
                  : "bg-amber-50 text-amber-700"
              }`}
            >
              ClamAV: {health?.clamav_ready ? "Active" : "Warming up"}
            </span>

            {isFirebaseConfigured ? (
              user ? (
                <button
                  onClick={logoutFirebase}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-100"
                >
                  Sign out ({user.email})
                </button>
              ) : (
                <button
                  onClick={loginWithGoogle}
                  className="rounded-lg bg-blue-600 px-3 py-1.5 font-medium text-white hover:bg-blue-700"
                >
                  Sign in with Google
                </button>
              )
            ) : (
              <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-600">
                Local Dev Mode (Firebase Ready)
              </span>
            )}
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="mx-auto flex max-w-6xl gap-6 px-6">
          {[
            { id: "screener", label: "1. Trial Screener & Funnel" },
            { id: "airlock", label: "2. ClamAV File Airlock" },
            { id: "audit", label: "3. Zero-PHI Audit Log" },
          ].map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id as "screener" | "airlock" | "audit")}
              className={`border-b-2 py-3 text-sm font-semibold transition ${
                tab === t.id
                  ? "border-blue-600 text-blue-600"
                  : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 py-6">
        {error && (
          <div className="mb-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            {error}
          </div>
        )}

        {/* TAB 1: SCREENER & FUNNEL */}
        {tab === "screener" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            {/* Left Column: Protocol & Criteria Builder */}
            <div className="space-y-5 lg:col-span-5">
              {/* Quick-Load Protocols */}
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <h2 className="mb-3 text-sm font-bold uppercase tracking-wide text-slate-600">
                  Quick-Load Clinical Trial Protocols
                </h2>
                <div className="flex flex-wrap gap-2">
                  {Object.entries(protocols).map(([key, proto]) => (
                    <button
                      key={key}
                      onClick={() => applyProtocol(key)}
                      className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-700 hover:bg-blue-100"
                    >
                      {proto.name}
                    </button>
                  ))}
                </div>
              </div>

              {/* What-If Threshold Sliders */}
              {activeNumericKeys.length > 0 && (
                <div className="rounded-xl border border-indigo-200 bg-indigo-50/60 p-5 shadow-sm">
                  <h2 className="mb-3 text-sm font-bold uppercase tracking-wide text-indigo-800">
                    &ldquo;What-If&rdquo; Threshold Simulator
                  </h2>
                  <div className="space-y-4">
                    {activeNumericKeys.map((key) => {
                      const spec = criteria[key];
                      const defaultVal = spec.value ?? 0;
                      const currentVal = overrides[key] ?? defaultVal;
                      const min = Math.max(0, Math.floor(defaultVal * 0.6));
                      const max = Math.ceil(defaultVal * 1.5);
                      const step = defaultVal < 15 ? 0.5 : 5;
                      return (
                        <div key={key}>
                          <div className="flex justify-between text-xs font-semibold text-indigo-950">
                            <span>{spec.label}</span>
                            <span>
                              {spec.operator?.toUpperCase()} {currentVal} {spec.unit}
                            </span>
                          </div>
                          <input
                            type="range"
                            min={min}
                            max={max}
                            step={step}
                            value={currentVal}
                            onChange={(e) =>
                              setOverrides({ ...overrides, [key]: parseFloat(e.target.value) })
                            }
                            className="mt-1 w-full accent-indigo-600"
                          />
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* 20 YAML Criteria Builder */}
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="text-sm font-bold uppercase tracking-wide text-slate-600">
                    Criteria Builder ({Object.keys(criteria).length} YAML Rules)
                  </h2>
                  <button
                    onClick={() => runScreen()}
                    disabled={loading || inclusions.length === 0}
                    className="rounded-lg bg-blue-600 px-4 py-2 text-xs font-bold text-white shadow hover:bg-blue-700 disabled:opacity-50"
                  >
                    {loading ? "Screening..." : "Run Screening"}
                  </button>
                </div>

                <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
                  {Object.entries(criteria).map(([key, spec]) => {
                    const role = inclusions.includes(key)
                      ? "inc"
                      : exclusions.includes(key)
                      ? "exc"
                      : "off";
                    return (
                      <div
                        key={key}
                        className="flex items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-xs font-semibold text-slate-800">
                            {spec.label}
                          </p>
                          <p className="text-[11px] text-slate-500">{spec.resource}</p>
                        </div>
                        <div className="flex shrink-0 gap-1 text-[11px] font-semibold">
                          {(["off", "inc", "exc"] as const).map((r) => (
                            <button
                              key={r}
                              onClick={() => setCriterionRole(key, r)}
                              className={`rounded px-2 py-1 uppercase ${
                                role === r
                                  ? r === "inc"
                                    ? "bg-emerald-600 text-white"
                                    : r === "exc"
                                    ? "bg-rose-600 text-white"
                                    : "bg-slate-600 text-white"
                                  : "bg-white text-slate-500 hover:bg-slate-200"
                              }`}
                            >
                              {r}
                            </button>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>

            {/* Right Column: Funnel Chart + Diversity */}
            <div className="space-y-5 lg:col-span-7">
              {!result ? (
                <div className="flex h-80 flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
                  <p className="text-base font-semibold text-slate-700">
                    Click a Protocol or &ldquo;Run Screening&rdquo; to view the Screen-Fail Waterfall
                  </p>
                  <p className="mt-1 text-xs text-slate-500">
                    Queries your live HAPI FHIR R4 server via FastAPI in seconds.
                  </p>
                </div>
              ) : (
                <>
                  {/* KPI Strip */}
                  <div className="grid grid-cols-3 gap-4">
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                      <p className="text-xs font-medium text-slate-500">Total Living Cohort</p>
                      <p className="mt-1 text-2xl font-bold text-slate-900">{baselineCount}</p>
                    </div>
                    <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 shadow-sm">
                      <p className="text-xs font-medium text-emerald-700">Eligible Patients</p>
                      <p className="mt-1 text-2xl font-bold text-emerald-900">
                        {result.eligible_count}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                      <p className="text-xs font-medium text-slate-500">Query Speed</p>
                      <p className="mt-1 text-2xl font-bold text-slate-900">
                        {result.elapsed_seconds}s
                      </p>
                    </div>
                  </div>

                  {/* Screen-Fail Waterfall Chart */}
                  <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
                    <h2 className="mb-1 text-base font-bold text-slate-900">
                      Screen-Fail Waterfall — {result.protocol_name}
                    </h2>
                    <p className="mb-5 text-xs text-slate-500">
                      Identify which inclusion or exclusion rule eliminates the most patients
                    </p>

                    <div className="space-y-4">
                      {result.steps.map((s, idx) => {
                        const widthPct = Math.max(
                          2,
                          Math.round((s.remaining / baselineCount) * 100)
                        );
                        const barColor =
                          s.role === "BASELINE"
                            ? "bg-slate-600"
                            : s.role === "INC"
                            ? "bg-blue-600"
                            : "bg-rose-500";
                        return (
                          <div key={`${s.key}-${idx}`}>
                            <div className="mb-1 flex items-center justify-between text-xs">
                              <span className="font-semibold text-slate-800">
                                {idx === 0 ? "Baseline" : `${idx}. [${s.role}]`} {s.label}
                              </span>
                              <span className="font-mono text-slate-600">
                                <strong>{s.remaining}</strong> remaining
                                {idx > 0 && (
                                  <span className="ml-2 text-rose-600">
                                    (-{s.dropped} / {s.drop_pct}%)
                                  </span>
                                )}
                              </span>
                            </div>
                            <div className="h-5 w-full overflow-hidden rounded-md bg-slate-100">
                              <div
                                className={`h-full rounded-md transition-all duration-300 ${barColor}`}
                                style={{ width: `${widthPct}%` }}
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Gender Diversity Equity Card */}
                  <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
                    <h3 className="mb-3 text-sm font-bold text-slate-900">
                      FDA Diversity Check — Eligible Cohort Gender Split
                    </h3>
                    {totalGender === 0 ? (
                      <p className="text-xs text-slate-500">No eligible patients matched.</p>
                    ) : (
                      <div className="space-y-2">
                        {Object.entries(result.gender_breakdown).map(([gender, count]) => {
                          const pct = Math.round((count / totalGender) * 100);
                          return (
                            <div key={gender} className="flex items-center gap-3 text-xs">
                              <span className="w-16 font-semibold capitalize text-slate-700">
                                {gender}
                              </span>
                              <div className="h-3 flex-1 overflow-hidden rounded-full bg-slate-100">
                                <div
                                  className="h-full rounded-full bg-indigo-500"
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                              <span className="w-20 text-right font-mono text-slate-700">
                                {count} ({pct}%)
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </>
              )}
            </div>
          </div>
        )}

        {/* TAB 2: CLAMAV FILE AIRLOCK */}
        {tab === "airlock" && (
          <div className="mx-auto max-w-3xl space-y-6">
            <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-base font-bold text-slate-900">
                ClamAV Deep Base64 FHIR File Airlock
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Scans raw uploaded files AND recursively decodes &amp; scans hidden Base64 payloads
                inside FHIR R4 <code>DocumentReference</code> / <code>Binary</code> JSON before
                anything touches HAPI FHIR.
              </p>

              <div className="mt-5 flex flex-wrap gap-3">
                <button
                  onClick={runDemoCleanScan}
                  disabled={scanLoading}
                  className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-bold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  1-Click Demo: Upload Clean FHIR Note
                </button>
                <button
                  onClick={runDemoStealthMalwareScan}
                  disabled={scanLoading}
                  className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-bold text-white hover:bg-rose-700 disabled:opacity-50"
                >
                  1-Click Demo: Upload Stealth Base64 Virus (EICAR)
                </button>
              </div>

              <div className="mt-5 border-t border-slate-100 pt-4">
                <label className="block text-xs font-semibold text-slate-700">
                  Or upload any PDF / JSON / YAML file from your computer:
                </label>
                <input
                  type="file"
                  className="mt-2 block text-xs text-slate-600"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) scanBlob(f.name, f);
                  }}
                />
              </div>

              {scanLoading && (
                <p className="mt-4 text-xs font-semibold text-blue-600">
                  Streaming bytes to ClamAV daemon...
                </p>
              )}

              {scanResult && (
                <div
                  className={`mt-5 rounded-lg border p-4 text-xs ${
                    scanResult.ok
                      ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                      : "border-rose-200 bg-rose-50 text-rose-900"
                  }`}
                >
                  <p className="text-sm font-bold">
                    {scanResult.ok ? "CLEAN — Passed Airlock" : "BLOCKED_MALWARE — Threat Stopped!"}
                  </p>
                  <pre className="mt-2 overflow-x-auto rounded bg-white/70 p-3 font-mono text-[11px]">
                    {JSON.stringify(scanResult.data, null, 2)}
                  </pre>
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 3: ZERO-PHI AUDIT LOG */}
        {tab === "audit" && (
          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="mb-4 flex items-center justify-between">
              <div>
                <h2 className="text-base font-bold text-slate-900">
                  Zero-PHI Audit Trail (21 CFR Part 11 / HIPAA Style)
                </h2>
                <p className="text-xs text-slate-500">
                  Logs researcher UID, timestamps, SHA-256 hashes, ClamAV verdicts, and aggregate
                  counts — zero PHI stored.
                </p>
              </div>
              <button
                onClick={loadAuditLogs}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Refresh
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Timestamp (UTC)</th>
                    <th className="px-3 py-2">User</th>
                    <th className="px-3 py-2">Action</th>
                    <th className="px-3 py-2">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {auditEvents.map((ev, i) => (
                    <tr key={i}>
                      <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px]">
                        {ev.timestamp?.slice(0, 19).replace("T", " ")}
                      </td>
                      <td className="px-3 py-2">{ev.email || ev.uid}</td>
                      <td className="px-3 py-2 font-semibold">{ev.action}</td>
                      <td className="px-3 py-2 font-mono text-[11px] text-slate-600">
                        {JSON.stringify(ev.metadata)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
