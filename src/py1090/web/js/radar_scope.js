"use strict";

(function (global) {
  const DEG2RAD = Math.PI / 180;
  const RAD2DEG = 180 / Math.PI;
  const TILE_SIZE = 256;
  const MAX_LAT = 85.05112878;

  const TILE_LAYERS = {
    dark: {
      // Keyless OpenStreetMap tiles styled as a dark tactical radar basemap via Canvas filter
      url: (z, x, y) => `https://tile.openstreetmap.org/${z}/${x}/${y}.png`,
      filter: "invert(92%) hue-rotate(180deg) brightness(80%) contrast(108%) saturate(45%)",
      scrim: "rgba(2, 10, 6, 0.28)",
    },
    osm: {
      url: (z, x, y) => `https://tile.openstreetmap.org/${z}/${x}/${y}.png`,
      filter: "none",
      scrim: "rgba(2, 10, 8, 0.42)",
    },
    satellite: {
      url: (z, x, y) =>
        `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${z}/${y}/${x}`,
      filter: "brightness(78%) contrast(108%)",
      scrim: "rgba(2, 8, 6, 0.28)",
    },
  };

  function clampLat(lat) {
    return Math.max(-MAX_LAT, Math.min(MAX_LAT, lat));
  }

  function haversineNm(lat1, lon1, lat2, lon2) {
    const p1 = lat1 * DEG2RAD;
    const p2 = lat2 * DEG2RAD;
    const dp = (lat2 - lat1) * DEG2RAD;
    const dl = (lon2 - lon1) * DEG2RAD;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * 3440.065 * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  function bearingDeg(lat1, lon1, lat2, lon2) {
    const p1 = lat1 * DEG2RAD;
    const p2 = lat2 * DEG2RAD;
    const dl = (lon2 - lon1) * DEG2RAD;
    const y = Math.sin(dl) * Math.cos(p2);
    const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
    return ((Math.atan2(y, x) * RAD2DEG) + 360) % 360;
  }

  function latLonToWorld(lat, lon, zoom) {
    const scale = TILE_SIZE * Math.pow(2, zoom);
    const cLat = clampLat(lat);
    const sinLat = Math.sin(cLat * DEG2RAD);
    const x = ((lon + 180) / 360) * scale;
    const y = (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * scale;
    return { x, y };
  }

  function worldToLatLon(wx, wy, zoom) {
    const scale = TILE_SIZE * Math.pow(2, zoom);
    const lon = (wx / scale) * 360 - 180;
    const n = Math.PI - (2 * Math.PI * wy) / scale;
    const lat = RAD2DEG * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
    return { lat: clampLat(lat), lon };
  }

  function altitudeColor(altFt, fallbackColor) {
    if (altFt == null) return fallbackColor;
    if (altFt < 3000) return "#ff8c2b";
    if (altFt < 10000) return "#ffd43b";
    if (altFt < 20000) return "#2eff7b";
    if (altFt < 32000) return "#18e0ff";
    return "#7aa2ff";
  }

  class RadarScope {
    constructor(canvas, callbacks) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.callbacks = callbacks || {};

      // Site & Camera (Web Mercator zoom + center)
      this.siteConfigured = false;
      this.siteLat = null;
      this.siteLon = null;
      this.centerLat = null;
      this.centerLon = null;
      this.zoom = 7.6;
      this.rangeNm = 120;

      // Display toggles
      this.mapMode = "dark"; // dark | osm | satellite | none
      this.showSweep = true;
      this.pathMode = "ALL"; // ALL | SELECTED | OFF
      this.showVectors = true;
      this.labelMode = "FULL"; // FULL | COMPACT | OFF
      this.showPolar = true;
      this.showGrid = true;
      this.showCPA = true;
      this.unitMode = "aviation";
      this.rulerMode = false;
      this.followSelected = false;

      // Live Data
      this.aircraft = [];
      this.vessels = [];
      this.entityFilter = "all"; // all | flights | ships
      this.conflicts = [];
      this.polarSectors = [];
      this.selectedIcao = null;
      this.hoveredIcao = null;

      // Tile cache
      this._tiles = new Map();

      // Animation / Phosphor state
      this.sweepAngleDeg = 0;
      this._lastFrameTs = performance.now();
      this._blipFlash = new Map();
      this._hitTargets = [];

      // Pan / Zoom / Path Drawing interaction
      this._dragging = false;
      this._dragMoved = false;
      this._dragStartX = 0;
      this._dragStartY = 0;
      this._dragStartWorld = null;
      this.cursorLat = null;
      this.cursorLon = null;
      this.rulerPoints = [];

      this._bindEvents();
      this._resize();
      requestAnimationFrame((ts) => this._loop(ts));
    }

    _resize() {
      const rect = this.canvas.parentElement.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.width = Math.max(100, rect.width);
      this.height = Math.max(100, rect.height);
      this.canvas.width = Math.floor(this.width * dpr);
      this.canvas.height = Math.floor(this.height * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this._syncRangeFromZoom();
    }

    _pxPerNm() {
      const lat = this.centerLat != null ? this.centerLat : 0;
      const metersPerPx = (156543.03392 * Math.cos(lat * DEG2RAD)) / Math.pow(2, this.zoom);
      return 1852.0 / Math.max(0.01, metersPerPx);
    }

    _syncRangeFromZoom() {
      const pxNm = this._pxPerNm();
      this.rangeNm = Math.max(1, (Math.min(this.width, this.height) * 0.45) / pxNm);
      if (this.callbacks.onRangeChange) {
        this.callbacks.onRangeChange(this.rangeNm);
      }
    }

    latLonToScreen(lat, lon) {
      if (this.centerLat == null || this.centerLon == null) {
        return { x: this.width * 0.5, y: this.height * 0.5 };
      }
      const cWorld = latLonToWorld(this.centerLat, this.centerLon, this.zoom);
      const pWorld = latLonToWorld(lat, lon, this.zoom);
      return {
        x: this.width * 0.5 + (pWorld.x - cWorld.x),
        y: this.height * 0.5 + (pWorld.y - cWorld.y),
      };
    }

    screenToLatLon(x, y) {
      const cWorld = latLonToWorld(this.centerLat, this.centerLon, this.zoom);
      const wx = cWorld.x + (x - this.width * 0.5);
      const wy = cWorld.y + (y - this.height * 0.5);
      return worldToLatLon(wx, wy, this.zoom);
    }

    recenter() {
      this.followSelected = false;
      if (this.siteLat != null && this.siteLon != null) {
        this.centerLat = this.siteLat;
        this.centerLon = this.siteLon;
      }
      this.zoom = 7.6;
      this._syncRangeFromZoom();
    }

    updateData(snapshot) {
      if (snapshot.site) {
        this.siteConfigured = Boolean(snapshot.site.configured);
        const refLat = snapshot.site.configured ? snapshot.site.lat : snapshot.site.center_lat;
        const refLon = snapshot.site.configured ? snapshot.site.lon : snapshot.site.center_lon;
        if (refLat != null && refLon != null) {
          const firstFix = this.centerLat == null || this.centerLon == null;
          this.siteLat = refLat;
          this.siteLon = refLon;
          if (firstFix) {
            this.centerLat = refLat;
            this.centerLon = refLon;
            this._syncRangeFromZoom();
          }
        }
      }
      this.aircraft = snapshot.aircraft || [];
      this.vessels = snapshot.vessels || [];
      this.conflicts = snapshot.conflicts || [];
      this.polarSectors = (snapshot.stats && snapshot.stats.polar_range_nm) || [];

      if (this.followSelected && this.selectedIcao) {
        const sel =
          this.aircraft.find((a) => a.icao === this.selectedIcao) ||
          this.vessels.find((v) => v.icao === this.selectedIcao);
        if (sel && sel.lat != null && sel.lon != null) {
          this.centerLat = sel.lat;
          this.centerLon = sel.lon;
        }
      }
    }

    _getTile(layerKey, z, x, y) {
      const n = 1 << z;
      const wx = ((x % n) + n) % n;
      if (y < 0 || y >= n) return null;
      const key = `${layerKey}/${z}/${wx}/${y}`;
      let entry = this._tiles.get(key);
      if (entry) return entry;

      if (this._tiles.size > 450) {
        const oldest = this._tiles.keys().next().value;
        this._tiles.delete(oldest);
      }

      const img = new Image();
      img.crossOrigin = "anonymous";
      entry = { img, status: "loading" };
      this._tiles.set(key, entry);
      img.onload = () => {
        entry.status = "ready";
      };
      img.onerror = () => {
        entry.status = "error";
      };
      img.src = TILE_LAYERS[layerKey].url(z, wx, y);
      return entry;
    }

    _drawMapTiles(ctx) {
      const layer = TILE_LAYERS[this.mapMode];
      if (!layer || this.centerLat == null || this.centerLon == null) return;

      const tz = Math.max(2, Math.min(17, Math.round(this.zoom)));
      const scaleFactor = Math.pow(2, this.zoom - tz);
      const drawTileSize = TILE_SIZE * scaleFactor;

      const cWorld = latLonToWorld(this.centerLat, this.centerLon, tz);
      const halfW = this.width / (2 * scaleFactor);
      const halfH = this.height / (2 * scaleFactor);

      const minTx = Math.floor((cWorld.x - halfW) / TILE_SIZE);
      const maxTx = Math.floor((cWorld.x + halfW) / TILE_SIZE);
      const minTy = Math.floor((cWorld.y - halfH) / TILE_SIZE);
      const maxTy = Math.floor((cWorld.y + halfH) / TILE_SIZE);

      ctx.save();
      if (layer.filter && "filter" in ctx) {
        ctx.filter = layer.filter;
      }
      for (let ty = minTy; ty <= maxTy; ty++) {
        for (let tx = minTx; tx <= maxTx; tx++) {
          const entry = this._getTile(this.mapMode, tz, tx, ty);
          if (!entry || entry.status !== "ready") continue;
          const sx = this.width * 0.5 + (tx * TILE_SIZE - cWorld.x) * scaleFactor;
          const sy = this.height * 0.5 + (ty * TILE_SIZE - cWorld.y) * scaleFactor;
          ctx.drawImage(entry.img, sx, sy, drawTileSize + 0.6, drawTileSize + 0.6);
        }
      }
      if ("filter" in ctx) {
        ctx.filter = "none";
      }
      if (layer.scrim) {
        ctx.fillStyle = layer.scrim;
        ctx.fillRect(0, 0, this.width, this.height);
      }
      ctx.restore();
    }

    _bindEvents() {
      window.addEventListener("resize", () => this._resize());
      if (typeof ResizeObserver !== "undefined" && this.canvas.parentElement) {
        this._ro = new ResizeObserver(() => this._resize());
        this._ro.observe(this.canvas.parentElement);
      }

      this.canvas.addEventListener(
        "wheel",
        (e) => {
          e.preventDefault();
          const delta = e.deltaY > 0 ? -0.32 : 0.32;
          this.zoom = Math.max(2.5, Math.min(16.0, this.zoom + delta));
          this._syncRangeFromZoom();
        },
        { passive: false }
      );

      this.canvas.addEventListener("mousedown", (e) => {
        if (this.centerLat == null || this.centerLon == null) return;
        this._dragging = true;
        this._dragMoved = false;
        this._dragStartX = e.clientX;
        this._dragStartY = e.clientY;
        this._dragStartWorld = latLonToWorld(this.centerLat, this.centerLon, this.zoom);
      });

      window.addEventListener("mousemove", (e) => {
        const rect = this.canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;
        if (sx >= 0 && sy >= 0 && sx <= this.width && sy <= this.height) {
          if (this.centerLat != null && this.centerLon != null) {
            const ll = this.screenToLatLon(sx, sy);
            this.cursorLat = ll.lat;
            this.cursorLon = ll.lon;
            if (this.callbacks.onCursorMove) {
              const refLat = this.siteLat != null ? this.siteLat : this.centerLat;
              const refLon = this.siteLon != null ? this.siteLon : this.centerLon;
              const brg = bearingDeg(refLat, refLon, ll.lat, ll.lon);
              const rng = haversineNm(refLat, refLon, ll.lat, ll.lon);
              this.callbacks.onCursorMove(ll.lat, ll.lon, brg, rng);
            }
          }
          let found = null;
          for (const ht of this._hitTargets) {
            if (Math.hypot(ht.x - sx, ht.y - sy) <= 15) {
              found = ht.icao;
              break;
            }
          }
          this.hoveredIcao = found;
          this.canvas.style.cursor = this.rulerMode ? "crosshair" : found ? "pointer" : "grab";
        }

        if (!this._dragging || !this._dragStartWorld) return;
        const dx = e.clientX - this._dragStartX;
        const dy = e.clientY - this._dragStartY;
        if (Math.hypot(dx, dy) > 4) {
          this._dragMoved = true;
          this.followSelected = false;
        }
        const nextLl = worldToLatLon(
          this._dragStartWorld.x - dx,
          this._dragStartWorld.y - dy,
          this.zoom
        );
        this.centerLat = nextLl.lat;
        this.centerLon = nextLl.lon;
      });

      window.addEventListener("mouseup", (e) => {
        if (!this._dragging) return;
        this._dragging = false;
        if (this._dragMoved) return;

        const rect = this.canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;
        if (sx < 0 || sy < 0 || sx > this.width || sy > this.height) return;
        if (this.centerLat == null || this.centerLon == null) return;

        if (this.rulerMode) {
          const ll = this.screenToLatLon(sx, sy);
          this.rulerPoints.push(ll);
          this._emitRulerUpdate();
          return;
        }

        let clicked = null;
        let bestDist = 17;
        for (const ht of this._hitTargets) {
          const d = Math.hypot(ht.x - sx, ht.y - sy);
          if (d < bestDist) {
            bestDist = d;
            clicked = ht.icao;
          }
        }
        if (this.callbacks.onSelectAircraft) {
          this.callbacks.onSelectAircraft(clicked);
        }
      });

      this.canvas.addEventListener("dblclick", () => {
        if (this.rulerMode && this.rulerPoints.length > 0) {
          this.rulerPoints = [];
          this._emitRulerUpdate();
        }
      });
    }

    _emitRulerUpdate() {
      if (!this.callbacks.onRulerUpdate) return;
      if (this.rulerPoints.length === 0) {
        this.callbacks.onRulerUpdate(null, null, 0);
        return;
      }
      if (this.rulerPoints.length === 1) {
        this.callbacks.onRulerUpdate(null, null, 1);
        return;
      }
      let totalNm = 0;
      for (let i = 1; i < this.rulerPoints.length; i++) {
        const a = this.rulerPoints[i - 1];
        const b = this.rulerPoints[i];
        totalNm += haversineNm(a.lat, a.lon, b.lat, b.lon);
      }
      const prev = this.rulerPoints[this.rulerPoints.length - 2];
      const last = this.rulerPoints[this.rulerPoints.length - 1];
      const lastBrg = bearingDeg(prev.lat, prev.lon, last.lat, last.lon);
      this.callbacks.onRulerUpdate(lastBrg, totalNm, this.rulerPoints.length);
    }

    _loop(nowTs) {
      const dt = Math.min(0.1, (nowTs - this._lastFrameTs) / 1000);
      this._lastFrameTs = nowTs;
      if (this.showSweep) {
        const prevSweep = this.sweepAngleDeg;
        this.sweepAngleDeg = (this.sweepAngleDeg + dt * 52.0) % 360.0;
        for (const ac of this.aircraft) {
          if (ac.bearing_deg == null) continue;
          const b = ac.bearing_deg;
          const crossed =
            prevSweep <= this.sweepAngleDeg
              ? b >= prevSweep && b <= this.sweepAngleDeg
              : b >= prevSweep || b <= this.sweepAngleDeg;
          if (crossed) {
            this._blipFlash.set(ac.icao, nowTs);
            if (this.callbacks.onSweepPing) {
              this.callbacks.onSweepPing(ac);
            }
          }
        }
      }
      this.draw(nowTs);
      requestAnimationFrame((ts) => this._loop(ts));
    }

    draw(nowTs) {
      const ctx = this.ctx;
      const pal = global.Py1090Telemetry.getThemePalette();
      const w = this.width;
      const h = this.height;

      ctx.fillStyle = pal.scopeBg;
      ctx.fillRect(0, 0, w, h);

      const pxNm = this._pxPerNm();
      if (this.centerLat == null || this.centerLon == null) {
        const originPt = { x: w * 0.5, y: h * 0.5 };
        this._drawRangeRingsAndRose(ctx, originPt, pxNm, pal);
        if (this.showSweep) {
          this._drawSweepBeam(ctx, originPt, Math.max(w, h) * 1.2, pal);
        }
        ctx.save();
        ctx.fillStyle = pal.accent + "CC";
        ctx.font = "bold 12px monospace";
        ctx.textAlign = "center";
        const nTrk = this.aircraft.length + this.vessels.length;
        const msg = nTrk > 0
          ? `TRACKING ${this.aircraft.length} FLIGHTS / ${this.vessels.length} SHIPS — AWAITING POSITION LOCK`
          : "SCANNING 1090 MHz / 162 MHz — LISTENING FOR ADS-B & AIS TRANSPONDERS";
        ctx.fillText(msg, w * 0.5, h * 0.5 - 16);
        ctx.restore();
        return;
      }

      // 0. Live Web Mercator Map Underlay
      if (this.mapMode !== "none") {
        this._drawMapTiles(ctx);
      }

      const refLat = this.siteLat != null ? this.siteLat : this.centerLat;
      const refLon = this.siteLon != null ? this.siteLon : this.centerLon;
      const sitePt = this.latLonToScreen(refLat, refLon);

      // 1. Tactical Lat/Lon Grid
      if (this.showGrid) {
        this._drawLatLonGrid(ctx, pal);
      }

      // 2. Polar RF Coverage Envelope
      if (this.showPolar && this.polarSectors.length === 36) {
        ctx.save();
        ctx.beginPath();
        this.polarSectors.forEach((rng, idx) => {
          const ang = (idx * 10 + 5) * DEG2RAD;
          const px = sitePt.x + rng * pxNm * Math.sin(ang);
          const py = sitePt.y - rng * pxNm * Math.cos(ang);
          if (idx === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.closePath();
        ctx.fillStyle = pal.accent + "12";
        ctx.fill();
        ctx.strokeStyle = pal.accentDim + "AA";
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.restore();
      }

      // 3. Concentric Range Rings & Azimuth Rose
      this._drawRangeRingsAndRose(ctx, sitePt, pxNm, pal);

      // 4. Rotating Radar Sweep Wedge
      if (this.showSweep) {
        this._drawSweepBeam(ctx, sitePt, Math.max(w, h) * 1.2, pal);
      }

      // 5. CPA Conflict Vectors
      const conflictIcaos = new Set();
      if (this.showCPA && this.conflicts.length > 0) {
        this._drawConflicts(ctx, pal, conflictIcaos);
      }

      // 6. Flight & Maritime Vessel Paths, Vectors, Markers & Data Blocks
      this._hitTargets = [];
      const placedLabels = [];
      const showFlights = this.entityFilter !== "ships";
      const showShips = this.entityFilter !== "flights";

      if (showFlights) {
        for (const ac of this.aircraft) {
          if (ac.lat == null || ac.lon == null) continue;
          const pos = this.latLonToScreen(ac.lat, ac.lon);
          if (pos.x < -90 || pos.x > w + 90 || pos.y < -90 || pos.y > h + 90) continue;

          this._hitTargets.push({ icao: ac.icao, x: pos.x, y: pos.y });

          const isSel = ac.icao === this.selectedIcao;
          const isHov = ac.icao === this.hoveredIcao;
          const isConflict = conflictIcaos.has(ac.icao);
          const flashAge = nowTs - (this._blipFlash.get(ac.icao) || 0);
          const phosphorBoost = this.showSweep && flashAge < 1600 ? 1.0 - flashAge / 1600 : 0.0;

          let color = pal.accent;
          if (ac.is_emergency) color = pal.danger;
          else if (isConflict) color = pal.warn;
          else if (ac.is_military) color = pal.mil;

          const drawPath =
            this.pathMode === "ALL" || (this.pathMode === "SELECTED" && (isSel || isHov));
          if (drawPath && ac.trail && ac.trail.length > 1) {
            this._drawFlightPath(ctx, ac, color, isSel);
          }

          const hdg = ac.track_deg != null ? ac.track_deg : ac.heading_deg;
          if (this.showVectors && hdg != null && ac.speed_kt != null && ac.speed_kt > 20) {
            const leadSec = isSel ? 180 : 75;
            const leadNm = (ac.speed_kt / 3600) * leadSec;
            const rad = hdg * DEG2RAD;
            const vx = pos.x + leadNm * pxNm * Math.sin(rad);
            const vy = pos.y - leadNm * pxNm * Math.cos(rad);
            ctx.save();
            ctx.beginPath();
            ctx.moveTo(pos.x, pos.y);
            ctx.lineTo(vx, vy);
            if (isSel) ctx.setLineDash([5, 4]);
            ctx.strokeStyle = color + (isSel ? "CC" : "99");
            ctx.lineWidth = isSel ? 1.5 : 1.1;
            ctx.stroke();
            ctx.restore();
          }

          if (phosphorBoost > 0.05 || isSel || ac.is_emergency) {
            const haloR = ac.is_emergency ? 18 + Math.sin(nowTs * 0.01) * 4 : 13 + phosphorBoost * 7;
            ctx.beginPath();
            ctx.arc(pos.x, pos.y, haloR, 0, Math.PI * 2);
            ctx.strokeStyle = color + (isSel ? "EE" : "66");
            ctx.lineWidth = isSel ? 1.8 : 1.0;
            ctx.stroke();
          }

          this._drawTargetSymbol(ctx, pos.x, pos.y, hdg || 0, ac, color, isSel || isHov);

          if (this.labelMode !== "OFF" || isSel || ac.is_emergency) {
            this._drawDataBlock(ctx, pos.x, pos.y, ac, color, isSel, placedLabels);
          }
        }
      }

      if (showShips) {
        for (const v of this.vessels) {
          if (v.lat == null || v.lon == null) continue;
          const pos = this.latLonToScreen(v.lat, v.lon);
          if (pos.x < -90 || pos.x > w + 90 || pos.y < -90 || pos.y > h + 90) continue;

          this._hitTargets.push({ icao: v.icao, x: pos.x, y: pos.y });
          const isSel = v.icao === this.selectedIcao;
          const isHov = v.icao === this.hoveredIcao;
          let color = "#ffaa2b";
          if (v.is_emergency) color = pal.danger;
          else if (v.is_military) color = pal.mil;
          else if (v.is_aton) color = "#7ee0ff";

          const drawPath =
            this.pathMode === "ALL" || (this.pathMode === "SELECTED" && (isSel || isHov));
          if (drawPath && v.trail && v.trail.length > 1) {
            this._drawVesselPath(ctx, v, color, isSel);
          }

          const hdg = v.track != null ? v.track : v.mag_heading;
          if (this.showVectors && hdg != null && v.speed != null && v.speed > 1.0) {
            const leadSec = isSel ? 600 : 300;
            const leadNm = (v.speed / 3600) * leadSec;
            const rad = hdg * DEG2RAD;
            const vx = pos.x + leadNm * pxNm * Math.sin(rad);
            const vy = pos.y - leadNm * pxNm * Math.cos(rad);
            ctx.save();
            ctx.beginPath();
            ctx.moveTo(pos.x, pos.y);
            ctx.lineTo(vx, vy);
            ctx.strokeStyle = color + "99";
            ctx.lineWidth = 1.2;
            ctx.stroke();
            ctx.restore();
          }

          if (isSel || v.is_emergency) {
            ctx.beginPath();
            ctx.arc(pos.x, pos.y, 13, 0, Math.PI * 2);
            ctx.strokeStyle = color;
            ctx.lineWidth = 1.6;
            ctx.stroke();
          }

          this._drawVesselSymbol(ctx, pos.x, pos.y, hdg || 0, v, color, isSel || isHov);

          if (this.labelMode !== "OFF" || isSel || v.is_emergency) {
            this._drawVesselDataBlock(ctx, pos.x, pos.y, v, color, isSel, placedLabels);
          }
        }
      }

      // 7. Site Origin Marker
      this._drawSiteMarker(ctx, sitePt, pal);

      // 8. Custom Drawn Waypoint Path
      if (this.rulerPoints.length > 0) {
        this._drawCustomPath(ctx, pal);
      }
    }

    _drawFlightPath(ctx, ac, baseColor, isSelected) {
      const pts = ac.trail;
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";

      for (let i = 1; i < pts.length; i++) {
        const p0 = this.latLonToScreen(pts[i - 1][0], pts[i - 1][1]);
        const p1 = this.latLonToScreen(pts[i][0], pts[i][1]);
        const segColor = ac.is_emergency
          ? baseColor
          : altitudeColor(pts[i][2], baseColor);

        ctx.beginPath();
        ctx.moveTo(p0.x, p0.y);
        ctx.lineTo(p1.x, p1.y);
        ctx.strokeStyle = isSelected ? segColor : segColor + "99";
        ctx.lineWidth = isSelected ? 2.6 : 1.6;
        ctx.stroke();
      }

      if (pts.length > 0) {
        const last = this.latLonToScreen(pts[pts.length - 1][0], pts[pts.length - 1][1]);
        const cur = this.latLonToScreen(ac.lat, ac.lon);
        ctx.beginPath();
        ctx.moveTo(last.x, last.y);
        ctx.lineTo(cur.x, cur.y);
        ctx.strokeStyle = baseColor;
        ctx.lineWidth = isSelected ? 2.6 : 1.6;
        ctx.stroke();
      }

      if (isSelected && pts.length >= 2) {
        const orig = this.latLonToScreen(pts[0][0], pts[0][1]);
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(orig.x, orig.y, 3.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.font = "bold 9px monospace";
        ctx.fillText("START", orig.x + 6, orig.y + 3);

        const stride = Math.max(1, Math.floor(pts.length / 12));
        for (let i = stride; i < pts.length; i += stride) {
          const wp = this.latLonToScreen(pts[i][0], pts[i][1]);
          ctx.fillStyle = altitudeColor(pts[i][2], baseColor);
          ctx.beginPath();
          ctx.arc(wp.x, wp.y, 2.2, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      ctx.restore();
    }

    _drawLatLonGrid(ctx, pal) {
      const topLeft = this.screenToLatLon(0, 0);
      const botRight = this.screenToLatLon(this.width, this.height);
      const stepDeg = this.rangeNm > 200 ? 2.0 : this.rangeNm > 70 ? 1.0 : 0.5;

      ctx.save();
      ctx.strokeStyle = pal.accentDim + "2B";
      ctx.fillStyle = pal.textDim + "AA";
      ctx.font = "9px monospace";
      ctx.lineWidth = 1;

      const latStart = Math.floor(botRight.lat / stepDeg) * stepDeg;
      for (let lat = latStart; lat <= topLeft.lat; lat += stepDeg) {
        const p = this.latLonToScreen(lat, this.centerLon);
        ctx.beginPath();
        ctx.moveTo(0, p.y);
        ctx.lineTo(this.width, p.y);
        ctx.stroke();
        ctx.fillText(`${lat.toFixed(1)}°`, 6, p.y - 3);
      }

      const lonStart = Math.floor(topLeft.lon / stepDeg) * stepDeg;
      for (let lon = lonStart; lon <= botRight.lon; lon += stepDeg) {
        const p = this.latLonToScreen(this.centerLat, lon);
        ctx.beginPath();
        ctx.moveTo(p.x, 0);
        ctx.lineTo(p.x, this.height);
        ctx.stroke();
        ctx.fillText(`${lon.toFixed(1)}°`, p.x + 3, 12);
      }
      ctx.restore();
    }

    _drawRangeRingsAndRose(ctx, sitePt, pxNm, pal) {
      ctx.save();
      const ringStep = this.rangeNm > 220 ? 50 : this.rangeNm > 90 ? 25 : this.rangeNm > 35 ? 10 : 5;
      const maxRing = Math.ceil((this.rangeNm * 1.8) / ringStep) * ringStep;

      ctx.font = "10px monospace";
      for (let r = ringStep; r <= maxRing; r += ringStep) {
        const rad = r * pxNm;
        ctx.beginPath();
        ctx.arc(sitePt.x, sitePt.y, rad, 0, Math.PI * 2);
        ctx.strokeStyle = r % (ringStep * 2) === 0 ? pal.accentDim + "88" : pal.accentDim + "44";
        ctx.lineWidth = 1;
        ctx.stroke();

        const u = window.Py1090Telemetry.getUnitProfile(this.unitMode);
        const labelVal = `${Math.round(r * u.distFactor)}${u.distUnit}`;
        ctx.fillStyle = pal.textDim;
        ctx.fillText(labelVal, sitePt.x + 4, sitePt.y - rad + 11);
      }

      const roseR = Math.min(this.width, this.height) * 0.46;
      for (let deg = 0; deg < 360; deg += 30) {
        const rad = deg * DEG2RAD;
        const sinA = Math.sin(rad);
        const cosA = Math.cos(rad);
        ctx.beginPath();
        ctx.moveTo(sitePt.x + 12 * sinA, sitePt.y - 12 * cosA);
        ctx.lineTo(sitePt.x + maxRing * pxNm * sinA, sitePt.y - maxRing * pxNm * cosA);
        ctx.strokeStyle = pal.accentDim + "33";
        ctx.stroke();

        const tx = sitePt.x + roseR * sinA;
        const ty = sitePt.y - roseR * cosA;
        ctx.fillStyle = pal.accent + "AA";
        ctx.fillText(String(deg).padStart(3, "0") + "°", tx - 12, ty + 3);
      }
      ctx.restore();
    }

    _drawSweepBeam(ctx, sitePt, radius, pal) {
      ctx.save();
      const headRad = (this.sweepAngleDeg - 90) * DEG2RAD;
      const trailSpan = 34 * DEG2RAD;
      const slices = 10;
      for (let i = 0; i < slices; i++) {
        const f0 = i / slices;
        const f1 = (i + 1) / slices;
        const a0 = headRad - trailSpan * (1 - f0);
        const a1 = headRad - trailSpan * (1 - f1);
        ctx.beginPath();
        ctx.moveTo(sitePt.x, sitePt.y);
        ctx.arc(sitePt.x, sitePt.y, radius, a0, a1);
        ctx.closePath();
        const alpha = Math.floor(f1 * f1 * 32).toString(16).padStart(2, "0");
        ctx.fillStyle = pal.accent + alpha;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.moveTo(sitePt.x, sitePt.y);
      ctx.lineTo(sitePt.x + radius * Math.cos(headRad), sitePt.y + radius * Math.sin(headRad));
      ctx.strokeStyle = pal.accent + "CC";
      ctx.lineWidth = 1.4;
      ctx.stroke();
      ctx.restore();
    }

    _drawConflicts(ctx, pal, conflictIcaos) {
      ctx.save();
      for (const c of this.conflicts) {
        conflictIcaos.add(c.icao_a);
        conflictIcaos.add(c.icao_b);
        const a = this.aircraft.find((x) => x.icao === c.icao_a);
        const b = this.aircraft.find((x) => x.icao === c.icao_b);
        if (!a || !b || a.lat == null || b.lat == null) continue;
        const pa = this.latLonToScreen(a.lat, a.lon);
        const pb = this.latLonToScreen(b.lat, b.lon);
        const col = c.severity === "CRITICAL" ? pal.danger : pal.warn;

        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
        ctx.setLineDash([6, 4]);
        ctx.strokeStyle = col;
        ctx.lineWidth = 1.6;
        ctx.stroke();
        ctx.setLineDash([]);

        const mx = (pa.x + pb.x) * 0.5;
        const my = (pa.y + pb.y) * 0.5;
        const u = window.Py1090Telemetry.getUnitProfile(this.unitMode);
        const txt = `CPA ${(c.cpa_nm * u.distFactor).toFixed(1)}${u.distUnit}`;
        ctx.fillStyle = "rgba(0,0,0,0.82)";
        ctx.fillRect(mx - 34, my - 9, 68, 15);
        ctx.strokeStyle = col;
        ctx.strokeRect(mx - 34, my - 9, 68, 15);
        ctx.fillStyle = col;
        ctx.font = "bold 9px monospace";
        ctx.fillText(txt, mx - 30, my + 2);
      }
      ctx.restore();
    }

    _drawVesselPath(ctx, v, color, isSelected) {
      const pts = v.trail;
      ctx.save();
      ctx.beginPath();
      pts.forEach((pt, idx) => {
        const p = this.latLonToScreen(pt[0], pt[1]);
        if (idx === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      });
      const cur = this.latLonToScreen(v.lat, v.lon);
      ctx.lineTo(cur.x, cur.y);
      ctx.strokeStyle = isSelected ? color : "#20e3b288";
      ctx.lineWidth = isSelected ? 2.2 : 1.4;
      ctx.stroke();
      ctx.restore();
    }

    _drawVesselSymbol(ctx, x, y, hdgDeg, v, color, highlighted) {
      ctx.save();
      ctx.translate(x, y);
      if (highlighted) {
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        ctx.strokeRect(-11, -11, 22, 22);
      }
      ctx.rotate(hdgDeg * DEG2RAD);
      ctx.fillStyle = color;
      ctx.strokeStyle = "#080808";
      ctx.lineWidth = 1.2;

      if (v.is_aton) {
        // Diamond buoy marker
        ctx.beginPath();
        ctx.moveTo(0, -6);
        ctx.lineTo(5, 0);
        ctx.lineTo(0, 6);
        ctx.lineTo(-5, 0);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      } else {
        // Pointed ship/boat hull icon
        ctx.beginPath();
        ctx.moveTo(0, -9);
        ctx.lineTo(4.2, -2);
        ctx.lineTo(4.2, 7.5);
        ctx.lineTo(-4.2, 7.5);
        ctx.lineTo(-4.2, -2);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }
      ctx.restore();
    }

    _drawVesselDataBlock(ctx, x, y, v, color, isSel, placedLabels) {
      const u = window.Py1090Telemetry.getUnitProfile(this.unitMode);
      const line1 = v.label || v.mmsi;
      const spd = v.speed != null ? `${(v.speed * u.speedFactor).toFixed(1)}${u.speedUnit}` : "--";
      const line2 = this.labelMode === "FULL" || isSel ? `${spd} ${(v.ship_category || "SEA")}` : spd;
      const boxW = Math.max(line1.length, line2.length) * 6.4 + 8;
      const boxH = this.labelMode === "COMPACT" && !isSel ? 15 : 26;
      const bx = x + 13;
      const by = y - 18;
      placedLabels.push({ x: bx, y: by, w: boxW, h: boxH });

      ctx.save();
      ctx.fillStyle = isSel ? "rgba(20, 14, 2, 0.92)" : "rgba(0, 0, 0, 0.68)";
      ctx.fillRect(bx, by, boxW, boxH);
      if (isSel) {
        ctx.strokeStyle = color;
        ctx.strokeRect(bx, by, boxW, boxH);
      }
      ctx.fillStyle = color;
      ctx.font = "bold 10px monospace";
      ctx.fillText(line1, bx + 4, by + 10);
      if (this.labelMode === "FULL" || isSel) {
        ctx.fillStyle = color + "DD";
        ctx.font = "9px monospace";
        ctx.fillText(line2, bx + 4, by + 21);
      }
      ctx.restore();
    }

    _drawTargetSymbol(ctx, x, y, hdgDeg, ac, color, highlighted) {
      ctx.save();
      ctx.translate(x, y);

      if (highlighted) {
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.6;
        const b = 13;
        const d = 5;
        ctx.beginPath();
        ctx.moveTo(-b, -b + d); ctx.lineTo(-b, -b); ctx.lineTo(-b + d, -b);
        ctx.moveTo(b - d, -b); ctx.lineTo(b, -b); ctx.lineTo(b, -b + d);
        ctx.moveTo(-b, b - d); ctx.lineTo(-b, b); ctx.lineTo(-b + d, b);
        ctx.moveTo(b - d, b); ctx.lineTo(b, b); ctx.lineTo(b, b - d);
        ctx.stroke();
      }

      ctx.rotate(hdgDeg * DEG2RAD);
      ctx.fillStyle = color;
      ctx.strokeStyle = "#041008";
      ctx.lineWidth = 1.2;

      const cat = ac.category || "";
      if (cat === "A7") {
        ctx.beginPath();
        ctx.ellipse(0, 1, 3.2, 6, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(-7, -5); ctx.lineTo(7, 5);
        ctx.moveTo(7, -5); ctx.lineTo(-7, 5);
        ctx.stroke();
      } else if (ac.is_military || cat === "A6") {
        ctx.beginPath();
        ctx.moveTo(0, -10);
        ctx.lineTo(3, -3);
        ctx.lineTo(9, 4);
        ctx.lineTo(9, 6);
        ctx.lineTo(2.5, 4.5);
        ctx.lineTo(3, 9);
        ctx.lineTo(0, 7.5);
        ctx.lineTo(-3, 9);
        ctx.lineTo(-2.5, 4.5);
        ctx.lineTo(-9, 6);
        ctx.lineTo(-9, 4);
        ctx.lineTo(-3, -3);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      } else {
        ctx.beginPath();
        ctx.moveTo(0, -10);
        ctx.lineTo(1.7, -3.5);
        ctx.lineTo(9.5, 2.2);
        ctx.lineTo(9.5, 4.0);
        ctx.lineTo(1.7, 1.5);
        ctx.lineTo(1.4, 6.2);
        ctx.lineTo(4.5, 8.6);
        ctx.lineTo(4.5, 9.8);
        ctx.lineTo(0, 8.4);
        ctx.lineTo(-4.5, 9.8);
        ctx.lineTo(-4.5, 8.6);
        ctx.lineTo(-1.4, 6.2);
        ctx.lineTo(-1.7, 1.5);
        ctx.lineTo(-9.5, 4.0);
        ctx.lineTo(-9.5, 2.2);
        ctx.lineTo(-1.7, -3.5);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }
      ctx.restore();
    }

    _drawDataBlock(ctx, x, y, ac, color, isSel, placedLabels) {
      const u = window.Py1090Telemetry.getUnitProfile(this.unitMode);
      const label = ac.label || ac.icao;
      const altVal = ac.on_ground
        ? "GND"
        : ac.altitude != null
        ? u.useFL
          ? `FL${String(Math.round(ac.altitude / 100)).padStart(3, "0")}`
          : `${Math.round(ac.altitude * u.altFactor)}${u.altUnit}`
        : "---";
      const vrArrow = ac.vert_rate > 180 ? "↑" : ac.vert_rate < -180 ? "↓" : "";
      const spdVal =
        ac.speed != null
          ? Math.round(ac.speed * u.speedFactor)
          : "--";
      const line1 = label;
      const line2 =
        this.labelMode === "FULL" || isSel
          ? `${altVal}${vrArrow} ${spdVal}${ac.squawk ? " " + ac.squawk : ""}`
          : altVal;

      const boxW = Math.max(line1.length, line2.length) * 6.4 + 8;
      const boxH = this.labelMode === "COMPACT" && !isSel ? 15 : 26;

      const offsets = [
        [15, -23],
        [15, 11],
        [-boxW - 15, -23],
        [-boxW - 15, 11],
      ];
      let chosen = offsets[0];
      for (const [ox, oy] of offsets) {
        const rx = x + ox;
        const ry = y + oy;
        const overlaps = placedLabels.some(
          (b) => rx < b.x + b.w && rx + boxW > b.x && ry < b.y + b.h && ry + boxH > b.y
        );
        if (!overlaps) {
          chosen = [ox, oy];
          break;
        }
      }

      const bx = x + chosen[0];
      const by = y + chosen[1];
      placedLabels.push({ x: bx, y: by, w: boxW, h: boxH });

      ctx.save();
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(bx + (chosen[0] < 0 ? boxW : 0), by + 7);
      ctx.strokeStyle = color + "88";
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.fillStyle = isSel ? "rgba(0, 20, 10, 0.92)" : "rgba(0, 0, 0, 0.68)";
      ctx.fillRect(bx, by, boxW, boxH);
      if (isSel || ac.is_emergency) {
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.strokeRect(bx, by, boxW, boxH);
      }

      ctx.fillStyle = color;
      ctx.font = "bold 10px monospace";
      ctx.fillText(line1, bx + 4, by + 10);
      if (this.labelMode === "FULL" || isSel) {
        ctx.fillStyle = color + "E6";
        ctx.font = "9px monospace";
        ctx.fillText(line2, bx + 4, by + 21);
      }
      ctx.restore();
    }

    _drawSiteMarker(ctx, pt, pal) {
      ctx.save();
      ctx.strokeStyle = pal.mil;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(pt.x - 8, pt.y); ctx.lineTo(pt.x + 8, pt.y);
      ctx.moveTo(pt.x, pt.y - 8); ctx.lineTo(pt.x, pt.y + 8);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    _drawCustomPath(ctx, pal) {
      ctx.save();
      const pts = this.rulerPoints.map((p) => this.latLonToScreen(p.lat, p.lon));
      if (pts.length >= 2) {
        ctx.beginPath();
        pts.forEach((p, idx) => {
          if (idx === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        });
        ctx.strokeStyle = pal.warn;
        ctx.setLineDash([6, 4]);
        ctx.lineWidth = 2.0;
        ctx.stroke();
        ctx.setLineDash([]);
      }
      pts.forEach((p, idx) => {
        ctx.fillStyle = pal.warn;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#fff";
        ctx.font = "bold 9px monospace";
        ctx.fillText(`WPT${idx + 1}`, p.x + 6, p.y - 4);
      });
      ctx.restore();
    }
  }

  global.RadarScope = RadarScope;
})(window);
