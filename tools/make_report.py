#!/usr/bin/env python3
"""Builds report.html (A4, two pages) from flags.csv. The wording is written by hand below; the chart is drawn from the flags."""
import sys, html
import pandas as pd

flags = pd.read_csv(sys.argv[1] if len(sys.argv) > 1 else "flags.csv", parse_dates=["start_utc", "end_utc"])
T0, T1 = pd.Timestamp("2025-03-01"), pd.Timestamp("2025-04-12")
RED, AMB, INK, GRN, MUTE = "#b5331b", "#c18a1a", "#1f2a33", "#3f6b52", "#7a8189"

# ------------------------------------------------------------------ timeline (what went wrong, when)
rows = [  # label, station, channel, kind
    ("S02", "pressure", "S02", "pressure_hpa"),
    ("S03", "temperature", "S03", "temp_c"),
    ("S04", "temperature, daytime", "S04", "temp_c"),
    ("S04", "rain gauge", "S04", "rain_mm"),
    ("S05", "humidity", "S05", "rh_pct"),
    ("S06", "clock (all readings)", "S06", "all"),
    ("S07", "wind speed", "S07", "wind_kmh"),
    ("S08", "records missing / repeated", "S08", "all"),
]
W, LBL, RH, TOP = 690, 178, 22, 26
span = (T1 - T0).total_seconds()
X = lambda t: LBL + (pd.Timestamp(t) - T0).total_seconds() / span * (W - LBL - 6)

svg = [f'<svg viewBox="0 0 {W} {TOP + RH * len(rows) + 8}" width="100%" role="img" aria-label="Timeline of faults by station">']
# week gridlines
for i, d in enumerate(pd.date_range("2025-03-03", "2025-04-07", freq="7D")):
    x = X(d)
    svg.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP - 6}" y2="{TOP + RH * len(rows)}" stroke="#d9d5cb" stroke-width=".8"/>')
    svg.append(f'<text x="{x + 3:.1f}" y="{TOP - 11}" font-size="9" fill="{MUTE}" font-family="Helvetica,Arial,sans-serif">{d:%-d %b}</text>')
for i, (st, label, s, ch) in enumerate(rows):
    y = TOP + i * RH
    svg.append(f'<text x="0" y="{y + 14}" font-size="10.5" fill="{INK}" font-family="Helvetica,Arial,sans-serif"><tspan font-weight="700">{st}</tspan> {html.escape(label)}</text>')
    svg.append(f'<rect x="{LBL}" y="{y + 6}" width="{W - LBL - 6}" height="8" fill="#ece8de"/>')
    sub = flags[(flags.station_id == s) & (flags.channel == ch) & (flags.action != "keep")]
    for _, r in sub.iterrows():
        if "metadata" in r.channel:
            continue
        colour = RED if r.action == "exclude" else AMB
        x0, x1 = X(r.start_utc), max(X(r.end_utc + pd.Timedelta(minutes=10)), X(r.start_utc) + 2.2)
        if s == "S04" and ch == "temp_c":                      # daytime only: striped
            svg.append(f'<rect x="{x0:.1f}" y="{y + 3}" width="{x1 - x0:.1f}" height="14" fill="url(#stripe)"/>')
        elif ch == "rain_mm" and r.action == "correct":
            svg.append(f'<rect x="{x0 - 1:.1f}" y="{y + 1}" width="3.4" height="18" fill="{AMB}"/>')
        else:
            svg.append(f'<rect x="{x0:.1f}" y="{y + 3}" width="{x1 - x0:.1f}" height="14" fill="{colour}"/>')
svg.insert(1, f'<defs><pattern id="stripe" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
              f'<rect width="5" height="5" fill="#f4e3df"/><rect width="2.4" height="5" fill="{RED}"/></pattern></defs>')
svg.append("</svg>")
timeline = "\n".join(svg)

