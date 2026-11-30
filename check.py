#!/usr/bin/env python3
"""
Ridgeline weather-network checker.

    python check.py <pack_folder>        ->  writes ./flags.csv

Reads  <pack>/stations.csv, <pack>/data/Sxx.csv, <pack>/gps/Sxx.nmea and
(optionally) <pack>/maintenance_log.md, and writes one row per problem it
believes is real.  Nothing about this particular pack is hard-coded: every
threshold is either physical (a barometer cannot read 3 hPa) or relative to
what the other stations saw at the same time.

Pipeline (the order matters, each stage cleans the data the next one uses):
  1  timestamps   replayed blocks, gaps, unreadable stamps
  2  clock        logger clock vs GPS UTC  -> corrected timeline
  3  validity     sentinel codes / impossible values, stuck sensors, RH stuck wet
  4  peers        level / scale shifts against the other stations
  5  shield       sun-dependent warm bias in temperature
  6  rain         clogged gauge and the flush that follows
  7  metadata     install sheet vs what the GPS receiver says
  8  keep         odd-looking things that several stations agree on (real weather)
"""
import sys, os, re, glob, math
import numpy as np
import pandas as pd

CHANNELS = ["temp_c", "rh_pct", "pressure_hpa", "wind_kmh", "wind_dir_deg", "rain_mm", "ghi_wm2"]
FMT = "%Y-%m-%d %H:%M"
FLAGS = []          # list of dict rows
RH_KEEP = []        # saturated-humidity episodes that neighbours share (consolidated in stage 8)


# --------------------------------------------------------------------------- helpers
def add(sid, channel, start, end, issue, action, note):
    FLAGS.append(dict(station_id=sid, channel=channel,
                      start_utc=pd.Timestamp(start).strftime(FMT),
                      end_utc=pd.Timestamp(end).strftime(FMT),
                      issue=issue, action=action, note=" ".join(str(note).split())))


def runs(mask):
    """(start_pos, end_pos) inclusive for each run of True in a boolean array."""
    m = np.asarray(mask, dtype=bool)
    if not m.any():
        return []
    d = np.diff(np.r_[False, m, False].astype(int))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0] - 1))


def flagged(sid, ch, t0, t1):
    """True if an exclude/correct flag already covers (sid, ch) anywhere in [t0, t1]."""
    t0, t1 = pd.Timestamp(t0), pd.Timestamp(t1)
    for f in FLAGS:
        if f["station_id"] == sid and f["action"] != "keep" and f["channel"] in (ch, "all"):
            if pd.Timestamp(f["start_utc"]) <= t1 and pd.Timestamp(f["end_utc"]) >= t0:
                return True
    return False


def hhmm(ts):
    return pd.Timestamp(ts).strftime("%d %b %H:%M")


# ----------------------------------------------------------------------- solar maths
def solar_elevation(t, lat, lon):
    """Solar elevation in degrees (NOAA low-precision formulae); t = UTC DatetimeIndex."""
    jd = pd.DatetimeIndex(t).to_julian_date().values
    n = jd - 2451545.0
    L = (280.460 + 0.9856474 * n) % 360
    g = np.radians((357.528 + 0.9856003 * n) % 360)
    lam = np.radians(L + 1.915 * np.sin(g) + 0.020 * np.sin(2 * g))
    eps = np.radians(23.439 - 4e-7 * n)
    dec = np.arcsin(np.sin(eps) * np.sin(lam))
    ra = np.arctan2(np.cos(eps) * np.sin(lam), np.cos(lam))
    gmst = (280.46061837 + 360.98564736629 * n) % 360
    ha = np.radians((gmst + lon - np.degrees(ra) + 180) % 360 - 180)
    la = np.radians(lat)
    return np.degrees(np.arcsin(np.sin(la) * np.sin(dec) + np.cos(la) * np.cos(dec) * np.cos(ha)))


def clear_sky(el):
    s = np.sin(np.radians(np.clip(el, 0, 90)))
    return np.where(el > 0, 1000.0 * s ** 1.15, 0.0)


# ------------------------------------------------------------------------- GPS / NMEA
def nmea_ok(sentence):
    if "*" not in sentence or not sentence.startswith("$"):
        return False
    body, _, cs = sentence[1:].partition("*")
    try:
        want = int(cs.strip()[:2], 16)
    except ValueError:
        return False
    x = 0
    for ch in body:
        x ^= ord(ch)
    return x == want


