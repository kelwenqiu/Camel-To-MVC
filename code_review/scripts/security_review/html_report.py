"""Self-contained HTML rendering of the review report (no external assets)."""

from __future__ import annotations

import html
import json
from typing import Any

from .constants import (
    API_CATEGORY_IDS,
    AUTH_DIMENSION_LABELS,
    AUTH_DIMENSIONS,
    SEVERITIES,
    WEB_CATEGORY_IDS,
)


def e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _chip(status: str) -> str:
    cls = {
        "pass": "ok", "fail": "bad", "not_applicable": "muted", "not_assessed": "grey",
        "checked_no_issue": "ok", "issue_found": "bad", "needs_context": "warn",
        "reviewed": "ok", "partial": "warn", "not_reviewed": "grey", "done": "ok", "pending": "grey",
        "dispatched": "info", "needs_fix": "warn", "failed": "bad", "complete": "ok",
        "complete_with_limitations": "warn", "incomplete": "bad",
    }.get(status, "grey")
    return f'<span class="chip chip-{cls}">{e(status)}</span>'


def _sev(sev: str) -> str:
    return f'<span class="sev sev-{e(sev)}">{e(sev)}</span>'


CSS = r"""
:root{
  --bg:#eef2f8; --panel:#ffffff; --ink:#0f172a; --muted:#5b6b82; --line:#dbe3ee;
  --brand:#1d4ed8; --brand-2:#0b2a5b; --accent:#2563eb; --ok:#0f766e; --bad:#b91c1c;
  --warn:#b45309; --grey:#64748b; --code-bg:#0b1526; --code-ink:#dbeafe;
  --radius:16px; --shadow:0 10px 30px rgba(15,23,42,.08);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
a{color:var(--brand)}
.wrap{max-width:1180px;margin:0 auto;padding:26px 20px 64px}
.hero{background:linear-gradient(135deg,#081a33 0%,#0f3162 58%,#1d4ed8 130%);color:#eaf2ff;border-radius:22px;padding:34px 34px 26px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.hero:after{content:"";position:absolute;right:-90px;top:-110px;width:360px;height:360px;border-radius:50%;background:radial-gradient(circle,rgba(96,165,250,.35),rgba(96,165,250,0) 70%)}
.hero .kicker{letter-spacing:.14em;text-transform:uppercase;font-size:12px;color:#9cc4ff;font-weight:700}
.hero h1{margin:8px 0 6px;font-size:31px;line-height:1.25;letter-spacing:-.01em}
.hero p.sub{margin:0;color:#c7dcff;max-width:840px}
.meta{display:flex;flex-wrap:wrap;gap:8px;margin-top:18px}
.meta span{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.18);padding:4px 10px;border-radius:99px;font-size:12.5px}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-top:24px;position:relative;z-index:1}
.stat{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.16);border-radius:14px;padding:14px 14px 12px}
.stat b{display:block;font-size:27px;line-height:1.15;letter-spacing:-.02em}
.stat small{color:#b9d2ff;font-size:12px}
.grid2{display:grid;grid-template-columns:1.3fr .9fr;gap:18px;margin-top:18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);box-shadow:0 4px 16px rgba(15,23,42,.04);padding:22px 24px;margin-top:18px}
.card.no-pad{padding:0;overflow:hidden}
.card h2{margin:0 0 12px;font-size:20px;letter-spacing:-.01em}
.card h3{margin:20px 0 8px;font-size:15.5px}
.card h4{margin:0 0 8px;font-size:14px;color:var(--muted);text-transform:uppercase;letter-spacing:.08em}
.lead{color:var(--muted)}
.small{font-size:12.8px;color:var(--muted)}
code,pre,.mono{font-family:"SFMono-Regular",Consolas,"Liberation Mono",Menlo,monospace}
code{font-size:12.7px;background:#eef2f8;border:1px solid #dde5f0;border-radius:5px;padding:1px 5px}
pre{margin:8px 0 0;background:var(--code-bg);color:var(--code-ink);padding:14px 16px;border-radius:12px;overflow:auto;font-size:12.5px;line-height:1.55;white-space:pre-wrap;word-break:break-word}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{padding:9px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:#f7f9fd;color:#334155;font-weight:650;font-size:12.3px;letter-spacing:.02em}
tr:last-child td{border-bottom:0}
.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:12px}
.chip{display:inline-block;padding:1px 8px;border-radius:99px;font-size:11.8px;font-weight:650;border:1px solid transparent;white-space:nowrap}
.chip-ok{background:#dcfce7;color:#166534;border-color:#bbf7d0}
.chip-bad{background:#fee2e2;color:#991b1b;border-color:#fecaca}
.chip-warn{background:#fef3c7;color:#92400e;border-color:#fde68a}
.chip-info{background:#dbeafe;color:#1e40af;border-color:#bfdbfe}
.chip-grey{background:#e2e8f0;color:#475569;border-color:#cbd5e1}
.chip-muted{background:#f1f5f9;color:#64748b;border-color:#e2e8f0}
.sev{display:inline-block;padding:2px 9px;border-radius:6px;font-size:11.8px;font-weight:750;text-transform:uppercase;letter-spacing:.03em}
.sev-critical{background:#5b1020;color:#fff}
.sev-high{background:#dc2626;color:#fff}
.sev-medium{background:#f59e0b;color:#3b2200}
.sev-low{background:#2563eb;color:#fff}
.sev-info{background:#64748b;color:#fff}
.gates{display:flex;flex-wrap:wrap;gap:10px}
.gate{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:10px;padding:7px 11px;font-size:12.8px;background:#fbfdff}
.gate b{font-family:monospace;font-size:12px}
.gate-dot{width:9px;height:9px;border-radius:50%;flex:0 0 auto}
.gate-pass .gate-dot{background:#16a34a}.gate-warn .gate-dot{background:#f59e0b}.gate-fail .gate-dot{background:#dc2626}
.donut-wrap{display:flex;gap:20px;align-items:center;flex-wrap:wrap}
.donut{--pct:0;width:132px;height:132px;border-radius:50%;background:conic-gradient(var(--accent) calc(var(--pct)*1%),#dbe4f0 0);display:grid;place-items:center;flex:0 0 auto}
.donut-inner{width:96px;height:96px;border-radius:50%;background:#fff;display:grid;place-items:center;text-align:center;line-height:1.15}
.donut-inner b{font-size:24px;display:block}
.donut-inner small{font-size:11px;color:var(--muted)}
.legend{display:grid;gap:6px;font-size:13px;min-width:210px}
.legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px}
.bar{height:8px;border-radius:99px;background:#e2e8f0;overflow:hidden;min-width:90px}
.bar>span{display:block;height:100%;background:linear-gradient(90deg,#2563eb,#60a5fa)}
.cat-table td:first-child{white-space:nowrap}
.cov-cell{font-variant-numeric:tabular-nums}
.method{font-family:monospace;font-weight:750;font-size:11.5px;padding:2px 7px;border-radius:6px;background:#e0e7ff;color:#3730a3}
.ep-card{border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-top:10px;background:#fcfdff}
.ep-head{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.ep-path{font-family:monospace;font-weight:700;font-size:14px}
.ep-summary{margin:8px 0 0;color:#334155}
.authorization-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.auth-chip{font-size:11.8px;border:1px solid var(--line);border-radius:8px;padding:2px 7px;background:#fff;color:#334155}
details.ep-details,details.finding{margin-top:10px}
details summary{cursor:pointer;font-weight:650;color:#1e3a8a;font-size:13px}
.finding{border:1px solid var(--line);border-left:6px solid #64748b;border-radius:12px;background:#fff;margin-top:12px;padding:0}
.finding.finding-sev-critical{border-left-color:#5b1020;background:linear-gradient(90deg,#fff7f8,#fff 160px);color:var(--ink)}
.finding.finding-sev-high{border-left-color:#dc2626;background:linear-gradient(90deg,#fff8f7,#fff 160px);color:var(--ink)}
.finding.finding-sev-medium{border-left-color:#f59e0b;background:linear-gradient(90deg,#fffdf5,#fff 160px);color:var(--ink)}
.finding.finding-sev-low{border-left-color:#2563eb;color:var(--ink)}
.finding.finding-sev-info{border-left-color:#64748b;color:var(--ink)}
.finding>summary{padding:14px 18px;list-style:none;display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:14.5px;color:var(--ink)}
.finding>summary::-webkit-details-marker{display:none}
.finding>summary .fid{font-family:monospace;font-weight:750;color:#334155}
.finding>summary .ftitle{font-weight:750;flex:1 1 340px}
.finding-body{padding:0 18px 18px;border-top:1px dashed var(--line);margin-top:0}
.finding-body h4{margin:14px 0 5px}
.finding-body p{margin:4px 0}
.ev{margin-top:10px}
.ev-loc{font-family:monospace;font-size:12.5px;color:#0f3d7a;font-weight:700}
.ev-exp{color:#334155;margin-top:3px}
ol.steps{margin:6px 0 0;padding-left:22px}
ol.steps li{margin:3px 0}
.callout{border-radius:12px;padding:14px 16px;margin-top:10px;border:1px solid #fde68a;background:#fffbeb}
.callout.bad{border-color:#fecaca;background:#fef2f2}
.callout.info{border-color:#bfdbfe;background:#eff6ff}
.callout ul{margin:6px 0 0;padding-left:20px}
.footer{margin-top:26px;color:var(--muted);font-size:12.5px;text-align:center}
.toc{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.toc a{background:#fff;border:1px solid var(--line);border-radius:99px;padding:4px 11px;text-decoration:none;font-size:12.5px;color:#1e3a8a}
@media(max-width:900px){.stats{grid-template-columns:repeat(2,1fr)}.grid2{grid-template-columns:1fr}.hero{padding:26px 22px 20px}.hero h1{font-size:25px}}
@media print{body{background:#fff}.card,.hero{box-shadow:none}.wrap{max-width:none;padding:0}.toc{display:none}details{open:true}}
"""


