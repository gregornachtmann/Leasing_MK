import type { Config, Context } from "@netlify/functions";
import { getStore } from "@netlify/blobs";
import { INITIAL_SNAPSHOT } from "./initial-deals.mts";

const USER_AGENT =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

interface ExtraSource {
  url: string;
  label: string;
  pattern: string;
  refRate: number | null;
}

interface ModelSource {
  lmUrl: string;
  lmSlug: string;
  lmRefRate: number;
  extraUrls: ExtraSource[];
}

interface AnalyzedDeal {
  title: string;
  terms: string;
  url: string;
  verifiedAt?: string;
}

interface CarEntry {
  id: string;
  name: string;
  rate36: number;
  rate48: number;
  origRate36?: number;
  origRate48?: number;
  analyzedDeals?: AnalyzedDeal[];
  liveStatus?: string;
  [key: string]: unknown;
}

interface SnapshotMeta {
  lastUpdated: string;
  lastUpdatedIso: string;
  sourcesChecked: number;
  sourcesOk: number;
  dealsChecked: number;
  dealsAlive: number;
  dealsRemoved: number;
  dealsAdded: number;
  totalOnlineLm: number;
  changes: string[];
}

interface DealSnapshot {
  meta: SnapshotMeta;
  cars: CarEntry[];
}

const MODEL_SOURCES: Record<string, ModelSource> = {
  "leapmotor-b10": {
    lmUrl: "https://www.leasingmarkt.de/leasing-leapmotor-b10",
    lmSlug: "leapmotor-b10",
    lmRefRate: 321.0,
    extraUrls: [
      {
        url: "https://dello-gruppe.de/leapmotor-angebote",
        label: "Autohaus Dello",
        pattern: "B10[^\\d]{0,90}(\\d{3}(?:,\\d{2})?)\\s*€",
        refRate: null,
      },
    ],
  },
  "leapmotor-c10": {
    lmUrl: "https://www.leasingmarkt.de/leasing-leapmotor-c10",
    lmSlug: "leapmotor-c10",
    lmRefRate: 292.59,
    extraUrls: [],
  },
  "geely-ex5": {
    lmUrl: "https://www.leasingmarkt.de/leasing-geely",
    lmSlug: "geely-e5",
    lmRefRate: 339.0,
    extraUrls: [
      {
        url: "https://www.hahn-gruppe.de/de-de/angebot/fahrzeug/geely/geely-e5-max-plus",
        label: "Hahn Gruppe MAX+",
        pattern: "Monatliche\\s+Leasingrate[^\\d]{0,30}(\\d{3}(?:,\\d{2})?)\\s*€",
        refRate: 299.0,
      },
    ],
  },
  "hyundai-kona": {
    lmUrl: "https://www.leasingmarkt.de/leasing-hyundai-kona_elektro",
    lmSlug: "hyundai-kona_elektro",
    lmRefRate: 299.0,
    extraUrls: [
      {
        url: "https://www.meinauto.de/hyundai/kona/elektro/",
        label: "MeinAuto Kona Elektro",
        pattern: "ab\\s+(\\d{3}(?:,\\d{2})?)\\s*€\\s*/\\s*Monat",
        refRate: 315.0,
      },
    ],
  },
  "omoda-e5": {
    lmUrl: "https://www.leasingmarkt.de/leasing-omoda",
    lmSlug: "omoda-5",
    lmRefRate: 302.66,
    extraUrls: [
      {
        url: "https://www.carwow.de/omoda/omoda-ev-5/leasing",
        label: "Carwow Omoda 5 EV",
        pattern: "ab\\s+(\\d{3}(?:,\\d{2})?)\\s*€\\s*(?:/\\s*Monat|mtl\\.)",
        refRate: 449.0,
      },
    ],
  },
  "byd-seal-u": {
    lmUrl: "https://www.leasingmarkt.de/leasing-byd-seal_u",
    lmSlug: "byd-seal_u",
    lmRefRate: 476.17,
    extraUrls: [
      {
        url: "https://www.meinauto.de/byd/neuwagen/seal/angebote/seal-u",
        label: "MeinAuto Seal U",
        pattern: "ab\\s+(\\d{3}(?:,\\d{2})?)\\s*€\\s*/\\s*Monat",
        refRate: 312.0,
      },
    ],
  },
  "xpeng-g6": {
    lmUrl: "https://www.leasingmarkt.de/leasing-xpeng-g6",
    lmSlug: "xpeng-g6",
    lmRefRate: 537.46,
    extraUrls: [
      {
        url: "https://www.starke-autos.de/detail/xpeng-g6-my26-privatleasing",
        label: "Autohaus Starke MY26 (0 € Prämie)",
        pattern: "Sonderzahlung\\s*0\\s*€[^€]{0,120}?(\\d{3}(?:,\\d{2})?)\\s*€",
        refRate: 469.0,
      },
    ],
  },
};

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function parseDeFloat(s: string): number | null {
  const cleaned = s.trim().replace(/\./g, "").replace(",", ".");
  const val = Number.parseFloat(cleaned);
  return Number.isFinite(val) ? val : null;
}