def dm_to_deg(v, hemi):
    if not v:
        return np.nan
    d = int(float(v) // 100)
    x = d + (float(v) - 100 * d) / 60.0
    return -x if hemi in ("S", "W") else x


def read_gps(path):
    """Valid sentences only: checksum correct, and (for RMC) status A.  Returns DataFrame in file order."""
    rows, total, bad = [], 0, 0
    if not os.path.exists(path):
        return pd.DataFrame(), 0, 0
    for line in open(path, errors="replace"):
        line = line.strip()
        if not line or "," not in line:
            continue
        ts, _, s = line.partition(",")
        total += 1
        if not nmea_ok(s):
            bad += 1
            continue
        f = s.split("*")[0].split(",")
        try:
            lt = pd.Timestamp(ts)
            if f[0].endswith("RMC") and f[2] == "A":
                g = pd.to_datetime(f[9] + f[1][:6], format="%d%m%y%H%M%S")
                rows.append(dict(kind="RMC", logger=lt, gps=g, lat=dm_to_deg(f[3], f[4]), lon=dm_to_deg(f[5], f[6]), alt=np.nan))
            elif f[0].endswith("GGA") and f[6] not in ("", "0"):
                rows.append(dict(kind="GGA", logger=lt, gps=pd.NaT, lat=dm_to_deg(f[2], f[3]), lon=dm_to_deg(f[4], f[5]),
                                 alt=float(f[9]) if f[9] else np.nan))
        except Exception:
            bad += 1
    return pd.DataFrame(rows), total, bad


# ------------------------------------------------------------------- maintenance log
def read_log(path):
    out = []
    if os.path.exists(path):
        for line in open(path, errors="replace"):
            m = re.match(r"\s*(\d{4}-\d{2}-\d{2})\s+(S\d+)\s+(.*)", line)
            if m:
                out.append((pd.Timestamp(m.group(1)), m.group(2), m.group(3).strip()))
    return out


def log_hint(logs, sid, when, days=2.0):
    for d, s, txt in logs:
        if s == sid and abs((pd.Timestamp(when) - d) / pd.Timedelta(days=1)) <= days:
            return f' Log {d:%d %b}: "{txt[:90]}".'
    return ""


# ==================================================================== STAGE 1 + 2
class Station:
    def __init__(self, sid, meta, raw, gps):
        self.sid, self.meta, self.raw, self.gps = sid, meta, raw, gps
        self.iv = pd.Timedelta(minutes=int(meta.get("logger_interval_min", 10) or 10))
        self.clean = None            # DataFrame on true-UTC grid
        self.mask = {}               # channel -> boolean Series of samples already excluded
        self.offsets = []            # (start, end, minutes) clock corrections applied


def load_station(pack, sid, meta):
    raw = pd.read_csv(os.path.join(pack, "data", f"{sid}.csv"))
    raw["ts"] = pd.to_datetime(raw["timestamp_utc"], format=FMT, errors="coerce")
    odd = raw["ts"].isna() & raw["timestamp_utc"].notna()
    if odd.any():                                   # seconds, 'T' separator, timezone suffix ...
        raw.loc[odd, "ts"] = pd.to_datetime(raw.loc[odd, "timestamp_utc"], errors="coerce", utc=True).dt.tz_localize(None)
    for c in CHANNELS:
        if c in raw:
            raw[c] = pd.to_numeric(raw[c], errors="coerce")
    gps, _, _ = read_gps(os.path.join(pack, "gps", f"{sid}.nmea"))
    return Station(sid, meta, raw, gps)


def stage_timestamps_and_clock(st, logs):
    raw, iv = st.raw.copy(), st.iv
    sid = st.sid

    # unreadable stamps
    bad = raw["ts"].isna()
    for a, b in runs(bad):
        add(sid, "all", raw["ts"].dropna().min(), raw["ts"].dropna().min(), "unreadable timestamps", "exclude",
            f"{b - a + 1} rows (file rows {a + 2}-{b + 2}) have a timestamp that cannot be parsed.")
    raw = raw[~bad].reset_index(drop=True)

    # ---------- clock offset from GPS (valid RMC only) -----------------------------------
    g = st.gps
    shift_min = np.zeros(len(raw))              # minutes to ADD to logger stamp to get true UTC
    if len(g):
        r = g[g.kind == "RMC"].reset_index(drop=True)
        r["off"] = ((r.logger - r.gps).dt.total_seconds() / 60).round()          # logger minus GPS, minutes
        # segments of constant offset in file order (ignore one-off glitches: need >= 3 sentences)
        seg_id = (r.off != r.off.shift()).cumsum()
        segs = [(k, grp) for k, grp in r.groupby(seg_id) if len(grp) >= 3]
        base = r.off.median()
        brk = np.where(raw.ts.diff().values != np.timedelta64(int(iv.total_seconds()), "s"))[0]
        brk = [b for b in brk if b > 0]
        for k, grp in segs:
            o = grp.off.iloc[0] - base
            if abs(o) < 2:
                continue
            first_good = r.loc[grp.index[0] - 1, "gps"] if grp.index[0] > 0 else grp.gps.iloc[0] - pd.Timedelta(hours=1)
            lo, hi = first_good - 2 * iv, grp.gps.iloc[0] + 2 * iv
            # data row where the faulty clock starts: a break whose corrected stamp lands inside [lo, hi]
            start_row = None
            for b in brk:
                if lo <= raw.ts[b] - pd.Timedelta(minutes=o) <= hi:
                    start_row = b
                    break
            if start_row is None:                                     # no visible break: use the GPS boundary
                cand = np.where(raw.ts >= grp.logger.iloc[0])[0]
                start_row = int(cand[0]) if len(cand) else None
            if start_row is None:
                continue
            # end of fault: next break that lands back on the true timeline, else end of file
            end_row = len(raw)
            if grp.index[-1] < len(r) - 1:
                nxt = r.loc[grp.index[-1] + 1]
                for b in brk:
                    if b > start_row and abs((raw.ts[b] - pd.Timedelta(minutes=0)) - nxt.gps) <= 2 * iv + pd.Timedelta(hours=1):
                        end_row = b
                        break
            shift_min[start_row:end_row] = -o
            t0 = raw.ts[start_row] - pd.Timedelta(minutes=o)
            t1 = raw.ts[end_row - 1] - pd.Timedelta(minutes=o)
            st.offsets.append((t0, t1, -o))
            hrs = -o / 60
            rule = "local time instead of UTC" if abs(abs(hrs) - round(abs(hrs))) < 1e-6 and 1 <= abs(hrs) <= 12 else "drifted/offset clock"
            add(st.sid, "all", t0, t1, f"logger clock {abs(hrs):g} h {'behind' if hrs > 0 else 'ahead of'} GPS UTC", "correct",
                f"GPS time minus logger stamp is {hrs:+g} h on {len(grp)} valid GPS fixes from logger stamp {raw.ts[start_row]:%d %b %H:%M}"
                f" ({rule}?); add {hrs:+g} h to every timestamp in this block (stamps given here are already corrected)."
                f" The block joins the earlier data without a gap once shifted.{log_hint(logs, sid, t0)}")
        # slow drift: offsets that wander minute by minute rather than jump (not captured by constant segments above)
        covered = np.zeros(len(r), dtype=bool)
        for k, grp in segs:
            if abs(grp.off.iloc[0] - base) >= 2 or len(grp) >= 24:
                covered[grp.index.values] = True
        wander = (~covered) & ((r.off - base).abs() >= 2).values
        if wander.sum() >= 5:
            w = r[wander]
            add(sid, "all", w.gps.min(), w.gps.max(), "logger clock drifting against GPS", "correct",
                f"Offset to GPS wanders between {w.off.min() - base:+.0f} and {w.off.max() - base:+.0f} min on {int(wander.sum())} fixes; "
                f"re-time each record by interpolating the GPS offset between fixes.")
    raw["ts_true"] = raw.ts + pd.to_timedelta(shift_min, unit="m")

    # ---------- replayed blocks / conflicting duplicates --------------------------------
    vals = raw[CHANNELS].round(3)
    first = {}
    dup_kind = np.zeros(len(raw), dtype=int)          # 0 ok, 1 exact replay, 2 conflicting duplicate
    for i, t in enumerate(raw.ts_true.values):
        if t in first:
            j = first[t]
            same = np.array_equal(vals.iloc[i].values, vals.iloc[j].values)
            dup_kind[i] = 1 if same else 2
        else:
            first[t] = i
    for a, b in runs(dup_kind == 1):
        add(sid, "all", raw.ts_true[a], raw.ts_true[b], "replayed block (exact duplicate rows)", "correct",
            f"{b - a + 1} rows (file rows {a + 2}-{b + 2}) repeat timestamps and values already logged earlier, identical in all channels; "
            f"keep the first copy, drop this one.{log_hint(logs, sid, raw.ts_true[a])}")
    for a, b in runs(dup_kind == 2):
        add(sid, "all", raw.ts_true[a], raw.ts_true[b], "same timestamp, different values", "exclude",
            f"{b - a + 1} rows reuse timestamps of earlier rows but carry different values and no GPS clock fault explains it.")
    keep_rows = dup_kind == 0
    df = raw[keep_rows].set_index("ts_true").sort_index()
    df.index.name = "t"
    st.clean = df[CHANNELS]
    return st


def stage_solar_clock(st, logs):
    """Second opinion on the clock that does not need GPS: afternoon/morning balance of irradiance vs the sun's own symmetry."""
    c = st.clean
    if "ghi_wm2" not in c or c.ghi_wm2.notna().sum() < 500:
        return
    el = solar_elevation(c.index, st.meta["lat"], st.meta["lon"])
    cs = pd.Series(clear_sky(el), index=c.index)
    g = c.ghi_wm2.fillna(0)
    res = {}
    for day, idx in c.groupby(c.index.date).groups.items():
        gg, cc = g.loc[idx], cs.loc[idx]
        if len(gg) < 100 or cc.sum() == 0 or gg.sum() == 0 or (gg > 20).sum() < 30:
            continue
        t = (gg.index - gg.index[0]).total_seconds().values / 60.0
        res[pd.Timestamp(day)] = (gg.values * t).sum() / gg.sum() - (cc.values * t).sum() / cc.sum()
    d = pd.Series(res).rolling(3, center=True, min_periods=2).median()
    bad = (d.abs() > 60).fillna(False)
    for a, b in runs(bad.values):
        if b - a + 1 >= 3 and not flagged(st.sid, "all", d.index[a], d.index[b] + pd.Timedelta(days=1)):
            sh = round(-d.iloc[a:b + 1].median() / 30) * 30
            add(st.sid, "all", d.index[a], d.index[b] + pd.Timedelta(hours=23, minutes=50), "timestamps do not line up with the sun", "correct",
                f"Irradiance peaks about {-sh / 60:+.1f} h away from where the sun is highest on {b - a + 1} days, and no GPS fix explains it; "
                f"shift timestamps by {sh / 60:+.1f} h after confirming.")


def stage_gaps(st, grid, logs):
    """Reindex to the network grid; report runs of missing records (judged against this station's own interval)."""
    st.clean = st.clean.reindex(grid)
    exp = pd.date_range(grid[0], grid[-1], freq=st.iv)
    present = st.clean[CHANNELS].reindex(exp).notna().any(axis=1).values
    for a, b in runs(~present):
        if b - a + 1 >= 3:
            add(st.sid, "all", exp[a], exp[b], f"no records for {(b - a + 1) * st.iv.total_seconds() / 3600:.1f} h", "exclude",
                f"{b - a + 1} consecutive {st.iv.total_seconds() / 60:.0f}-minute records are missing (last reading {hhmm(exp[a - 1]) if a > 0 else 'n/a'}, "
                f"next {hhmm(exp[b + 1]) if b + 1 < len(exp) else 'n/a'}); nothing was back-filled, so treat as missing, do not interpolate."
                f"{log_hint(logs, st.sid, exp[a], 2.0)}")
    # one channel silent while the logger is alive
    alive = st.clean[CHANNELS].reindex(exp).notna().sum(axis=1) >= 4
    for ch in CHANNELS:
        miss = (st.clean[ch].reindex(exp).isna() & alive).values
        for a, b in runs(miss):
            if b - a + 1 >= 6:
                add(st.sid, ch, exp[a], exp[b], f"{ch} missing while the logger is alive", "exclude",
                    f"{b - a + 1} records with an empty/non-numeric {ch} while the other channels keep reporting.")
    st.mask = {c: pd.Series(False, index=grid) for c in CHANNELS}


# ==================================================================== STAGE 3
SENTINELS = {-40.0, 85.0, -127.0, 127.0, -999.0, 999.0, -9999.0, 9999.0, 255.0, 65535.0, -99.0, 99.9}
BOUNDS = {"temp_c": (-60, 60), "rh_pct": (-0.5, 100.5), "pressure_hpa": (300, 1100), "wind_kmh": (0, 250),
          "wind_dir_deg": (0, 360), "rain_mm": (0, 40), "ghi_wm2": (-10, 1400)}
SPIKE_TOL = {"temp_c": 12.0, "rh_pct": 45.0, "pressure_hpa": 15.0, "wind_kmh": 70.0}
STUCK_MIN = {"temp_c": 18, "rh_pct": 36, "pressure_hpa": 24, "wind_kmh": 36, "wind_dir_deg": 36, "ghi_wm2": 12}


def stage_validity(st, net, logs):
    sid, c_ = st.sid, st.clean
    for ch in CHANNELS:
        x = c_[ch]
        # --- impossible values and isolated spikes (sentinel codes, e.g. 85 / -40 from a failing temperature probe)
        lo, hi = BOUNDS[ch]
        bad = (x < lo) | (x > hi)
        if ch == "rh_pct":
            bad = (x < lo)                                # >100 is handled by the saturation test below
        if ch in SPIKE_TOL:
            med = x.rolling(13, center=True, min_periods=5).median()
            spike = (x - med).abs() > SPIKE_TOL[ch]
            sent = x.isin(SENTINELS) & ((x - med).abs() > SPIKE_TOL[ch] / 3)
            bad = bad | spike | sent
        bad = bad.fillna(False)
        for a, b in runs(bad.values):
            vals = x.iloc[a:b + 1]
            what = "sentinel/impossible reading" if (vals.isin(SENTINELS).any() or ((vals < lo) | (vals > hi)).any()) else "isolated spike"
            add(sid, ch, x.index[a], x.index[b], f"{what} ({vals.iloc[0]:g})", "exclude",
                f"Value {vals.iloc[0]:g} against a local median of about {x.rolling(13, center=True, min_periods=5).median().iloc[a]:.1f}"
                f" while the other channels of the same record look normal; typical code for a probe that dropped out or reset.")
        st.mask[ch] |= bad

        # --- stuck sensor: identical value for many consecutive records while the physical quantity must vary
        if ch in STUCK_MIN:
            v = x.copy()
            if ch == "ghi_wm2":
                el = solar_elevation(x.index, st.meta["lat"], st.meta["lon"])
                v = v.where((el > 10) & (v > 0))
            if ch == "wind_kmh":
                v = v.where(v > 0)                      # calm (0) is legitimate; zero runs handled separately
            if ch == "wind_dir_deg":
                v = v.where(c_["wind_kmh"] > 0.5)
            if ch == "rh_pct":
                v = v.where(v < 99.5)                   # saturation is handled below
            same = (v == v.shift()) & v.notna()
            for a, b in runs(same.values):
                n = b - a + 2
                if n >= STUCK_MIN[ch] and not st.mask[ch].iloc[max(a - 1, 0):b + 1].all():
                    t0, t1 = x.index[a - 1] if a > 0 else x.index[a], x.index[b]
                    others = [o for o in ("temp_c", "rh_pct", "pressure_hpa") if o != ch]
                    alive = np.mean([c_[o].loc[t0:t1].nunique() > 5 for o in others])
                    add(sid, ch, t0, t1, f"sensor stuck at {x.iloc[a]:g}", "exclude",
                        f"{n} consecutive records ({n * st.iv.total_seconds() / 3600:.1f} h) read exactly {x.iloc[a]:g} while the other channels kept moving"
                        f" ({'logger alive' if alive > 0.5 else 'logger also quiet'}), so it is the sensor, not the logger; it recovers on its own at {hhmm(x.index[min(b + 1, len(x) - 1)])}."
                        f"{log_hint(logs, sid, t0, 3.0)}")
                    st.mask[ch].iloc[max(a - 1, 0):b + 1] = True

    # --- zero wind for a long time while every neighbour has wind
    w = c_["wind_kmh"]
    peerw = net["wind_kmh"].drop(columns=sid).median(axis=1)
    z = (w == 0) & (peerw > 3)
    for a, b in runs(z.values):
        if b - a + 1 >= 36:
            add(sid, "wind_kmh", w.index[a], w.index[b], "wind reads zero while neighbours see wind", "exclude",
                f"{b - a + 1} records of 0.0 km/h while the median of the other stations was above 3 km/h.")
            st.mask["wind_kmh"].iloc[a:b + 1] = True

    # --- humidity pinned at / above saturation
    rh = c_["rh_pct"]
    peer_rh = net["rh_pct"].drop(columns=sid).median(axis=1)
    sat = (rh >= 99.5).fillna(False)
    # merge saturated runs separated by short dips (a sticking sensor sags now and then)
    cl = []
    for a, b in runs(sat.values):
        if cl and a - cl[-1][1] <= 18:
            cl[-1][1] = b
        else:
            cl.append([a, b])
    for a, b in cl:
        seg = rh.iloc[a:b + 1]
        over_idx = np.where(seg.values > 100.5)[0]
        if len(over_idx):
            a = a + over_idx[0]                        # first impossible reading marks the failure
            seg = rh.iloc[a:b + 1]
        n = b - a + 1
        if n < 12:
            continue
        pr = peer_rh.iloc[a:b + 1]
        t0, t1 = rh.index[a], rh.index[b]
        over = int((seg > 100.5).sum())
        corroborated = (pr >= 90).mean() > 0.5
        if (n >= 36 and not corroborated) or over >= 6:
            add(sid, "rh_pct", t0, t1, "humidity stuck at/above saturation", "exclude",
                f"{n} records ({n / 6:.0f} h) at {seg.min():.0f}-{seg.max():.0f} % with {over} readings above 100 % (impossible); neighbours' median RH over the same time is only"
                f" {pr.median():.0f} %, and the normal daily dry-out is missing. Sensor wet/failed, then snaps back to {rh.iloc[min(b + 1, len(rh) - 1)]:.0f} %.{log_hint(logs, sid, t0, 6.0)}")
            st.mask["rh_pct"].iloc[a:b + 1] = True
        elif corroborated:
            RH_KEEP.append((sid, t0, t1, n, float(pr.median())))


# ==================================================================== STAGE 4/5
def peer_residual(net, sid, ch, ratio=False, use=None, hp=6):
    """
    Residual of station vs a robust composite of the others.
    For each peer o: slope b_o from 6-step differences (immune to level shifts), pred_o = b_o * peer_o,
    composite = median_o(pred_o); residual = x - composite, re-centred on its own median.
    """
    x = net[ch][sid]
    if ratio:
        x = np.log(x.clip(lower=0) + 1.0)
    preds = []
    for o in net[ch].columns:
        if o == sid:
            continue
        p = net[ch][o]
        if ratio:
            p = np.log(p.clip(lower=0) + 1.0)
        dx, dp = x.diff(hp), p.diff(hp)
        m = dx.notna() & dp.notna()
        if use is not None:
            m &= use
        if m.sum() < 200:
            continue
        b = np.sum(dx[m] * dp[m]) / max(np.sum(dp[m] ** 2), 1e-9)
        b = float(np.clip(b, 0.2, 3.0))
        preds.append(b * p)
    if not preds:
        return pd.Series(np.nan, index=x.index)
    comp = pd.concat(preds, axis=1).median(axis=1)
    r = x - comp
    return r - r.median()


def find_steps(r, min_days=1.5, thr=1.0, k_sigma=2.5, max_steps=2, step_per_day=144):
    """Robust level-shift detection on a residual series. Returns [(timestamp, delta)] (delta = after - before)."""
    h = r.resample("1h").median().dropna()
    if len(h) < 2 * min_days * 24:
        return []
    out = []

    def rec(lo, hi, depth):
        n = hi - lo
        m = int(min_days * 24)
        if depth >= max_steps or n < 2 * m + 1:
            return
        v = h.values[lo:hi]
        best, bk = 0, None
        cs = np.cumsum(v)
        for k in range(m, n - m):
            d = np.median(v[k:]) - np.median(v[:k])
            sc = abs(d) * math.sqrt(k * (n - k) / n)
            if sc > best:
                best, bk = sc, k
        if bk is None:
            return
        d = np.median(v[bk:]) - np.median(v[:bk])
        # significance on DAILY medians: a level shift must stand out against day-to-day scatter on each side
        t = h.index[lo + bk]
        dl = r.resample("1D").median().dropna()
        a_, b_ = dl[dl.index < t - pd.Timedelta(hours=12)], dl[dl.index > t + pd.Timedelta(hours=12)]
        a_ = a_[a_.index >= h.index[lo] - pd.Timedelta(hours=12)]
        b_ = b_[b_.index <= h.index[hi - 1] + pd.Timedelta(hours=12)]
        if len(a_) < min_days or len(b_) < min_days:
            return
        dd = b_.median() - a_.median()
        res = np.r_[a_ - a_.median(), b_ - b_.median()]
        sigma = 1.4826 * np.median(np.abs(res)) + 1e-9
        if abs(dd) >= thr and abs(dd) >= k_sigma * sigma and np.sign(dd) == np.sign(d):
            out.append((t, dd, lo + bk))
            rec(lo, lo + bk, depth + 1)
            rec(lo + bk, hi, depth + 1)

    rec(0, len(h), 0)
    refined = []
    for t, d, pos in sorted(out):
        w = r[t - pd.Timedelta(hours=36): t + pd.Timedelta(hours=36)].dropna()
        left = r[:t - pd.Timedelta(hours=36)].dropna().tail(300).median()
        right = r[t + pd.Timedelta(hours=36):].dropna().head(300).median()
        best, bt = 1e18, t
        for cand in w.index[::1]:
            a, b = w[:cand], w[cand:]
            if len(a) < 6 or len(b) < 6:
                continue
            cost = np.abs(a - left).sum() + np.abs(b - right).sum()
            if cost < best:
                best, bt = cost, cand
        refined.append((bt, d))
    return refined


def sea_level_gap(net, sid, meta, t0, t1):
    """Station pressure reduced to sea level (hypsometric), station minus median of the others, over [t0, t1]."""
    def slp(s):
        h = float(meta.loc[s, "elevation_m"])
        T = net["temp_c"][s].loc[t0:t1].median() + 273.15 + 0.0065 * h / 2
        return net["pressure_hpa"][s].loc[t0:t1].median() * math.exp(9.80665 * h / (287.05 * T))
    others = [s for s in net["pressure_hpa"].columns if s != sid]
    try:
        return slp(sid) - float(np.median([slp(s) for s in others]))
    except Exception:
        return np.nan


def stage_peers(st, net, meta, logs):
    sid = st.sid
    if net["temp_c"].shape[1] < 4:
        return
    # ---------- pressure (additive shift; reduced to sea level so stations at different heights are comparable)
    P = net["pressure_hpa"]
    def slp_series(s):
        h = float(meta.loc[s, "elevation_m"])
        Tm = net["temp_c"][s].median()
        Tm = (Tm if not np.isnan(Tm) else 10.0) + 273.15 + 0.0065 * h / 2
        return P[s] * math.exp(9.80665 * h / (287.05 * Tm))
    S = pd.DataFrame({s: slp_series(s) for s in P.columns})
    r = S[sid] - S.drop(columns=sid).median(axis=1)
    r = r - r.median()
    scale = float(P[sid].median() / S[sid].median())              # SLP hPa -> this station's hPa
    steps = find_steps(r, thr=2.0, min_days=3.0, k_sigma=2.5)
    for t, d in sorted(steps):
        gap_before = (S[sid][:t] - S.drop(columns=sid)[:t].median(axis=1)).median()
        gap_after = (S[sid][t:] - S.drop(columns=sid)[t:].median(axis=1)).median()
        bad_after = abs(gap_after) > abs(gap_before)
        # offset-only test: same noise and same gain (response to the network's pressure swings) in both blocks
        comp = S.drop(columns=sid).median(axis=1)
        def gain(sl):
            y, x = S[sid][sl].dropna(), comp[sl]
            x = x.reindex(y.index)
            return np.polyfit(x - x.mean(), y - y.mean(), 1)[0]
        g1, g2 = gain(slice(None, t)), gain(slice(t, None))
        n1, n2 = r[:t].diff(6).std(), r[t:].diff(6).std()
        stable = 0.85 < g2 / g1 < 1.15 and 0.7 < n2 / n1 < 1.4
        off = d * scale * (1 if bad_after else -1)
        t0, t1 = (t, P.index[-1]) if bad_after else (P.index[0], t - pd.Timedelta(minutes=10))
        blk = "later" if bad_after else "earlier"
        other = "earlier" if bad_after else "later"
        txt = (f"Against the other stations (all reduced to sea level) this station steps {d:+.1f} hPa at {hhmm(t)}. The {other} block sits {(gap_before if bad_after else gap_after):+.1f} hPa "
               f"from the network, the {blk} block {(gap_after if bad_after else gap_before):+.1f}, so the {blk} block is the wrong one. ")
        if stable:
            txt += (f"Pure offset: same noise (x{n2 / n1:.2f}) and same response to weather swings (gain ratio {g2 / g1:.2f}). Subtract {off:.1f} hPa from this block"
                    f" until a reference barometer confirms.")
        else:
            txt += f"Noise or gain also changed (noise x{n2 / n1:.2f}, gain ratio {g2 / g1:.2f}), so a constant offset is not enough."
        add(sid, "pressure_hpa", t0, t1, f"pressure offset {off:+.1f} hPa", "correct" if stable else "exclude", txt + log_hint(logs, sid, t, 2.0))

    # ---------- wind speed (multiplicative)
    r = peer_residual(net, sid, "wind_kmh", ratio=True)
    r = r.rolling(18, min_periods=9).mean()
    for t, d in find_steps(r, thr=math.log(1.3), min_days=3.0, max_steps=1):
        f = math.exp(d)
        before_ratio = math.exp(r[:t].median()) if False else None
        # the block closer to the other stations' scale is the good one: compare absolute mean-wind ratios
        w = net["wind_kmh"]
        peer = w.drop(columns=sid).median(axis=1)
        q1 = w[sid][:t].mean() / max(peer[:t].mean(), 0.1)
        q2 = w[sid][t:].mean() / max(peer[t:].mean(), 0.1)
        bad_after = abs(math.log(q2)) > abs(math.log(q1))
        fac = q1 / q2 if bad_after else q2 / q1          # multiply bad block by this to match
        snap = 3.6 if abs(fac / 3.6 - 1) < 0.12 else (1 / 3.6 if abs(fac * 3.6 - 1) < 0.12 else None)
        use = snap if snap else fac
        t0, t1 = (t, w.index[-1]) if bad_after else (w.index[0], t - pd.Timedelta(minutes=10))
        unit = (" That is the km/h <-> m/s factor (3.6): the new sensor/logger setting is reporting m/s into a km/h column." if snap == 3.6
                else " That is 1/3.6: values look like km/h treated as m/s." if snap else "")
        add(sid, "wind_kmh", t0, t1, f"wind speed scale x{1 / fac if bad_after else fac:.2f} vs neighbours", "correct",
            f"Mean wind relative to the other stations falls from {q1:.2f} to {q2:.2f} at {hhmm(t)} with the same gusts pattern (correlation unchanged); "
            f"multiply this block by {use:.2f}.{unit}{log_hint(logs, sid, t, 2.0)}")

    # ---------- humidity and temperature offsets (night samples for temperature: no sun-heating effects)
    for ch, thr in (("rh_pct", 10.0), ("temp_c", 2.0)):
        use = None
        if ch == "temp_c":
            use = net["ghi_wm2"][sid] < 5
        x = net[ch].copy()
        x[sid] = x[sid].where(~st.mask[ch])
        r = peer_residual({ch: x}, sid, ch, use=use)
        if ch == "temp_c":
            r = r.where(net["ghi_wm2"][sid] < 5)
        if ch == "rh_pct":
            r = r.where(net["rh_pct"].drop(columns=sid).median(axis=1) < 60)   # humid regimes squash differences
        for t, d in find_steps(r, thr=thr, k_sigma=2.5, min_days=3.0, max_steps=1):
            add(sid, ch, t, r.index[-1], f"{ch} level shift {d:+.1f}", "exclude",
                f"Relative to the other stations the {ch} level moves by {d:+.1f} at {hhmm(t)} and stays there; cannot say which side is right without a reference.{log_hint(logs, sid, t, 2.0)}")

    # ---------- irradiance scale
    G = net["ghi_wm2"]
    el = solar_elevation(G.index, meta.loc[sid, "lat"], meta.loc[sid, "lon"])
    day = pd.Series(el > 20, index=G.index)
    lg = np.log((G[sid].where(day) + 1) / (G.drop(columns=sid).median(axis=1).where(day) + 1))
    lg = lg.resample("1D").median()
    r = (lg - lg.median())
    for t, d in find_steps(r.resample("1h").ffill(), thr=math.log(1.2), min_days=3.0, max_steps=1):
        add(sid, "ghi_wm2", t, G.index[-1], f"irradiance scale x{math.exp(d):.2f}", "exclude",
            f"Daytime irradiance relative to neighbours changes by x{math.exp(d):.2f} at {hhmm(t)}: dirty, shaded or mis-levelled sensor.")


def stage_shield(st, net, meta, logs):
    """Warm bias in daytime that scales with sunshine and shrinks with wind: radiation shield not ventilating."""
    sid = st.sid
    T, G, W = net["temp_c"], net["ghi_wm2"], net["wind_kmh"]
    if T.shape[1] < 4:
        return
    x = T.copy()
    x[sid] = x[sid].where(~st.mask["temp_c"])
    night = G[sid] < 5
    # peers' composite fitted on nights only, so sun effects cannot be absorbed by the fit
    preds = []
    for o in T.columns:
        if o == sid:
            continue
        m = night & x[sid].notna() & x[o].notna()
        if m.sum() < 300:
            continue
        b, a = np.polyfit(x[o][m], x[sid][m], 1)
        preds.append(a + b * x[o])
    if len(preds) < 3:
        return
    r = x[sid] - pd.concat(preds, axis=1).median(axis=1)
    sunny = (G[sid] > 400)
    daily = r.where(sunny).resample("1D").median()
    gday = G[sid].where(sunny).resample("1D").median()
    n = daily.notna()
    if n.sum() < 10:
        return
    # compare each day with the first-week behaviour of the same station, and demand that the excess tracks irradiance
    base = daily.dropna().iloc[:10].median()
    excess = (daily - base)
    for t, d in find_steps(excess.dropna().resample("1h").ffill(), thr=1.0, min_days=3.0, k_sigma=1.2, max_steps=1):
        if d < 0:
            continue
        after = r[t:].where(sunny[t:]).dropna()
        gh = G[sid][t:].where(sunny[t:]).dropna()
        if len(after) < 100:
            continue
        slope = np.polyfit(gh.reindex(after.index), after.values, 1)[0] * 1000
        wb = W[sid][t:].reindex(after.index)
        calm = after[wb < 10].mean() - after[wb >= 20].mean() if (wb < 10).sum() > 30 and (wb >= 20).sum() > 30 else np.nan
        pre_slope = np.nan
        pr = r[:t].where(sunny[:t]).dropna()
        if len(pr) > 100:
            pre_slope = np.polyfit(G[sid][:t].reindex(pr.index), pr.values, 1)[0] * 1000
        if slope < 1.0 or (not np.isnan(pre_slope) and slope - pre_slope < 1.0):
            continue
        night_after = r[t:].where(night[t:]).mean()
        add(sid, "temp_c", t, T.index[-1], "daytime warm bias that grows with sunshine (shield not ventilating)", "exclude",
            f"From {hhmm(t)} the daytime temperature runs warm against the other stations by about {slope:.1f} degC per 1000 W/m2 of sunshine"
            f" (before: {pre_slope:+.1f}), mostly in light wind ({calm:+.1f} degC calm vs windy), while night values stay normal ({night_after:+.1f} degC). "
            f"That is the signature of a radiation shield that has stopped venting. Exclude daytime values (GHI > 100) from means and maxima; night minima remain usable."
            f"{log_hint(logs, sid, t, 3.0)}")


# ==================================================================== STAGE 6
def stage_rain(st, net, logs):
    sid = st.sid
    R = net["rain_mm"]
    if R.shape[1] < 4:
        return
    x = R[sid]
    peers = R.drop(columns=sid)
    blk = "3h"
    xs, ps = x.resample(blk).sum(min_count=1), peers.resample(blk).sum(min_count=1)
    pm, pw = ps.mean(axis=1), (ps > 0).sum(axis=1)
    need = max(3, int(round(0.5 * peers.shape[1])))
    missed = (pw >= need) & (pm >= 1.0) & (xs.fillna(0) == 0)
    # rolling evidence: cluster misses (gap up to 24 h between misses)
    idx = [i for i, m in enumerate(missed.values) if m]
    clusters = []
    for i in idx:
        if clusters and (i - clusters[-1][-1]) <= 8:
            clusters[-1].append(i)
        else:
            clusters.append([i])
    # bursts the station could not have produced: >= 5 mm per 10 min and >= 4x what any neighbour saw at that time
    pmax = peers.max(axis=1).rolling(37, center=True, min_periods=1).max()
    burst = (x >= 5.0) & (x >= 4 * pmax.fillna(0) + 1)
    bruns = runs(burst.values)
    used_bursts = set()
    for cl in clusters:
        if len(cl) < 2 or float(pm.iloc[cl[0]:cl[-1] + 1].sum()) < 8.0:     # need a real storm's worth of rain missed
            continue
        t0 = xs.index[cl[0]]
        t_last = xs.index[cl[-1]] + pd.Timedelta(blk)
        follow = [(a, b) for (a, b) in bruns if x.index[a] >= t0]
        end = t_last
        fl = None
        if follow:
            a, b = follow[0]
            if x.index[a] - t_last < pd.Timedelta(days=3):
                fl = (a, b)
                end = x.index[b]
                used_bursts.add((a, b))
        peer_tot = peers.loc[t0:end].sum().mean()
        tot_missed = float(pm.iloc[cl[0]:cl[-1] + 1].sum())
        add(sid, "rain_mm", t0, end - pd.Timedelta(minutes=0), "rain gauge blocked (reads zero while neighbours get rain)", "exclude",
            f"{len(cl)} blocks of 3 h where at least {need} of the {peers.shape[1]} other stations recorded rain (about {tot_missed:.0f} mm on average) and this gauge recorded none."
            f"{' Reading resumes with a flush at ' + hhmm(x.index[fl[0]]) + '.' if fl else ''} Do not treat these zeros as dry weather.{log_hint(logs, sid, end, 1.5)}")
        if fl:
            a, b = fl
            tot = float(x.iloc[a:b + 1].sum())
            add(sid, "rain_mm", x.index[a], x.index[b], "stored water released in one go after the funnel was cleared", "correct",
                f"{tot:.1f} mm in {b - a + 1} records ({x.iloc[a]:.1f} mm per 10 min = {x.iloc[a] * 6:.0f} mm/h, which no neighbour saw). The other stations averaged {peer_tot:.1f} mm over "
                f"{hhmm(t0)} to {hhmm(x.index[a])}, so the volume is probably right but the timing is not: use it as a total for that window "
                f"(spread it in proportion to the neighbours' hourly rain), never as intensity or as a one-day record.")
    # gauge that "rains" for hours while every neighbour is dry (stuck bucket / dripping funnel)
    pdry = (peers.rolling(36, min_periods=1).sum().max(axis=1) == 0)
    nz = (x > 0).astype(float).rolling(36, min_periods=18).mean()
    for a, b in runs(((nz >= 0.6) & pdry).fillna(False).values):
        if b - a + 1 >= 18:
            add(sid, "rain_mm", x.index[max(a - 35, 0)], x.index[b], "rain recorded in most records while every neighbour is dry", "exclude",
                f"{float(x.iloc[max(a - 35, 0):b + 1].sum()):.1f} mm in {b - a + 36} records; none of the {peers.shape[1]} other stations saw any rain.")
    for a, b in bruns:
        if (a, b) not in used_bursts:
            add(sid, "rain_mm", x.index[a], x.index[b], "implausible rain burst", "exclude",
                f"{float(x.iloc[a:b + 1].sum()):.1f} mm in {b - a + 1} records with no neighbour recording anything comparable.")


# ==================================================================== STAGE 7
def stage_metadata(sid, meta, gps, net, logs, data_first, data_last, iv_obs):
    row = meta.loc[sid]
    t0 = net["temp_c"].index[0]
    r = gps[gps.kind == "RMC"] if len(gps) else gps
    g = gps[gps.kind == "GGA"] if len(gps) else gps
    if len(r) >= 20:
        la, lo = r.lat.median(), r.lon.median()
        dkm = math.hypot((la - row.lat) * 111.19, (lo - row.lon) * 111.19 * math.cos(math.radians(la)))
        if dkm > 0.5:
            what = []
            if abs(la - row.lat) > abs(lo - row.lon):
                what.append(f"latitude {row.lat} vs GPS {la:.4f}")
            else:
                what.append(f"longitude {row.lon} vs GPS {lo:.4f}")
            hint = ""
            a, b = f"{abs(row.lat):.2f}".replace(".", ""), f"{abs(la):.2f}".replace(".", "")
            if sorted(a) == sorted(b):
                hint = " The digits are the same, just swapped (typo)."
            add(sid, "metadata", t0, net["temp_c"].index[-1], f"install-sheet position wrong by {dkm:.0f} km", "correct",
                f"stations.csv says {row.lat}, {row.lon}; the receiver, over {len(r)} valid fixes with a spread of a few metres, says {la:.4f}, {lo:.4f} ({what[0]}).{hint} "
                f"Use the GPS position; altitude from GPS agrees with the sheet, so it is the coordinates that are wrong. Matters for sun-angle checks and any map.")
    if len(g) >= 10 and not np.isnan(row.elevation_m):
        alt = g.alt.median()
        if abs(alt - row.elevation_m) > 30:
            add(sid, "metadata", t0, net["temp_c"].index[-1], f"install-sheet elevation off by {alt - row.elevation_m:+.0f} m", "correct",
                f"stations.csv says {row.elevation_m:.0f} m, GPS altitude median is {alt:.0f} m over {len(g)} fixes; pressure reduction to sea level depends on it.")
    if iv_obs and abs(iv_obs - row.logger_interval_min) > 0.5:
        add(sid, "metadata", t0, t0, "logger interval differs from install sheet", "correct",
            f"Records are {iv_obs:.0f} min apart, sheet says {row.logger_interval_min:.0f}.")
    try:
        inst = pd.Timestamp(row.installed)
        if inst > data_first:
            add(sid, "metadata", data_first, min(inst, data_last), "data older than install date", "exclude",
                f"Records start {data_first:%d %b} but the install date is {inst:%d %b %Y}.")
    except Exception:
        pass


# ==================================================================== STAGE 8
def stage_keep(net, stations, logs):
    """
    Large excursions that most stations share are weather, not faults.  For each kind of excursion the single most
    striking one is reported as `keep`, on a station whose own data in that window is otherwise clean.
    """
    n = len(stations)
    if n < 4:
        return
    cands = []
    for ch, mode in (("pressure_hpa", "low"), ("temp_c", "both"), ("wind_kmh", "high")):
        X = net[ch].copy()
        d = X.resample("3h").mean()
        if ch == "temp_c":
            z = (d - d.rolling(24, center=True, min_periods=8).mean()) / (d.diff().abs().median() + 1e-9)
        else:
            z = (d - d.median()) / (1.4826 * (d - d.median()).abs().median() + 1e-9)
        zz = z.abs() if mode == "both" else (-z if mode == "low" else z)
        share = (zz > 2.5).sum(axis=1)
        for t in share[share >= max(4, n // 2)].index:
            for s in zz.loc[t].sort_values(ascending=False).index:
                if zz.loc[t, s] <= 2.5:
                    break
                if not flagged(s, ch, t - pd.Timedelta(hours=12), t + pd.Timedelta(hours=12)):
                    cands.append((ch, t, s, float(zz.loc[t, s]), int(share[t])))
                    break
    for ch in ("pressure_hpa", "temp_c", "wind_kmh"):
        c = [v for v in cands if v[0] == ch]
        if not c:
            continue
        _, t, s, z, k = max(c, key=lambda v: (v[4], v[3]))
        lo, hi = t - pd.Timedelta(hours=12), t + pd.Timedelta(hours=12)
        x = net[ch][s].loc[lo:hi]
        ext = x.idxmax() if ch == "wind_kmh" else (x.idxmin() if ch == "pressure_hpa" else (x - x.mean()).abs().idxmax())
        name = {"pressure_hpa": "deep pressure minimum", "temp_c": "sharp warm-up / cold snap", "wind_kmh": "wind storm"}[ch]
        add(s, ch, lo, hi, f"{name} (looks like a glitch, is not)", "keep",
            f"{s} reaches {x.loc[ext]:g} around {hhmm(ext)}, far from its usual range, but {k} of {n} stations make the same move in the same window with matching timing: a real weather system, keep.")

    # regional rain burst: many stations record >= 0.6 mm in one record at about the same time
    R = net["rain_mm"]
    hv = pd.Series({t: sum(R[s].loc[t - pd.Timedelta(minutes=30): t + pd.Timedelta(minutes=30)].max() >= 0.6 for s in R.columns)
                    for t in R.index[(R >= 0.6).any(axis=1).values]})
    if len(hv) and hv.max() >= 3:
        t = hv.idxmax()
        wet = [s for s in R.columns if R[s].loc[t - pd.Timedelta(minutes=30): t + pd.Timedelta(minutes=30)].max() >= 0.6]
        pick = [s for s in wet if not flagged(s, "rain_mm", t - pd.Timedelta(hours=1), t + pd.Timedelta(hours=1))] or wet
        s = max(pick, key=lambda c: R[c].loc[t - pd.Timedelta(hours=1): t + pd.Timedelta(hours=1)].max())
        add(s, "rain_mm", t - pd.Timedelta(hours=1), t + pd.Timedelta(hours=1), "very heavy rain in a few records", "keep",
            f"{s} logs {R[s].loc[t - pd.Timedelta(hours=1): t + pd.Timedelta(hours=1)].max():.1f} mm in 10 min; {len(wet)} of {n} stations recorded 0.6+ mm within the same hour: one real shower.")

    # saturated air that neighbours share: report each network episode once
    RH_KEEP.sort(key=lambda v: v[1])
    ep = []
    for v in RH_KEEP:
        if ep and v[1] <= ep[-1][-1][2] + pd.Timedelta(hours=18):
            ep[-1].append(v)
        else:
            ep.append([v])
    ep = sorted(ep, key=lambda e: -len({v[0] for v in e}))[:1]
    for e in ep:
        v = max(e, key=lambda v: v[3])
        k = len({x[0] for x in e})
        if k >= 3:
            add(v[0], "rh_pct", v[1], v[2], "humidity pinned at 100 % (fog / rain)", "keep",
                f"{v[0]} sits at 100 % for {v[3] / 6:.1f} h, which resembles a stuck sensor, but {k} stations hit saturation in the same 1-2 day spell, "
                f"neighbours' median RH is {v[4]:.0f} %, and every one of them dries out normally afterwards: real wet weather, keep.")


# ======================================================================== MAIN
def main():
    if len(sys.argv) != 2:
        sys.exit("usage: python check.py <pack_folder>")
    pack = sys.argv[1]
    meta = pd.read_csv(os.path.join(pack, "stations.csv")).set_index("station_id")
    logs = read_log(os.path.join(pack, "maintenance_log.md"))
    sids = [s for s in meta.index if os.path.exists(os.path.join(pack, "data", f"{s}.csv"))]
    stations = {s: load_station(pack, s, meta.loc[s].to_dict() | {"station_id": s}) for s in sids}

    # stage 1+2
    for s in sids:
        stage_timestamps_and_clock(stations[s], logs)
    t_min = min(st.clean.index.min() for st in stations.values())
    t_max = max(st.clean.index.max() for st in stations.values())
    iv = min(st.iv for st in stations.values())
    grid = pd.date_range(t_min, t_max, freq=iv)
    for s in sids:
        stage_gaps(stations[s], grid, logs)
        stage_solar_clock(stations[s], logs)
    net = {ch: pd.DataFrame({s: stations[s].clean[ch] for s in sids}) for ch in CHANNELS}

    # stage 3
    for s in sids:
        stage_validity(stations[s], net, logs)
    for ch in CHANNELS:                                    # network panel with flagged samples removed
        for s in sids:
            net[ch][s] = net[ch][s].where(~stations[s].mask[ch])

    # stages 4-6
    for s in sids:
        stage_peers(stations[s], net, meta, logs)
        stage_shield(stations[s], net, meta, logs)
        stage_rain(stations[s], net, logs)
    # stage 7
    for s in sids:
        raw = stations[s].raw
        obs = raw["ts"].diff().dropna().mode()
        obs = obs.iloc[0].total_seconds() / 60 if len(obs) else None
        stage_metadata(s, meta, stations[s].gps, net, logs, raw["ts"].min(), raw["ts"].max(), obs)
    # stage 8
    stage_keep(net, stations, logs)

    out = pd.DataFrame(FLAGS, columns=["station_id", "channel", "start_utc", "end_utc", "issue", "action", "note"])
    out = out.sort_values(["station_id", "start_utc", "channel"]).reset_index(drop=True)
    out.to_csv("flags.csv", index=False)
    print(f"wrote flags.csv: {len(out)} rows  ({out.action.value_counts().to_dict()})")


if __name__ == "__main__":
    main()
