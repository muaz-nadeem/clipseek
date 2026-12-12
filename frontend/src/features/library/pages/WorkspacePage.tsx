import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { askVideo, deleteVideo, listVideos, reindexVideo, uploadVideo, type Moment, type SearchResponse, type VideoStatus } from "../../../shared/api/client";
import { useAuth } from "../../auth/context/AuthProvider";
import { DEV_AUTH_BYPASS } from "../../auth/config";
import { Brand, Icon } from "../../../shared/components/Icon";
import { MomentList } from "../../search/components/MomentList";
import { MomentPlayer } from "../../search/components/MomentPlayer";

const VIDEO_EXTENSIONS = /\.(mp4|m4v|mov|avi|mkv|webm|wmv|flv|3gp|ts|mts|m2ts|mpg|mpeg|h264|264|h265|265|hevc|dav)$/i;
const MAX_BYTES = 4 * 1024 ** 3;
const SUGGESTIONS = ["A person carrying a bag", "A white car", "Someone on a bicycle", "How many people walked by?"];

function minutes(seconds: number | null | undefined) {
  if (seconds == null) return "";
  const s = Math.round(seconds);
  return s >= 3600 ? `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function isBusy(video: VideoStatus) {
  return video.status === "queued" || video.status === "processing";
}

type Upload = { name: string; progress: number };

export function HomePage() {
  const { email, logout } = useAuth();
  const [videos, setVideos] = useState<VideoStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [upload, setUpload] = useState<Upload | null>(null);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [asking, setAsking] = useState(false);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [active, setActive] = useState<Moment | null>(null);
  const [playToken, setPlayToken] = useState(0);
  const [queue, setQueue] = useState<Moment[]>([]);
  const fileInput = useRef<HTMLInputElement>(null);
  const requestId = useRef(0);

  const selected = videos.find((video) => video.video_id === selectedId) ?? null;
  const anyBusy = videos.some(isBusy);

  const refresh = useCallback(async () => {
    try {
      const list = await listVideos();
      setVideos(list);
      setSelectedId((current) => current != null && list.some((video) => video.video_id === current) ? current : list[0]?.video_id ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load your videos");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    if (!anyBusy) return;
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => window.clearInterval(timer);
  }, [anyBusy, refresh]);

  function clearAnswer() {
    requestId.current += 1;
    setResponse(null); setActive(null); setQueue([]); setAsking(false);
  }

  function select(id: number) {
    if (id === selectedId) return;
    setSelectedId(id); clearAnswer(); setQuery("");
  }

  async function uploadFiles(files: File[]) {
    setError(null);
    for (const file of files) {
      if (!VIDEO_EXTENSIONS.test(file.name)) { setError(`“${file.name}” is not a supported video file.`); continue; }
      if (file.size === 0) { setError(`“${file.name}” is empty.`); continue; }
      if (file.size > MAX_BYTES) { setError(`“${file.name}” is larger than the 4 GB limit.`); continue; }
      setUpload({ name: file.name, progress: 0 });
      try {
        const created = await uploadVideo(file, (progress) => setUpload({ name: file.name, progress }));
        await refresh();
        setSelectedId(created.video_id); clearAnswer(); setQuery("");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Upload failed");
      }
    }
    setUpload(null);
    if (fileInput.current) fileInput.current.value = "";
  }

  function onDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault(); setDragging(false);
    if (!upload) void uploadFiles(Array.from(event.dataTransfer.files));
  }

  async function onDelete(video: VideoStatus) {
    const extra = isBusy(video) ? " Indexing will be cancelled." : "";
    if (!window.confirm(`Delete “${video.filename}”? This removes the video and its index and cannot be undone.${extra}`)) return;
    try {
      await deleteVideo(video.video_id);
      if (video.video_id === selectedId) { setSelectedId(null); clearAnswer(); }
      await refresh();
    } catch (err) { setError(err instanceof Error ? err.message : "Delete failed"); }
  }

  async function onRetry(video: VideoStatus) {
    try { await reindexVideo(video.video_id); await refresh(); }
    catch (err) { setError(err instanceof Error ? err.message : "Could not restart indexing"); }
  }

  async function ask(text: string) {
    const question = text.trim();
    if (!question || !selected || selected.status !== "completed") return;
    const id = ++requestId.current;
    setQuery(question); setAsking(true); setError(null); setActive(null); setQueue([]);
    try {
      const result = await askVideo(question, selected.video_id);
      if (id !== requestId.current) return;
      setResponse(result);
    } catch (err) {
      if (id === requestId.current) setError(err instanceof Error ? err.message : "Could not answer that");
    } finally {
      if (id === requestId.current) setAsking(false);
    }
  }

  function play(moment: Moment | null) {
    setQueue([]); setActive(moment); setPlayToken((n) => n + 1);
  }

  function playAll() {
    if (!response?.results.length) return;
    const ordered = [...response.results].sort((a, b) => a.start - b.start);
    setActive(ordered[0]); setQueue(ordered.slice(1)); setPlayToken((n) => n + 1);
  }

  function onMomentEnd() {
    if (!queue.length) { setActive(null); return false; }
    setActive(queue[0]); setQueue(queue.slice(1)); setPlayToken((n) => n + 1);
    return true;
  }

  const ready = selected?.status === "completed";

  return <div className="app">
    <a href="#viewer" className="skip-link">Skip to video</a>
    <header className="app-header">
      <Link to="/" aria-label="Clipseek home"><Brand /></Link>
      <div className="app-account">
        <span title={email ?? undefined}>{DEV_AUTH_BYPASS ? "Local testing" : email}</span>
        {!DEV_AUTH_BYPASS && <button className="icon-button" onClick={logout} aria-label="Sign out" title="Sign out"><Icon name="logout" size={18} /></button>}
      </div>
    </header>

    <div className="app-grid">
      <aside className="library" aria-label="Your videos">
        <label
          className={`dropzone ${dragging ? "dragging" : ""} ${upload ? "busy" : ""}`}
          onDragOver={(event) => { event.preventDefault(); if (!upload) setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          {upload ? <>
            <strong>Uploading {upload.name}</strong>
            <span className="progress-track"><span className="progress-fill" style={{ width: `${Math.round(upload.progress * 100)}%` }} /></span>
            <span>{upload.progress < 1 ? `${Math.round(upload.progress * 100)}%` : "Checking the video…"}</span>
          </> : <>
            <Icon name="upload" size={22} />
            <strong>Drop footage here or browse</strong>
            <span>MP4, AVI, MOV, MKV, DVR exports · up to 4 GB / 3 h</span>
          </>}
          <input ref={fileInput} type="file" multiple accept="video/*,.mkv,.avi,.ts,.mts,.h264,.264,.h265,.265,.hevc,.dav" aria-label="Upload video" disabled={!!upload} onChange={(event) => void uploadFiles(Array.from(event.target.files ?? []))} />
        </label>

        {error && <div className="error" role="alert">{error}<button className="icon-button" onClick={() => setError(null)} aria-label="Dismiss"><Icon name="close" size={14} /></button></div>}

        <p className="eyebrow library-title">YOUR VIDEOS <span>{videos.length || ""}</span></p>
        {loading ? <p className="muted library-note" role="status">Loading…</p>
          : !videos.length ? <p className="muted library-note">No footage yet. Upload a recording to start asking questions.</p>
          : <ul className="video-list">{videos.map((video) => <li key={video.video_id} className={video.video_id === selectedId ? "selected" : ""}>
            <button className="video-item" onClick={() => select(video.video_id)} aria-current={video.video_id === selectedId}>
              <Icon name="film" size={18} />
              <span>
                <strong>{video.filename}</strong>
                <small>{video.status === "completed" ? <>Ready{video.duration ? ` · ${minutes(video.duration)}` : ""}</>
                  : video.status === "processing" ? <>Indexing {Math.round((video.progress ?? 0) * 100)}%</>
                  : video.status === "queued" ? "Waiting to index" : "Failed"}</small>
                {isBusy(video) && <span className="progress-track"><span className="progress-fill" style={{ width: `${Math.round((video.progress ?? 0) * 100)}%` }} /></span>}
              </span>
            </button>
            <button className="icon-button" onClick={() => void onDelete(video)} aria-label={`Delete ${video.filename}`} title="Delete"><Icon name="trash" size={16} /></button>
          </li>)}</ul>}
      </aside>

      <main className="viewer" id="viewer">
        {!selected ? <div className="viewer-empty">
          <Icon name="film" size={30} />
          <h1>Ask your footage anything.</h1>
          <p>Upload a CCTV recording or any video. Once it is indexed, ask questions like “when did a white van arrive?” and jump straight to the moments that match.</p>
        </div> : <>
          <div className="viewer-heading">
            <div>
              <h1>{selected.filename}</h1>
              <p className="muted">
                {[selected.duration ? minutes(selected.duration) : null,
                  selected.status === "completed" && selected.index_seconds ? `indexed in ${Math.max(1, Math.round(selected.index_seconds))}s` : null,
                  selected.grayscale ? "night / IR footage" : null].filter(Boolean).join(" · ")}
              </p>
            </div>
            {selected.status === "failed" && <button className="btn secondary small" onClick={() => void onRetry(selected)}>Try again</button>}
          </div>

          <MomentPlayer
            key={selected.video_id}
            video={selected}
            moments={response?.results ?? []}
            active={active}
            playToken={playToken}
            onSelect={play}
            onMomentEnd={onMomentEnd}
          />

          {isBusy(selected) && <div className="notice" role="status">
            {selected.status === "queued" ? "Waiting for the indexer…" : `Indexing ${Math.round((selected.progress ?? 0) * 100)}% — you can watch the video meanwhile. Questions open when it’s done.`}
          </div>}
          {selected.status === "failed" && <div className="error" role="alert">Indexing failed: {selected.error_message ?? "unknown error"}</div>}

          <form className="ask" onSubmit={(event: FormEvent) => { event.preventDefault(); void ask(query); }}>
            <div className="search-bar">
              <Icon name="search" size={20} />
              <input aria-label="Ask about this video" placeholder={ready ? "Ask about this video, e.g. “when did a person in a red jacket appear?”" : "Available once indexing finishes"} value={query} maxLength={500} disabled={!ready} onChange={(event) => setQuery(event.target.value)} />
              <button className="btn primary" type="submit" disabled={!ready || asking || !query.trim()}>{asking ? "Searching…" : "Ask"}<Icon name="arrow" size={16} /></button>
            </div>
            {ready && !response && !asking && <div className="suggestions">{SUGGESTIONS.map((text) => <button type="button" key={text} onClick={() => void ask(text)}>{text}</button>)}</div>}
          </form>

          {response && <section className="answer" aria-live="polite">
            <div className="answer-text">
              <p>{response.answer}</p>
              {response.results.length > 1 && <button className="btn secondary small" onClick={playAll}><Icon name="play" size={14} />Play all {response.results.length}</button>}
            </div>
            {response.interpreted_query.toLowerCase() !== response.query.toLowerCase().replace(/[?.!]+$/, "") && <p className="muted interpreted">Searched for “{response.interpreted_query}”</p>}
            {response.results.length > 0 && <MomentList moments={response.results} active={active} onSelect={play} />}
          </section>}
        </>}
      </main>
    </div>
  </div>;
}
