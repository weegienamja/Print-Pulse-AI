"use client";
import { useCallback, useEffect, useState } from "react";
import { api } from "./types";
import "./workshop.css";

type Run = {
  id: number;
  filename: string | null;
  started: number;
  updated: number;
  ended: number | null;
  state: string;
  notes: string;
  progress: number | null;
};
type Spool = {
  id: number;
  name: string;
  material: string;
  colour: string;
  grams: number;
  price_kg: number;
  device: string | null;
  slot: string | null;
};
type Plate = { id: string; name: string; state: string };
type Rules = {
  events: boolean;
  autopause: boolean;
  detector: boolean;
  first_layer: boolean;
  timelapse: boolean;
};
type Board = {
  runs: Run[];
  spools: Spool[];
  queue: Plate[];
  slots: string[];
  rules: Rules;
  commands: { id: number; action: string; state: string }[];
  slices: Plate[];
  capabilities: {
    controls: boolean;
    detector: boolean;
    nozzle: boolean;
    slicer: boolean;
  };
};
type Detail = {
  run: Run;
  has_photo: boolean;
  cost: number;
  unknown_cost: number;
  events: { ts: number; detail: string }[];
  trace: { minute: number; bed: number | null; nozzle: number | null }[];
  checks: {
    id: number;
    captured: number;
    observation: string;
    image: boolean;
    cost: number | null;
  }[];
  usage: { name: string; grams: number; cost: number }[];
  captures: { id: number; source: string; result: string; image: boolean }[];
  alerts: { id: number; observation: string; diagnosis: string }[];
  resonance: {
    source: string;
    peaks: Record<string, number | null>;
    points: number[][];
  } | null;
};
type Preview = {
  machine: string;
  tools: {
    index: number;
    colour: string;
    material: string;
    grams: number | null;
  }[];
  warnings: string[];
  layers: { layer: number; segments: number[][] }[];
  layer_count: number | null;
};
const date = (ts: number) => new Date(ts * 1000).toLocaleString();
const money = (usd: number) => "$" + usd.toFixed(6);
const post = async (path: string, data: object = {}) => api(path, data);
async function upload(path: string, file: Blob) {
  const res = await fetch(path, {
    method: "PUT",
    body: file,
    headers: { "Content-Type": "application/octet-stream" },
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Upload failed.");
  return data;
}
type Task = (fn: () => Promise<unknown>) => Promise<void>;

function LineChart({
  lines,
  labels,
}: {
  lines: number[][][];
  labels: string[];
}) {
  const points = lines.flat();
  if (!points.length) return <p>No measurements in this run.</p>;
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]);
  const lo = Math.min(...xs),
    span = Math.max(1, Math.max(...xs) - lo),
    hi = Math.max(1, ...ys);
  return (
    <figure className="workChart">
      <svg viewBox="0 0 360 84" role="img" aria-label={labels.join(", ")}>
        {lines.map((line, i) => (
          <polyline
            key={i}
            points={line
              .map(
                ([x, y]) =>
                  (((x - lo) / span) * 354 + 3).toFixed(1) +
                  "," +
                  (80 - (y / hi) * 74).toFixed(1),
              )
              .join(" ")}
            fill="none"
            stroke={["#087888", "#916dba", "#c46d30"][i]}
            strokeWidth="2"
          />
        ))}
      </svg>
      <figcaption>
        {labels.join(" · ")} · peak {hi.toFixed(1)}
      </figcaption>
    </figure>
  );
}

