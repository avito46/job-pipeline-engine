"""Generates a self-contained interactive Filter Board at docs/index.html."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import json
from pathlib import Path
from typing import Any

from src.database import JobDatabase


def _safe_json_for_html(payload: Any) -> str:
    """Serialize payload to JSON safe for inline <script> embedding."""
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")


def render_board_html(jobs: list[dict[str, Any]], stats: dict[str, Any]) -> str:
    """Render the self-contained Filter Board HTML string from jobs & summary stats."""
    generated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    serialized_jobs = _safe_json_for_html(jobs)

    # Pre-render a noscript / initial-paint summary and embed full interactive state
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Autonomous Job Filter Board</title>
  <style>
    :root {{
      --bg: #0b1020;
      --surface: #121931;
      --surface-2: #192242;
      --border: #28345e;
      --text: #eef2ff;
      --muted: #9aa7d1;
      --accent: #6366f1;
      --accent-2: #22d3ee;
      --green: #10b981;
      --amber: #f59e0b;
      --red: #ef4444;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top right, #172042, var(--bg) 55%);
      color: var(--text);
      min-height: 100vh;
    }}
    .container {{
      max-width: 1280px;
      margin: 0 auto;
      padding: 24px 18px 60px;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 20px;
    }}
    h1 {{
      margin: 0;
      font-size: 1.55rem;
      letter-spacing: -0.02em;
    }}
    .subtitle {{
      color: var(--muted);
      font-size: 0.88rem;
      margin-top: 4px;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 12px;
      margin-bottom: 20px;
    }}
    .kpi {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 16px;
    }}
    .kpi-label {{
      color: var(--muted);
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
    }}
    .kpi-value {{
      font-size: 1.65rem;
      font-weight: 700;
      margin-top: 6px;
    }}
    .controls {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 16px;
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      align-items: center;
      margin-bottom: 18px;
    }}
    .controls input[type="search"],
    .controls select {{
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 8px;
      padding: 9px 12px;
      font-size: 0.9rem;
    }}
    .controls input[type="search"] {{
      flex: 1 1 240px;
    }}
    .slider-wrap {{
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 0.88rem;
      color: var(--muted);
    }}
    .tabs {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 16px;
    }}
    .tab-btn {{
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--muted);
      border-radius: 999px;
      padding: 8px 16px;
      font-size: 0.9rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .tab-btn.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .cards {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
      gap: 14px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .card-top {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
    }}
    .job-title {{
      font-weight: 700;
      font-size: 1.02rem;
      margin: 0;
    }}
    .job-meta {{
      color: var(--muted);
      font-size: 0.85rem;
      margin-top: 3px;
    }}
    .score-pill {{
      background: rgba(99, 102, 241, 0.2);
      color: #c7d2fe;
      border: 1px solid rgba(99, 102, 241, 0.45);
      border-radius: 999px;
      padding: 4px 10px;
      font-weight: 700;
      font-size: 0.82rem;
      white-space: nowrap;
    }}
    .badge-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .badge {{
      font-size: 0.75rem;
      padding: 3px 8px;
      border-radius: 6px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--muted);
    }}
    .badge.missing {{
      border-color: rgba(245, 158, 11, 0.45);
      color: #fcd34d;
    }}
    .badge.source {{
      border-color: rgba(34, 211, 238, 0.45);
      color: #67e8f9;
      text-transform: uppercase;
    }}
    .reasoning {{
      font-size: 0.86rem;
      color: #d7def7;
      line-height: 1.45;
    }}
    .pitch-box {{
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px;
      font-size: 0.83rem;
      color: #cbd5f5;
      line-height: 1.4;
    }}
    .actions {{
      display: flex;
      gap: 8px;
      margin-top: auto;
      padding-top: 4px;
    }}
    .btn {{
      flex: 1;
      text-align: center;
      text-decoration: none;
      border-radius: 8px;
      padding: 8px 12px;
      font-size: 0.85rem;
      font-weight: 600;
      cursor: pointer;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
    }}
    .btn-primary {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      overflow: hidden;
    }}
    th, td {{
      padding: 11px 12px;
      text-align: left;
      border-bottom: 1px solid var(--border);
      font-size: 0.86rem;
    }}
    th {{
      background: var(--surface-2);
      color: var(--muted);
      font-weight: 600;
    }}
    .empty {{
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: 12px;
      padding: 28px;
      text-align: center;
      color: var(--muted);
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>Autonomous Job Filter Board</h1>
        <div class="subtitle">Last updated: {html.escape(generated_utc)}</div>
      </div>
    </header>

    <section class="kpi-grid" aria-label="Pipeline KPI Summary">
      <div class="kpi"><div class="kpi-label">Total Discovered</div><div class="kpi-value" id="kpi-total">{stats.get("total_discovered", 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Auto-Applied</div><div class="kpi-value" id="kpi-applied" style="color:var(--green)">{stats.get("auto_applied", 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Ready for 1-Click</div><div class="kpi-value" id="kpi-ready" style="color:var(--accent-2)">{stats.get("ready_count", 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Filtered Out</div><div class="kpi-value" id="kpi-filtered" style="color:var(--amber)">{stats.get("filtered_out", 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Avg Match Score</div><div class="kpi-value" id="kpi-avg">{stats.get("avg_match_score", 0)}%</div></div>
    </section>

    <section class="controls" aria-label="Filter Controls">
      <input id="search-input" type="search" placeholder="Search by title or company..." />
      <select id="source-filter" aria-label="Filter by source">
        <option value="all">All Sources</option>
        <option value="linkedin">LinkedIn</option>
        <option value="greenhouse">Greenhouse</option>
        <option value="lever">Lever</option>
        <option value="ashby">Ashby</option>
        <option value="remotive">Remotive</option>
        <option value="arbeitnow">Arbeitnow</option>
      </select>
      <div class="slider-wrap">
        <label for="min-score">Min Score: <strong id="min-score-val">0</strong></label>
        <input id="min-score" type="range" min="0" max="100" value="0" />
      </div>
    </section>

    <nav class="tabs" aria-label="Job Queues">
      <button class="tab-btn active" data-tab="ready">Ready Queue</button>
      <button class="tab-btn" data-tab="applied">Applied</button>
      <button class="tab-btn" data-tab="filtered">Filter Audit Log</button>
    </nav>

    <main id="board-root"></main>
  </div>

  <script>
    const JOBS = {serialized_jobs};
    let activeTab = "ready";

    const searchEl = document.getElementById("search-input");
    const sourceEl = document.getElementById("source-filter");
    const minScoreEl = document.getElementById("min-score");
    const minScoreVal = document.getElementById("min-score-val");
    const boardRoot = document.getElementById("board-root");

    function esc(str) {{
      const d = document.createElement("div");
      d.textContent = str ?? "";
      return d.innerHTML;
    }}

    function effectiveScore(job) {{
      return job.llm_score !== null && job.llm_score !== undefined
        ? Number(job.llm_score)
        : Number(job.deterministic_score ?? 0);
    }}

    function filterJobs() {{
      const q = searchEl.value.trim().toLowerCase();
      const src = sourceEl.value.toLowerCase();
      const minS = Number(minScoreEl.value);

      return JOBS.filter((j) => {{
        if (activeTab === "ready" && !["READY_FOR_1CLICK", "QUEUED", "MANUAL_REVIEW"].includes(j.status)) return false;
        if (activeTab === "applied" && j.status !== "AUTO_APPLIED") return false;
        if (activeTab === "filtered" && !["FILTERED_OUT", "FAILED"].includes(j.status)) return false;

        if (src !== "all" && (j.source || "").toLowerCase() !== src) return false;
        if (activeTab !== "filtered" && effectiveScore(j) < minS) return false;
        if (q) {{
          const hay = `${{j.title || ""}} ${{j.company || ""}} ${{j.location || ""}}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }}
        return true;
      }}).sort((a, b) => effectiveScore(b) - effectiveScore(a));
    }}

    function copyPitch(uid, btn) {{
      const job = JOBS.find((x) => x.job_uid === uid);
      if (!job || !job.tailored_pitch) return;
      navigator.clipboard.writeText(job.tailored_pitch).then(() => {{
        const prev = btn.textContent;
        btn.textContent = "Copied!";
        setTimeout(() => {{ btn.textContent = prev; }}, 1400);
      }});
    }}

    function render() {{
      const items = filterJobs();
      if (!items.length) {{
        boardRoot.innerHTML = '<div class="empty">No jobs match the current filters in this view.</div>';
        return;
      }}

      if (activeTab === "filtered") {{
        const rows = items.map((j) => `
          <tr>
            <td><strong>${{esc(j.title)}}</strong></td>
            <td>${{esc(j.company)}}</td>
            <td><span class="badge source">${{esc(j.source)}}</span></td>
            <td>${{esc(j.location)}}</td>
            <td>${{esc(j.deterministic_score ?? 0)}}</td>
            <td>${{esc(j.filter_reason || j.status)}}</td>
          </tr>
        `).join("");
        boardRoot.innerHTML = `
          <table>
            <thead>
              <tr>
                <th>Title</th><th>Company</th><th>Source</th><th>Location</th><th>Det. Score</th><th>Filter Reason</th>
              </tr>
            </thead>
            <tbody>${{rows}}</tbody>
          </table>
        `;
        return;
      }}

      const cards = items.map((j) => {{
        const score = effectiveScore(j);
        const missing = (j.missing_skills || []).map((s) => `<span class="badge missing">Missing: ${{esc(s)}}</span>`).join("");
        const timestamp = activeTab === "applied" && j.applied_at ? `<span class="badge">Applied: ${{esc(j.applied_at)}}</span>` : "";
        const pitch = j.tailored_pitch ? `<div class="pitch-box">${{esc(j.tailored_pitch)}}</div>` : "";
        const reasoning = j.llm_reasoning ? `<div class="reasoning">${{esc(j.llm_reasoning)}}</div>` : "";
        const actions = activeTab === "ready"
          ? `<div class="actions">
               <button class="btn" onclick="copyPitch('${{esc(j.job_uid)}}', this)">Copy Pitch</button>
               <a class="btn btn-primary" href="${{esc(j.apply_url)}}" target="_blank" rel="noopener noreferrer">Apply Now ↗</a>
             </div>`
          : `<div class="actions">
               <a class="btn" href="${{esc(j.apply_url)}}" target="_blank" rel="noopener noreferrer">View Posting ↗</a>
             </div>`;

        return `
          <article class="card">
            <div class="card-top">
              <div>
                <h2 class="job-title">${{esc(j.title)}}</h2>
                <div class="job-meta">${{esc(j.company)}} · ${{esc(j.location)}}</div>
              </div>
              <span class="score-pill">${{score}}%</span>
            </div>
            <div class="badge-row">
              <span class="badge source">${{esc(j.source)}}</span>
              <span class="badge">${{esc(j.status)}}</span>
              ${{timestamp}}
              ${{missing}}
            </div>
            ${{reasoning}}
            ${{pitch}}
            ${{actions}}
          </article>
        `;
      }}).join("");

      boardRoot.innerHTML = `<div class="cards">${{cards}}</div>`;
    }}

    document.querySelectorAll(".tab-btn").forEach((btn) => {{
      btn.addEventListener("click", () => {{
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        activeTab = btn.dataset.tab;
        render();
      }});
    }});
    searchEl.addEventListener("input", render);
    sourceEl.addEventListener("change", render);
    minScoreEl.addEventListener("input", () => {{
      minScoreVal.textContent = minScoreEl.value;
      render();
    }});

    render();
  </script>
</body>
</html>
"""


def build_filter_board(
    db: JobDatabase,
    output_path: str | Path = "docs/index.html",
) -> Path:
    """Query SQLite jobs & stats and write the static Filter Board HTML file."""
    jobs = db.get_all_jobs()
    stats = db.get_summary_stats()
    html_doc = render_board_html(jobs, stats)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html_doc, encoding="utf-8")
    return out
