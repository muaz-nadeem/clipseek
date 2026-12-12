import { useEffect, useRef, useState, type MouseEvent } from "react";
import { mediaUrl, type Moment, type VideoStatus } from "../../../shared/api/client";

type Props = {
  video: VideoStatus;
  moments: Moment[];
  active: Moment | null;
  /** Changes every time the same moment should start playing again. */
  playToken: number;
  onSelect: (moment: Moment | null) => void;
  /** Called when the active moment finishes; return true if another moment will play. */
  onMomentEnd: () => boolean;
};

function clock(seconds: number) {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rest = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${rest}` : `${m}:${rest}`;
}

export function MomentPlayer({ video, moments, active, playToken, onSelect, onMomentEnd }: Props) {
  const ref = useRef<HTMLVideoElement>(null);
  const [time, setTime] = useState(0);
  const [mediaDuration, setMediaDuration] = useState<number | null>(null);
  // Formats the browser cannot decode fall back to short transcoded clips per moment.
  const [fallback, setFallback] = useState(video.playable === false);
  const [box, setBox] = useState<{ left: number; top: number; width: number; height: number } | null>(null);
  const duration = video.duration || mediaDuration || 0;
  const src = fallback ? (active ? mediaUrl(active.clip_url) : undefined) : mediaUrl(video.stream_url);

  useEffect(() => { setFallback(video.playable === false); }, [video.video_id, video.playable]);

  useEffect(() => {
    const element = ref.current;
    if (!element || !active || fallback) return;
    const start = () => {
      element.currentTime = active.start;
      void element.play().catch(() => undefined);
    };
    if (element.readyState >= 1) start();
    else element.addEventListener("loadedmetadata", start, { once: true });
    return () => element.removeEventListener("loadedmetadata", start);
  }, [active, playToken, fallback]);

  function onTimeUpdate() {
    const element = ref.current;
    if (!element) return;
    const now = fallback && active ? active.start + element.currentTime : element.currentTime;
    setTime(now);
    if (active && !fallback && now >= active.end) {
      if (!onMomentEnd()) element.pause();
    }
    // Outline the matched object while the matched frame is on screen.
    if (active && active.label !== "Scene" && Math.abs(now - active.match_time) < 0.7 && element.videoWidth) {
      const scale = Math.min(element.clientWidth / element.videoWidth, element.clientHeight / element.videoHeight);
      const width = element.videoWidth * scale;
      const height = element.videoHeight * scale;
      const offsetX = (element.clientWidth - width) / 2;
      const offsetY = (element.clientHeight - height) / 2;
      const [x1, y1, x2, y2] = active.bounding_box;
      setBox({ left: offsetX + x1 * width, top: offsetY + y1 * height, width: (x2 - x1) * width, height: (y2 - y1) * height });
    } else if (box) {
      setBox(null);
    }
  }

  function onSeeked() {
    const element = ref.current;
    if (!element || !active || fallback) return;
    // A manual seek outside the moment means the user is browsing freely again.
    if (element.currentTime < active.start - 1 || element.currentTime > active.end + 1) onSelect(null);
  }

  function seekTimeline(event: MouseEvent<HTMLDivElement>) {
    const element = ref.current;
    if (!element || !duration || fallback) return;
    const rect = event.currentTarget.getBoundingClientRect();
    onSelect(null);
    element.currentTime = ((event.clientX - rect.left) / rect.width) * duration;
  }

  return <div className="player">
    <div className="player-frame">
      {src ? <video
        ref={ref}
        key={src}
        src={src}
        controls
        playsInline
        preload="metadata"
        autoPlay={fallback && !!active}
        onTimeUpdate={onTimeUpdate}
        onSeeked={onSeeked}
        onEnded={() => { if (fallback) onMomentEnd(); }}
        onLoadedMetadata={(event) => { if (Number.isFinite(event.currentTarget.duration)) setMediaDuration(event.currentTarget.duration); }}
        onError={() => { if (!fallback) setFallback(true); }}
      /> : <div className="player-placeholder">
        <p>This format can’t play directly in the browser.</p>
        <span>Ask a question, then pick a moment — it will be converted on the fly.</span>
      </div>}
      {box && <span className="player-box" style={box} aria-hidden="true" />}
    </div>
    {duration > 0 && <div className="timeline" onClick={seekTimeline} role="presentation" title="Matching moments">
      {moments.map((moment) => <button
        key={`${moment.start}-${moment.end}`}
        type="button"
        className={active === moment ? "timeline-mark active" : "timeline-mark"}
        style={{ left: `${(moment.start / duration) * 100}%`, width: `max(4px, ${((moment.end - moment.start) / duration) * 100}%)` }}
        aria-label={`Play ${moment.start_label} to ${moment.end_label}`}
        onClick={(event) => { event.stopPropagation(); onSelect(moment); }}
      />)}
      {!fallback && <span className="timeline-head" style={{ left: `${Math.min(time / duration, 1) * 100}%` }} />}
    </div>}
    {duration > 0 && <div className="timeline-labels"><span>{clock(0)}</span>{active && <span>Playing {active.start_label} – {active.end_label}</span>}<span>{clock(duration)}</span></div>}
  </div>;
}