def _finding_html(f: dict[str, Any]) -> str:
    open_attr = " open" if f.get("severity") in ("critical", "high") else ""
    cats = " ".join(f'<span class="chip chip-info">{e(c)}</span>' for c in f.get("categories", []))
    cwes = " ".join(f'<span class="chip chip-grey">{e(c)}</span>' for c in (f.get("cwe") or []))
    evidence_html = []
    for ev in f.get("evidence", []):
        evidence_html.append(
            f'<div class="ev"><div class="ev-loc">{e(ev.get("repo"))}/{e(ev.get("file"))}:{e(ev.get("line_start"))}-{e(ev.get("line_end"))}'
            + (f' · {e(ev.get("symbol"))}' if ev.get("symbol") else "")
            + f'</div><div class="ev-exp">{e(ev.get("explanation"))}</div><pre>{e(ev.get("quote"))}</pre></div>'
        )
    rec = f.get("recommendation") or {}
    steps = "".join(f"<li>{e(s)}</li>" for s in rec.get("steps", []))
    code_example = f'<pre>{e(rec["code_example"])}</pre>' if rec.get("code_example") else ""
    pre = "".join(f"<li>{e(p)}</li>" for p in f.get("preconditions") or [])
    sources = ""
    if len(f.get("sources", [])) > 1:
        sources = '<span class="small">Merged from: ' + e(", ".join(s["task_id"] + "/" + s["local_id"] for s in f["sources"])) + "</span>"
    return f"""
<details class="finding finding-sev-{e(f.get('severity'))}"{open_attr}>
  <summary><span class="fid">{e(f.get('id'))}</span>{_sev(f.get('severity'))}<span class="ftitle">{e(f.get('title'))}</span>{cats}</summary>
  <div class="finding-body">
    <div class="small">Confidence: {_chip(f.get('confidence'))} {cwes} {sources}</div>
    <h4>What the issue is</h4><p>{e(f.get('description'))}</p>
    <h4>Impact</h4><p>{e(f.get('impact'))}</p>
    {('<h4>Preconditions</h4><ul>' + pre + '</ul>') if pre else ''}
    <h4>Vulnerable code</h4>{''.join(evidence_html)}
    <h4>Remediation</h4><p>{e(rec.get('summary'))}</p><ol class="steps">{steps}</ol>{code_example}
    <h4>Verification</h4><p>{e(rec.get('verification'))}</p>
    {('<p class="small">References: ' + e('; '.join(f.get('references') or [])) + '</p>') if f.get('references') else ''}
  </div>
</details>"""


