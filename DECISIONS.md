DECISIONS



Shantanu Mane



01 The visit



I would send the technician to S04 – Foothills Community Garden. Its temperature readings show an increasing difference during bright afternoons compared with other stations: +0.2°C, +1.6°C, +2.3°C and +4.7°C across the periods. However, its night-time readings are fine. The maintenance log also mentions that the fence and the radiation shield post were painted white on 15 March.



During the one-hour visit, I would ask the technician to:



1\. Inspect the radiation shield, its position and airflow around it.

2\. Compare its temperature readings with a calibrated thermometer kept in a shaded location.

3\. Check the sensor mounting and ventilation, and record readings in sunny conditions and after sunset.



I would check the shield and airflow first because the temperature difference is related to sunshine and becomes larger in light wind. S02 is my second choice because of its pressure-board replacement, but S04 needs a physical inspection to understand the possible shielding problem.



02 My least certain call



My least certain decision is the S02 pressure correction, marked as `correct` in my `flags.csv`. The maintenance log says that the pressure board was replaced at around 11:00 local time on 21 March. The corresponding change appears in the data at approximately 17:20 UTC.



The readings after replacement show a level shift, but their normal variation and response to weather remain similar. This supports the possibility of a constant pressure offset. However, I do not have a calibration reading for the replacement board, so I cannot be completely certain about the exact correction.



The one thing that would settle this is a calibration measurement of the replacement board against a known reference.



Although S02 is my second-best station for a visit, it can still be my least certain correction. The visit decision is about where a technician is needed, while the uncertainty decision is about how confident I am in the data correction.





03 Next year



If the same checker has to work with 500 stations, I would change it to group repeated flags and show a summary of the most important problems. I would also add severity and confidence levels so that users can check serious problems first instead of reading every flag.



I would automate GPS clock checks by comparing GPS time with station logger timestamps. This would help identify incorrect clock settings and suggest time corrections.



I would drop duplicate warnings and unnecessary alerts for small changes that are within normal sensor limits.



However, I would not completely automate decisions about correcting or excluding important climate data. For example, the system should not decide automatically which side of a level shift is correct. A sudden change could be caused by a faulty sensor or a real environmental change. A human should review and approve such important decisions.



05 By hand



S04 is located at 105.146° West longitude. The Earth rotates 360 degrees in 24 hours, so one degree represents four minutes.



105.146 × 4 = 420.584 minutes, which is approximately 7 hours and 35 seconds.



Starting from 12:00 UTC, the approximate solar noon is 19:00:35 UTC.



On 20 March 2025, the equation of time is approximately −7.4 minutes. The negative value means apparent solar time is behind clock time, so we add about 7.4 minutes.



Therefore, the sun is highest at approximately \*\*19:08 UTC\*\*.



This calculation is useful for comparing the time of strongest sunlight with S04's temperature readings. It can help identify whether the temperature difference increases around peak sunlight. It can also help identify incorrect station clock settings by comparing logger timestamps with GPS time.

