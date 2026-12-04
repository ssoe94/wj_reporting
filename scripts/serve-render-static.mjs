import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import { createServer } from "node:http";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(scriptDir, "..");
const root = resolve(process.env.WJ_STATIC_ROOT || join(repoRoot, "frontend", "dist"));
const port = Number(process.env.WJ_STATIC_PORT || 5184);
const host = process.env.WJ_STATIC_HOST || "127.0.0.1";
const apiProxyOrigin = process.env.WJ_STATIC_API_PROXY?.replace(/\/$/, "");
const mockAuth = process.env.WJ_STATIC_MOCK_AUTH !== "false";
const proxyAuthPassthrough = process.env.WJ_STATIC_API_PROXY_AUTH === "passthrough";

if (!mockAuth && !apiProxyOrigin) {
  throw new Error("WJ_STATIC_API_PROXY is required when WJ_STATIC_MOCK_AUTH=false");
}

if (!mockAuth && !proxyAuthPassthrough) {
  throw new Error(
    "WJ_STATIC_API_PROXY_AUTH=passthrough is required when WJ_STATIC_MOCK_AUTH=false",
  );
}

function json(res, body, status = 200) {
  res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
  res.end(JSON.stringify(body));
}

function base64Url(value) {
  return Buffer.from(JSON.stringify(value)).toString("base64url");
}

function token(kind) {
  return `${base64Url({ alg: "HS256", typ: "JWT" })}.${base64Url({
    token_type: kind,
    exp: Math.floor(Date.now() / 1000) + 86400,
  })}.qa`;
}

function contentType(file) {
  if (file.endsWith(".js")) return "text/javascript; charset=utf-8";
  if (file.endsWith(".css")) return "text/css; charset=utf-8";
  if (file.endsWith(".html")) return "text/html; charset=utf-8";
  if (file.endsWith(".json")) return "application/json; charset=utf-8";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".jpg") || file.endsWith(".jpeg")) return "image/jpeg";
  if (file.endsWith(".svg")) return "image/svg+xml";
  if (file.endsWith(".ico")) return "image/x-icon";
  return "application/octet-stream";
}

function safeFilePath(urlPath) {
  const decoded = decodeURIComponent(urlPath.replace(/^\/+/, ""));
  const file = resolve(root, decoded);
  return file === root || file.startsWith(`${root}\\`) || file.startsWith(`${root}/`) ? file : null;
}

function mockCurrentUser() {
  return {
    id: 1,
    username: "qa-user",
    email: "qa@example.com",
    is_staff: false,
    groups: ["qa"],
    department: "QA",
    permissions: {
      can_view_injection: true,
      can_view_assembly: true,
      can_view_quality: true,
      can_view_sales: true,
      can_view_development: true,
      can_edit_injection: false,
      can_edit_assembly: false,
      can_edit_quality: false,
      can_edit_sales: false,
      can_edit_development: false,
      can_edit_machining: false,
      can_edit_eco: false,
      can_edit_inventory: false,
      is_admin: false,
    },
  };
}

function emptyProductionPlanSummary(date) {
  return {
    plan_date: date,
    latest_updated_at: null,
    injection: { records: [], machine_summary: [], model_summary: [] },
    machining: { records: [], machine_summary: [], model_summary: [] },
  };
}

function emptyMesMatrix() {
  return {
    timestamp: new Date().toISOString(),
    time_slots: [],
    rollup_time_slots: [],
    hourly_rollup_time_slots: [],
    rollup_bucket_minutes: 30,
    interval_type: "30min",
    machine_numbers: [],
    actual_production_matrix: {},
    cumulative_production_matrix: {},
    temperature_matrix: {},
    power_usage_matrix: {},
    setup_data: {},
    mes_source: true,
  };
}

function emptyPage() {
  return { count: 0, next: null, previous: null, results: [] };
}

function emptyReportSummary() {
  return {
    total_count: 0,
    total_plan_qty: 0,
    total_actual_qty: 0,
    total_defect_qty: 0,
    achievement_rate: 0,
    defect_rate: 0,
  };
}

function emptyAssemblyPageKpis(date) {
  return {
    date,
    recordCount: 0,
    comparisonDates: [],
    achievement: { value: null, previousMean: null, deltaPp: null, comparisonDays: 0, plan: 0, actual: 0 },
    shortfall: { count: 0, quantity: 0, partNos: [], recordIds: [], parts: [] },
    defects: {
      rate: null, quantity: 0, population: 0,
      categories: ["processing", "injection", "outsourcing"].map(key => ({ key, quantity: 0, share: null })),
      major: null,
      incoming: { quantity: 0, share: null },
      unclassified: { quantity: 0, share: null },
    },
    upph: { value: null, previousMean: null, deltaPercent: null, comparisonDays: 0, recordCount: 0, workerHours: null },
    lines: { count: 0, values: [] },
    staffing: { averagePerRecord: null, recordCount: 0 },
  };
}

