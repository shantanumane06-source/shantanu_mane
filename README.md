Name: Shantanu Machindra Mane
Email: shantanumane06@gmail.com
Video: https://drive.google.com/file/d/1PCRF_XddeM_Rs6gVuBm47xPTwCq9dInK/view?usp=sharing
Run: `python check.py "E:\ridgeline_data_pack"`

# Ridgeline weather network: checker and health report

`check.py` reads the data pack and writes `flags.csv` into the folder you run it from. It takes about 3 seconds
and needs only `pandas` and `numpy` (`pip install -r requirements.txt`).

```
python check.py ../ridgeline\_data\_pack      # -> ./flags.csv
python tools/make\_report.py flags.csv       # -> ./report.html (the report text is hand-written; the chart is drawn from flags.csv)
```

Nothing is hard-coded to this pack: no station ids, dates or magnitudes. Thresholds are either physical
("a barometer cannot read 0 hPa") or relative to what the other stations saw at the same moment.
`tests/make\_variant.py` builds a modified pack with the same *kinds* of faults moved to other stations, times and
sizes, and checks that the checker finds them.

## What the checks do, in the order they run

1. **Timestamps.** Rows that repeat an earlier row exactly are a replayed block (`correct`: drop the copy). Missing runs of 3+ records are gaps (`exclude`, never interpolated). A channel that goes empty while the others report is flagged.
2. **Clock vs GPS.** Only checksum-valid `$GPRMC` sentences with status `A` are used. Logger time minus GPS time is tracked in file order; a stretch where it sits at a constant offset (>= 2 min, >= 3 fixes) is a clock fault. The break in the data file whose *corrected* time lands where the GPS says the fault began marks the first affected row. Slow drift is handled separately. A sun-based check (irradiance centroid vs the sun's own symmetry) is a second opinion where GPS is missing.
3. **Validity.** Impossible values and isolated spikes (sentinel codes like -40 / 85 / -999), sensors stuck for far longer than nature allows, wind reading 0 while every neighbour has wind, humidity pinned at or above 100 % while neighbours are drier. Saturation that neighbours share is real fog/rain: `keep`.
4. **Peers.** Each station is compared with a robust composite of the others (median of per-peer fits; slopes estimated on 1-hour differences so a level shift cannot hide in the fit). A level shift must stand out against day-to-day scatter. Pressure is reduced to sea level so stations at different heights compare, which also says *which side* of a step is wrong. Wind and irradiance are tested as ratios and snapped to 3.6 when the factor is a km/h <-> m/s conversion. Humidity is compared only in dry conditions, because saturation squashes differences.
5. **Shield.** Fit on night-time data only, then look for a daytime warm bias that grows with irradiance and shrinks with wind: a shield that no longer ventilates.
6. **Rain.** A gauge that reads zero while at least half its neighbours record a storm's worth of rain is blocked; a later burst far beyond anything a neighbour saw is the stored water being released (the total is usable, the timing is not).
7. **Metadata.** `stations.csv` position and altitude against the median of the receiver's valid fixes.
8. **Keep.** Pressure lows, wind storms, heat spells, fog and heavy showers that most stations share are reported once each as `keep`, on a station whose data is otherwise clean, so a reader does not "fix" real weather.

Each flag's `note` gives the evidence in one or two sentences, and for `correct` says exactly how.
If `maintenance\_log.md` exists, an entry within two days of a flag is quoted in the note.

## Assumptions

* Stamps are the *end* of the interval, as the pack README says; I did not shift them.
* For pressure the side of a step nearer the network (after sea-level reduction) is taken as correct. For humidity and temperature there is no such reference, so a level shift is `exclude`, not `correct`.
* "Daytime" for the S04 shield means irradiance above 100 W/m2; night minima stay usable.
* GPS fixes with a bad checksum or status `V` are ignored. They are scattered randomly and are not evidence of anything.

## What I did not get to

* The checker does not *apply* its corrections to produce a cleaned dataset; `flags.csv` says what to do.
* Multi-year seasonality, DST transitions beyond what the GPS offset shows, and stations with different logging intervals were handled in code but only tested on synthetic variants.
* The size of the S04 shield bias is estimated, not calibrated; a reference thermometer on site would settle it.
* The humidity level-shift test is deliberately conservative; a slow humidity drift of under about 10 % would pass.

