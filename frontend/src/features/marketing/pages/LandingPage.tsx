import { useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../auth/context/AuthProvider";
import { Brand, Icon, type IconName } from "../../../shared/components/Icon";

const questions = [
  ["What can I ask?", "Describe what you’re looking for or ask about it: “a person in a red jacket”, “when did a white van arrive?”, “how many people walked by after 2:00?”. Clipseek finds moments by what is visible; it does not transcribe audio or read licence plates."],
  ["Does it work with CCTV exports?", "Yes. It is tuned for fixed security cameras: idle footage is skipped automatically, burned-in clocks and flickering lights are ignored, and night/IR footage is detected. MP4, AVI, MOV, MKV, TS and raw H.264/H.265 recorder exports are accepted, up to 4 GB and 3 hours."],
  ["How long does indexing take?", "Usually a fraction of the video’s length, because only frames with activity are analysed. You can watch the video while it indexes; questions open as soon as it finishes."],
  ["Will it find every appearance?", "Not always. Matching uses AI similarity, so very small, distant, or blurry objects can be missed, and counts come from object tracking. Every answer links to the exact clip so you can verify it."],
  ["Who can see my footage?", "Only your account. Videos and their index stay on this deployment until you delete them."],
];

export function LandingPage() {
  const { token } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const destination = token ? "/app" : "/signup";
  return <div className="landing">
    <a className="skip-link" href="#main">Skip to content</a>
    <header className="site-header">
      <div className="site-nav container">
        <Link to="/" aria-label="Clipseek home"><Brand /></Link>
        <nav className={menuOpen ? "marketing-nav is-open" : "marketing-nav"} aria-label="Main navigation">
          <a href="#how-it-works" onClick={() => setMenuOpen(false)}>How it works</a>
          <a href="#faq" onClick={() => setMenuOpen(false)}>FAQ</a>
        </nav>
        <div className="nav-actions">{!token && <Link className="login-link" to="/login">Log in</Link>}<Link className="btn primary small" to={destination}>{token ? "Open workspace" : "Get started"}<Icon name="arrow" size={16} /></Link><button className="icon-button mobile-menu" aria-label="Toggle navigation" aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}><Icon name={menuOpen ? "close" : "menu"} /></button></div>
      </div>
    </header>

    <main id="main">
      <section className="landing-hero container">
        <div className="eyebrow-pill"><span className="tiny-dot" /> Built for CCTV footage</div>
        <h1>Your footage.<br /><span>Finally searchable.</span></h1>
        <p className="hero-description">Upload a recording and ask what happened.<br className="desktop-break" /> Clipseek answers with the exact moments, not hours of scrubbing.</p>
        <div className="hero-actions"><Link className="btn primary" to={destination}>{token ? "Go to your library" : "Create your workspace"}<Icon name="arrow" size={18} /></Link><a className="btn secondary" href="#how-it-works"><Icon name="play" size={16} />See how it works</a></div>
        <p className="hero-note">Upload once. Ask as many questions as you like.</p>
        <div className="product-preview" aria-label="Illustrative preview of the Clipseek workspace">
          <div className="preview-toolbar"><div className="window-dots"><i /><i /><i /></div><span>YOUR VIDEO, A LITTLE MORE INTELLIGENT</span><span className="preview-label">Product preview</span></div>
          <div className="preview-body">
            <aside className="preview-sidebar"><Brand /><div className="preview-nav-item"><Icon name="library" size={16} />My library</div><div className="preview-nav-item active"><Icon name="search" size={16} />Search videos</div><div className="preview-sidebar-bottom"><span className="avatar">JD</span><span>Your workspace<small>Everything in one place</small></span></div></aside>
            <div className="preview-main">
              <div className="preview-title"><span>Find a moment</span><span className="muted">Camera 2 – junction.mp4</span></div>
              <div className="preview-search"><Icon name="search" size={18} /><span>When did a car pass the junction?</span><span className="preview-enter"><Icon name="arrow" size={16} /></span></div>
              <div className="preview-content"><div className="preview-image"><img src="/city-scene.jpg" alt="Black and white city street with vehicles and tall buildings" fetchPriority="high" /><span className="frame-corner top-left" /><span className="frame-corner bottom-right" /><span className="preview-image-label"><span className="tiny-dot" /> MATCH PREVIEW</span><span className="preview-play"><Icon name="play" size={24} /></span><div className="preview-timeline"><span>00:16</span><div><i /></div><span>00:23</span></div></div>
                <div className="preview-matches"><p className="eyebrow">THE MOMENT YOU MEANT</p><div className="preview-match"><span className="match-number">01</span><div><strong>00:16 – 00:23</strong><p>Street scene</p></div><Icon name="play" size={15} /></div><p className="preview-caption">Relevant moments.<br />Ready to play.</p><span className="preview-example">Illustrative example</span></div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section id="how-it-works" className="how-section"><div className="container section"><div className="section-heading"><div><p className="eyebrow">FROM UPLOAD TO ANSWER.</p><h2>Three steps.<br />No scrubbing.</h2></div><p>No manual tagging, no watching hours of empty corridor.<br />Just your footage and a question.</p></div><div className="steps-grid">{[
        ["01", "Upload the footage.", "Drop in a CCTV export or any video. Only the parts with activity are analysed, so indexing is quick.", "upload"],
        ["02", "Ask a question.", "“Did anyone carry a box out?” “When did the white van arrive?” Plain language, with times like “after 2:00”.", "search"],
        ["03", "Watch only what matters.", "Get an answer and the matching moments on a timeline. Play one, or play them all back to back.", "play"],
      ].map(([number, title, text, icon]) => <article className="step" key={number}><div className="step-track"><span>{number}</span><Icon name={icon as IconName} size={22} /></div><h3>{title}</h3><p>{text}</p></article>)}</div></div></section>

      <section id="faq" className="faq-section container section"><div><p className="eyebrow">A LITTLE MORE CLARITY.</p><h2>Good questions.<br />Straight answers.</h2></div><div className="faq-list">{questions.map(([question, answer]) => <details key={question}><summary>{question}<Icon name="plus" size={18} /></summary><p>{answer}</p></details>)}</div></section>

    </main>
    <footer className="site-footer container"><div><Link to="/" aria-label="Clipseek home"><Brand /></Link><p>Find the moment, not the filename.</p></div><div className="footer-links"><a href="#how-it-works">How it works</a><Link to="/privacy">Privacy</Link><Link to="/terms">Terms</Link><Link to={token ? "/app" : "/login"}>{token ? "Workspace" : "Log in"}</Link></div><span className="copyright">© {new Date().getFullYear()} Clipseek</span></footer>
  </div>;
}
