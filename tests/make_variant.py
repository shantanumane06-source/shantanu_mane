#!/usr/bin/env python3
"""
Generalisation test: copy a pack and inject *different* faults at *different* places, then run the checker on it.

    python tests/make_variant.py <pack_folder> <out_folder>
    cd /tmp && python <repo>/check.py <out_folder> && cat flags.csv

Injected: S01 pressure -9 hPa from 10 Mar 12:00 | S08 wind x3.6 from 1 Apr | S02 wind direction frozen 12-15 Mar |
S07 pressure sentinel 0 on 5 Mar | S05 humidity +18 from 20 Mar | S02 logger clock +1 h from 1 Apr (GPS shifted too) |
S03 GPS file deleted | maintenance log deleted.   The checker should flag each one within about half a day.
"""
import sys, shutil, os
import pandas as pd

src, V = sys.argv[1], sys.argv[2]
shutil.rmtree(V, ignore_errors=True); shutil.copytree(src, V)
rd = lambda s: (lambda d: d.assign(t=pd.to_datetime(d.timestamp_utc)))(pd.read_csv(f"{V}/data/{s}.csv"))
wr = lambda s, d: d.drop(columns="t", errors="ignore").to_csv(f"{V}/data/{s}.csv", index=False)

d = rd("S01"); d.loc[d.t >= "2025-03-10 12:00", "pressure_hpa"] -= 9.0; wr("S01", d)
d = rd("S08"); d.loc[d.t >= "2025-04-01", "wind_kmh"] *= 3.6; wr("S08", d)
d = rd("S02"); d.loc[(d.t >= "2025-03-12") & (d.t < "2025-03-15"), "wind_dir_deg"] = 270; wr("S02", d)
d = rd("S07"); d.loc[(d.t >= "2025-03-05") & (d.t < "2025-03-05 06:00"), "pressure_hpa"] = 0; wr("S07", d)
d = rd("S05"); m = d.t >= "2025-03-20"; d.loc[m, "rh_pct"] = (d.loc[m, "rh_pct"] + 18).clip(upper=100); wr("S05", d)
d = rd("S02"); m = d.t >= "2025-04-01"; d.loc[m, "t"] += pd.Timedelta(hours=1)
d["timestamp_utc"] = d.t.dt.strftime("%Y-%m-%d %H:%M"); wr("S02", d)
out = []
for l in open(f"{V}/gps/S02.nmea").read().splitlines():
    ts, _, s = l.partition(",")
    if pd.Timestamp(ts) >= pd.Timestamp("2025-04-01"):
        ts = (pd.Timestamp(ts) + pd.Timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    out.append(ts + "," + s)
open(f"{V}/gps/S02.nmea", "w").write("\n".join(out) + "\n")
os.remove(f"{V}/gps/S03.nmea"); os.remove(f"{V}/maintenance_log.md")
print("variant written to", V)
