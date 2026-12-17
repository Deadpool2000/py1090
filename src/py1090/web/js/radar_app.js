"use strict";

(function () {
  const {
    renderAltSparkline,
    renderPolarCoverage,
    renderRFDrawer,
    TacticalAudio,
  } = window.Py1090Telemetry;

  const state = {
    snapshot: null,
    selectedIcao: null,
    filterMode: "all",
    search: "",
    altMin: 0,
    altMax: 60000,
    sortKey: "messages",
    sortAsc: false,
    metric: false,
    enrichCache: new Map(),
    enrichLoading: new Set(),
  };

  const audio = new TacticalAudio();
  const scopeCanvas = document.getElementById("radar-canvas");

  const scope = new window.RadarScope(scopeCanvas, {
    onSelectAircraft: (icao) => selectTarget(icao),
    onRangeChange: (nm) => updateRangeLabel(nm),
    onCursorMove: (lat, lon, brg, rng) => {
      document.getElementById("cursor-coords").textContent = `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
      const rngTxt = state.metric ? `${(rng * 1.852).toFixed(1)} KM` : `${rng.toFixed(1)} NM`;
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
        const rngTxt = state.metric ? `${(rng * 1.852).toFixed(1)} KM` : `${rng.toFixed(1)} NM`;
        txt.textContent = `${count} WPTS · LEG ${String(Math.round(brg)).padStart(3, "0")}° · TOTAL ${rngTxt}`;
      }
    },
    onSweepPing: (ac) => {
      audio.pingBlip(ac.is_emergency);
    },
  });

  function updateRangeLabel(nm) {
    const val = state.metric ? `${Math.round(nm * 1.852)} KM` : `${Math.round(nm)} NM`;
    document.getElementById("scope-range-nm").textContent = val;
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

  function filterAndSortAircraft(list) {
    const q = state.search.trim().toUpperCase();
    const filtered = list.filter((ac) => {
      if (state.filterMode === "mil" && !ac.is_military) return false;
      if (state.filterMode === "emerg" && !ac.is_emergency) return false;
      if (state.filterMode === "air" && ac.on_ground) return false;
      if (state.filterMode === "gnd" && !ac.on_ground) return false;

      const alt = typeof ac.altitude === "number" ? ac.altitude : null;
      if (alt !== null && (alt < state.altMin || alt > state.altMax)) return false;

      if (q) {
        const hay = `${ac.icao} ${ac.callsign || ""} ${ac.squawk || ""} ${ac.country || ""} ${ac.registration || ""}`.toUpperCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      // Pin emergencies at top
      if (a.is_emergency !== b.is_emergency) return a.is_emergency ? -1 : 1;

      const dir = state.sortAsc ? 1 : -1;
      const getVal = (x) => {
        switch (state.sortKey) {
          case "label": return x.label || x.icao;
          case "squawk": return x.squawk || "9999";
          case "alt": return typeof x.altitude === "number" ? x.altitude : -9999;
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

  function renderTable(aircraft) {
    const tbody = document.getElementById("track-tbody");
    document.getElementById("filtered-count").textContent = `${aircraft.length} TRK`;

    tbody.innerHTML = aircraft
      .map((ac) => {
        const cls = [
          ac.icao === state.selectedIcao ? "selected" : "",
          ac.is_military ? "mil" : "",
          ac.is_emergency ? "emerg" : "",
        ]
          .filter(Boolean)
          .join(" ");

        const altStr = ac.on_ground
          ? "GND"
          : typeof ac.altitude === "number"
          ? state.metric
            ? `${Math.round(ac.altitude * 0.3048)}m`
            : `${ac.altitude}`
          : "---";
        const spdStr =
          ac.speed != null
            ? Math.round(state.metric ? ac.speed * 1.852 : ac.speed)
            : "---";
        const rngStr =
          ac.distance_nm != null
            ? (state.metric ? ac.distance_nm * 1.852 : ac.distance_nm).toFixed(1)
            : "---";
        const sigStr = ac.rssi != null ? ac.rssi.toFixed(0) : "---";

        return `<tr data-icao="${ac.icao}" class="${cls}">
          <td><b>${ac.label || ac.icao}</b><div class="dim" style="font-size:9px">${ac.icao}</div></td>
          <td>${ac.squawk || "----"}</td>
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
        const ac = (state.snapshot?.aircraft || []).find((a) => a.icao === tr.dataset.icao);
        if (ac && ac.lat != null && ac.lon != null) {
          scope.centerLat = ac.lat;
          scope.centerLon = ac.lon;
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
      ? state.metric
        ? `${Math.round(alt * 0.3048)} m`
        : `${alt.toLocaleString()} ft`
      : "---";
    document.getElementById("dos-alt-src").textContent =
      `BARO ${ac.alt_baro ?? "---"} · GNSS ${ac.alt_geom ?? "---"}`;

    const vr = ac.vert_rate;
    document.getElementById("dos-vr").textContent =
      vr != null ? (vr > 0 ? `+${vr}` : `${vr}`) : "---";

    document.getElementById("dos-spd").textContent =
      ac.speed != null
        ? state.metric
          ? `${Math.round(ac.speed * 1.852)} km/h`
          : `${Math.round(ac.speed)} kt`
        : "---";
    document.getElementById("dos-ias").textContent =
      ac.airspeed_kt != null ? `${ac.airspeed_type || "AS"} ${Math.round(ac.airspeed_kt)} kt` : "GS VECTOR";

    const hdg = ac.track != null ? ac.track : ac.mag_heading;
    document.getElementById("dos-hdg").textContent =
      hdg != null ? `${String(Math.round(hdg)).padStart(3, "0")}°` : "---";

    const rngTxt =
      ac.distance_nm != null
        ? state.metric
          ? `${(ac.distance_nm * 1.852).toFixed(1)} km`
          : `${ac.distance_nm.toFixed(1)} NM`
        : "---";
    const brgTxt = ac.bearing_deg != null ? `${String(Math.round(ac.bearing_deg)).padStart(3, "0")}°` : "---";
    document.getElementById("dos-brg-rng").textContent = `${brgTxt} / ${rngTxt}`;
    document.getElementById("dos-pos").textContent =
      ac.lat != null ? `${ac.lat.toFixed(4)}, ${ac.lon.toFixed(4)}` : "NO CPR FIX";

    document.getElementById("dos-sqk-sig").textContent =
      `${ac.squawk || "----"} · ${ac.rssi != null ? ac.rssi.toFixed(1) + "dB" : "---"}`;
    document.getElementById("dos-msgs").textContent = `${ac.messages} MSGS · AGE ${ac.seen}s`;

    document.getElementById("dos-sel-alt").textContent =
      ac.selected_alt_ft != null ? `${ac.selected_alt_ft} ft` : "---";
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
    renderAltSparkline(document.getElementById("alt-sparkline"), ac.alt_history, state.metric);
  }

  function renderAll() {
    const snap = state.snapshot;
    if (!snap) return;

    document.getElementById("site-name").textContent = snap.site?.name || "PY1090 COMMAND";
    document.getElementById("source-label").textContent = snap.source || "LIVE RECEIVER";

    const list = snap.aircraft || [];
    const posCount = list.filter((a) => a.lat != null).length;
    document.getElementById("kpi-tracks").textContent = `${list.length} / ${posCount}`;
    document.getElementById("kpi-rate").textContent = `${(snap.stats?.msg_rate ?? 0).toFixed(1)}/s`;
    const maxR = snap.stats?.max_range_nm ?? 0;
    document.getElementById("kpi-range").textContent = state.metric
      ? `${(maxR * 1.852).toFixed(1)} KM`
      : `${maxR.toFixed(1)} NM`;
    document.getElementById("kpi-noise").textContent = `${(snap.stats?.noise_floor_dbfs ?? -55).toFixed(1)} dB`;

    // Alert banner
    const emergList = list.filter((a) => a.is_emergency);
    const conflicts = snap.conflicts || [];
    const banner = document.getElementById("alert-banner");
    const bannerText = document.getElementById("alert-text");
    if (emergList.length > 0) {
      banner.classList.remove("hidden", "advisory");
      bannerText.textContent = emergList
        .map((e) => `EMERGENCY SQUAWK ${e.squawk || e.emergency_state}: ${e.label} (${e.icao}) ALT ${e.altitude ?? "---"}`)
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

    const filtered = filterAndSortAircraft(list);
    renderTable(filtered);
    renderDossier(list);
    renderRFDrawer(snap.stats, snap.recent_frames);
    renderPolarCoverage(
      document.getElementById("polar-canvas"),
      snap.stats?.polar_range_nm,
      snap.stats?.max_range_nm
    );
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
  document.getElementById("theme-select").addEventListener("change", (e) => {
    document.documentElement.setAttribute("data-theme", e.target.value);
  });

  document.getElementById("btn-units").addEventListener("click", (e) => {
    state.metric = !state.metric;
    scope.metric = state.metric;
    e.target.textContent = state.metric ? "KM / M" : "NM / FT";
    updateRangeLabel(scope.rangeNm);
    renderAll();
  });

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