# ------------------------------------------------------------------ traffic-light grid
G, F, O = "good", "fix", "out"
cols = ["Temperature", "Humidity", "Pressure", "Wind", "Rain", "Sunshine", "Timestamps"]
grid = {
    "S01 Saddle Ridge Hut": [(G, ""), (G, ""), (G, ""), (G, ""), (G, ""), (G, ""), (G, "")],
    "S02 North Mesa School": [(G, ""), (G, ""), (F, "−6.6 hPa after 21 Mar"), (G, ""), (G, ""), (G, ""), (G, "")],
    "S03 Valley Library": [(O, "4 error codes; flat 18–21 Mar"), (G, ""), (G, ""), (G, ""), (G, ""), (G, ""), (G, "")],
    "S04 Foothills Garden": [(O, "daytime, since 16 Mar"), (G, ""), (G, ""), (G, ""), (O, "29 Mar – 2 Apr"), (G, ""), (G, "")],
    "S05 Eastside Rec Centre": [(G, ""), (O, "7 – 11 Mar"), (G, ""), (G, ""), (G, ""), (G, ""), (G, "")],
    "S06 South Hills Fire Stn": [(G, ""), (G, ""), (G, ""), (G, ""), (G, ""), (G, ""), (F, "+6 h after 24 Mar")],
    "S07 Riverbend Farm": [(G, ""), (G, ""), (G, ""), (F, "×3.6 after 26 Mar"), (G, ""), (G, ""), (G, "")],
    "S08 Plains Grange Hall": [(O, "no data 16–18 Mar"), (O, "no data 16–18 Mar"), (O, "no data 16–18 Mar"), (O, "no data 16–18 Mar"), (O, "no data 16–18 Mar"), (O, "no data 16–18 Mar"), (F, "5 Apr is a copy")],
}
cell_cls = {G: "g", F: "f", O: "o"}
th = "".join(f"<th>{c}</th>" for c in cols)
body = ""
for name, cells in grid.items():
    sid, rest = name.split(" ", 1)
    tds = ""
    s8 = sid == "S08"
    for i, (k, txt) in enumerate(cells):
        if s8 and k == O and i > 0:
            continue
        span_ = ' colspan="6"' if (s8 and i == 0) else ""
        tds += f'<td class="{cell_cls[k]}"{span_}><span>{html.escape(txt) if txt else "&nbsp;"}</span></td>'
    body += f'<tr><th class="st"><b>{sid}</b> {rest}</th>{tds}</tr>'

counts = flags.action.value_counts().to_dict()