function RunCard({
  base,
  id,
  spools,
  execute,
  revision,
  control,
}: {
  base: string;
  id: number;
  spools: Spool[];
  execute: Task;
  revision: number;
  control: boolean;
}) {
  const [d, set] = useState<Detail | null>(null),
    [notes, setNotes] = useState(""),
    [err, error] = useState(""),
    [replay, setReplay] = useState(false);
  const [spool, select] = useState(""),
    [grams, weight] = useState("");
  const url = base + "/runs/" + id;
  useEffect(() => {
    const ac = new AbortController();
    const fetchRun = () =>
      api<Detail>(url, undefined, ac.signal)
        .then((r) => {
          if (!ac.signal.aborted) {
            set(r);
            error("");
          }
        })
        .catch((e) => {
          if (!ac.signal.aborted) error(e.message);
        });
    void fetchRun();
    const timer = setInterval(fetchRun, 10000);
    return () => {
      ac.abort();
      clearInterval(timer);
    };
  }, [url, revision]);
  useEffect(() => {
    setNotes(d?.run.notes || "");
  }, [d?.run.notes]);
  if (!d) return <section className="panel">{err || "Loading print…"}</section>;
  const r = d.run;
  const attach = (kind: string, file?: File) => {
    if (file) void execute(() => upload(url + "/" + kind, file));
  };
  return (
    <article className="panel workRun">
      <h3>{r.filename || "Unnamed print"}</h3>
      <p>
        {date(r.started)} · {r.state} ·{" "}
        {Math.max(0, Math.round(((r.ended || r.updated) - r.started) / 60))} min
        observed
      </p>
      {!r.ended && control && (
        <div className="workActions">
          {(r.state === "paused" ? ["resume", "stop"] : ["pause", "stop"]).map(
            (a) => (
              <button
                key={a}
                onClick={() =>
                  window.confirm(a + " this print on the physical printer?") &&
                  execute(() => post(base + "/control", { action: a, run: id }))
                }
              >
                {a === "stop"
                  ? "Stop print"
                  : a === "pause"
                    ? "Pause print"
                    : "Resume print"}
              </button>
            ),
          )}
        </div>
      )}
      <h4>Temperature trace</h4>
      <LineChart
        labels={["Nozzle °C", "Bed °C"]}
        lines={["nozzle", "bed"].map((k) =>
          d.trace.flatMap((t) => {
            const v = t[k as "nozzle" | "bed"];
            return v === null ? [] : [[t.minute, v]];
          }),
        )}
      />
      <p>
        {d.checks.length} Flash checks · {money(d.cost)} estimated automated AI
        cost{d.unknown_cost > 0 ? " · " + d.unknown_cost + " unpriced" : ""}
      </p>
      {d.has_photo && (
        <img
          className="runPhoto"
          src={url + "/photo?v=" + revision}
          alt="Finished print close-up"
        />
      )}
      <label>
        Attach finished-print close-up
        <input
          type="file"
          accept="image/jpeg,image/png,image/webp"
          onChange={(e) => attach("photo", e.target.files?.[0])}
        />
      </label>
      <label>
        Print notes
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} />
      </label>
      <button
        onClick={() => execute(() => post(url + "/notes", { text: notes }))}
      >
        Save notes
      </button>
      <details>
        <summary>Camera evidence and replay</summary>
        {(d.checks.some((c) => c.image) || d.captures.some((c) => c.image)) && (
          <button onClick={() => setReplay(!replay)}>
            {replay ? "Close timelapse" : "Play timelapse"}
          </button>
        )}
        {replay && (
          <img
            className="runPhoto"
            src={url + "/timelapse.webp"}
            alt="Timelapse from retained print frames"
          />
        )}
        {d.checks.map((c) => (
          <div className="workFrame" key={c.id}>
            {!!c.image && (
              <img
                loading="lazy"
                src={
                  base.replace("/shop/", "/watch/checks/") +
                  "/" +
                  c.id +
                  "/image"
                }
                alt="Flash inspection"
              />
            )}
            <span>
              {date(c.captured)} · {c.observation} ·{" "}
              {c.cost === null ? "Unpriced" : money(c.cost)}
            </span>
          </div>
        ))}
        {d.captures.map((c) => (
          <div className="workFrame" key={c.id}>
            {!!c.image && (
              <img
                loading="lazy"
                src={url + "/frames/" + c.id}
                alt={c.source}
              />
            )}
            <span>
              {c.source} · {c.result}
            </span>
          </div>
        ))}
      </details>
      <details>
        <summary>Printer events and alerts</summary>
        {d.events.map((e, i) => (
          <p key={i}>
            {date(e.ts)} · {e.detail}
          </p>
        ))}
        {d.alerts.map((a) => (
          <p key={a.id}>
            {a.observation} {a.diagnosis}
          </p>
        ))}
      </details>
      <details>
        <summary>Filament and material cost</summary>
        {d.usage.map((u) => (
          <p key={u.name}>
            {u.name} · {u.grams.toFixed(1)} g · ${u.cost.toFixed(2)}
          </p>
        ))}
        <label>
          Spool
          <select value={spool} onChange={(e) => select(e.target.value)}>
            <option value="">Choose spool</option>
            {spools.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Total used on this run (g)
          <input
            type="number"
            value={grams}
            onChange={(e) => weight(e.target.value)}
          />
        </label>
        <button
          disabled={!spool || Number(grams) <= 0}
          onClick={() =>
            execute(() =>
              post(url + "/usage", {
                spool: Number(spool),
                grams: Number(grams),
              }),
            )
          }
        >
          Record usage
        </button>
      </details>
      <details>
        <summary>Vibration measurements</summary>
        <label>
          Import accelerometer or Klipper resonance CSV
          <input
            type="file"
            accept=".csv"
            onChange={(e) => attach("resonance", e.target.files?.[0])}
          />
        </label>
        {d.resonance && (
          <>
            <p>
              {d.resonance.source} ·{" "}
              {Object.entries(d.resonance.peaks)
                .map(([a, v]) => a + " " + (v === null ? "—" : v + " Hz"))
                .join(" · ")}
            </p>
            <LineChart
              labels={["X power", "Y power", "Z power"]}
              lines={[1, 2, 3].map((i) =>
                d.resonance!.points.map((p) => [p[0], p[i]]),
              )}
            />
          </>
        )}
      </details>
    </article>
  );
}

