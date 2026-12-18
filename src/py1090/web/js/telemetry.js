"use strict";

(function (global) {
  const UNIT_PROFILES = {
    aviation: {
      label: "NM / FT",
      distFactor: 1.0,
      distUnit: "NM",
      altFactor: 1.0,
      altUnit: "ft",
      speedFactor: 1.0,
      speedUnit: "kt",
      vrFactor: 1.0,
      vrUnit: "FT/MIN",
      vrDecimals: 0,
      lenFactor: 1.0,
      lenUnit: "m",
      useFL: true,
    },
    metric: {
      label: "KM / M",
      distFactor: 1.852,
      distUnit: "km",
      altFactor: 0.3048,
      altUnit: "m",
      speedFactor: 1.852,
      speedUnit: "km/h",
      vrFactor: 0.00508,
      vrUnit: "M/S",
      vrDecimals: 1,
      lenFactor: 1.0,
      lenUnit: "m",
      useFL: false,
    },
    miles: {
      label: "MI / FT",
      distFactor: 1.15078,
      distUnit: "mi",
      altFactor: 1.0,
      altUnit: "ft",
      speedFactor: 1.15078,
      speedUnit: "mph",
      vrFactor: 1.0,
      vrUnit: "FT/MIN",
      vrDecimals: 0,
      lenFactor: 3.28084,
      lenUnit: "ft",
      useFL: false,
    },
    si: {
      label: "KM / M/S",
      distFactor: 1.852,
      distUnit: "km",
      altFactor: 0.3048,
      altUnit: "m",
      speedFactor: 0.514444,
      speedUnit: "m/s",
      vrFactor: 0.00508,
      vrUnit: "M/S",
      vrDecimals: 1,
      lenFactor: 1.0,
      lenUnit: "m",
      useFL: false,
    },
  };

  function getUnitProfile(unitMode) {
    if (unitMode === true) return UNIT_PROFILES.metric;
    if (unitMode === false || !unitMode) return UNIT_PROFILES.aviation;
    return UNIT_PROFILES[unitMode] || UNIT_PROFILES.aviation;
  }

  function getThemePalette() {
    const cs = getComputedStyle(document.documentElement);
    return {
      accent: cs.getPropertyValue("--accent").trim() || "#2eff7b",
      accentDim: cs.getPropertyValue("--accent-dim").trim() || "#147a3b",
      mil: cs.getPropertyValue("--mil").trim() || "#38e8ff",
      warn: cs.getPropertyValue("--warn").trim() || "#ffbe2e",
      danger: cs.getPropertyValue("--danger").trim() || "#ff3b4e",
      text: cs.getPropertyValue("--text").trim() || "#c8f7d6",
      textDim: cs.getPropertyValue("--text-dim").trim() || "#629975",
      scopeBg: cs.getPropertyValue("--scope-bg").trim() || "#020804",
    };
  }

  function renderAltSparkline(canvas, altHistory, unitMode) {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    const pal = getThemePalette();
    const u = getUnitProfile(unitMode);

    ctx.clearRect(0, 0, w, h);
    if (!altHistory || altHistory.length < 2) {
      ctx.fillStyle = pal.textDim;
      ctx.font = "10px monospace";
      ctx.fillText("AWAITING ALTITUDE SAMPLES...", 12, h / 2 + 3);
      return;
    }

    const vals = altHistory.map((p) => p[1]);
    let minA = Math.min(...vals);
    let maxA = Math.max(...vals);
    if (maxA - minA < 500) {
      minA -= 250;
      maxA += 250;
    }

    // Subtle horizontal grid
    ctx.strokeStyle = "rgba(255,255,255,0.08)";
    ctx.lineWidth = 1;
    for (let g = 1; g <= 2; g++) {
      const y = (h * g) / 3;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    // Fill area
    ctx.beginPath();
    vals.forEach((v, i) => {
      const x = (i / (vals.length - 1)) * (w - 8) + 4;
      const y = h - 8 - ((v - minA) / (maxA - minA)) * (h - 18);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = pal.accent;
    ctx.lineWidth = 1.8;
    ctx.stroke();

    ctx.lineTo(w - 4, h - 4);
    ctx.lineTo(4, h - 4);
    ctx.closePath();
    ctx.fillStyle = pal.accent + "22";
    ctx.fill();

    // Min/Max labels
    ctx.fillStyle = pal.textDim;
    ctx.font = "9px monospace";
    const unit = u.altUnit;
    const dispMax = Math.round(maxA * u.altFactor);
    const dispMin = Math.round(minA * u.altFactor);
    ctx.fillText(`${dispMax}${unit}`, 4, 10);
    ctx.fillText(`${dispMin}${unit}`, 4, h - 3);
  }

  function renderPolarCoverage(canvas, sectors, maxRangeNm) {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    const pal = getThemePalette();

    ctx.clearRect(0, 0, w, h);
    const cx = w / 2;
    const cy = h / 2;
    const r = Math.min(w, h) * 0.43;

    // Concentric rings
    ctx.strokeStyle = pal.accentDim + "66";
    ctx.lineWidth = 1;
    [0.33, 0.66, 1.0].forEach((f) => {
      ctx.beginPath();
      ctx.arc(cx, cy, r * f, 0, Math.PI * 2);
      ctx.stroke();
    });

    if (!sectors || sectors.length !== 36) return;
    const peak = Math.max(25, maxRangeNm || 0, ...sectors);

    ctx.beginPath();
    sectors.forEach((rng, idx) => {
      const ang = ((idx * 10 + 5 - 90) * Math.PI) / 180;
      const rad = (rng / peak) * r;
      const x = cx + rad * Math.cos(ang);
      const y = cy + rad * Math.sin(ang);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.closePath();
    ctx.fillStyle = pal.accent + "33";
    ctx.fill();
    ctx.strokeStyle = pal.accent;
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }

  function renderRFDrawer(stats, recentFrames, device) {
    const dfEl = document.getElementById("df-bars");
    if (dfEl && stats && stats.df_counts) {
      const entries = Object.entries(stats.df_counts);
      const maxCnt = Math.max(1, ...entries.map((e) => e[1]));
      dfEl.innerHTML = entries
        .map(([df, cnt]) => {
          const pct = Math.min(100, (cnt / maxCnt) * 100);
          return `<div class="df-row">
            <span>DF${df.padStart(2, "0")}</span>
            <div class="df-bar-bg"><div class="df-bar-fill" style="width:${pct.toFixed(1)}%"></div></div>
            <span style="text-align:right">${cnt}</span>
          </div>`;
        })
        .join("");
    }

    const crcEl = document.getElementById("crc-summary");
    if (crcEl && stats) {
      const tot = stats.total_frames || 0;
      const bad = stats.bad_crc || 0;
      const okRate = tot + bad > 0 ? ((tot / (tot + bad)) * 100).toFixed(1) : "100.0";
      let devHtml = "";
      if (device) {
        const st = device.state || "UNKNOWN";
        const cls = st === "ONLINE" ? "badge-live" : (st === "RECONNECTING" ? "badge-warn" : (st === "ERROR" ? "badge-offline" : ""));
        const freqTxt = device.freq_mhz != null ? `${Number(device.freq_mhz).toFixed(3)}MHz` : "---";
        const srTxt = device.sample_rate_mhz != null ? `${Number(device.sample_rate_mhz).toFixed(2)}MSPS` : "";
        const gainTxt = device.gain_db != null ? `${device.gain_db}dB` : "---";
        const rateTxt = device.iq_mbps != null ? `${Number(device.iq_mbps).toFixed(2)}MB/s` : "0.00MB/s";
        const conflicts = (device.kernel_conflicts || []).length ? ` · DVB:${device.kernel_conflicts.join(",")}` : "";
        const errLine = device.error ? `<div class="badge-offline">SDR ERR: ${device.error}</div>` : "";
        devHtml =
          `<div>HW: <b class="${cls}">${st}</b> · ${device.device_name || device.backend || "SDR"} · ${rateTxt}</div>` +
          `<div>RF: <b>${freqTxt}</b> ${srTxt} · GAIN <b>${gainTxt}</b>${conflicts}</div>` +
          errLine;
      }
      crcEl.innerHTML =
        devHtml +
        `<div>ADS-B OK: <b>${stats.valid_crc ?? 0}</b> (${okRate}%) · 1B: <b>${stats.fixed_1bit ?? 0}</b> · BAD: <b>${bad}</b></div>` +
        `<div>AIS SHIPS: <b>${stats.ais_messages ?? 0}</b> (CH A:${stats.ais_ch_a ?? 0} / B:${stats.ais_ch_b ?? 0})</div>` +
        `<div>CPR G/L: <b>${stats.cpr_global_ok ?? 0}/${stats.cpr_local_ok ?? 0}</b> (REJ ${stats.cpr_rejected ?? 0})</div>`;
    }

    const logEl = document.getElementById("packet-log");
    if (logEl && recentFrames) {
      logEl.innerHTML = recentFrames
        .slice(0, 14)
        .map((f) => {
          const t = new Date(f.ts * 1000).toISOString().slice(11, 21);
          const isAis = String(f.df).startsWith("AIS");
          const dfLabel = isAis ? String(f.df) : `DF${String(f.df).padStart(2, "0")}`;
          const tc = isAis ? `CH-${f.tc || "A"}` : (f.tc ? `TC${String(f.tc).padStart(2, "0")}` : "----");
          const fix = f.fixed ? `*FIX${f.fixed}` : "";
          return `<div class="pkt-line">
            <span class="dim">${t}</span>
            <span>${dfLabel}</span>
            <span>${tc}</span>
            <span>${f.icao}</span>
            <span>${(f.callsign || "--------").padEnd(8, " ")}</span>
            <span class="dim">${f.hex}</span>
            <span>${f.rssi?.toFixed(1) ?? "---"}dB ${fix}</span>
          </div>`;
        })
        .join("");
    }
  }

  class TacticalAudio {
    constructor() {
      this.enabled = false;
      this.ctx = null;
      this._lastEmergTs = 0;
    }

    toggle() {
      this.enabled = !this.enabled;
      if (this.enabled && !this.ctx) {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (AudioCtx) this.ctx = new AudioCtx();
      }
      if (this.ctx && this.ctx.state === "suspended") {
        this.ctx.resume();
      }
      return this.enabled;
    }

    pingBlip(isEmergency) {
      if (!this.enabled || !this.ctx) return;
      const now = this.ctx.currentTime;
      if (isEmergency) {
        if (Date.now() - this._lastEmergTs < 2500) return;
        this._lastEmergTs = Date.now();
        this._tone(880, 0.12, 0.08, now);
        this._tone(660, 0.12, 0.08, now + 0.14);
      } else {
        this._tone(1320, 0.04, 0.02, now);
      }
    }

    _tone(freq, dur, gainVal, when) {
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, when);
      gain.gain.setValueAtTime(gainVal, when);
      gain.gain.exponentialRampToValueAtTime(0.0001, when + dur);
      osc.connect(gain);
      gain.connect(this.ctx.destination);
      osc.start(when);
      osc.stop(when + dur);
    }
  }

  global.Py1090Telemetry = {
    UNIT_PROFILES,
    getUnitProfile,
    getThemePalette,
    renderAltSparkline,
    renderPolarCoverage,
    renderRFDrawer,
    TacticalAudio,
  };
})(window);
