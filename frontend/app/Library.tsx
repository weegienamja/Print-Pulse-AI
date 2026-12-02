"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./types";
import "./library.css";

type Model = {
  id: string;
  collection: string;
  title: string;
  cover_kind: string;
  parts: number;
  files: number;
};
type Asset = {
  id: string;
  name: string;
  folder: string;
  size: number;
  part: boolean;
  facets: number | null;
  dimensions: number[] | null;
};
type Detail = Pick<Model, "id" | "title" | "collection" | "cover_kind"> & {
  files: Asset[];
  shared: Asset[];
};
type Index = { models: Model[]; files: number; bytes: number; free: number };
const base = "/api/library";
const mib = (v: number) => (v / 1048576).toFixed(1) + " MiB";
const size = (v: number) =>
  v >= 1048576 ? mib(v) : Math.max(1, Math.round(v / 1024)) + " KiB";
const cover = (id: string) => base + "/models/" + id + "/cover";
const thumb = (id: string) => base + "/files/" + id + "/preview";
const link = (f: Asset) =>
  base + "/files/" + f.id + "/download/" + encodeURIComponent(f.name);
const pick = () => location.hash.match(/^#library\/([a-f0-9]{32})$/)?.[1] || "";

async function put(url: string, file: File) {
  const res = await fetch(url, {
    method: "PUT",
    body: file,
    headers: { "Content-Type": "application/octet-stream" },
  });
  if (res.status === 401) window.dispatchEvent(new Event("pp:signin"));
  const data = await res.json().catch(() => ({}));
  if (!res.ok)
    throw new Error(
      typeof data.detail === "string" ? data.detail : "Upload failed.",
    );
  return data;
}

function FileList({ items, title }: { items: Asset[]; title: string }) {
  return items.length > 0 ? (
    <details className="libFiles">
      <summary>
        {title} <span>{items.length}</span>
      </summary>
      {items.map((f) => (
        <a href={link(f)} download={f.name} key={f.id}>
          <span>
            {f.name}
            {f.folder && <small>{f.folder}</small>}
          </span>
          <small>{size(f.size)}</small>
        </a>
      ))}
    </details>
  ) : null;
}

function ImageViewer({
  src,
  title,
  close,
}: {
  src: string;
  title: string;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="libViewer"
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === dialog.current) close();
      }}
    >
      <div>
        <div className="panelHead">
          <strong>{title}</strong>
          <button onClick={close}>Close</button>
        </div>
        <img src={src} alt={title} />
      </div>
    </dialog>
  );
}