function PlateView({ p }: { p: Preview }) {
  const [i, pick] = useState(0),
    [iso, setIso] = useState(false);
  const idx = Math.min(i, p.layers.length - 1);
  const lines = p.layers[idx]?.segments || [];
  const bounds = p.layers
    .flatMap((l) => l.segments)
    .reduce(
      (b, s) => [
        Math.min(b[0], s[0], s[2]),
        Math.min(b[1], s[1], s[3]),
        Math.max(b[2], s[0], s[2]),
        Math.max(b[3], s[1], s[3]),
      ],
      [Infinity, Infinity, -Infinity, -Infinity],
    );
  const [x, y, X, Y] = bounds,
    span = Math.max(1, X - x, Y - y);
  const proj = (a: number, b: number, z: number) =>
    iso
      ? [
          150 + ((a - x - (b - y)) / span) * 80,
          140 +
            ((a - x + (b - y)) / span) * 28 -
            (z / Math.max(1, p.layers.length)) * 85,
        ]
      : [15 + ((a - x) / span) * 230, 240 - ((b - y) / span) * 230];
  const draw = (pieces: number[][], z: number) =>
    pieces
      .map((s) => {
        const a = proj(s[0], s[1], z),
          b = proj(s[2], s[3], z);
        return "M" + a.join(" ") + "L" + b.join(" ");
      })
      .join(" ");
  return (
    <div>
      <p>
        {p.machine || "Printer profile unreported"} ·{" "}
        {p.layer_count ?? "Unknown"} layers
      </p>
      {lines.length > 0 && (
        <>
          <svg
            className="workPlate"
            viewBox="0 0 270 255"
            role="img"
            aria-label="Sampled extrusion paths"
          >
            {iso &&
              p.layers
                .filter(
                  (_, j) =>
                    j < idx && j % Math.max(1, Math.ceil(idx / 12)) === 0,
                )
                .map((l) => (
                  <path
                    key={l.layer}
                    d={draw(l.segments, p.layers.indexOf(l))}
                    fill="none"
                    stroke="#739ca5"
                    opacity=".32"
                  />
                ))}
            <path
              d={draw(lines, idx)}
              fill="none"
              stroke="#087888"
              strokeWidth="1.2"
            />
          </svg>
          <label>
            Preview layer {p.layers[idx].layer}
            <input
              type="range"
              min="0"
              max={p.layers.length - 1}
              value={idx}
              onChange={(e) => pick(+e.target.value)}
            />
          </label>
          <button onClick={() => setIso(!iso)}>
            {iso ? "Top view" : "3D view"}
          </button>
        </>
      )}
      {p.tools.map((t) => (
        <p key={t.index}>
          Tool {t.index} · {t.material || "Material unreported"} {t.colour} ·{" "}
          {t.grams ?? "?"} g
        </p>
      ))}
      {p.warnings.map((w) => (
        <p key={w} className="notice">
          {w}
        </p>
      ))}
    </div>
  );
}