function apiResponse(url) {
  const date = url.searchParams.get("date") || url.searchParams.get("business_date") || "2026-07-02";

  if (url.pathname === "/api/token/" || url.pathname === "/api/token") {
    return { access: token("access"), refresh: token("refresh") };
  }
  if (url.pathname === "/api/token/refresh/" || url.pathname === "/api/token/refresh") {
    return { access: token("access") };
  }
  if (url.pathname === "/api/injection/user/me/" || url.pathname === "/api/injection/user/me") {
    return mockCurrentUser();
  }
  if (url.pathname.startsWith("/api/production/plan-dates")) {
    return { injection: [date], machining: [date] };
  }
  if (url.pathname.startsWith("/api/production/plan-summary")) {
    return emptyProductionPlanSummary(date);
  }
  if (url.pathname.startsWith("/api/production/plan-change-logs")) {
    return { date, latest_updated_at: null, logs: [] };
  }
  if (url.pathname.startsWith("/api/production/status")) {
    return { injection: [], machining: [] };
  }
  if (url.pathname.startsWith("/api/production/mes-report-stats")) {
    return {
      date,
      plan_type: url.searchParams.get("plan_type") || "injection",
      total_actual: 0,
      total_plan: 0,
      records: [],
      totals: {},
      summary: {},
    };
  }
  if (url.pathname.startsWith("/api/production/ai/briefing")) {
    return {
      answer: "QA static preview data is empty.",
      severity: "normal",
      source: "calculated",
    };
  }
  if (url.pathname.startsWith("/api/injection/monitoring-dates")) {
    return {
      dates: [date],
      latest_timestamp: null,
      earliest_timestamp: null,
    };
  }
  if (url.pathname.startsWith("/api/injection/production-matrix")) {
    return emptyMesMatrix();
  }
  if (url.pathname.startsWith("/api/injection/update-recent-snapshots")) {
    return { status: "idle", updated: 0 };
  }
  if (url.pathname.startsWith("/api/injection/reports/dates")) {
    return [];
  }
  if (url.pathname.startsWith("/api/injection/reports/summary")) {
    return emptyReportSummary();
  }
  if (url.pathname.startsWith("/api/injection/reports")) {
    return emptyPage();
  }
  if (url.pathname.startsWith("/api/injection/parts")) {
    return emptyPage();
  }
  if (url.pathname.startsWith("/api/assembly/reports/dates")) {
    return [];
  }
  if (url.pathname.startsWith("/api/assembly/reports/summary")) {
    return emptyAssemblyPageKpis(date);
  }
  if (url.pathname.startsWith("/api/assembly/reports")) {
    return emptyPage();
  }
  if (url.pathname.startsWith("/api/quality/reports")) {
    return emptyPage();
  }
  if (url.pathname.startsWith("/api/quality/suppliers")) {
    return emptyPage();
  }

  return {};
}

function shouldMockApi(url) {
  return (
    url.pathname === "/api/token/" ||
    url.pathname === "/api/token" ||
    url.pathname === "/api/token/refresh/" ||
    url.pathname === "/api/token/refresh" ||
    url.pathname === "/api/injection/user/me/" ||
    url.pathname === "/api/injection/user/me"
  );
}

async function proxyApi(url, req, res) {
  const target = `${apiProxyOrigin}${url.pathname}${url.search}`;
  const headers = { ...req.headers };
  delete headers.host;
  if (!proxyAuthPassthrough) {
    delete headers.authorization;
  }

  const response = await fetch(target, {
    method: req.method,
    headers,
    body: req.method === "GET" || req.method === "HEAD" ? undefined : req,
    duplex: "half",
  });

  res.writeHead(response.status, {
    "content-type": response.headers.get("content-type") || "application/octet-stream",
    "cache-control": response.headers.get("cache-control") || "no-store",
  });
  if (req.method === "HEAD") {
    res.end();
    return;
  }

  const buffer = Buffer.from(await response.arrayBuffer());
  res.end(buffer);
}

const server = createServer((req, res) => {
  const url = new URL(req.url || "/", `http://${req.headers.host || `${host}:${port}`}`);

  if (url.pathname.startsWith("/api/")) {
    if (apiProxyOrigin && (!mockAuth || !shouldMockApi(url))) {
      proxyApi(url, req, res).catch((error) => {
        res.writeHead(502, { "content-type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ error: error instanceof Error ? error.message : "API proxy failed" }));
      });
      return;
    }

    if (/^\/api\/assembly\/reports\/summary\/?$/.test(url.pathname)) {
      const dates = url.searchParams.getAll("date");
      const date = dates[0];
      const parsed = new Date(`${date}T00:00:00Z`);
      if (dates.length !== 1 || [...url.searchParams.keys()].some(key => key !== "date") ||
          !/^\d{4}-\d{2}-\d{2}$/.test(date || "") || Number.isNaN(parsed.getTime()) || parsed.getUTCFullYear() < 1 ||
          parsed.toISOString().slice(0, 10) !== date) {
        json(res, { detail: "Use date=YYYY-MM-DD." }, 400);
        return;
      }
    }
    json(res, apiResponse(url));
    return;
  }

  if (url.pathname === "/injection/monitoring" || url.pathname === "/injection/monitoring/") {
    res.writeHead(302, { location: "/mes/monitoring" });
    res.end();
    return;
  }

  const file = safeFilePath(url.pathname);
  if (file && existsSync(file) && statSync(file).isFile()) {
    res.writeHead(200, { "content-type": contentType(file) });
    createReadStream(file).pipe(res);
    return;
  }

  res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
  res.end(readFileSync(join(root, "index.html")));
});

server.listen(port, host, () => {
  console.log(`serving ${root} at http://${host}:${port}`);
});