page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Ridgeline network health – Monday</title>
<style>
@page {{ size: A4; margin: 13mm 14mm 12mm; }}
:root {{ --ink:{INK}; --red:{RED}; --amb:{AMB}; --grn:{GRN}; --mute:{MUTE}; --paper:#fbf9f4; --rule:#cfc9bb; }}
* {{ box-sizing: border-box; }}
html {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
body {{ margin:0; background:#fff; color:var(--ink); font: 9.6pt/1.42 Charter,"Bitstream Charter","Iowan Old Style",Georgia,serif; }}
.page {{ width:182mm; margin:0 auto; position:relative; }}
.page + .page {{ page-break-before: always; }}
.sans {{ font-family: "Helvetica Neue",Helvetica,Arial,sans-serif; }}
.kicker {{ font: 700 7.4pt/1 "Helvetica Neue",Helvetica,Arial,sans-serif; letter-spacing:.14em; text-transform:uppercase; color:var(--mute); }}
h1 {{ font-size:23pt; line-height:1.05; margin:3mm 0 1.5mm; font-weight:700; letter-spacing:-.01em; }}
.dek {{ color:#4b5560; margin:0 0 5mm; font-size:10pt; }}
.rule {{ border:0; border-top:1.2pt solid var(--ink); margin:0 0 4mm; }}
h2 {{ font: 700 7.6pt/1 "Helvetica Neue",Helvetica,Arial,sans-serif; letter-spacing:.14em; text-transform:uppercase; margin:0 0 2mm; color:var(--red); }}
h3 {{ font-size:12.5pt; line-height:1.2; margin:0 0 1.8mm; }}
.ans {{ display:grid; grid-template-columns: 1fr 1fr; gap:7mm; padding-bottom:4.5mm; border-bottom:.6pt solid var(--rule); margin-bottom:4mm; }}
.ans p {{ margin:0 0 1.6mm; }}
.big {{ font-size:11.2pt; line-height:1.3; font-weight:700; margin-bottom:2mm !important; }}
ol.first {{ margin:1mm 0 0; padding-left:4.2mm; }}
ol.first li {{ margin-bottom:.9mm; }}
.num {{ font-family: ui-monospace,"DejaVu Sans Mono",Menlo,monospace; font-size:8.6pt; }}
table.grid {{ width:100%; border-collapse:separate; border-spacing:1.2pt; font-family:"Helvetica Neue",Helvetica,Arial,sans-serif; font-size:7.4pt; table-layout:fixed; }}
table.grid th {{ font-weight:600; text-align:left; color:#4b5560; padding:0 1mm 1mm; font-size:7pt; }}
table.grid th.st {{ color:var(--ink); font-size:8pt; padding:0 1.5mm 0 0; vertical-align:middle; white-space:nowrap; }}
table.grid td {{ height:10.2mm; padding:0 1.2mm; vertical-align:middle; line-height:1.15; }}
td.g {{ background:#e1ece4; color:#2f5442; }} td.g span::before {{ content:"OK"; font-weight:700; letter-spacing:.06em; font-size:6.4pt; }}
td.f {{ background:#f6e7bd; color:#6b4b00; font-weight:600; }}
td.o {{ background:#f2d3cb; color:#8a2512; font-weight:600; }}
.legend {{ font:7.2pt "Helvetica Neue",Helvetica,Arial,sans-serif; color:#4b5560; margin:2mm 0 0; display:flex; gap:5mm; flex-wrap:wrap; }}
.sw {{ display:inline-block; width:8px; height:8px; margin-right:1.6mm; vertical-align:-1px; }}
.foot {{ position:absolute; bottom:0; left:0; right:0; font:7pt "Helvetica Neue",Helvetica,Arial,sans-serif; color:var(--mute); border-top:.6pt solid var(--rule); padding-top:1.6mm; display:flex; justify-content:space-between; }}
.two {{ display:grid; grid-template-columns: 1fr 1fr; gap:7mm; }}
table.fix {{ width:100%; border-collapse:collapse; font-size:8.7pt; line-height:1.35; }}
table.fix td, table.fix th {{ text-align:left; vertical-align:top; padding:1.3mm 2mm 1.3mm 0; border-top:.5pt solid var(--rule); }}
table.fix th {{ font:700 6.8pt "Helvetica Neue",Helvetica,Arial,sans-serif; letter-spacing:.1em; text-transform:uppercase; color:var(--mute); border-top:0; padding-bottom:1mm; }}
table.fix td:first-child {{ font-family:"Helvetica Neue",Helvetica,Arial,sans-serif; font-weight:700; width:11mm; }}
.sure {{ font:600 6.8pt "Helvetica Neue",Helvetica,Arial,sans-serif; letter-spacing:.06em; text-transform:uppercase; white-space:nowrap; }}
.hi {{ color:var(--grn); }} .mid {{ color:var(--amb); }}
.small {{ font-size:8.6pt; }} .small p {{ margin:0 0 1.6mm; }}
ul.tight {{ margin:0; padding-left:4mm; }} ul.tight li {{ margin-bottom:1.3mm; }}
.note {{ background:var(--paper); border-left:2.4pt solid var(--ink); padding:2.4mm 3.5mm; margin-top:4mm; font-size:9pt; }}
</style></head>
<body>

<section class="page" style="height:271mm">
  <div class="kicker">Ridgeline Schools Weather Network &nbsp;·&nbsp; health check &nbsp;·&nbsp; readings 1 Mar – 11 Apr 2025</div>
  <h1>Seven stations are fine to use.<br>One needs a visit.</h1>
  <p class="dek">Every station can go into the spring summary. Five of them need a correction made at a desk, a few short stretches must be left out, and one fault can only be fixed on site.</p>
  <hr class="rule">

  <div class="ans">
    <div>
      <h2>Monday decision 1</h2>
      <h3>Which data is good enough for the summary?</h3>
      <p class="big">All eight stations, once the corrections below are made. Leave short gaps empty; do not fill them in.</p>
      <p>Pressure at <b>S02</b>, the clock at <b>S06</b> and wind at <b>S07</b> are wrong in a steady, predictable way, so we can put them right (page 2). Humidity at <b>S05</b>, temperature at <b>S03</b> and a day and a half at <b>S08</b> are simply missing or meaningless, and are left out.</p>
      <p>The one set we cannot repair from the office is <b>S04’s daytime temperature since 16 March</b>. Use its night-time values; leave its daytime ones out.</p>
    </div>
    <div>
      <h2>Monday decision 2</h2>
      <h3>Where does the technician go? <span style="color:var(--red)">S04, Foothills Community Garden.</span></h3>
      <p>Its thermometer reads too warm whenever the sun is on it, and the error keeps growing. On bright afternoons it was about <span class="num">+0.2 °C</span> before the fence was painted on 15 March, <span class="num">+1.6</span> in late March, <span class="num">+2.3</span> in early April and <span class="num">+4.7 °C</span> by 8–11 April. At night it is correct. The numbers look ordinary, so nobody noticed, and temperature is the headline of a climate summary.</p>
      <p style="margin-bottom:1mm"><b>First thing to check on the day:</b></p>
      <ol class="first">
        <li>Arrive about <b>1 pm local time</b> on a sunny day. The sun is highest at <span class="num">19:08 UTC</span> and the error is biggest then.</li>
        <li>Hold a hand thermometer in the shade beside the shield for ten minutes and compare. Then look at the shield’s slats: is paint blocking the air?</li>
        <li>If time is left, check the rain funnel is still clear.</li>
      </ol>
    </div>
  </div>

  <div class="kicker" style="margin-bottom:2.4mm">Station by measurement</div>
  <table class="grid"><colgroup><col style="width:41mm">{"<col>"*7}</colgroup><thead><tr><th></th>{th}</tr></thead><tbody>{body}</tbody></table>
  <div class="legend">
    <span><i class="sw" style="background:#e1ece4"></i>OK: use as it is</span>
    <span><i class="sw" style="background:#f6e7bd"></i>Correct at a desk, then use</span>
    <span><i class="sw" style="background:#f2d3cb"></i>Leave this period out</span>
  </div>

  <div class="note">
    <b>Why S04 and not S03?</b> S03’s temperature probe also fails (four error codes and one flat stretch of three days), but its faults are loud: the bad readings are obvious and removable, and we lose a few days at most. S04’s fault is quiet. It puts believable but wrong numbers into the summary, and it grows as the sun gets stronger. Quiet faults go first.
  </div>

  <div class="foot"><span>Times are UTC; local mountain time is 6 hours earlier. Details for every flag are in flags.csv.</span><span>1 / 2</span></div>
</section>

<section class="page" style="height:271mm">
  <div class="kicker">Page 2 &nbsp;·&nbsp; the detail behind the page-1 answers</div>
  <h1 style="font-size:17pt;margin-top:2mm">What went wrong, and when</h1>
  <hr class="rule" style="margin-bottom:2mm">
  {timeline}
  <div class="legend" style="margin:1mm 0 4mm">
    <span><i class="sw" style="background:{RED}"></i>leave out</span>
    <span><i class="sw" style="background:{AMB}"></i>correct, then use (runs to the end of the record)</span>
    <span><i class="sw" style="background:repeating-linear-gradient(45deg,{RED} 0 2px,#f4e3df 2px 4px)"></i>daytime only</span>
    <span>S03: the thin marks are single error codes (−40 and 85)</span>
  </div>

  <div class="kicker" style="margin-bottom:1.5mm">Five corrections to make at a desk</div>
  <table class="fix">
    <tr><th></th><th>What happened</th><th>What to do</th><th>How sure</th></tr>
    <tr><td>S02</td><td>Volunteers swapped the pressure board on 21 Mar (about 11 am local). The new one reads high; the old one was right, which we can tell because its readings match every other station once adjusted for height.</td><td>Subtract <span class="num">6.6 hPa</span> from every reading after 21 Mar 17:20.</td><td><span class="sure hi">Jump: certain</span><br><span class="sure mid">Constant: likely</span></td></tr>
    <tr><td>S06</td><td>After the battery swap on 24 Mar the clock runs on local time, six hours behind true time. 435 GPS checks agree on exactly six hours.</td><td>Add <span class="num">6 hours</span> to every timestamp after 24 Mar 10:10 (as logged). The two stretches then join without a gap.</td><td><span class="sure hi">Certain</span></td></tr>
    <tr><td>S07</td><td>The new anemometer (26 Mar) reads about a quarter of the true wind. The factor, <span class="num">0.28</span>, is one over 3.6, which is the km/h to m/s conversion: the new unit appears to report m/s into a km/h column.</td><td>Multiply readings after 26 Mar 15:40 by <span class="num">3.6</span>. Set the unit on the logger when convenient.</td><td><span class="sure hi">Scale: certain</span><br><span class="sure mid">Cause: likely</span></td></tr>
    <tr><td>S08</td><td>No data from 16 Mar 14:00 to 18 Mar 01:30 (36 hours; the logger never filled it in, so nothing can be recovered). Separately, 5 April appears twice, identical to the last digit.</td><td>Leave the gap empty. Delete the second copy of 5 April.</td><td><span class="sure hi">Certain</span></td></tr>
    <tr><td>S05</td><td>The install sheet puts the station at latitude <span class="num">39.57</span>; its GPS receiver, over 980 good fixes, says <span class="num">39.754</span>. Two digits swapped; the error is 20 km.</td><td>Correct stations.csv to the GPS value.</td><td><span class="sure hi">Certain</span></td></tr>
  </table>

  <div class="two" style="margin-top:4.5mm">
    <div class="small">
      <div class="kicker" style="margin-bottom:1.6mm">Leave out, do not fill in</div>
      <ul class="tight">
        <li><b>S03 temperature.</b> Four readings of −40 or 85 °C (error codes from a probe that dropped out), and a frozen <span class="num">6.5 °C</span> from 18 Mar 06:00 to 21 Mar 14:00 while its other sensors kept moving.</li>
        <li><b>S05 humidity</b>, 7 Mar 12:10 to 11 Mar 00:00. Stuck at 100–105 %, which is impossible, with no daily dry-out. The children’s note on 10 Mar describes it.</li>
        <li><b>S04 rain</b>, 29 Mar to 2 Apr. The funnel was blocked, so the gauge showed zero through the biggest storm of the period. When cleaned it released <span class="num">33.4 mm</span> in half an hour; the other stations averaged <span class="num">32.5 mm</span> over that storm. Use that as the storm total, never as a daily or hourly figure.</li>
        <li><b>S04 daytime temperature</b>, 16 Mar onward (page 1).</li>
      </ul>
    </div>
    <div class="small">
      <div class="kicker" style="margin-bottom:1.6mm">Looks wrong but is real: keep</div>
      <ul class="tight">
        <li><b>14 Mar pressure low.</b> All stations fall together; S01 touches 683 hPa, normal for 2,900 m in a storm.</li>
        <li><b>4 Mar wind storm</b>, seen at nearly every station.</li>
        <li><b>30 Mar humidity at 100 %</b> (S05, S06 and others). Several stations hit saturation in the same spell and dry out normally afterwards.</li>
        <li><b>14 Mar heavy shower</b> (1 mm in ten minutes), recorded at several stations at once.</li>
        <li><b>The hot dry spell of 9–11 Apr.</b></li>
      </ul>
      <div class="kicker" style="margin:3mm 0 1.4mm">Not logged, but real</div>
      <p style="margin:0">Nobody wrote down the S03 probe faults (its notes say “all good” on 9 Apr), the S04 sunshine error, the S05 humidity fault or the S05 coordinates. The checker found them from the data.</p>
    </div>
  </div>

  <div class="foot"><span>Produced by check.py from the data pack; every row above traces to a line in flags.csv.</span><span>2 / 2</span></div>
</section>
</body></html>"""
open("report.html", "w").write(page)
print("report.html written")