export default function Workshop({
  device,
  initialSpool,
  initialQueue,
}: {
  device: string;
  initialSpool?: string;
  initialQueue?: boolean;
}) {
  const base = "/api/shop/" + device;
  const [tab, setTab] = useState(initialSpool ? "Spools" : initialQueue ? "Plate queue" : "Prints"),
    [board, setBoard] = useState<Board | null>(null),
    [before, page] = useState<number | null>(null);
  const [a, first] = useState(""),
    [b, second] = useState(""),
    [msg, notice] = useState(""),
    [busy, setBusy] = useState(false),
    [rev, tick] = useState(0);
  const [filament, filamentSource] = useState("");
  const [plate, choose] = useState(""),
    [preview, setPreview] = useState<Preview | null>(null),
    [file, chooseFile] = useState<File | null>(null);
  const [name, setName] = useState(""),
    [mat, material] = useState("PLA"),
    [col, colour] = useState("#3187a6"),
    [g, weight] = useState("1000"),
    [price, cost] = useState("20");
  const fetchBoard = useCallback(
    (signal: AbortSignal) =>
      api<Board>(base + (before ? "?before=" + before : ""), undefined, signal)
        .then((r) => {
          if (!signal.aborted) setBoard(r);
        })
        .catch((e) => {
          if (!signal.aborted) notice(e.message);
        }),
    [base, before],
  );
  useEffect(() => {
    const ac = new AbortController();
    void fetchBoard(ac.signal);
    const t = setInterval(() => fetchBoard(ac.signal), 6000);
    return () => {
      ac.abort();
      clearInterval(t);
    };
  }, [fetchBoard, rev]);
  const exec: Task = async (fn) => {
    if (busy) return;
    setBusy(true);
    notice("");
    try {
      await fn();
      tick((n) => n + 1);
    } catch (e) {
      notice((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    setPreview(null);
    if (!plate) return;
    const ac = new AbortController();
    void api<Preview>(base + "/plates/" + plate, undefined, ac.signal)
      .then((p) => {
        if (!ac.signal.aborted) setPreview(p);
      })
      .catch((e) => {
        if (!ac.signal.aborted) notice(e.message);
      });
    return () => ac.abort();
  }, [base, plate, rev]);
  async function stage() {
    if (!file) return;
    if (file.name.toLowerCase().endsWith(".stl")) {
      await upload(base + "/model?name=" + encodeURIComponent(file.name), file);
      notice("Model queued for local slicing.");
      return;
    }
    const t = await api<{ id: string }>("/api/media/" + device + "/files", {
      name: file.name,
      size: file.size,
      review: true,
    });
    for (let i = 0; i < file.size; i += 524288) {
      const r = await upload(
        "/api/media/uploads/" + t.id + "?offset=" + i,
        file.slice(i, i + 524288),
      );
      if (r.state === "rejected")
        throw new Error("The collector could not validate this sliced file.");
    }
    choose(t.id);
    notice("Plate staged for review.");
  }
  const list = board?.runs.slice(0, 30) || [],
    current = a || String(list[0]?.id || "");
  const titles: Record<keyof Rules, string> = {
    events: "Notify on print events",
    autopause: "Pause after a confirmed visual fault",
    detector: "Use local spaghetti detector",
    first_layer: "Inspect first layer with nozzle camera",
    timelapse: "Capture a timelapse frame every minute",
  };
  return (
    <section className="workShop">
      <div className="tabs">
        {["Prints", "Plate queue", "Spools", "Monitoring"].map((t) => (
          <button key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>
      {msg && (
        <p role="status" className="notice">
          {msg}
        </p>
      )}
      {!board ? (
        <p>Loading workshop…</p>
      ) : (
        <fieldset disabled={busy}>
          {tab === "Prints" && (
            <>
              <div className="panel workActions">
                {list.length ? (
                  <>
                    <label>
                      Print
                      <select
                        value={current}
                        onChange={(e) => first(e.target.value)}
                      >
                        {list.map((r) => (
                          <option key={r.id} value={r.id}>
                            {date(r.started)} · {r.filename || r.state}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Compare with
                      <select
                        value={b}
                        onChange={(e) => second(e.target.value)}
                      >
                        <option value="">One print</option>
                        {list
                          .filter((r) => String(r.id) !== current)
                          .map((r) => (
                            <option key={r.id} value={r.id}>
                              {date(r.started)} · {r.filename || r.state}
                            </option>
                          ))}
                      </select>
                    </label>
                  </>
                ) : (
                  <p>No print runs recorded.</p>
                )}
                {board.runs.length > 30 && (
                  <button
                    onClick={() => {
                      page(list[29].id);
                      first("");
                      second("");
                    }}
                  >
                    Older prints
                  </button>
                )}
                {before && (
                  <button
                    onClick={() => {
                      page(null);
                      first("");
                      second("");
                    }}
                  >
                    Latest prints
                  </button>
                )}
              </div>
              <div className="workCompare">
                {[...new Set([current, b].filter(Boolean))].map((id) => (
                  <RunCard
                    key={id}
                    id={Number(id)}
                    base={base}
                    spools={board.spools}
                    execute={exec}
                    revision={rev}
                    control={board.capabilities.controls}
                  />
                ))}
              </div>
            </>
          )}
          {tab === "Plate queue" && (
            <section className="panel">
              <h2>Prepare a plate</h2>
              <label>
                Model or sliced file
                <input
                  type="file"
                  accept=".stl,.gcode,.3mf"
                  onChange={(e) => chooseFile(e.target.files?.[0] || null)}
                />
              </label>
              {file?.name.toLowerCase().endsWith(".stl") && (
                <p>
                  {board.capabilities.slicer
                    ? "Uses the collector’s configured machine, process and filament profiles."
                    : "The collector needs a configured slicer to process STL models."}
                </p>
              )}
              <button
                disabled={
                  !file ||
                  (file.name.toLowerCase().endsWith(".stl") &&
                    !board.capabilities.slicer)
                }
                onClick={() => exec(stage)}
              >
                Prepare for review
              </button>
              {board.slices.map((s) => (
                <p key={s.id}>
                  {s.name} · {s.state}
                </p>
              ))}
              <h3>Plates</h3>
              {board.queue.map((q) => (
                <button
                  className="workItem"
                  key={q.id}
                  onClick={() => choose(q.id)}
                >
                  {q.name} · {q.state}
                </button>
              ))}
              {preview && (
                <>
                  <PlateView key={plate} p={preview} />
                  {board.queue.find((q) => q.id === plate)?.state ===
                    "staged" && (
                    <button
                      onClick={() =>
                        exec(() => post(base + "/plates/" + plate + "/send"))
                      }
                    >
                      Send reviewed file to printer
                    </button>
                  )}
                  {board.queue.find((q) => q.id === plate)?.state ===
                    "delivered" && (
                    <>
                      <label>
                        Filament source
                        <select
                          value={filament}
                          onChange={(e) => filamentSource(e.target.value)}
                        >
                          <option value="">Choose before starting</option>
                          <option value="ace">ACE · match tool to slot</option>
                          <option value="external">External spool</option>
                        </select>
                      </label>
                      <button
                        disabled={!board.capabilities.controls || !filament}
                        onClick={() =>
                          window.confirm(
                            "Bed clear, correct material loaded, and plate ready to print?",
                          ) &&
                          exec(() =>
                            post(base + "/control", {
                              action: "start",
                              plate,
                              filament,
                            }),
                          )
                        }
                      >
                        Start this plate
                      </button>
                    </>
                  )}
                </>
              )}
              <h3>Control receipts</h3>
              {board.commands.length ? (
                board.commands.map((c) => (
                  <p key={c.id}>
                    {c.action} · {c.state}
                  </p>
                ))
              ) : (
                <p>No commands requested.</p>
              )}
            </section>
          )}
          {tab === "Spools" && (
            <section className="panel">
              <h2>Filament inventory</h2>
              <div className="workActions">
                <label>
                  Spool name
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                </label>
                <label>
                  Material
                  <input
                    value={mat}
                    onChange={(e) => material(e.target.value)}
                  />
                </label>
                <label>
                  Colour
                  <input
                    type="color"
                    value={col}
                    onChange={(e) => colour(e.target.value)}
                  />
                </label>
                <label>
                  Remaining grams
                  <input
                    type="number"
                    value={g}
                    onChange={(e) => weight(e.target.value)}
                  />
                </label>
                <label>
                  USD per kg
                  <input
                    type="number"
                    value={price}
                    onChange={(e) => cost(e.target.value)}
                  />
                </label>
                <button
                  disabled={!name.trim()}
                  onClick={() =>
                    exec(async () => {
                      await post(base + "/spools", {
                        name,
                        material: mat,
                        colour: col,
                        grams: +g,
                        price_kg: +price,
                      });
                      setName("");
                    })
                  }
                >
                  Add spool
                </button>
              </div>
              {board.spools.map((s) => (
                <details
                  key={s.id}
                  open={initialSpool === String(s.id) || undefined}
                >
                  <summary>
                    {s.name} · {s.material} · {s.grams.toFixed(1)} g
                  </summary>
                  <label>
                    Assignment
                    <select
                      value={
                        s.device === device
                          ? s.slot || "unassigned"
                          : "unassigned"
                      }
                      onChange={(e) =>
                        exec(() =>
                          post(base + "/spools/" + s.id + "/slot", {
                            slot: e.target.value,
                          }),
                        )
                      }
                    >
                      {Array.from(
                        new Set([
                          "unassigned",
                          "external",
                          ...board.slots,
                          ...(s.device === device && s.slot ? [s.slot] : []),
                        ]),
                      ).map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                  <img
                    width="130"
                    height="130"
                    loading="lazy"
                    src={base + "/spools/" + s.id + "/label.png"}
                    alt={"QR label for " + s.name}
                  />
                </details>
              ))}
            </section>
          )}
          {tab === "Monitoring" && (
            <section className="panel">
              <h2>Workshop monitoring</h2>
              {(Object.keys(titles) as (keyof Rules)[]).map((k) => (
                <label className="workItem" key={k}>
                  <input
                    type="checkbox"
                    checked={!!board.rules[k]}
                    disabled={
                      !board.rules[k] &&
                      ((k === "detector" && !board.capabilities.detector) ||
                        (k === "first_layer" && !board.capabilities.nozzle) ||
                        (k === "autopause" && !board.capabilities.controls))
                    }
                    onChange={(e) => {
                      const v = e.target.checked;
                      if (
                        k === "autopause" &&
                        v &&
                        !window.confirm(
                          "Allow PrintPulse to pause an active job after two matching visual detections?",
                        )
                      )
                        return;
                      void exec(() =>
                        post(base + "/rules", { ...board.rules, [k]: v }),
                      );
                    }}
                  />
                  {titles[k]}
                </label>
              ))}
              <p>
                Local detector{" "}
                {board.capabilities.detector
                  ? "configured"
                  : "requires Obico weights on the collector or an ML service"}
                . Nozzle camera{" "}
                {board.capabilities.nozzle
                  ? "connected"
                  : "requires a configured close-up camera"}
                . First-layer analysis uses your Flash budget.
              </p>
            </section>
          )}
        </fieldset>
      )}
    </section>
  );
}