export default function Library({
  device,
  onQueue,
}: {
  device: string | null;
  onQueue: () => void;
}) {
  const [mid, select] = useState(pick),
    [index, setIndex] = useState<Index | null>(null),
    [detail, show] = useState<Detail | null>(null);
  const [folder, setFolder] = useState(""),
    [query, search] = useState(""),
    [rev, refresh] = useState(0);
  const [msg, notice] = useState(""),
    [err, failure] = useState(""),
    [busy, working] = useState(false),
    [queued, setQueued] = useState(false);
  const [adding, add] = useState(false),
    [collection, group] = useState(""),
    [name, rename] = useState(""),
    [upload, file] = useState<File | null>(null);
  const [zoom, enlarge] = useState<{ src: string; title: string } | null>(null);
  const change = useCallback(() => {
    select(pick());
    show(null);
    notice("");
    failure("");
    add(false);
    setQueued(false);
    enlarge(null);
    file(null);
  }, []);
  useEffect(() => {
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, [change]);
  useEffect(() => {
    const ac = new AbortController();
    api<Index>(base, undefined, ac.signal)
      .then(setIndex)
      .catch((e) => {
        if (!ac.signal.aborted) failure(e.message);
      });
    return () => ac.abort();
  }, [rev]);
  useEffect(() => {
    if (!mid) return;
    const ac = new AbortController();
    api<Detail>(base + "/models/" + mid, undefined, ac.signal)
      .then((r) => {
        if (!ac.signal.aborted) show(r);
      })
      .catch((e) => {
        if (!ac.signal.aborted) failure(e.message);
      });
    return () => ac.abort();
  }, [mid, rev]);
  async function task(action: () => Promise<void>) {
    if (busy) return;
    working(true);
    notice("");
    failure("");
    try {
      await action();
    } catch (e) {
      failure((e as Error).message);
    } finally {
      working(false);
    }
  }
  const folders = Array.from(
    new Set(index?.models.map((m) => m.collection)),
  ).sort();
  const filtered = (index?.models || []).filter(
    (m) =>
      (!folder || m.collection === folder) &&
      (m.title + " " + m.collection)
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const groups = new Map<string, Model[]>();
  for (const model of filtered) {
    const members = groups.get(model.collection);
    if (members) members.push(model);
    else groups.set(model.collection, [model]);
  }
  const parts = detail?.files.filter((f) => f.part) || [];
  async function save() {
    if (!upload) return;
    const params = new URLSearchParams({
      name: upload.name,
      ...(mid
        ? { mid }
        : { collection: collection.trim(), title: name.trim() }),
    });
    const result = await put(base + "/parts?" + params, upload);
    add(false);
    file(null);
    refresh((v) => v + 1);
    if (!mid) location.hash = "library/" + result.model;
    else notice("STL added to this model.");
  }
  const form = adding && (
    <form
      className="libForm"
      onSubmit={(e) => {
        e.preventDefault();
        void task(save);
      }}
    >
      {!mid && (
        <>
          <label>
            Folder
            <input
              required
              maxLength={100}
              list="libFolders"
              value={collection}
              onChange={(e) => group(e.target.value)}
            />
            <datalist id="libFolders">
              {folders.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </datalist>
          </label>
          <label>
            Model name
            <input
              required
              maxLength={100}
              value={name}
              onChange={(e) => rename(e.target.value)}
            />
          </label>
        </>
      )}
      <label>
        STL file
        <input
          type="file"
          accept=".stl"
          required
          onChange={(e) => file(e.target.files?.[0] || null)}
        />
      </label>
      <div>
        <button className="primary" disabled={busy || !upload}>
          {busy ? "Saving…" : "Save to library"}
        </button>{" "}
        <button type="button" disabled={busy} onClick={() => add(false)}>
          Cancel
        </button>
      </div>
    </form>
  );
  const state = (
    <>
      {err && (
        <p role="alert" className="notice">
          {err}
        </p>
      )}
      {msg && (
        <p role="status" className="notice">
          {msg} {queued && <button onClick={onQueue}>View plate queue</button>}
        </p>
      )}
    </>
  );
  return (
    <section className="libPage">
      {state}
      {!mid ? (
        <>
          <div className="libTools">
            <div className="libFind">
              <label>
                Search models
                <input
                  type="search"
                  placeholder="Model or folder name"
                  value={query}
                  onChange={(e) => search(e.target.value)}
                />
              </label>
              <label>
                Folder
                <select
                  value={folder}
                  onChange={(e) => setFolder(e.target.value)}
                >
                  <option value="">All folders</option>
                  {folders.map((f) => (
                    <option key={f}>{f}</option>
                  ))}
                </select>
              </label>
            </div>
            <button
              onClick={() => {
                group(folder);
                rename("");
                file(null);
                add(true);
              }}
            >
              Add model
            </button>
          </div>
          {form}
          {index ? (
            <>
              <p className="libCount">
                {index.models.length} models · {index.files} source files ·{" "}
                {mib(index.bytes)} of files ·{" "}
                {index.free >= 1073741824
                  ? (index.free / 1073741824).toFixed(1) + " GiB"
                  : mib(index.free)}{" "}
                available
              </p>
              {Array.from(groups)
                .sort(
                  ([a, x], [b, y]) => y.length - x.length || a.localeCompare(b),
                )
                .map(([f, members]) => (
                  <section className="libGroup" key={f}>
                    <h2>{f}</h2>
                    <div className="libGrid">
                      {members.map((m) => (
                        <a
                          className="libCard"
                          key={m.id}
                          href={"#library/" + m.id}
                        >
                          <img
                            loading="lazy"
                            src={cover(m.id) + "?v=" + rev}
                            alt={m.title + " · " + m.cover_kind}
                          />
                          <div>
                            <strong>{m.title}</strong>
                            <small>
                              {m.parts} STL {m.parts === 1 ? "part" : "parts"}
                            </small>
                          </div>
                        </a>
                      ))}
                    </div>
                  </section>
                ))}
              {!filtered.length && (
                <p>
                  {index.models.length
                    ? "No models match this search."
                    : "Add your first model to start the library."}
                </p>
              )}
            </>
          ) : (
            !err && <p>Loading models…</p>
          )}
        </>
      ) : (
        <>
          <a className="libBack" href="#library">
            ‹ All models
          </a>
          {detail && detail.id === mid ? (
            <>
              <section className="libHero">
                <button
                  className="libCover"
                  aria-label={"Enlarge " + detail.title + " cover"}
                  onClick={() =>
                    enlarge({
                      src: cover(mid) + "?v=" + rev,
                      title: detail.title,
                    })
                  }
                >
                  <img
                    src={cover(mid) + "?v=" + rev}
                    alt={detail.title + " · " + detail.cover_kind}
                  />
                </button>
                <div>
                  <small>{detail.collection}</small>
                  <h2>{detail.title}</h2>
                  <p>
                    {parts.length} STL {parts.length === 1 ? "part" : "parts"} ·{" "}
                    {detail.cover_kind}
                  </p>
                  <div className="libCommands">
                    <button
                      onClick={() => {
                        file(null);
                        add(true);
                      }}
                    >
                      Add STL
                    </button>
                    <label className="libFileButton">
                      Add finished-print photo
                      <input
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        disabled={busy}
                        onChange={(e) => {
                          const f = e.target.files?.[0];
                          e.target.value = "";
                          if (f)
                            void task(async () => {
                              await put(cover(mid), f);
                              refresh((v) => v + 1);
                              notice("Cover photo updated.");
                            });
                        }}
                      />
                    </label>
                  </div>
                </div>
              </section>
              {form}
              <h3>STL parts</h3>
              <div className="libPartGrid">
                {parts.map((f) => (
                  <article className="libPart" key={f.id}>
                    <button
                      aria-label={"Enlarge " + f.name}
                      onClick={() =>
                        enlarge({ src: thumb(f.id), title: f.name })
                      }
                    >
                      <img
                        loading="lazy"
                        src={thumb(f.id)}
                        alt={"Geometry of " + f.name}
                      />
                    </button>
                    <h4>{f.name}</h4>
                    <p>
                      {f.dimensions?.join(" × ")} mm · {size(f.size)}
                    </p>
                    <div className="libPartActions">
                      <a href={link(f)} download={f.name}>
                        Download STL
                      </a>
                      {device && (
                        <button
                          disabled={busy}
                          onClick={() =>
                            void task(async () => {
                              await api(
                                base + "/files/" + f.id + "/prepare/" + device,
                                {},
                              );
                              setQueued(true);
                              notice(f.name + " queued for slicing.");
                            })
                          }
                        >
                          Prepare plate
                        </button>
                      )}
                    </div>
                  </article>
                ))}
              </div>
              <FileList
                title="Project files"
                items={detail.files.filter((f) => !f.part)}
              />
              <FileList title="Shared folder files" items={detail.shared} />
            </>
          ) : (
            !err && <p>Loading model…</p>
          )}
        </>
      )}
      {zoom && <ImageViewer {...zoom} close={() => enlarge(null)} />}
    </section>
  );
}
