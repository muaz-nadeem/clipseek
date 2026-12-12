import { mediaUrl, type Moment } from "../../../shared/api/client";
import { Icon } from "../../../shared/components/Icon";

type Props = {
  moments: Moment[];
  active: Moment | null;
  onSelect: (moment: Moment) => void;
};

export function MomentList({ moments, active, onSelect }: Props) {
  const best = moments.reduce<Moment | null>((top, m) => (!top || m.score > top.score ? m : top), null);
  const ordered = [...moments].sort((a, b) => a.start - b.start);
  return <ol className="moments">
    {ordered.map((moment) => {
      const [x1, y1, x2, y2] = moment.bounding_box;
      const showBox = moment.label !== "Scene" && x2 > x1 && y2 > y1;
      return <li key={`${moment.video_id}-${moment.start}`}>
        <button
          type="button"
          className={active === moment ? "moment active" : "moment"}
          aria-pressed={active === moment}
          onClick={() => onSelect(moment)}
        >
          <span className="moment-thumb">
            <img src={mediaUrl(moment.frame_url)} alt="" loading="lazy" />
            {showBox && <i style={{ left: `${x1 * 100}%`, top: `${y1 * 100}%`, width: `${(x2 - x1) * 100}%`, height: `${(y2 - y1) * 100}%` }} />}
            <span className="moment-play"><Icon name="play" size={14} /></span>
          </span>
          <span className="moment-info">
            <strong>{moment.start_label} – {moment.end_label}</strong>
            <span>{moment.label === "Scene" ? "Whole scene" : moment.label}{moment.track_ids.length > 1 ? ` ×${moment.track_ids.length}` : ""} · {Math.round(moment.relevance * 100)}% match</span>
            {moment === best && moments.length > 1 && <em>Best match</em>}
          </span>
        </button>
      </li>;
    })}
  </ol>;
}
