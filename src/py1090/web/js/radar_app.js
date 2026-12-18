"use strict";

(function () {
  const {
    UNIT_PROFILES,
    getUnitProfile,
    renderAltSparkline,
    renderPolarCoverage,
    renderRFDrawer,
    TacticalAudio,
  } = window.Py1090Telemetry;

  const UNIT_ORDER = ["aviation", "metric", "miles", "si"];

  const state = {
    snapshot: null,
    selectedIcao: null,
    filterMode: "all",
    search: "",
    altMin: 0,
    altMax: 60000,
    sortKey: "messages",
    sortAsc: false,
    unitMode: "aviation",
    enrichCache: new Map(),
    enrichLoading: new Set(),
  };

  function units() {
    return getUnitProfile(state.unitMode);
  }

  const audio = new TacticalAudio();
  const scopeCanvas = document.getElementById("radar-canvas");

  const scope = new window.RadarScope(scopeCanvas, {
    onSelectAircraft: (icao) => selectTarget(icao),
    onRangeChange: (nm) => updateRangeLabel(nm),
    onCursorMove: (lat, lon, brg, rng) => {
      document.getElementById("cursor-coords").textContent = `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
      const u = units();
      const rngTxt = `${(rng * u.distFactor).toFixed(1)} ${u.distUnit.toUpperCase()}`;
      document.getElementById("cursor-brg-rng").textContent = `${String(Math.round(brg)).padStart(3, "0")}° / ${rngTxt}`;
    },
    onRulerUpdate: (brg, rng, count) => {
      const box = document.getElementById("ruler-readout");
      const txt = document.getElementById("ruler-text");
      if (!count) {
        box.classList.add("hidden");
        return;
      }
      box.classList.remove("hidden");
      if (count === 1 || brg == null) {
        txt.textContent = "WPT1 SET — CLICK NEXT WAYPOINT (DBL-CLICK TO CLEAR)";
      } else {
        const u = units();
        const rngTxt = `${(rng * u.distFactor).toFixed(1)} ${u.distUnit.toUpperCase()}`;
        txt.textContent = `${count} WPTS · LEG ${String(Math.round(brg)).padStart(3, "0")}° · TOTAL ${rngTxt}`;
      }
    },
    onSweepPing: (ac) => {
      audio.pingBlip(ac.is_emergency);
    },
  });

  function updateRangeLabel(nm) {
    const u = units();
    const val = `${Math.round(nm * u.distFactor)} ${u.distUnit.toUpperCase()}`;
    document.getElementById("scope-range-nm").textContent = val;
  }

  function setUnitMode(mode) {
    state.unitMode = UNIT_PROFILES[mode] ? mode : "aviation";
    scope.unitMode = state.unitMode;
    const u = units();
    const btn = document.getElementById("btn-units");
    if (btn) btn.textContent = u.label;
    const sel = document.getElementById("dos-unit-select");
    if (sel && sel.value !== state.unitMode) sel.value = state.unitMode;
    updateRangeLabel(scope.rangeNm);
    renderAll();
  }

  function fetchFlightEnrichment(icao, callsign) {
    if (!icao) return;
    const key = `${icao}:${callsign || ""}`;
    if (state.enrichCache.has(key) || state.enrichLoading.has(key)) return;
    state.enrichLoading.add(key);
    const btn = document.getElementById("btn-fetch-fr24");
    if (btn) btn.textContent = "LOADING...";

    const qs = callsign ? `?callsign=${encodeURIComponent(callsign)}` : "";
    fetch(`/api/enrich/${encodeURIComponent(icao)}${qs}`)
      .then((r) => r.json())
      .then((data) => {
        state.enrichCache.set(key, data);
        state.enrichCache.set(icao, data);
      })
      .catch(() => {})
      .finally(() => {
        state.enrichLoading.delete(key);
        if (btn) btn.textContent = "FR24 LOOKUP";
        renderAll();
      });
  }

  function selectTarget(icao) {
    state.selectedIcao = icao;
    scope.selectedIcao = icao;
    const followBtn = document.getElementById("btn-follow");
    if (!icao) {
      scope.followSelected = false;
      followBtn.disabled = true;
      followBtn.classList.remove("active");
    } else {
      followBtn.disabled = false;
      if (state.snapshot && state.snapshot.online_lookup) {
        const ac = (state.snapshot.aircraft || []).find((a) => a.icao === icao);
        fetchFlightEnrichment(icao, ac?.callsign);
      }
    }
    renderAll();
  }

  function filterAndSortTargets(list) {
    const q = state.search.trim().toUpperCase();
    const filtered = list.filter((t) => {
      const isSea = t.entity_type === "vessel";
      if (state.filterMode === "flights" && isSea) return false;
      if (state.filterMode === "ships" && !isSea) return false;
      if (state.filterMode === "mil" && !t.is_military) return false;
      if (state.filterMode === "emerg" && !t.is_emergency) return false;

      if (!isSea) {
        const alt = typeof t.altitude === "number" ? t.altitude : null;
        if (alt !== null && (alt < state.altMin || alt > state.altMax)) return false;
      }

      if (q) {
        const hay = `${t.icao} ${t.mmsi || ""} ${t.name || ""} ${t.callsign || ""} ${t.squawk || ""} ${t.country || ""} ${t.registration || ""} ${t.ship_type || ""} ${t.destination || ""}`.toUpperCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      if (a.is_emergency !== b.is_emergency) return a.is_emergency ? -1 : 1;

      const dir = state.sortAsc ? 1 : -1;
      const getVal = (x) => {
        switch (state.sortKey) {
          case "label": return x.label || x.icao;
          case "squawk": return x.entity_type === "vessel" ? (x.ship_category || "SEA") : (x.squawk || "9999");
          case "alt": return x.entity_type === "vessel" ? -1 : (typeof x.altitude === "number" ? x.altitude : -9999);
          case "speed": return x.speed ?? -1;
          case "rng": return x.distance_nm ?? 9999;
          case "rssi": return x.rssi ?? -99;
          default: return x.messages ?? 0;
        }
      };
      const va = getVal(a);
      const vb = getVal(b);
      if (va < vb) return -1 * dir;
      if (va > vb) return 1 * dir;
      return a.icao.localeCompare(b.icao);
    });
    return filtered;
  }

  function renderTable(targets) {
    const tbody = document.getElementById("track-tbody");
    document.getElementById("filtered-count").textContent = `${targets.length} TRK`;

    tbody.innerHTML = targets
      .map((t) => {
        const isSea = t.entity_type === "vessel";
        const cls = [
          t.icao === state.selectedIcao ? "selected" : "",
          isSea ? "sea" : "",
          t.is_military ? "mil" : "",
          t.is_emergency ? "emerg" : "",
        ]
          .filter(Boolean)
          .join(" ");

        const u = units();
        const altStr = isSea
          ? (t.ship_category || "SEA")
          : t.on_ground
          ? "GND"
          : typeof t.altitude === "number"
          ? `${Math.round(t.altitude * u.altFactor)}${u.altUnit === "m" ? "m" : ""}`
          : "---";
        const spdStr =
          t.speed != null
            ? isSea
              ? (t.speed * u.speedFactor).toFixed(1)
              : Math.round(t.speed * u.speedFactor)
            : "---";
        const rngStr =
          t.distance_nm != null
            ? (t.distance_nm * u.distFactor).toFixed(1)
            : "---";
        const sigStr = t.rssi != null ? t.rssi.toFixed(0) : "---";
        const col2 = isSea ? "AIS" : (t.squawk || "----");
        const subId = isSea ? `MMSI ${t.mmsi}` : t.icao;

        return `<tr data-icao="${t.icao}" class="${cls}">
          <td><b>${t.label || t.icao}</b><div class="dim" style="font-size:9px">${subId}</div></td>
          <td>${col2}</td>
          <td class="num">${altStr}</td>
          <td class="num">${spdStr}</td>
          <td class="num">${rngStr}</td>
          <td class="num">${sigStr}</td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll("tr").forEach((tr) => {
      tr.addEventListener("click", () => selectTarget(tr.dataset.icao));
      tr.addEventListener("dblclick", () => {
        const all = [...(state.snapshot?.aircraft || []), ...(state.snapshot?.vessels || [])];
        const t = all.find((x) => x.icao === tr.dataset.icao);
        if (t && t.lat != null && t.lon != null) {
          scope.centerLat = t.lat;
          scope.centerLon = t.lon;
        }
      });
    });
  }

  function renderDossier(list) {
    const emptyEl = document.getElementById("dossier-empty");
    const contentEl = document.getElementById("dossier-content");
    const ac = list.find((a) => a.icao === state.selectedIcao);

    if (!ac) {
      emptyEl.classList.remove("hidden");
      contentEl.classList.add("hidden");
      return;
    }

    emptyEl.classList.add("hidden");
    contentEl.classList.remove("hidden");

    const u = units();
    const isSea = ac.entity_type === "vessel";
    const fr24Btn = document.getElementById("btn-fetch-fr24");
    const sparkEl = document.getElementById("alt-sparkline");
    const vrUnitEl = document.getElementById("dos-vr-unit");

    if (isSea) {
      document.getElementById("dos-photo-wrap").classList.add("hidden");
      document.getElementById("dos-route-card").classList.add("hidden");
      if (fr24Btn) fr24Btn.classList.add("hidden");

      document.getElementById("dos-callsign").textContent = ac.name || ac.mmsi;
      document.getElementById("dos-airline").textContent = `${ac.ship_type || "Vessel"}${ac.destination ? " → " + ac.destination : ""}`;
      document.getElementById("dos-icao-line").textContent =
        `MMSI ${ac.mmsi}${ac.imo ? " · IMO " + ac.imo : ""}${ac.callsign ? " · CALL " + ac.callsign : ""} · ${ac.country}`;
      document.getElementById("dos-phase").textContent = (ac.nav_status || "AT SEA").toUpperCase();
      const fmtLen = (m) => (m != null ? `${Math.round(m * u.lenFactor)}${u.lenUnit}` : "?");
      const dims = ac.length_m ? `${fmtLen(ac.length_m)} × ${fmtLen(ac.beam_m)}` : "---";
      const draughtStr = ac.draught_m != null ? `${(ac.draught_m * u.lenFactor).toFixed(1)}${u.lenUnit}` : "---";
      document.getElementById("dos-model-line").textContent =
        `DIM: ${dims} · DRAUGHT: ${draughtStr} · AIS CH ${ac.channel || "A"}`;

      const badges = [`<span class="tbadge">AIS VESSEL</span>`];
      if (ac.is_emergency) badges.push(`<span class="tbadge emerg">AIS SOS</span>`);
      if (ac.is_military) badges.push(`<span class="tbadge mil">NAVAL / SAR</span>`);
      document.getElementById("dos-badges").innerHTML = badges.join("");

      document.getElementById("dos-alt").textContent = "SEA LEVEL";
      document.getElementById("dos-alt-src").textContent = ac.ship_category || "MARITIME";
      document.getElementById("dos-vr").textContent = ac.rot_deg_min != null ? `${ac.rot_deg_min}°/m` : "---";
      if (vrUnitEl) vrUnitEl.textContent = "RATE OF TURN";
      document.getElementById("dos-spd").textContent =
        ac.speed != null
          ? `${(ac.speed * u.speedFactor).toFixed(1)} ${u.speedUnit}`
          : "---";
      document.getElementById("dos-ias").textContent = "SOG";
      const hdg = ac.track != null ? ac.track : ac.mag_heading;
      document.getElementById("dos-hdg").textContent = hdg != null ? `${String(Math.round(hdg)).padStart(3, "0")}°` : "---";

      const rngTxt =
        ac.distance_nm != null
          ? `${(ac.distance_nm * u.distFactor).toFixed(1)} ${u.distUnit}`
          : "---";
      const brgTxt = ac.bearing_deg != null ? `${String(Math.round(ac.bearing_deg)).padStart(3, "0")}°` : "---";
      document.getElementById("dos-brg-rng").textContent = `${brgTxt} / ${rngTxt}`;
      document.getElementById("dos-pos").textContent = ac.lat != null ? `${ac.lat.toFixed(4)}, ${ac.lon.toFixed(4)}` : "NO GPS FIX";
      document.getElementById("dos-sqk-sig").textContent = `CH ${ac.channel || "A"} · ${ac.rssi != null ? ac.rssi.toFixed(1) + "dB" : "---"}`;
      document.getElementById("dos-msgs").textContent = `${ac.messages} MSGS · AGE ${ac.seen}s`;
      document.getElementById("dos-sel-alt").textContent = ac.destination || "---";
      document.getElementById("dos-qnh").textContent = draughtStr;
      document.getElementById("dos-modes").textContent = ac.nav_status || "---";
      document.getElementById("dos-adsb").textContent = `MMSI ${ac.mmsi} · ${ac.iso2}`;
      document.getElementById("dos-raw-hex").textContent = ac.last_hex || "---";
      if (sparkEl) renderAltSparkline(sparkEl, [], state.unitMode);
      return;
    }

    if (fr24Btn) fr24Btn.classList.remove("hidden");

    const enrichKey = `${ac.icao}:${ac.callsign || ""}`;
    const online = state.enrichCache.get(enrichKey) || state.enrichCache.get(ac.icao) || null;

    const reg = (online && online.registration) || ac.registration || "NO REG";
    const airline = (online && (online.airline || online.operator)) || ac.airline || (ac.is_military ? "MILITARY / GOV" : "CIVIL / PRIVATE");
    const model = (online && online.type) || ac.aircraft_model || "UNKNOWN TYPE";
    const typeCode = (online && online.icao_type) || ac.icao_type || "---";

    document.getElementById("dos-callsign").textContent = ac.callsign || ac.icao;
    document.getElementById("dos-airline").textContent = airline;
    document.getElementById("dos-icao-line").textContent =
      `HEX ${ac.icao} · REG ${reg} · ${ac.country} (${ac.iso2})`;
    document.getElementById("dos-phase").textContent = ac.flight_phase || "AIRBORNE";
    document.getElementById("dos-model-line").textContent = `AIRCRAFT: ${typeCode} · ${model}`;

    const photoWrap = document.getElementById("dos-photo-wrap");
    if (online && online.photo_url) {
      photoWrap.classList.remove("hidden");
      document.getElementById("dos-photo").src = online.photo_url;
      document.getElementById("dos-photo-credit").textContent = online.photo_credit ? `© ${online.photo_credit}` : "";
    } else {
      photoWrap.classList.add("hidden");
    }

    const routeCard = document.getElementById("dos-route-card");
    if (online && online.origin && online.destination) {
      routeCard.classList.remove("hidden");
      document.getElementById("dos-orig-iata").textContent = online.origin.iata || "---";
      document.getElementById("dos-orig-city").textContent = online.origin.city || online.origin.name || "";
      document.getElementById("dos-dest-iata").textContent = online.destination.iata || "---";
      document.getElementById("dos-dest-city").textContent = online.destination.city || online.destination.name || "";
    } else {
      routeCard.classList.add("hidden");
    }

    const badges = [];
    if (ac.is_emergency) badges.push(`<span class="tbadge emerg">EMERG ${ac.squawk || ac.emergency_state}</span>`);
    if (ac.is_military) badges.push(`<span class="tbadge mil">MILITARY</span>`);
    if (ac.category) badges.push(`<span class="tbadge">CAT ${ac.category}</span>`);
    document.getElementById("dos-badges").innerHTML = badges.join("");

    const alt = typeof ac.altitude === "number" ? ac.altitude : null;
    document.getElementById("dos-alt").textContent = ac.on_ground
      ? "ON GROUND"
      : alt != null
      ? `${Math.round(alt * u.altFactor).toLocaleString()} ${u.altUnit}`
      : "---";
    const fmtAltVal = (v) => (v != null ? `${Math.round(v * u.altFactor)}${u.altUnit}` : "---");
    document.getElementById("dos-alt-src").textContent =
      `BARO ${fmtAltVal(ac.alt_baro)} · GNSS ${fmtAltVal(ac.alt_geom)}`;

    const vr = ac.vert_rate;
    if (vrUnitEl) vrUnitEl.textContent = u.vrUnit;
    if (vr != null) {
      const vrConv = vr * u.vrFactor;
      const vrStr = u.vrDecimals ? vrConv.toFixed(u.vrDecimals) : `${Math.round(vrConv)}`;
      document.getElementById("dos-vr").textContent = vr > 0 ? `+${vrStr}` : `${vrStr}`;
    } else {
      document.getElementById("dos-vr").textContent = "---";
    }

    document.getElementById("dos-spd").textContent =
      ac.speed != null
        ? `${(u.speedUnit === "m/s" ? (ac.speed * u.speedFactor).toFixed(1) : Math.round(ac.speed * u.speedFactor))} ${u.speedUnit}`
        : "---";
    document.getElementById("dos-ias").textContent =
      ac.airspeed_kt != null
        ? `${ac.airspeed_type || "AS"} ${Math.round(ac.airspeed_kt * u.speedFactor)} ${u.speedUnit}`
        : "GS VECTOR";

    const hdg = ac.track != null ? ac.track : ac.mag_heading;
    document.getElementById("dos-hdg").textContent =
      hdg != null ? `${String(Math.round(hdg)).padStart(3, "0")}°` : "---";

    const rngTxt =
      ac.distance_nm != null
        ? `${(ac.distance_nm * u.distFactor).toFixed(1)} ${u.distUnit}`
        : "---";
    const brgTxt = ac.bearing_deg != null ? `${String(Math.round(ac.bearing_deg)).padStart(3, "0")}°` : "---";
    document.getElementById("dos-brg-rng").textContent = `${brgTxt} / ${rngTxt}`;
    document.getElementById("dos-pos").textContent =
      ac.lat != null ? `${ac.lat.toFixed(4)}, ${ac.lon.toFixed(4)}` : "NO CPR FIX";

    document.getElementById("dos-sqk-sig").textContent =
      `${ac.squawk || "----"} · ${ac.rssi != null ? ac.rssi.toFixed(1) + "dB" : "---"}`;
    document.getElementById("dos-msgs").textContent = `${ac.messages} MSGS · AGE ${ac.seen}s`;

    document.getElementById("dos-sel-alt").textContent =
      ac.selected_alt_ft != null ? `${Math.round(ac.selected_alt_ft * u.altFactor)} ${u.altUnit}` : "---";
    document.getElementById("dos-qnh").textContent =
      ac.qnh_hpa != null ? `${ac.qnh_hpa} hPa` : "---";
    const modes = [
      ac.autopilot ? "AP" : null,
      ac.vnav ? "VNAV" : null,
      ac.alt_hold ? "ALTHLD" : null,
      ac.tcas ? "TCAS" : null,
    ]
      .filter(Boolean)
      .join(" · ");
    document.getElementById("dos-modes").textContent = modes || "NONE";
    document.getElementById("dos-adsb").textContent =
      `VER ${ac.adsb_version ?? "-"} · NACp ${ac.nacp ?? "-"} · SIL ${ac.sil ?? "-"}`;

    document.getElementById("dos-raw-hex").textContent = ac.last_hex || "---";
    renderAltSparkline(document.getElementById("alt-sparkline"), ac.alt_history, state.unitMode);
  }

  function renderAll() {
    const snap = state.snapshot;
    if (!snap) return;

    document.getElementById("site-name").textContent = snap.site?.name || "PY1090 COMMAND";
    document.getElementById("source-label").textContent = snap.source || "LIVE RECEIVER";

    const acList = snap.aircraft || [];
    const seaList = snap.vessels || [];
    const combinedList = [...acList, ...seaList];
    const posCount = combinedList.filter((a) => a.lat != null).length;
    if (seaList.length > 0 || snap.mode === "sea" || snap.mode === "both") {
      document.getElementById("kpi-tracks").textContent = `${acList.length}A · ${seaList.length}S`;
    } else {
      document.getElementById("kpi-tracks").textContent = `${acList.length} / ${posCount}`;
    }
    document.getElementById("kpi-rate").textContent = `${(snap.stats?.msg_rate ?? 0).toFixed(1)}/s`;
    const u = units();
    const maxR = snap.stats?.max_range_nm ?? 0;
    document.getElementById("kpi-range").textContent = `${(maxR * u.distFactor).toFixed(1)} ${u.distUnit.toUpperCase()}`;
    document.getElementById("kpi-noise").textContent = `${(snap.stats?.noise_floor_dbfs ?? -55).toFixed(1)} dB`;

    const sdrEl = document.getElementById("kpi-sdr");
    const sdrBox = document.getElementById("kpi-sdr-box");
    if (sdrEl && snap.device) {
      const d = snap.device;
      const st = d.state || "UNKNOWN";
      if (st === "ONLINE") {
        sdrEl.textContent = `ONLINE ${(d.iq_mbps ?? 0).toFixed(1)}M/s`;
        sdrEl.className = "kpi-value mono badge-live";
      } else if (st === "RECONNECTING") {
        sdrEl.textContent = `RETRY #${d.reconnects ?? 1}`;
        sdrEl.className = "kpi-value mono badge-warn";
      } else if (st === "ERROR") {
        sdrEl.textContent = "ERROR";
        sdrEl.className = "kpi-value mono badge-offline";
      } else {
        sdrEl.textContent = st;
        sdrEl.className = "kpi-value mono";
      }
      if (sdrBox) {
        const parts = [
          `Device: ${d.device_name || d.backend || "SDR"}`,
          d.serial ? `Serial: ${d.serial}` : null,
          d.freq_mhz != null ? `Freq: ${d.freq_mhz} MHz` : null,
          d.sample_rate_mhz != null ? `Rate: ${d.sample_rate_mhz} MSPS` : null,
          d.gain_db != null ? `Gain: ${d.gain_db} dB` : null,
          `Uptime: ${d.uptime_sec ?? 0}s`,
          (d.kernel_conflicts || []).length ? `DVB Conflicts: ${d.kernel_conflicts.join(", ")}` : null,
          d.error ? `Error: ${d.error}` : null,
        ].filter(Boolean);
        sdrBox.title = parts.join(" | ");
      }
    }

    // Alert banner
    const emergList = combinedList.filter((a) => a.is_emergency);
    const conflicts = snap.conflicts || [];
    const banner = document.getElementById("alert-banner");
    const bannerText = document.getElementById("alert-text");
    if (emergList.length > 0) {
      banner.classList.remove("hidden", "advisory");
      bannerText.textContent = emergList
        .map((e) => `EMERGENCY ${e.squawk || e.emergency_state || "SOS"}: ${e.label} (${e.icao})`)
        .join("  |  ");
    } else if (conflicts.length > 0) {
      banner.classList.remove("hidden");
      banner.classList.add("advisory");
      bannerText.textContent = conflicts
        .map((c) => `CPA ${c.severity}: ${c.callsign_a} / ${c.callsign_b} — ${c.cpa_nm} NM (T-${c.cpa_sec}s, Δ${c.vertical_ft}ft)`)
        .join("  |  ");
    } else {
      banner.classList.add("hidden");
    }

    const filtered = filterAndSortTargets(combinedList);
    renderTable(filtered);
    renderDossier(combinedList);
    renderRFDrawer(snap.stats, snap.recent_frames, snap.device);
    renderPolarCoverage(
      document.getElementById("polar-canvas"),
      snap.stats?.polar_range_nm,
      snap.stats?.max_range_nm
    );

    if (snap.mode) {
      document.querySelectorAll("#rx-mode-switch .mode-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.mode === snap.mode);
      });
    }
  }

  // Zulu UTC Clock
  setInterval(() => {
    document.getElementById("zulu-clock").textContent = new Date().toISOString().slice(11, 19) + "Z";
  }, 1000);

  let activeWs = null;

  function fetchSnapshotOnce() {
    fetch("/api/snapshot", { cache: "no-store" })
      .then((r) => r.json())
      .then((data) => {
        state.snapshot = data;
        scope.updateData(data);
        renderAll();
      })
      .catch(() => {});
  }

  // WebSocket Stream with Auto-Reconnect
  function connectWebSocket() {
    const badge = document.getElementById("link-badge");
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${location.host}/ws`;
    const ws = new WebSocket(wsUrl);
    activeWs = ws;

    ws.onopen = () => {
      badge.textContent = "WS LIVE";
      badge.className = "kpi-value badge-live";
    };
    ws.onmessage = (evt) => {
      try {
        state.snapshot = JSON.parse(evt.data);
        scope.updateData(state.snapshot);
        renderAll();
      } catch (err) {
        console.error("WS parse error", err);
      }
    };
    ws.onclose = () => {
      if (activeWs === ws) activeWs = null;
      badge.textContent = "HTTP FALLBACK";
      badge.className = "kpi-value badge-offline";
      setTimeout(connectWebSocket, 1500);
    };
    ws.onerror = () => ws.close();
  }

  // Initial REST bootstrap + WebSocket stream + HTTP fallback poll when WS is down
  fetchSnapshotOnce();
  connectWebSocket();
  setInterval(() => {
    if (!activeWs || activeWs.readyState !== WebSocket.OPEN) {
      fetchSnapshotOnce();
    }
  }, 1000);

  // UI Event Bindings
  function applyReceiverMode(mode) {
    document.querySelectorAll("#rx-mode-switch .mode-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === mode);
    });
    // Also sync map/table filter to match chosen mode seamlessly
    const filterMap = { air: "flights", sea: "ships", both: "all" };
    const targetFilter = filterMap[mode] || "all";
    state.filterMode = targetFilter;
    scope.entityFilter = targetFilter === "all" ? "all" : targetFilter;
    document.querySelectorAll(".chip").forEach((c) => {
      c.classList.toggle("active", c.dataset.filter === targetFilter);
    });

    if (activeWs && activeWs.readyState === WebSocket.OPEN) {
      activeWs.send(JSON.stringify({ action: "set_mode", mode }));
    }
    fetch(`/api/mode?mode=${encodeURIComponent(mode)}`, { cache: "no-store" })
      .then((r) => r.json())
      .then((info) => {
        if (info.source) document.getElementById("source-label").textContent = info.source;
      })
      .catch(() => {});
  }

  document.querySelectorAll("#rx-mode-switch .mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyReceiverMode(btn.dataset.mode));
  });

  document.getElementById("theme-select").addEventListener("change", (e) => {
    document.documentElement.setAttribute("data-theme", e.target.value);
  });

  document.getElementById("btn-units").addEventListener("click", () => {
    const nextIdx = (UNIT_ORDER.indexOf(state.unitMode) + 1) % UNIT_ORDER.length;
    setUnitMode(UNIT_ORDER[nextIdx]);
  });

  const dosUnitSel = document.getElementById("dos-unit-select");
  if (dosUnitSel) {
    dosUnitSel.addEventListener("change", (e) => setUnitMode(e.target.value));
  }

  document.getElementById("btn-audio").addEventListener("click", (e) => {
    const on = audio.toggle();
    e.target.textContent = on ? "AUDIO: ON" : "AUDIO: OFF";
    e.target.classList.toggle("active", on);
  });

  // Panel Minimize / Maximize / Restore Management
  const panelEls = {
    tracks: document.getElementById("panel-tracks"),
    scope: document.getElementById("panel-scope"),
    dossier: document.getElementById("panel-dossier"),
    drawer: document.getElementById("rf-drawer"),
  };

  function syncWindowButtons() {
    const anyMax = Object.values(panelEls).some((el) => el && el.classList.contains("is-maximized"));
    document.body.classList.toggle("has-maximized", anyMax);
    document.body.classList.toggle(
      "drawer-maximized",
      Boolean(panelEls.drawer && panelEls.drawer.classList.contains("is-maximized"))
    );

    const drawerBtn = document.getElementById("btn-drawer");
    if (drawerBtn && panelEls.drawer) {
      const hiddenOrMin =
        panelEls.drawer.classList.contains("hidden") ||
        panelEls.drawer.classList.contains("is-minimized");
      drawerBtn.classList.toggle("active", !hiddenOrMin);
    }

    document.querySelectorAll('.win-btn[data-action="max"]').forEach((btn) => {
      const el = panelEls[btn.dataset.comp];
      const isMax = Boolean(el && el.classList.contains("is-maximized"));
      btn.textContent = isMax ? "🗗" : "⛶";
      btn.title = isMax ? "Restore Panel" : "Maximize Panel";
    });
    document.querySelectorAll('.win-btn[data-action="min"]').forEach((btn) => {
      const el = panelEls[btn.dataset.comp];
      const isMin = Boolean(el && el.classList.contains("is-minimized"));
      btn.textContent = isMin ? "+" : "—";
      btn.title = isMin ? "Restore Panel" : "Minimize Panel";
    });

    requestAnimationFrame(() => scope._resize());
  }

  function resetLayout() {
    Object.values(panelEls).forEach((el) => {
      if (!el) return;
      el.classList.remove("is-minimized", "is-maximized", "hidden");
    });
    syncWindowButtons();
  }

  document.querySelectorAll(".win-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const comp = btn.dataset.comp;
      const action = btn.dataset.action;
      const el = panelEls[comp];
      if (!el) return;

      if (action === "min") {
        el.classList.remove("is-maximized");
        el.classList.toggle("is-minimized");
      } else if (action === "max") {
        const wasMax = el.classList.contains("is-maximized");
        Object.values(panelEls).forEach((p) => p && p.classList.remove("is-maximized"));
        if (!wasMax) {
          el.classList.remove("is-minimized", "hidden");
          el.classList.add("is-maximized");
        }
      }
      syncWindowButtons();
    });
  });

  document.querySelectorAll(".minimized-rail").forEach((rail) => {
    rail.addEventListener("click", () => {
      const el = panelEls[rail.dataset.restore];
      if (!el) return;
      el.classList.remove("is-minimized");
      syncWindowButtons();
    });
  });

  document.getElementById("btn-reset-layout").addEventListener("click", resetLayout);

  document.getElementById("btn-drawer").addEventListener("click", () => {
    const drawer = panelEls.drawer;
    if (!drawer) return;
    drawer.classList.remove("is-maximized");
    if (drawer.classList.contains("hidden") || drawer.classList.contains("is-minimized")) {
      drawer.classList.remove("hidden", "is-minimized");
    } else {
      drawer.classList.add("is-minimized");
    }
    syncWindowButtons();
  });

  document.getElementById("track-search").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderAll();
  });

  document.getElementById("alt-min").addEventListener("change", (e) => {
    state.altMin = Number(e.target.value) || 0;
    renderAll();
  });
  document.getElementById("alt-max").addEventListener("change", (e) => {
    state.altMax = Number(e.target.value) || 60000;
    renderAll();
  });

  document.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      btn.classList.add("active");
      state.filterMode = btn.dataset.filter;
      if (state.filterMode === "flights") scope.entityFilter = "flights";
      else if (state.filterMode === "ships") scope.entityFilter = "ships";
      else scope.entityFilter = "all";
      renderAll();
    });
  });

  document.querySelectorAll(".track-table thead th[data-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      const k = th.dataset.sort;
      if (state.sortKey === k) state.sortAsc = !state.sortAsc;
      else {
        state.sortKey = k;
        state.sortAsc = k === "label" || k === "rng";
      }
      renderAll();
    });
  });

  function toggleScopeBtn(id, prop) {
    document.getElementById(id).addEventListener("click", (e) => {
      scope[prop] = !scope[prop];
      e.target.classList.toggle("active", scope[prop]);
    });
  }

  document.getElementById("map-select").addEventListener("change", (e) => {
    scope.mapMode = e.target.value;
  });

  toggleScopeBtn("btn-sweep", "showSweep");
  toggleScopeBtn("btn-vectors", "showVectors");
  toggleScopeBtn("btn-polar", "showPolar");
  toggleScopeBtn("btn-grid", "showGrid");
  toggleScopeBtn("btn-cpa", "showCPA");

  document.getElementById("btn-trails").addEventListener("click", (e) => {
    const order = ["ALL", "SELECTED", "OFF"];
    scope.pathMode = order[(order.indexOf(scope.pathMode) + 1) % order.length];
    e.target.textContent = `PATH: ${scope.pathMode}`;
    e.target.classList.toggle("active", scope.pathMode !== "OFF");
  });

  document.getElementById("btn-labels").addEventListener("click", (e) => {
    const order = ["FULL", "COMPACT", "OFF"];
    scope.labelMode = order[(order.indexOf(scope.labelMode) + 1) % order.length];
    e.target.textContent = `DATA: ${scope.labelMode}`;
    e.target.classList.toggle("active", scope.labelMode !== "OFF");
  });

  document.getElementById("btn-ruler").addEventListener("click", (e) => {
    scope.rulerMode = !scope.rulerMode;
    if (!scope.rulerMode) {
      scope.rulerPoints = [];
      document.getElementById("ruler-readout").classList.add("hidden");
    }
    e.target.classList.toggle("active", scope.rulerMode);
  });

  document.getElementById("btn-center").addEventListener("click", () => {
    scope.recenter();
    updateRangeLabel(scope.rangeNm);
  });

  document.getElementById("btn-follow").addEventListener("click", (e) => {
    if (!state.selectedIcao) return;
    scope.followSelected = !scope.followSelected;
    e.target.classList.toggle("active", scope.followSelected);
  });

  document.getElementById("btn-fetch-fr24").addEventListener("click", () => {
    if (!state.selectedIcao || !state.snapshot) return;
    const ac = (state.snapshot.aircraft || []).find((a) => a.icao === state.selectedIcao);
    fetchFlightEnrichment(state.selectedIcao, ac?.callsign);
  });

  window.addEventListener("keydown", (e) => {
    if (document.activeElement && document.activeElement.tagName === "INPUT") return;
    if (e.key === "Escape") {
      if (document.body.classList.contains("has-maximized")) {
        Object.values(panelEls).forEach((p) => p && p.classList.remove("is-maximized"));
        syncWindowButtons();
      } else {
        selectTarget(null);
      }
    }
    else if (e.key.toLowerCase() === "c") scope.recenter();
    else if (e.key.toLowerCase() === "s") document.getElementById("btn-sweep").click();
  });
})();
