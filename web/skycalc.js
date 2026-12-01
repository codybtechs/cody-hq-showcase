/* Sunrise, sunset and moon phase, computed locally from latitude and longitude. No network, no API, no stored data.
     Sun:  the NOAA solar calculator (Meeus, "Astronomical Algorithms": equation of time and solar declination, with the
           standard -0.833 degree horizon for the sun's upper limb and refraction). Accurate to about a minute at mid latitudes.
     Moon: the phase angle from Meeus chapter 47 (mean elongation plus the largest periodic terms). Good to about half a day,
           which is plenty for naming a phase and showing how much of the disc is lit.
   This file is also loaded by node (tests/api/skycalc_test.js) with fixed dates.
     CodySky.sunTimes(year, month, day, lat, lon) -> { rise: ms|null, set: ms|null, noon: ms, polar: null|'day'|'night' }
         (year, month 1-12, day: the local civil date; lon is positive east; times are UTC milliseconds)
     CodySky.moon(ms) -> { fraction (0 new, 0.5 full), illumination (0..1), name, waxing }
     CodySky.localDate(ms, timeZone) -> { y, m, d }     CodySky.fmtTime(ms, timeZone) -> "07:31"
     CodySky.today(ms, lat, lon, timeZone) -> everything the card shows */
(function (root) {
  'use strict';

  var RAD = Math.PI / 180, DEG = 180 / Math.PI;

  function julianDay(y, m, d) {                     /* 0h UT on the given civil date */
    if (m <= 2) { y -= 1; m += 12; }
    var A = Math.floor(y / 100), B = 2 - A + Math.floor(A / 4);
    return Math.floor(365.25 * (y + 4716)) + Math.floor(30.6001 * (m + 1)) + d + B - 1524.5;
  }
  function centuries(jd) { return (jd - 2451545.0) / 36525.0; }

  function sunParams(t) {
    var L0 = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360;
    var M = 357.52911 + t * (35999.05029 - 0.0001537 * t);
    var e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t);
    var C = Math.sin(M * RAD) * (1.914602 - t * (0.004817 + 0.000014 * t)) + Math.sin(2 * M * RAD) * (0.019993 - 0.000101 * t) + Math.sin(3 * M * RAD) * 0.000289;
    var trueLong = L0 + C;
    var omega = 125.04 - 1934.136 * t;
    var lambda = trueLong - 0.00569 - 0.00478 * Math.sin(omega * RAD);
    var eps0 = 23 + (26 + ((21.448 - t * (46.815 + t * (0.00059 - t * 0.001813)))) / 60) / 60;
    var eps = eps0 + 0.00256 * Math.cos(omega * RAD);
    var dec = Math.asin(Math.sin(eps * RAD) * Math.sin(lambda * RAD)) * DEG;
    var y = Math.pow(Math.tan(eps * RAD / 2), 2);
    var eq = 4 * DEG * (y * Math.sin(2 * L0 * RAD) - 2 * e * Math.sin(M * RAD) + 4 * e * y * Math.sin(M * RAD) * Math.cos(2 * L0 * RAD) -
      0.5 * y * y * Math.sin(4 * L0 * RAD) - 1.25 * e * e * Math.sin(2 * M * RAD));       /* equation of time, minutes */
    return { dec: dec, eq: eq };
  }

  /* minutes after 0h UT of the civil date at which the sun is on the horizon, or null with `polar` set */
  function eventMinutes(rise, jd, lat, lon) {
    var p = sunParams(centuries(jd));
    var cosH = Math.cos(90.833 * RAD) / (Math.cos(lat * RAD) * Math.cos(p.dec * RAD)) - Math.tan(lat * RAD) * Math.tan(p.dec * RAD);
    if (cosH > 1) return { polar: 'night' };
    if (cosH < -1) return { polar: 'day' };
    var H = Math.acos(cosH) * DEG;
    return { min: 720 - 4 * (lon + (rise ? H : -H)) - p.eq };
  }
  function event(rise, jd, lat, lon) {
    var first = eventMinutes(rise, jd, lat, lon);
    if (first.polar) return first;
    var second = eventMinutes(rise, jd + first.min / 1440, lat, lon);     /* once more at the event time itself */
    return second.polar ? second : { min: second.min };
  }

  function sunTimes(y, m, d, lat, lon) {
    var jd = julianDay(y, m, d), base = Date.UTC(y, m - 1, d);
    var up = event(true, jd, lat, lon), down = event(false, jd, lat, lon);
    var p = sunParams(centuries(jd + 0.5 - lon / 360));
    var noon = base + (720 - 4 * lon - p.eq) * 60000;
    if (up.polar || down.polar) return { rise: null, set: null, noon: noon, polar: up.polar || down.polar };
    return { rise: base + up.min * 60000, set: base + down.min * 60000, noon: noon, polar: null };
  }

  /* Meeus ch. 47 phase angle i (0 = full, 180 = new) from the mean elongation D, the sun's mean anomaly M and the moon's M'. */
  function moon(ms) {
    var t = centuries(ms / 86400000 + 2440587.5);
    var D = (297.8501921 + 445267.1114034 * t - 0.0018819 * t * t) % 360;
    var M = (357.5291092 + 35999.0502909 * t) % 360;
    var Mp = (134.9633964 + 477198.8675055 * t + 0.0087414 * t * t) % 360;
    var i = 180 - D - 6.289 * Math.sin(Mp * RAD) + 2.100 * Math.sin(M * RAD) - 1.274 * Math.sin((2 * D - Mp) * RAD) -
      0.658 * Math.sin(2 * D * RAD) - 0.214 * Math.sin(2 * Mp * RAD) - 0.110 * Math.sin(D * RAD);
    var fraction = (((180 - i) / 360) % 1 + 1) % 1;                        /* 0 new, 0.25 first quarter, 0.5 full, 0.75 last quarter */
    var names = [[0.0338, 'New moon'], [0.2162, 'Waxing crescent'], [0.2838, 'First quarter'], [0.4662, 'Waxing gibbous'],
                 [0.5338, 'Full moon'], [0.7162, 'Waning gibbous'], [0.7838, 'Last quarter'], [0.9662, 'Waning crescent'], [1.01, 'New moon']];
    var name = names.filter(function (n) { return fraction < n[0]; })[0][1];
    return { fraction: fraction, illumination: (1 + Math.cos(i * RAD)) / 2, name: name, waxing: fraction < 0.5 };
  }

  function localDate(ms, timeZone) {
    var parts = new Intl.DateTimeFormat('en-CA', { timeZone: timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(ms));
    var o = {};
    parts.forEach(function (p) { o[p.type] = Number(p.value); });
    return { y: o.year, m: o.month, d: o.day };
  }
  function fmtTime(ms, timeZone) {
    return ms === null || ms === undefined ? '—' : new Intl.DateTimeFormat('en-GB', { timeZone: timeZone, hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(ms + 30000));   /* to the nearest minute, as almanacs print */
  }
  function dayLength(rise, set) {
    if (rise === null || set === null) return null;
    var min = Math.round((set - rise) / 60000);
    return Math.floor(min / 60) + ' h ' + (min % 60 < 10 ? '0' : '') + (min % 60) + ' min';
  }

  /* Everything the card and the window show for the moment `ms` at a place. */
  function today(ms, lat, lon, timeZone) {
    var ld = localDate(ms, timeZone), s = sunTimes(ld.y, ld.m, ld.d, lat, lon), mo = moon(ms);
    var phase = s.polar ? (s.polar === 'day' ? 'polar day' : 'polar night') : ms < s.rise ? 'before sunrise' : ms <= s.set ? 'daylight' : 'after sunset';
    return { date: ld.y + '-' + (ld.m < 10 ? '0' : '') + ld.m + '-' + (ld.d < 10 ? '0' : '') + ld.d, sunrise: fmtTime(s.rise, timeZone), sunset: fmtTime(s.set, timeZone),
             solarNoon: fmtTime(s.noon, timeZone), dayLength: dayLength(s.rise, s.set), polar: s.polar, phase: phase, riseMs: s.rise, setMs: s.set,
             moonName: mo.name, moonIllumination: Math.round(mo.illumination * 100), moonFraction: mo.fraction, moonWaxing: mo.waxing };
  }

  var api = { sunTimes: sunTimes, moon: moon, localDate: localDate, fmtTime: fmtTime, today: today, julianDay: julianDay };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CodySky = api;
})(typeof window !== 'undefined' ? window : globalThis);
