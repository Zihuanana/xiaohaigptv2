(function () {
    "use strict";
    function loadCss() {
        if (typeof document === "undefined") return;
        var href = "./city/cucroute/style.css";
        if (document.querySelector('link[href^="' + href + '"]')) return;
        var l = document.createElement("link"); l.rel = "stylesheet";
        var v = window.CGO_ASSET_VERSION || "";
        l.href = v ? href + "?v=" + v : href;
        document.head.appendChild(l);
    }
    loadCss();

    function n(v) { return String(Math.round(Number(v) * 1000) / 1000); }

    // PDF-style station marker:
    // rail: white-filled circle with coloured 2.848 stroke and a 1.424 white stroke drawn on
    // top of the same circle (leaves two thin coloured rings around a white centre);
    // bus: orange-filled 1.924 white-stroked circle plus a 0.962 orange inner stroke.
    function markerSvg(station) {
        if (station && station.busStop) {
            return { className: 'cuc-bus-station',
                html: '<svg class="cuc-bus-svg" viewBox="-5.2 -5.2 10.4 10.4" aria-hidden="true">'
                    + '<circle cx="0" cy="0" r="3.8" fill="#F39700" stroke="#ffffff" stroke-width="1.924"/>'
                    + '<circle cx="0" cy="0" r="3.8" fill="none" stroke="#F39700" stroke-width="0.962"/>'
                    + '</svg>', width: 10.4, height: 10.4, zIndex: 23 };
        }
        var rings = Array.isArray(station.rings) ? station.rings : [];
        if (!rings.length) return null;
        var ex = 5.6, ey = 5.6;
        rings.forEach(function (r) {
            ex = Math.max(ex, Math.abs(Number(r.dx) || 0) + 5.6);
            ey = Math.max(ey, Math.abs(Number(r.dy) || 0) + 5.6);
        });
        var w = ex * 2 + 4, h = ey * 2 + 4;
        var parts = ['<svg class="cuc-rail-svg" viewBox="' + n(-ex - 2) + ' ' + n(-ey - 2) + ' ' + n(w) + ' ' + n(h) + '" aria-hidden="true">'];
        rings.forEach(function (r) {
            var dx = Number(r.dx) || 0, dy = Number(r.dy) || 0;
            parts.push('<g class="cuc-ring" data-line-id="' + r.lid + '" transform="translate(' + n(dx) + ' ' + n(dy) + ')">'
                + '<circle cx="0" cy="0" r="5.6" fill="#ffffff" stroke="' + r.color + '" stroke-width="2.848"/>'
                + '<circle cx="0" cy="0" r="5.6" fill="none" stroke="#ffffff" stroke-width="1.424"/>'
                + '<circle cx="0" cy="0" r="8.2" fill="transparent"/>'
                + '</g>');
        });
        parts.push('</svg>');
        return { className: 'cuc-rail-station', html: parts.join(''), width: w, height: h, zIndex: 22 };
    }

    var TrialCity = {
        id: "cucroute",
        name: "黎安试验区",
        searchCity: "陵水黎安",
        center: { x: 531.3, y: 243.1 },
        defaultScale: 1.36,
        minScale: 0.45,
        maxScale: 3.2,
        mapSize: { width: 1062.63, height: 486.125 },
        TRAM_LINES: ["L1", "L2", "TEACHER"],
        SUBURBAN_LINES: [],
        MERGE_STATIONS: [],
        CROSS_PLATFORM_STATIONS: [],
        LINE_SYNC_GROUPS: [],
        LINE_SORT_ORDER: ["L1","L2","TEACHER","COUNTY","BUS"],
        LINE_META: {},
        FREE_LABEL_DRAG: true,
        dataFiles: {},
        isTramLine: function (id) { return this.TRAM_LINES.indexOf(id) !== -1; },
        isRailwayStation: function () { return false; },
        formatOwnerName: function (raw) { return raw || "陵水公交"; },
        formatCompanyString: function (list) { return Array.from(new Set(list)).join("，"); },
        getNavigationUrl: function (stationName) {
            return "https://uri.amap.com/search?keyword=" + encodeURIComponent(stationName) + "&city=" + encodeURIComponent("陵水");
        },
        renderStationIcon: function (station) { return markerSvg(station); },
        // 会堂在 1 号线的环线站序里出现两次：一次是
        //   中传专享楼 → 会堂 → 1 号食堂，
        // 另一次是
        //   海洋信息中心 → 会堂 → 生活一区 2 号门。
        // 引擎的单交路面板只取 ids.indexOf() 的首次出现，这里按两次经停补全两个
        // 上一站和两个下一站。其余车站仍走引擎默认逻辑。
        handleLineMerge: function (station, relatedLinesInfo) {
            if (!station || station.id !== "R11" || !Array.isArray(relatedLinesInfo)) return;
            var line = (typeof linesData !== "undefined" ? linesData : []).find(function (l) { return l.id === "L1"; });
            var info = relatedLinesInfo.find(function (i) { return i.id === "L1"; });
            if (!line || !info || !Array.isArray(line.stationIds)) return;
            var ids = line.stationIds;
            var palette = (typeof stationsData !== "undefined" ? stationsData : {});
            var occurrences = [];
            ids.forEach(function (sid, index) { if (sid === station.id) occurrences.push(index); });
            if (occurrences.length < 2) return;
            function stationName(index) {
                var sid = ids[(index + ids.length) % ids.length];
                var s = palette[sid];
                return (s && s.cn) ? s.cn : sid;
            }
            var prevNames = [];
            var nextNames = [];
            occurrences.forEach(function (index) {
                var p = stationName(index - 1);
                var q = stationName(index + 1);
                if (prevNames.indexOf(p) === -1) prevNames.push(p);
                if (nextNames.indexOf(q) === -1) nextNames.push(q);
            });
            info.prev = prevNames.join("<br>");
            info.next = nextNames.join("<br>");
        }
    };

    // ---- 共享层「行程规划 / 路线导航」的最小城市配置 ----
    // 数据来自当前 47 站（含隐藏方向端点）与 OPPO 字体无关；无时刻表与官方票价，
    // 所以用时走共享层的坐标距离模型，换乘用现有 VIRTUAL_TRANSFER_MAP。
    window.CGO_ROUTE_CONFIG = {
        cityIcon: "train",
        lineCodes: { TEACHER: "教", COUNTY: "县", BUS: "陵" },
        // 坐标兜底：把地图像素线性映射到陵水一带的经纬度（1 像素 ≈ 3 米，仅用于估算区间用时）
        coordOf: (function () {
            var KM_PER_PX = 0.003;
            var LAT0 = 18.5, LNG0 = 110.0;
            var DEG_LAT = KM_PER_PX / 110.574;
            var DEG_LNG = KM_PER_PX / (111.320 * Math.cos(LAT0 * Math.PI / 180));
            var lookup = null;
            function plain(v) {
                return String(v == null ? "" : v).replace(/<br\s*\/?>/gi, " ").replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim();
            }
            return function (name) {
                if (!lookup) {
                    lookup = Object.create(null);
                    var table = (typeof stationsData !== "undefined" ? stationsData : {});
                    Object.keys(table).forEach(function (sid) {
                        if (sid.indexOf("station_") === 0) return; // 方向端点不参与导航
                        var key = plain(table[sid].cn);
                        if (key && !(key in lookup)) lookup[key] = table[sid];
                    });
                }
                var st = lookup[plain(name)];
                if (!st || !Number.isFinite(Number(st.x)) || !Number.isFinite(Number(st.y))) return null;
                return (LNG0 + Number(st.x) * DEG_LNG).toFixed(6) + "," + (LAT0 - Number(st.y) * DEG_LAT).toFixed(6);
            };
        })(),
        reader: function () { return []; },
        walkMinutes: 2,
        xferMinutes: 1,
        bend: 1.05
    };

    window.CUCROUTE_CITY = TrialCity;
    window.CURRENT_CITY = TrialCity;
    window.CityDataManager && window.CityDataManager.registerCity && window.CityDataManager.registerCity({
        id: TrialCity.id, name: TrialCity.name, folder: "./city/cucroute",
        mainLogic: "./city/cucroute/cucroute.js", center: TrialCity.center,
        defaultScale: TrialCity.defaultScale, mapSize: TrialCity.mapSize,
        searchCity: TrialCity.searchCity, status: "offline", isDefault: false,
        title: "海南陵水黎安国际教育创新试验区 · 公共交通路线图",
        description: "海南陵水黎安国际教育创新试验区公共交通路线图（2026年10月数据）：1号线、2号线、教师专线三趟摆渡车，9路/11路公交车及县城通勤专线。",
        keywords: "CGo OpenMap, 海南, 陵水, 黎安, 试验区, 摆渡车, 公共交通, 线路图",
        stationCount: 44,
        ...TrialCity
    });
})();