def render_html(report: dict[str, Any], coverage_rows: list[dict[str, Any]]) -> str:
    s = report["summary"]
    scope = report["scope"]
    cov = report["coverage"]
    ow = cov["overall"]["owasp"]
    au = cov["overall"]["authorization"]
    status_label = {"complete": "Complete", "complete_with_limitations": "Complete · with explicit limitations", "incomplete": "Incomplete"}.get(s["status"], s["status"])

    gates_html = []
    for g in report["quality_gates"]:
        gates_html.append(
            f'<div class="gate gate-{e(g["status"])}" title="{e(g["message"])}"><span class="gate-dot"></span><b>{e(g["id"])}</b><span>{e(g["status"]).upper()}</span></div>'
        )

    repo_rows = []
    for r in report.get("repositories", []):
        repo_rows.append(
            f"<tr><td><code>{e(r.get('name'))}</code></td><td><code>{e(r.get('path'))}</code></td>"
            f"<td>{e(r.get('branch') or '—')}</td><td><code>{e(str(r.get('commit') or '')[:12] or '—')}</code></td>"
            f"<td class='cov-cell'>{e(scope['endpoints_by_repo'].get(r.get('name', ''), 0))}</td></tr>"
        )

    task_rows = []
    for t in report["review"]["tasks"]:
        task_rows.append(
            f"<tr><td><code>{e(t['task_id'])}</code></td><td>{e(t['repo'])}</td><td>{len(t['endpoint_ids'])}</td>"
            f"<td>{_chip(t['state'])}</td><td>{e(t['attempts'])}</td><td><code>{e(t['result_path'])}</code></td></tr>"
        )

    def category_rows(cat_map: dict[str, Any], ids: list[str]) -> str:
        rows = []
        for cid in ids:
            c = cat_map[cid]
            pct = c["coverage_percent"]
            rows.append(
                f"<tr><td><code>{e(cid)}</code></td><td><b>{e(c['name'])}</b></td>"
                f"<td class='cov-cell'>{c['issue_found']}</td><td class='cov-cell'>{c['checked_no_issue']}</td>"
                f"<td class='cov-cell'>{c['needs_context']}</td><td class='cov-cell'>{c['not_assessed']}</td>"
                f"<td class='cov-cell'>{c['not_applicable']}</td>"
                f"<td style='min-width:130px'><div class='bar'><span style='width:{pct}%'></span></div><span class='small'>{pct}%</span></td></tr>"
            )
        return "".join(rows)

    auth_rows = []
    for dim in AUTH_DIMENSIONS:
        d = cov["authorization"]["dimensions"][dim]
        auth_rows.append(
            f"<tr><td><b>{e(AUTH_DIMENSION_LABELS[dim])}</b><br><code>{e(dim)}</code></td>"
            f"<td class='cov-cell'>{d['pass']}</td><td class='cov-cell'>{d['fail']}</td>"
            f"<td class='cov-cell'>{d['not_assessed']}</td><td class='cov-cell'>{d['not_applicable']}</td>"
            f"<td style='min-width:130px'><div class='bar'><span style='width:{d['decided_percent']}%'></span></div><span class='small'>{d['decided_percent']}%</span></td></tr>"
        )

    endpoint_cards = []
    for a in report["review"]["endpoints"]:
        entry = a.get("entry") or {}
        entry_loc = f"{a['repo']}/{entry.get('file', 'UNKNOWN')}" + (f":{entry['line']}" if entry.get("line") else "")
        auth_chips = []
        for dim in AUTH_DIMENSIONS:
            st = (a.get("authorization") or {}).get(dim, {}).get("status", "not_assessed")
            auth_chips.append(f'<span class="auth-chip">{e(AUTH_DIMENSION_LABELS[dim])} {_chip(st)}</span>')
        examined = "".join(
            f"<li><code>{e(fe.get('repo', a['repo']))}/{e(fe.get('path'))}</code>"
            + (f" ({e(fe.get('lines'))})" if fe.get("lines") else "")
            + f" — {e(fe.get('purpose'))}</li>"
            for fe in a.get("files_examined", [])
        )
        notes = "".join(f"<li>{e(n)}</li>" for n in a.get("coverage_notes", []))
        task_note = f"Task <code>{e(a.get('task_id'))}</code>" if a.get("task_id") else "No valid task result"
        endpoint_cards.append(
            f'<div class="ep-card"><div class="ep-head"><span class="method">{e(a["method"])}</span><span class="ep-path">{e(a["path"])}</span>'
            f'<span class="small">{e(a["repo"])}</span>{_chip(a["review_status"])}<span class="small">{task_note}</span></div>'
            f'<div class="ep-summary">{e(a.get("summary"))}</div>'
            f'<div class="authorization-chips">{"".join(auth_chips)}</div>'
            f'<details class="ep-details"><summary>Show entry point, files examined and coverage notes</summary>'
            f'<div class="small" style="margin-top:6px">Entry point: <code>{e(entry_loc)}</code>'
            + (f" · <code>{e(entry.get('symbol'))}</code>" if entry.get("symbol") else "")
            + f'</div><h4>Files examined</h4><ul class="small">{examined or "<li>—</li>"}</ul>'
            f'<h4>Coverage notes</h4><ul class="small">{notes or "<li>—</li>"}</ul></details></div>'
        )

    finding_rows = []
    for f in report["findings"]:
        ev = (f.get("evidence") or [{}])[0]
        cat_chips = " ".join('<span class="chip chip-info">' + e(c) + "</span>" for c in f["categories"])
        finding_rows.append(
            f"<tr><td><code>{e(f['id'])}</code></td><td>{_sev(f['severity'])}</td><td><b>{e(f['title'])}</b></td>"
            f"<td>{cat_chips}</td>"
            f"<td><code>{e(ev.get('repo'))}/{e(ev.get('file'))}:{e(ev.get('line_start'))}</code></td></tr>"
        )
    findings_html = "".join(_finding_html(f) for f in report["findings"])
    if not report["findings"]:
        findings_html = '<div class="callout info">No reportable findings were identified. Interpret this conclusion together with the quality gates and limitations.</div>'

    auth_evidence_blocks = []
    for entry in report.get("authorization_evidence", []):
        rows = []
        details = []
        for dim in AUTH_DIMENSIONS:
            d = (entry.get("dimensions") or {}).get(dim, {})
            st = d.get("status", "not_assessed")
            evs = d.get("evidence") if isinstance(d.get("evidence"), list) else []
            ev_locs = "".join(
                f'<div class="ev-loc"><code>{e(ev.get("repo"))}/{e(ev.get("file"))}:{e(ev.get("line_start"))}-{e(ev.get("line_end"))}</code></div>'
                for ev in evs
            ) or '<span class="small">—</span>'
            rows.append(
                f"<tr><td><b>{e(AUTH_DIMENSION_LABELS[dim])}</b></td><td>{_chip(st)}</td>"
                f"<td>{e(d.get('reason', ''))}</td><td>{ev_locs}</td></tr>"
            )
            if st == "pass":
                for ev in evs:
                    details.append(
                        f'<div class="ev"><div class="ev-loc">{e(ev.get("repo"))}/{e(ev.get("file"))}:{e(ev.get("line_start"))}-{e(ev.get("line_end"))}'
                        + f' · {e(AUTH_DIMENSION_LABELS[dim])}</div><div class="ev-exp">{e(ev.get("explanation"))}</div>'
                        + f'<pre>{e(ev.get("quote"))}</pre></div>'
                    )
        evidence_count = sum(
            len((entry.get("dimensions") or {}).get(dim, {}).get("evidence") or []) for dim in AUTH_DIMENSIONS
        )
        detail_html = (
            f'<details class="ep-details"><summary>Show protection code evidence ({evidence_count})</summary>{"".join(details)}</details>'
            if details
            else ""
        )
        auth_evidence_blocks.append(
            f'<div class="ep-card"><div class="ep-head"><span class="method">{e(entry.get("method"))}</span>'
            f'<span class="ep-path">{e(entry.get("path"))}</span><span class="small">{e(entry.get("repo"))}</span>'
            f'<span class="small"><code>{e(entry.get("endpoint_id"))}</code></span></div>'
            f'<div class="table-wrap" style="margin-top:8px"><table><thead><tr><th>Dimension</th><th>Status</th><th>Rationale</th><th>Evidence location</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>{detail_html}</div>'
        )
    auth_evidence_html = "".join(auth_evidence_blocks) or '<div class="callout">No authorization records for endpoints.</div>'

    limitations_html = "".join(f"<li>{e(x)}</li>" for x in report["limitations"])
    scope_notes = ""
    if scope.get("scope_assessment"):
        sa = scope["scope_assessment"]
        bits = []
        bits.append(f"added {len(sa.get('changes', {}).get('added', []))}")
        bits.append(f"removed {len(sa.get('changes', {}).get('removed', []))}")
        bits.append(f"corrected {len(sa.get('changes', {}).get('corrected', []))}")
        bits.append(f"excluded {len(sa.get('excluded', []))}")
        notes = "".join(f"<li>{e(n)}</li>" for n in sa.get("coverage_notes", []))
        scope_notes = f'<p class="small">Scope review: {e(" · ".join(bits))}</p><ul class="small">{notes}</ul>'

    artifacts = "".join(
        f"<tr><td><code>{e(k)}</code></td><td><code>{e(v)}</code></td></tr>" for k, v in report["artifacts"].items()
    )
    sev_counts = s["findings_by_severity"]
    sev_bits = " ".join(f"{_sev(k)} <b>{sev_counts.get(k, 0)}</b>" for k in SEVERITIES)
    donut_pct = min(100.0, max(0.0, float(ow["coverage_percent"])))
    auth_pct = min(100.0, max(0.0, float(au["decided_percent"])))

    sub = (
        f"Endpoint-centric review covering authorization (authentication / object-level / function-level / property-level) and OWASP API Security Top 10 2023 + OWASP Top 10 2025; "
        f"reviewed {s['endpoints_total']} endpoints and identified {s['findings_total']} findings."
    )
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>API Security Review Report · {e(report['run_id'])}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <div class="kicker">Ontology-driven API Security Review</div>
    <h1>API Security Code Review Report {_chip(s['status'])}</h1>
    <p class="sub">{e(sub)}</p>
    <div class="meta">
      <span>Run ID · <b>{e(report['run_id'])}</b></span>
      <span>Generated at {e(report['generated_at'])}</span>
      <span>Ontology v{e(report['ontology_version'])}</span>
      <span>Authorization passes with code evidence {e(s.get('authorization_pass_with_evidence', 0))}/{e(s.get('authorization_pass_total', 0))}</span>
      <span>{e(scope['api_list_description'])}</span>
    </div>
    <div class="stats">
      <div class="stat"><b>{s['endpoints_total']}</b><small>Endpoints reviewed</small></div>
      <div class="stat"><b>{s['endpoints_reviewed'] + s['endpoints_partial']}</b><small>Reviewed / partially reviewed</small></div>
      <div class="stat"><b>{s['findings_total']}</b><small>Findings</small></div>
      <div class="stat"><b>{s['owasp_coverage_percent']}%</b><small>OWASP 20-category coverage</small></div>
      <div class="stat"><b>{s['authorization_decided_percent']}%</b><small>Authorization dimensions decided</small></div>
    </div>
    <div class="toc">
      <a href="#summary">Executive summary</a><a href="#scope">What was reviewed</a><a href="#coverage">Coverage matrix</a>
      <a href="#findings">Findings</a><a href="#auth-evidence">Authorization evidence</a><a href="#limits">Limitations</a>
    </div>
  </header>

  <section class="card" id="summary">
    <h2>Executive Summary</h2>
    <div class="grid2" style="margin-top:0">
      <div>
        <p class="lead" style="margin-top:0">Overall status: {_chip(s['status'])} <b>{e(status_label)}</b>. Tasks completed <b>{s['tasks_done']}/{s['tasks_total']}</b>;
        fully reviewed <b>{s['endpoints_reviewed']}</b>, partially reviewed <b>{s['endpoints_partial']}</b>, not reviewed <b>{s['endpoints_not_reviewed']}</b>.</p>
        <p>{sev_bits}</p>
        <div class="gates">{''.join(gates_html)}</div>
      </div>
      <div>
        <div class="donut-wrap">
          <div class="donut" style="--pct:{donut_pct}"><div class="donut-inner"><div><b>{donut_pct}%</b><small>OWASP coverage</small></div></div></div>
          <div class="legend">
            <div><i style="background:#2563eb"></i>checked (checked_no_issue / issue_found): {ow['checked']}</div>
            <div><i style="background:#f59e0b"></i>needs_context：{ow['needs_context']}</div>
            <div><i style="background:#94a3b8"></i>not_assessed：{ow['not_assessed']}</div>
            <div><i style="background:#e2e8f0"></i>not_applicable：{ow['not_applicable']}</div>
            <div class="small">Denominator (applicable units): {ow['applicable']}</div>
          </div>
        </div>
      </div>
    </div>
    <h3>Authorization coverage</h3>
    <div class="donut-wrap">
      <div class="donut" style="--pct:{auth_pct};background:conic-gradient(#0f766e calc({auth_pct} * 1%),#dbe4f0 0)">
        <div class="donut-inner"><div><b>{auth_pct}%</b><small>decided</small></div></div>
      </div>
      <div class="legend">
        <div>pass <b>{au['pass']}</b> · fail <b>{au['fail']}</b></div>
        <div>not_assessed <b>{au['not_assessed']}</b> · not_applicable <b>{au['not_applicable']}</b></div>
        <div class="small">Authorization requirements come from the "Project Authorization Notes" in <code>endpoint-reviewer.md</code> and the repository code.</div>
        <div class="small">A pass must include code evidence (repo/file/line + verbatim quote); a fail must be supported by a finding.</div>
      </div>
    </div>
  </section>

  <section class="card" id="scope">
    <h2>What Was Reviewed</h2>
    <p class="lead" style="margin-top:0">API list: {e(scope['api_list_description'])}, <b>{scope['total_endpoints']}</b> endpoints in total.</p>
    <div class="table-wrap" style="margin-top:10px">
      <table><thead><tr><th>Repository</th><th>Workspace path</th><th>Branch</th><th>Commit</th><th>Endpoints</th></tr></thead>
      <tbody>{''.join(repo_rows) or '<tr><td colspan="5">—</td></tr>'}</tbody></table>
    </div>
    {scope_notes}
    <h3>Review tasks</h3>
    <div class="table-wrap">
      <table><thead><tr><th>Task</th><th>Repository</th><th>Endpoints</th><th>State</th><th>Attempts</th><th>Result file</th></tr></thead>
      <tbody>{''.join(task_rows) or '<tr><td colspan="6">—</td></tr>'}</tbody></table>
    </div>
    <h3>Per-endpoint review records</h3>
    <p class="small">Each record corresponds to an <code>srr:EndpointAssessment</code> in the ontology and describes the entry point, files examined, the four authorization dimensions and coverage notes.</p>
    {''.join(endpoint_cards)}
  </section>

  <section class="card" id="coverage">
    <h2>Coverage Matrix</h2>
    <p class="lead" style="margin-top:0">Coverage definition: <code>applicable = total − not_applicable</code>; <code>checked = checked_no_issue + issue_found</code>. For authorization dimensions only pass/fail count as decided, and a pass must include code evidence.</p>
    <h3>OWASP API Security Top 10 2023</h3>
    <div class="table-wrap">
      <table class="cat-table"><thead><tr><th>Category</th><th>Name</th><th>issue_found</th><th>checked_no_issue</th><th>needs_context</th><th>not_assessed</th><th>not_applicable</th><th>Coverage</th></tr></thead>
      <tbody>{category_rows(cov['owasp']['api']['categories'], API_CATEGORY_IDS)}</tbody></table>
    </div>
    <h3>OWASP Top 10 2025</h3>
    <div class="table-wrap">
      <table class="cat-table"><thead><tr><th>Category</th><th>Name</th><th>issue_found</th><th>checked_no_issue</th><th>needs_context</th><th>not_assessed</th><th>not_applicable</th><th>Coverage</th></tr></thead>
      <tbody>{category_rows(cov['owasp']['web']['categories'], WEB_CATEGORY_IDS)}</tbody></table>
    </div>
    <h3>Authorization dimensions (authentication / object-level / function-level / property-level)</h3>
    <div class="table-wrap">
      <table><thead><tr><th>Dimension</th><th>pass</th><th>fail</th><th>not_assessed</th><th>not_applicable</th><th>Decided</th></tr></thead>
      <tbody>{''.join(auth_rows)}</tbody></table>
    </div>
  </section>

  <section class="card" id="findings">
    <h2>Findings</h2>
    <p class="lead" style="margin-top:0">Each finding includes what the issue is, its impact, the affected code, concrete remediation and verification steps. Higher-severity entries are expanded by default.</p>
    {('<div class="table-wrap" style="margin-bottom:14px"><table><thead><tr><th>ID</th><th>Severity</th><th>Title</th><th>OWASP category</th><th>Primary evidence</th></tr></thead><tbody>' + ''.join(finding_rows) + '</tbody></table></div>') if report['findings'] else ''}
    {findings_html}
  </section>

  <section class="card" id="auth-evidence">
    <h2>Authorization Protections and Code Evidence</h2>
    <p class="lead" style="margin-top:0">Authorization review requirements are written in the "Project Authorization Notes (filled in by user)" section of <code>.opencode/agents/endpoint-reviewer.md</code> and judged against repository code (no <code>authorization-rules.yaml</code>, no per-endpoint instructions). <code>pass</code> means protection is implemented in code and must cite repository, file, line numbers and verbatim evidence; <code>fail</code> means protection is missing and must be supported by a finding.</p>
    {auth_evidence_html}
  </section>

  <section class="card" id="limits">
    <h2>Limitations and Gaps</h2>
    <div class="callout"><ul>{limitations_html}</ul></div>
    <h3>Artifacts</h3>
    <div class="table-wrap"><table><thead><tr><th>Artifact</th><th>Path</th></tr></thead><tbody>{artifacts}</tbody></table></div>
  </section>

  <div class="footer">srr ontology v{report['ontology_version']} · report schema v{report['schema_version']} · deterministically generated by reviewctl, not manually edited</div>
</div>
</body>
</html>
"""
    return html_doc