function stripHtml(html: string): string {
  return html
    .replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&#185;/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function berlinTimestamps(date: Date): { full: string; short: string; hm: string } {
  const fmtFull = new Intl.DateTimeFormat("de-DE", {
    timeZone: "Europe/Berlin",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
  const fmtShort = new Intl.DateTimeFormat("de-DE", {
    timeZone: "Europe/Berlin",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
  const fmtHm = new Intl.DateTimeFormat("de-DE", {
    timeZone: "Europe/Berlin",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
  return {
    full: `${fmtFull.replace(",", ",")} Uhr`,
    short: fmtShort,
    hm: fmtHm,
  };
}

function escapeRegex(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

async function fetchPage(url: string, timeoutMs = 6500): Promise<{ status: number; body: string }> {
  try {
    const res = await fetch(url, {
      redirect: "follow",
      signal: AbortSignal.timeout(timeoutMs),
      headers: {
        "user-agent": USER_AGENT,
        accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "de-DE,de;q=0.9",
      },
    });
    const body = res.ok ? await res.text() : "";
    return { status: res.status, body };
  } catch {
    return { status: 0, body: "" };
  }
}

async function checkUrlStatus(url: string, timeoutMs = 5000): Promise<number> {
  try {
    const res = await fetch(url, {
      method: "HEAD",
      redirect: "follow",
      signal: AbortSignal.timeout(timeoutMs),
      headers: { "user-agent": USER_AGENT },
    });
    if (res.status === 405 || res.status === 403 || res.status === 0) {
      const getRes = await fetch(url, {
        method: "GET",
        redirect: "follow",
        signal: AbortSignal.timeout(timeoutMs),
        headers: { "user-agent": USER_AGENT },
      });
      return getRes.status;
    }
    return res.status;
  } catch {
    return 0;
  }
}

function extractLmInfo(html: string, slug: string): { count: number | null; lowRate: number | null; links: string[] } {
  const txt = stripHtml(html);
  const mCnt = txt.match(/Jetzt\s+(\d+)\s+Leasing\s+Angebote/i);
  const count = mCnt ? Number.parseInt(mCnt[1], 10) : null;

  let lowRate: number | null = null;
  const mLow =
    txt.match(/Niedrigste\s+Leasingrate\s+([\d.]+,\d{2})\s*€/i) ||
    txt.match(/zwischen\s+([\d.]+,\d{2})\s*€\s+und/i);
  if (mLow) {
    lowRate = parseDeFloat(mLow[1]);
  }

  const reLinks = new RegExp(`/leasing/pkw/${escapeRegex(slug)}/\\d+`, "g");
  const matches = html.match(reLinks) ?? [];
  const links = Array.from(new Set(matches.map((p) => `https://www.leasingmarkt.de${p}`)));
  return { count, lowRate, links };
}

function getContextStore(context: Context) {
  const storeName = context.deploy?.context === "production" ? "leasing-deals-prod" : "leasing-deals-preview";
  return getStore({ name: storeName, consistency: "strong" });
}

async function readStoredSnapshot(context: Context): Promise<DealSnapshot | null> {
  try {
    const store = getContextStore(context);
    const data = await store.get("latest", { type: "json" });
    if (data && typeof data === "object" && Array.isArray((data as DealSnapshot).cars)) {
      return data as DealSnapshot;
    }
    return null;
  } catch {
    return null;
  }
}

async function saveStoredSnapshot(context: Context, snapshot: DealSnapshot): Promise<void> {
  try {
    const store = getContextStore(context);
    await store.setJSON("latest", snapshot);
  } catch {
    // Store optional (e.g. local isolated test without blobs context)
  }
}

async function refreshDeals(base: DealSnapshot): Promise<DealSnapshot> {
  const snapshot: DealSnapshot = structuredClone(base);
  const now = new Date();
  const ts = berlinTimestamps(now);

  const changes: string[] = [];
  let sourcesChecked = 0;
  let sourcesOk = 0;
  let dealsChecked = 0;
  let dealsAlive = 0;
  let dealsRemoved = 0;
  let dealsAdded = 0;
  let totalOnlineLm = 0;

  // Externe Händlerdomains parallel vorladen
  const externalTasks: Array<{ carId: string; extra: ExtraSource; promise: Promise<{ status: number; body: string }> }> =
    [];
  for (const car of snapshot.cars) {
    const cfg = MODEL_SOURCES[car.id];
    if (!cfg) continue;
    for (const extra of cfg.extraUrls) {
      sourcesChecked += 1;
      externalTasks.push({ carId: car.id, extra, promise: fetchPage(extra.url, 6500) });
    }
  }
  const externalResults = await Promise.all(
    externalTasks.map(async (t) => ({ carId: t.carId, extra: t.extra, res: await t.promise }))
  );

  // LeasingMarkt-Modellseiten respektvoll nacheinander prüfen (600 ms Pause)
  const lmEntries = Object.entries(MODEL_SOURCES);
  const lmResults = new Map<string, { status: number; body: string }>();
  for (let idx = 0; idx < lmEntries.length; idx++) {
    const [carId, cfg] = lmEntries[idx];
    if (idx > 0) await sleep(600);
    sourcesChecked += 1;
    lmResults.set(carId, await fetchPage(cfg.lmUrl, 6500));
  }

  for (const car of snapshot.cars) {
    if (car.id === "custom" || !(car.id in MODEL_SOURCES)) continue;
    const cfg = MODEL_SOURCES[car.id];

    if (typeof car.origRate36 !== "number") car.origRate36 = car.rate36;
    if (typeof car.origRate48 !== "number") car.origRate48 = car.rate48;

    const statusParts: string[] = [];
    let observedDelta: number | null = null;
    let newLmLinks: string[] = [];

    const lmRes = lmResults.get(car.id);
    if (lmRes && lmRes.status === 200 && lmRes.body.length > 2000) {
      const info = extractLmInfo(lmRes.body, cfg.lmSlug);
      if (info.count !== null || info.links.length > 0 || info.lowRate !== null) {
        sourcesOk += 1;
        newLmLinks = info.links;
        const cnt = info.count !== null ? info.count : info.links.length;
        totalOnlineLm += cnt;
        if (info.lowRate !== null) {
          statusParts.push(`${cnt} Deals (ab ${Math.round(info.lowRate)} € Basis)`);
          if (car.id === "leapmotor-b10" || car.id === "leapmotor-c10") {
            const diff = info.lowRate - cfg.lmRefRate;
            if (Math.abs(diff) >= 2 && Math.abs(diff) <= 45) {
              observedDelta = diff;
            }
          }
        } else {
          statusParts.push(`${cnt} Deals online`);
        }
      } else {
        statusParts.push("LM gedrosselt – Stand behalten");
      }
    } else {
      statusParts.push("LM aktuell nicht abrufbar");
    }

    for (const er of externalResults.filter((x) => x.carId === car.id)) {
      if (er.res.status === 200 && er.res.body.length > 1000) {
        sourcesOk += 1;
        const txt = stripHtml(er.res.body);
        const re = new RegExp(er.extra.pattern, "i");
        const m = txt.match(re);
        if (m) {
          const val = parseDeFloat(m[1]);
          if (val !== null && val >= 180 && val <= 900) {
            statusParts.push(`${er.extra.label}: ${Math.round(val)} €`);
            if (er.extra.refRate !== null && observedDelta === null) {
              const diff = val - er.extra.refRate;
              if (Math.abs(diff) >= 2 && Math.abs(diff) <= 45) {
                observedDelta = diff;
              }
            }
          } else {
            statusParts.push(`${er.extra.label} erreichbar`);
          }
        } else {
          statusParts.push(`${er.extra.label} erreichbar`);
        }
      }
    }

    // Einzelinserate prüfen (parallel je Modell für Nicht-LM-Hosts, gedrosselt für LM)
    const currentDeals = Array.isArray(car.analyzedDeals) ? car.analyzedDeals : [];
    const keptDeals: AnalyzedDeal[] = [];
    const existingUrls = new Set<string>();

    for (const deal of currentDeals) {
      dealsChecked += 1;
      const isLm = deal.url.includes("leasingmarkt.de");
      const code = await checkUrlStatus(deal.url, 5000);
      if (isLm) await sleep(150);

      if (code === 404 || code === 410) {
        dealsRemoved += 1;
        const tail = deal.url.split("/").filter(Boolean).pop() ?? deal.url;
        changes.push(`${car.name}: abgelaufenes Inserat entfernt (${tail})`);
        continue;
      }
      if (code === 200) {
        dealsAlive += 1;
        keptDeals.push({ ...deal, verifiedAt: ts.hm });
        existingUrls.add(deal.url);
      } else {
        // WAF/403/Timeout -> letzten verifizierten Stand behalten
        keptDeals.push({ ...deal });
        existingUrls.add(deal.url);
      }
    }

    if (keptDeals.length < currentDeals.length && newLmLinks.length > 0) {
      for (const cand of newLmLinks) {
        if (!existingUrls.has(cand)) {
          const dealId = cand.split("/").pop() ?? "";
          keptDeals.unshift({
            title: `LeasingMarkt – Neues Live-Inserat #${dealId}`,
            terms: "Gerade live auf der Modellseite gefunden – Laufleistung (20.000 km) & Ausstattung direkt im Inserat prüfen.",
            url: cand,
            verifiedAt: ts.hm,
          });
          existingUrls.add(cand);
          dealsAdded += 1;
          changes.push(`${car.name}: neues Inserat #${dealId} verlinkt`);
          if (keptDeals.length >= currentDeals.length) break;
        }
      }
    }

    car.analyzedDeals = keptDeals;

    if (observedDelta !== null) {
      const newR48 = Math.round((car.origRate48 as number) + observedDelta);
      const newR36 = Math.round((car.origRate36 as number) + observedDelta);
      if (newR48 !== car.rate48) {
        const oldR48 = car.rate48;
        car.rate48 = newR48;
        car.rate36 = newR36;
        changes.push(`${car.name}: Rate 48M/20 tkm angepasst (${oldR48} € → ${newR48} €)`);
      }
    }

    car.liveStatus = `Geprüft ${ts.short}${statusParts.length ? " · " + statusParts.join(" · ") : " · Letzter geprüfter Stand"}`;
  }

  snapshot.meta = {
    lastUpdated: ts.full,
    lastUpdatedIso: now.toISOString(),
    sourcesChecked,
    sourcesOk,
    dealsChecked,
    dealsAlive,
    dealsRemoved,
    dealsAdded,
    totalOnlineLm,
    changes,
  };

  return snapshot;
}

export default async (req: Request, context: Context) => {
  const url = new URL(req.url);
  const headers = { "cache-control": "no-store" };

  if (req.method === "GET" && url.pathname.endsWith("/api/deals")) {
    const stored = await readStoredSnapshot(context);
    const snap = stored ?? (structuredClone(INITIAL_SNAPSHOT) as DealSnapshot);
    return Response.json({ ok: true, ...snap }, { headers });
  }

  if (req.method === "POST" && url.pathname.endsWith("/api/refresh")) {
    try {
      const stored = await readStoredSnapshot(context);
      const base = stored ?? (structuredClone(INITIAL_SNAPSHOT) as DealSnapshot);
      const updated = await refreshDeals(base);
      await saveStoredSnapshot(context, updated);
      return Response.json({ ok: true, ...updated }, { headers });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unbekannter Fehler";
      return Response.json({ ok: false, error: message }, { status: 500, headers });
    }
  }

  return Response.json({ ok: false, error: "Methode oder Pfad nicht unterstützt" }, { status: 405, headers });
};

export const config: Config = {
  path: ["/api/deals", "/api/refresh"],
  method: ["GET", "POST"],
};
