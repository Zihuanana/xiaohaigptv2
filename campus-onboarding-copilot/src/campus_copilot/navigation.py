"""校园导航：地名解析 + 百度地图路线链接 + 摆渡车 / 打车切换（2026-12-18）。

定位
----
- **无百度地图 AK 也能用**：走「百度地图 URI API」的 Web 路线页
  ``https://api.map.baidu.com/direction?origin=...&destination=...&mode=...&output=html&src=xiaohaigpt``。
  2026-12-18 实测：无需 AK，200 并 302 到路线页，可直接 ``<iframe src>`` 嵌入，也可新窗口打开。
- 环境变量 ``BAIDU_MAP_AK`` 只是**预留入口**：配置了也只在 ``baidu.ak_configured`` 里标 True
  并给升级提示；当前链接仍用免 AK 的 URI 方案。本模块不发任何网络请求、不返回 AK 值。
  没有 AK 时绝不调用需要 AK 的 Web 服务 API（如 direction/v2、place/v2）。

地名 / 坐标
-----------
- 地名表与坐标在 ``config/campus_nav.json``（只读；按文件 mtime 自动重读，改文件无需重启）。
  别名还会自动并入 ``config/campus_places.json`` 里的识图误写 variants
  （例如「中传专楼」→ 中传专享楼、「北部专享楼」→ 北邮专享楼）。
- **lat / lng 一律是 BD-09（百度地图经纬度）**：百度 URI 的 ``latlng`` 参数直接可用，
  并且链接显式带 ``coord_type=bd09``；``name:...|latlng:lat,lng`` 里是**先纬度后经度**。
- 坐标来源：OSM/Photon（WGS84）、高德地图 POI（GCJ-02，海韵广场）、携程酒店地图点（约 WGS84，生活一区）；
  生成时统一用公开的 WGS84→GCJ-02→BD-09 算法换算（与 poi86 的「大墩村公交站」三套坐标核对，
  误差 < 1e-5°）。``approx=true`` 的点是园区内相对位置估算，只作大体定位，请以现场为准。
- 需要别的坐标系时可用 ``bd09_to_gcj02(lat, lng)`` / ``wgs84_to_bd09(lat, lng)``。

规则
----
- 步行 / 骑行 / 驾车 三个 mode 永远在 ``modes`` 里。
- **摆渡车**：仅当起点、终点都在 ``shuttle_zone``（校园 / 试验区）**且** 北京时间
  ``07:00 <= now < 19:00`` 才 ``available_now=True``；否则 ``available_now=False``，
  ``shuttle.reason`` 写明原因（"非摆渡车服务时段" / "不在摆渡车可达范围"）。
  ``modes`` 里的 shuttle 项始终存在，用 ``available`` 表示当前能否显示 —— **前端必须按
  ``modes[].available`` 过滤，不可显示 available=false 的项**（尤其摆渡车）。
  线路图是 Central Go Openmap 的占位（``placeholder=True``），先展示已核对的
  1号线 / 2号线 / 教师专线 站序，等 Central Go 地图接入后替换。
- **打车**：起点或终点只要在 ``taxi_zone``（海韵广场 / 县城 / 陵水站）就出现 taxi mode。
  百度地图 URI 没有 taxi 模式 → ``links["taxi"]`` 复用驾车路线页（起终点已带入，可在百度地图里
  看打车参考价 / 切换打车），另给 ``links["taxi_didi"]``（滴滴出行网页版
  https://webapp.didi.cn/ ，打开后需手动输入起终点）。否则不出现 taxi。
- 起终点相同 / 距离过近、缺参数、解析不了 → ``{"ok": False, "error": ..., "error_code": ...}``，
  不会抛异常。

时间
----
``now`` 为 None 时取当前北京时间（固定 UTC+8，不依赖服务器时区）；naive datetime 当作北京时间；
aware datetime 会换算成北京时间；也接受 ISO 字符串（方便测试 / 调试）。

对外接口
--------
``resolve_place(raw)``、``build_navigation(spec, now=None)``、
``analyze_navigation_request(query)``、``shuttle_status(now=None)``、``baidu_map_ak()``。
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlencode

__all__ = [
    "BEIJING_TZ",
    "NAV_CONFIG_PATH",
    "resolve_place",
    "build_navigation",
    "analyze_navigation_request",
    "shuttle_status",
    "baidu_map_ak",
    "reload_navigation_data",
    "wgs84_to_gcj02",
    "gcj02_to_bd09",
    "bd09_to_gcj02",
    "wgs84_to_bd09",
]

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
NAV_CONFIG_PATH = _PROJECT_ROOT / "config" / "campus_nav.json"
_PLACES_PATH = _PROJECT_ROOT / "config" / "campus_places.json"
_ROUTES_PATH = _PROJECT_ROOT / "config" / "campus_routes.json"

BEIJING_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

_DEFAULT_HOURS = "07:00-19:00"
_DEFAULT_OPEN_MINUTE = 7 * 60
_DEFAULT_CLOSE_MINUTE = 19 * 60
_DEFAULT_SRC = "xiaohaigpt"
_DEFAULT_REGION = "海南省"
_DEFAULT_DIDI_URL = "https://webapp.didi.cn/"
# 2026-12-20 dev27：骑行改走高德（百度网页版不支持骑行；高德「嵌入路线」可 iframe 且 type=ride 为真实骑行路线）
_AMAP_EMBED_DIR_URL = "https://www.amap.com/ssr/embed/dir"
_AMAP_DIR_URL = "https://www.amap.com/dir"
_SAME_PLACE_METERS = 8.0  # 起终点相距 < 8m 视作“相同/过近”（坐标本身约有几十米误差）

# ---------------------------------------------------------------------------
# 坐标换算（公开的 WGS84→GCJ-02→BD-09 算法；入参出参都是 (lat, lng)）
# ---------------------------------------------------------------------------
_A = 6378245.0
_EE = 0.00669342162296594323
_X_PI = math.pi * 3000.0 / 180.0


def _transform_lat(x: float, y: float) -> float:
    r = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    r += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return r


def _transform_lng(x: float, y: float) -> float:
    r = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    r += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    r += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    r += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return r


def wgs84_to_gcj02(lat: float, lng: float) -> Tuple[float, float]:
    """WGS84 → GCJ-02（火星坐标）。返回 (lat, lng)。"""
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * math.pi)
    dlng = (dlng * 180.0) / (_A / sqrtmagic * math.cos(radlat) * math.pi)
    return lat + dlat, lng + dlng


def gcj02_to_bd09(lat: float, lng: float) -> Tuple[float, float]:
    """GCJ-02 → BD-09（百度经纬度）。返回 (lat, lng)。"""
    z = math.sqrt(lng * lng + lat * lat) + 0.00002 * math.sin(lat * _X_PI)
    theta = math.atan2(lat, lng) + 0.000003 * math.cos(lng * _X_PI)
    return z * math.sin(theta) + 0.006, z * math.cos(theta) + 0.0065


def bd09_to_gcj02(lat: float, lng: float) -> Tuple[float, float]:
    """BD-09 → GCJ-02。返回 (lat, lng)。（给以后的 Central Go Openmap / 高德用）"""
    x = lng - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * _X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _X_PI)
    return z * math.sin(theta), z * math.cos(theta)


def wgs84_to_bd09(lat: float, lng: float) -> Tuple[float, float]:
    """WGS84 → BD-09。返回 (lat, lng)。"""
    glat, glng = wgs84_to_gcj02(lat, lng)
    return gcj02_to_bd09(glat, glng)


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


# ---------------------------------------------------------------------------
# 数据加载（只读；按 mtime 自动重读）
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _file_stamp(paths: Iterable[Path]) -> Tuple[Any, ...]:
    out: List[Any] = []
    for p in paths:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None, None))
    return tuple(out)


_CACHE: Dict[str, Any] = {"stamp": None, "data": None}


def reload_navigation_data() -> None:
    """清空地名表缓存。一般不用调：文件变了会按 mtime 自动重读。"""
    _CACHE["stamp"] = None
    _CACHE["data"] = None


def _dedupe(items: Iterable[Any]) -> List[str]:
    seen = set()
    out: List[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


_PUNCT_RE = re.compile(
    r"[\s\u3000·•・\-—_~!！?？,，.。;；:：、'\"“”‘’（）()\[\]【】《》〈〉「」『』/\\|]+"
)


def _skeleton(text: Any) -> str:
    """NFKC + 小写 + 去空白/标点，用于别名与输入的比较（保留中文、字母、数字）。"""
    if not isinstance(text, str):
        return ""
    return _PUNCT_RE.sub("", unicodedata.normalize("NFKC", text).lower())


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _hhmm_to_minute(text: Any, fallback: int) -> int:
    try:
        parts = str(text).strip().split(":")
        hour, minute = int(parts[0]), int(parts[1])
        if 0 <= hour <= 24 and 0 <= minute < 60:
            return hour * 60 + minute
    except (TypeError, ValueError, IndexError):
        pass
    return fallback


def _normalize_place(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    pid = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    lat = _to_float(raw.get("lat"))
    lng = _to_float(raw.get("lng"))
    if not pid or not name or lat is None or lng is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    aliases = _dedupe(raw.get("aliases") or [])
    return {
        "id": pid,
        "name": name,
        "detail": str(raw.get("detail") or name).strip(),
        "lat": round(lat, 6),
        "lng": round(lng, 6),
        "shuttle_zone": bool(raw.get("shuttle_zone", False)),
        "taxi_zone": bool(raw.get("taxi_zone", False)),
        "kind": str(raw.get("kind") or "place").strip() or "place",
        "aliases": aliases,
        "approx": bool(raw.get("approx", False)),
        "source": str(raw.get("source") or "").strip(),
        "region": str(raw.get("region") or _guess_region(lat, lng)).strip() or _DEFAULT_REGION,
        "baidu_name": str(raw.get("baidu_name") or "").strip(),
    }


def _build_compiled_data() -> Dict[str, Any]:
    cfg = _read_json(NAV_CONFIG_PATH)

    places: List[Dict[str, Any]] = []
    for raw in cfg.get("places") or []:
        place = _normalize_place(raw)
        if place is not None:
            places.append(place)

    # 并入 campus_places.json 的识图误写 variants（如 中传专楼 / 北部专享楼）
    cp = _read_json(_PLACES_PATH)
    by_skeleton: Dict[str, Dict[str, Any]] = {}
    for place in places:
        for alias in [place["name"], *place["aliases"]]:
            key = _skeleton(alias)
            if key and key not in by_skeleton:
                by_skeleton[key] = place
    for item in cp.get("places") or []:
        if not isinstance(item, dict):
            continue
        target = by_skeleton.get(_skeleton(str(item.get("name") or "")))
        if target is None:
            continue
        for variant in item.get("variants") or []:
            text = str(variant).strip()
            if text and text not in target["aliases"] and _skeleton(text) != _skeleton(target["name"]):
                target["aliases"].append(text)

    by_id: Dict[str, Dict[str, Any]] = {p["id"]: p for p in places}
    alias_index: Dict[str, str] = {}
    detail_index: Dict[str, str] = {}
    for p in places:
        for alias in [p["name"], *p["aliases"]]:
            key = _skeleton(alias)
            if key and key not in alias_index:
                alias_index[key] = p["id"]
        dkey = _skeleton(p["detail"])
        if dkey and dkey not in detail_index:
            detail_index[dkey] = p["id"]
    containment = sorted(set(alias_index) | set(detail_index), key=len, reverse=True)

    # 摆渡车配置
    sh_raw = cfg.get("shuttle") if isinstance(cfg.get("shuttle"), dict) else {}
    open_text = str(sh_raw.get("open") or "07:00")
    close_text = str(sh_raw.get("close") or "19:00")
    shuttle_config = {
        "hours": str(sh_raw.get("hours") or _DEFAULT_HOURS),
        "open": open_text,
        "close": close_text,
        "open_minute": _hhmm_to_minute(open_text, _DEFAULT_OPEN_MINUTE),
        "close_minute": _hhmm_to_minute(close_text, _DEFAULT_CLOSE_MINUTE),
        "provider": str(sh_raw.get("provider") or "central-go-openmap"),
        "provider_name": str(sh_raw.get("provider_name") or "Central Go Openmap"),
        "placeholder": bool(sh_raw.get("placeholder", True)),
        "note": str(sh_raw.get("note") or ""),
        "lines": _dedupe(sh_raw.get("lines") or []),
    }

    # 摆渡车线路线序（来自 campus_routes.json；只取 shuttle.lines 里列出的三条约线）
    line_names = shuttle_config["lines"]
    route_lines = _read_json(_ROUTES_PATH).get("lines") or []
    routes: List[Dict[str, Any]] = []
    for line in route_lines:
        if not isinstance(line, dict):
            continue
        lname = str(line.get("name") or "")
        if line_names and lname not in line_names:
            continue
        raw_stations = [str(s) for s in (line.get("order") or []) if str(s).strip()]
        if not raw_stations:
            continue
        # stations 保留 campus_routes.json 的权威原始站序（环线会有重复站）；unique_stations 去重供展示
        routes.append({
            "name": lname,
            "loop": bool(line.get("loop")),
            "stations": raw_stations,
            "unique_stations": _dedupe(raw_stations),
        })
    route_names = [r["name"] for r in routes]
    all_stations = _dedupe(s for r in routes for s in r["stations"])

    # 百度配置
    bd_raw = cfg.get("baidu") if isinstance(cfg.get("baidu"), dict) else {}
    mode_map = bd_raw.get("mode_map") if isinstance(bd_raw.get("mode_map"), dict) else {}
    baidu_config = {
        "direction_url": str(bd_raw.get("direction_url") or "https://api.map.baidu.com/direction"),
        "mode_map": {
            "walk": str(mode_map.get("walk") or "walking"),
            "ride": str(mode_map.get("ride") or "riding"),
            "drive": str(mode_map.get("drive") or "driving"),
        },
        "src": str(bd_raw.get("src") or _DEFAULT_SRC),
        "coord_type": str(bd_raw.get("coord_type") or "bd09"),
        "ak_env": str(bd_raw.get("ak_env") or "BAIDU_MAP_AK"),
        "didi_url": str(bd_raw.get("didi_url") or _DEFAULT_DIDI_URL),
    }

    return {
        "places": places,
        "by_id": by_id,
        "alias_index": alias_index,
        "detail_index": detail_index,
        "containment": containment,
        "routes": routes,
        "route_names": route_names,
        "all_stations": all_stations,
        "shuttle_config": shuttle_config,
        "baidu_config": baidu_config,
        "config_version": cfg.get("version"),
        "updated_at": str(cfg.get("updated_at") or ""),
        "coord_system": str(cfg.get("coord_system") or "bd09"),
    }


def _load_navigation_data() -> Dict[str, Any]:
    stamp = _file_stamp((NAV_CONFIG_PATH, _PLACES_PATH, _ROUTES_PATH))
    cached = _CACHE.get("data")
    if cached is not None and _CACHE.get("stamp") == stamp:
        return cached
    data = _build_compiled_data()
    _CACHE["data"] = data
    _CACHE["stamp"] = stamp
    return data


def _public_place(place: Dict[str, Any], matched: Optional[str] = None,
                  match: Optional[str] = None) -> Dict[str, Any]:
    """把内部地名条目转成对外 dict（每次都是新对象，调用方改了也不影响缓存）。"""
    out: Dict[str, Any] = {
        "id": place["id"],
        "name": place["name"],
        "detail": place["detail"],
        "lat": place["lat"],
        "lng": place["lng"],
        "shuttle_zone": place["shuttle_zone"],
        "taxi_zone": place["taxi_zone"],
        "aliases": list(place["aliases"]),
        "approx": place["approx"],
        "source": place["source"],
        "kind": place["kind"],
        "region": place["region"],
        "coord_system": "bd09",
        "matched": matched,
        "match": match,
        "baidu_name": place.get("baidu_name") or "",
    }
    return out


def _guess_region(lat: float, lng: float) -> str:
    """只有调用方自带坐标（前端定位等）时才需要猜 region：先陵水，再海南，再北京。"""
    if 18.30 <= lat <= 18.70 and 109.80 <= lng <= 110.30:
        return "陵水黎族自治县"
    if 18.10 <= lat <= 20.30 and 108.50 <= lng <= 111.30:
        return "海南省"
    if 39.60 <= lat <= 40.30 and 116.00 <= lng <= 116.90:
        return "北京市"
    return _DEFAULT_REGION


# ---------------------------------------------------------------------------
# resolve_place
# ---------------------------------------------------------------------------
_BEIJING_MARKERS = ("本部", "北京", "校本部", "定福庄", "朝阳区")
_BEIJING_CONTEXT = ("中传", "传媒大学", "中国传媒大学", "cuc", "校区", "学校")


def _looks_like_beijing(skel: str) -> bool:
    """「中传本部 / 北京校区 / 中传北京 / 中国传媒大学北京校区」→ 北京；普通「中传」不受影响。"""
    if not any(marker in skel for marker in _BEIJING_MARKERS):
        return False
    return any(ctx in skel for ctx in _BEIJING_CONTEXT)


def resolve_place(raw: str) -> Optional[Dict[str, Any]]:
    """把用户 / 模型给的地名规范化（支持闲聊式写法：「去中传」「海韵广场怎么走」等）。

    返回 dict（至少含 name/detail/lat/lng/shuttle_zone/taxi_zone/aliases，另带 id、approx、
    source、kind、region、coord_system='bd09'、matched、match）；解析不了返回 None。
    重要分流：普通「中传 / 学校 / 中国传媒大学」默认**海南国际学院**；
    只有出现「本部 / 北京 / 校本部 / 定福庄…」才去中国传媒大学（北京校区）。
    """
    if not isinstance(raw, str):
        return None
    skel = _skeleton(raw)
    if not skel:
        return None
    data = _load_navigation_data()
    by_id = data["by_id"]

    # 1) 北京校区优先判定：出现「本部/北京」且带中传/学校语境 → 北京（普通「中传」不会命中）
    if _looks_like_beijing(skel):
        bj = by_id.get("cuc_beijing")
        if bj is not None:
            return _public_place(bj, matched=None, match="beijing_rule")

    # 2) 精确命中别名 / 名称
    pid = data["alias_index"].get(skel)
    if pid:
        match_alias = None
        for alias in [by_id[pid]["name"], *by_id[pid]["aliases"]]:
            if _skeleton(alias) == skel:
                match_alias = alias
                break
        return _public_place(by_id[pid], matched=match_alias, match="exact")

    # 3) 精确命中 detail（「已解析的 name/detail」里只传 detail 的情况）
    pid = data["detail_index"].get(skel)
    if pid:
        return _public_place(by_id[pid], matched=by_id[pid]["detail"], match="detail")

    # 4) 包含匹配：最长别名优先（「中传专享楼」优先于「中传」；「黎安镇」优先于「黎安」）
    for key in data["containment"]:
        if len(key) < 2 or key not in skel:
            continue
        pid = data["alias_index"].get(key) or data["detail_index"].get(key)
        if pid:
            return _public_place(by_id[pid], matched=key, match="contains")
    return None


# ---------------------------------------------------------------------------
# 时间 / 摆渡车
# ---------------------------------------------------------------------------
def _to_beijing(now: Any = None) -> datetime:
    """把 now 归一成北京时间（UTC+8）。naive 视为北京时间；也接受 ISO 字符串。"""
    if now is None:
        return datetime.now(BEIJING_TZ)
    if isinstance(now, str):
        text = now.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            now = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("now 不是合法的 ISO 时间: %r" % (now,)) from exc
    if not isinstance(now, datetime):
        raise TypeError("now 需为 datetime、ISO 字符串或 None")
    if now.tzinfo is None:
        return now.replace(tzinfo=BEIJING_TZ)
    return now.astimezone(BEIJING_TZ)


def shuttle_status(now: Any = None) -> Dict[str, Any]:
    """当前时刻是否在摆渡车服务窗口内（07:00 起可乘，19:00 整起停止：左闭右开）。"""
    sc = _load_navigation_data()["shuttle_config"]
    bj = _to_beijing(now)
    minutes = bj.hour * 60 + bj.minute
    open_now = sc["open_minute"] <= minutes < sc["close_minute"]
    return {
        "hours": sc["hours"],
        "open": sc["open"],
        "close": sc["close"],
        "timezone": "Asia/Shanghai",
        "current_time": bj.strftime("%H:%M"),
        "open_now": open_now,
    }


def baidu_map_ak() -> str:
    """读 BAIDU_MAP_AK（也认 BAIDU_MAP_KEY）。空串 = 未配置；本模块只用来标记，不拼进任何 URL。"""
    return (os.getenv("BAIDU_MAP_AK") or os.getenv("BAIDU_MAP_KEY") or "").strip()


# ---------------------------------------------------------------------------
# build_navigation
# ---------------------------------------------------------------------------
def _coerce_place(value: Any) -> Optional[Dict[str, Any]]:
    """把 spec 的一端（字符串 / 已解析 dict / 调用方坐标 dict）归一成 place dict。

    - str：走 resolve_place；
    - dict 带 lat/lng（或 latitude/longitude）：视为调用方给的坐标（如浏览器定位），
      shuttle_zone / taxi_zone 默认 False（可显式给 true）；
    - dict 只有 name / detail：回查地名表（「已解析的 name/detail」）。
    """
    if value is None:
        return None
    if isinstance(value, str):
        return resolve_place(value)
    if not isinstance(value, dict):
        return None

    lat = _to_float(value.get("lat", value.get("latitude")))
    lng = _to_float(value.get("lng", value.get("lon", value.get("longitude"))))
    if lat is not None and lng is not None:
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            return None
        if lat == 0 and lng == 0:
            return None
        name = str(value.get("name") or value.get("label") or "").strip() or "自定义位置"
        detail = str(value.get("detail") or value.get("address") or "").strip() or name
        pid = str(value.get("id") or "").strip() or "custom:%s,%s" % (round(lat, 5), round(lng, 5))
        aliases = value.get("aliases") if isinstance(value.get("aliases"), list) else []
        region = str(value.get("region") or "").strip() or _guess_region(lat, lng)
        return {
            "id": pid,
            "name": name,
            "detail": detail,
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "shuttle_zone": bool(value.get("shuttle_zone", False)),
            "taxi_zone": bool(value.get("taxi_zone", False)),
            "kind": str(value.get("kind") or "custom"),
            "aliases": _dedupe(aliases),
            "approx": bool(value.get("approx", False)),
            "source": str(value.get("source") or "调用方提供的坐标"),
            "region": region,
            "coord_system": "bd09",
            "matched": None,
            "match": "input",
            "baidu_name": str(value.get("baidu_name") or "").strip(),
        }

    for key in ("name", "detail", "place", "text", "raw"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            resolved = resolve_place(candidate)
            if resolved is not None:
                return resolved
    return None


def _value_label(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("name", "detail", "place", "text", "raw"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key].strip()
        return "（自定义坐标）"
    return "" if value is None else str(value)


def _region_params(origin: Dict[str, Any], destination: Dict[str, Any]) -> Dict[str, str]:
    """同城用 region；跨市（如 海南 ↔ 北京）用 origin_region + destination_region（实测才会给路线）。"""
    ro = origin.get("region") or _guess_region(origin["lat"], origin["lng"])
    rd = destination.get("region") or _guess_region(destination["lat"], destination["lng"])
    if ro and rd and ro != rd:
        return {"origin_region": ro, "destination_region": rd}
    return {"region": ro or rd or _DEFAULT_REGION}


def _direction_url(origin: Dict[str, Any], destination: Dict[str, Any], mode: str,
                   region_params: Dict[str, str]) -> str:
    """百度地图 Web URI（output=html，免 AK）：name + latlng 同时给，坐标优先。"""
    data = _load_navigation_data()
    bc = data["baidu_config"]
    # 2026-12-18 dev22：百度路线页按 name 解析 POI；短地名（生活一区 / 公共教学楼…）解析不了会
    # 退化成「生活一区→生活一区」不出路线。优先用百度 suggestion 核到的规范 POI 名（baidu_name），
    # 没有才退回显示名。latlng 仍带实际 BD-09 坐标。
    origin_name = origin.get("baidu_name") or origin["name"]
    destination_name = destination.get("baidu_name") or destination["name"]
    params: Dict[str, str] = {
        "origin": "name:%s|latlng:%.6f,%.6f" % (origin_name, origin["lat"], origin["lng"]),
        "destination": "name:%s|latlng:%.6f,%.6f" % (
            destination_name, destination["lat"], destination["lng"]),
        "mode": mode,
    }
    params.update(region_params)
    params.update({
        "output": "html",
        "src": bc["src"],
        "coord_type": bc["coord_type"],
    })
    return bc["direction_url"] + "?" + urlencode(params)


def _amap_urls(origin: Dict[str, Any], destination: Dict[str, Any], mode: str) -> Tuple[str, str]:
    """高德的两个 URL：返回 (iframe 嵌入路线, 独立路线页)。

    2026-12-20 dev27：先用于骑行（百度 Web 不支持骑行 → 之前拿驾车冒充被用户指出）。
    dev28：用户「嵌入地图全部用高德吧，百度这个太难看了」→ 步行/骑行/驾车/打车 全部改走这里。
    - embed = 高德官方「嵌入路线」 https://www.amap.com/ssr/embed/dir （实测可 iframe、无登录墙）
      from/to = lon,lat,name（GCJ-02）；type: walk / ride / car；骑行带 ride_type=bike。
    - link  = https://www.amap.com/dir?type=walk|bike|car&from[name]=...&from[lnglat]=lon,lat...
    """
    o_lat, o_lng = bd09_to_gcj02(float(origin["lat"]), float(origin["lng"]))
    d_lat, d_lng = bd09_to_gcj02(float(destination["lat"]), float(destination["lng"]))
    embed_type = {"walk": "walk", "ride": "ride", "drive": "car"}.get(mode, "car")
    page_type = {"walk": "walk", "ride": "bike", "drive": "car"}.get(mode, "car")
    embed_params: Dict[str, str] = {
        "from": "%.6f,%.6f,%s" % (o_lng, o_lat, origin["name"]),
        "to": "%.6f,%.6f,%s" % (d_lng, d_lat, destination["name"]),
        "type": embed_type,
        "policy": "1",
        "idx": "0",
        "src": "xiaohaigpt",
    }
    if mode == "ride":
        embed_params["ride_type"] = "bike"
    embed = _AMAP_EMBED_DIR_URL + "?" + urlencode(embed_params)
    page_params: Dict[str, str] = {
        "type": page_type,
        "from[name]": origin["name"],
        "from[lnglat]": "%.6f,%.6f" % (o_lng, o_lat),
        "to[name]": destination["name"],
        "to[lnglat]": "%.6f,%.6f" % (d_lng, d_lat),
    }
    page = _AMAP_DIR_URL + "?" + urlencode(page_params)
    return embed, page


# 2026-12-20 dev28：导航地名 → routemap `city/cucroute/data_stations.js` 的站点 ID / 短名。
# 用于在嵌入的线路图里高亮「起点站 / 终点站」。
# 绝大多数来自名称精确匹配（去掉「站」、括号副名、空格）；少数语义/就近别名见末尾 8 条。
_SHUTTLE_STATION_BY_PLACE: Dict[str, Tuple[str, str]] = {
    "public_teaching": ("R04", "公共教学楼"),
    "public_lab": ("R05", "公共实验楼"),
    "sports_center": ("R07", "综合体育中心游泳馆"),
    "stadium": ("R21", "体育场"),
    "auditorium": ("R11", "会堂"),
    "dorm3": ("R14", "生活三区"),
    "cuc_exclusive": ("R03", "中传专享楼"),
    "beiyou_exclusive": ("R19", "北邮专享楼"),
    "dianke_exclusive": ("R20", "电科专享楼"),
    "minda_exclusive": ("R23", "民大专享楼"),
    "beiti_exclusive": ("R06", "北体专享楼"),
    "student_activity": ("R08", "大学生活动中心"),
    "ocean_info": ("R02", "海洋信息中心"),
    "innovation_center": ("R13", "双创中心"),
    "lian_academy": ("R24", "黎安书院"),
    "library": ("R22", "图书馆"),
    "canteen1": ("R12", "1号食堂"),
    "canteen8": ("R18", "8号食堂"),
    "gate_dorm1_1": ("C01", "生活一区1号门"),
    "gate_dorm1_2": ("R16", "生活一区2号门"),
    "gate_dorm2_1": ("C02", "生活二区1号门"),
    "gate_dorm2_2": ("R17", "生活二区2号门"),
    "mingde_station": ("R15", "明德"),
    "siyuan_station": ("R01", "思源"),
    "lide_station": ("R10", "立德路"),
    "ziqiang_station": ("R09", "自强路"),
    # 没有同名站点的别名（按语义/坐标就近）：
    "cuc_hainan": ("R03", "中传专享楼"),     # 中传校园最近/专属站
    "li_an_zone": ("R03", "中传专享楼"),     # 试验区中心一带
    "police_station": ("R15", "明德"),       # 明德大道派出所（明德站旁）
    "campus_hospital": ("R15", "明德"),      # 明德大道校区医院（明德站旁）
    "mcdonalds": ("R18", "8号食堂"),         # 麦当劳在 8 号食堂负一层
    "dorm1": ("R16", "生活一区2号门"),       # 1 号线停靠生活一区 2 号门
    "dorm2": ("R17", "生活二区2号门"),       # 1 号线停靠生活二区 2 号门
    "kfc": ("R12", "1号食堂"),               # 肯德基在 1 号食堂旁下沉广场
}


def _station_for_place(place: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """给导航起点/终点找线路图上的站（用于 ?from=R12&to=R03 高亮）。"""
    if not place:
        return None
    hit = _SHUTTLE_STATION_BY_PLACE.get(str(place.get("id") or ""))
    if not hit:
        return None
    return {"id": hit[0], "name": hit[1]}


def _same_place(origin: Dict[str, Any], destination: Dict[str, Any]) -> bool:
    if origin.get("id") and origin.get("id") == destination.get("id"):
        return True
    return _haversine_m(
        origin["lat"], origin["lng"], destination["lat"], destination["lng"]
    ) < _SAME_PLACE_METERS


def _shuttle_block(in_zone: bool, now_bj: datetime) -> Dict[str, Any]:
    data = _load_navigation_data()
    sc = data["shuttle_config"]
    hours = sc["hours"]
    minutes = now_bj.hour * 60 + now_bj.minute
    window_open = sc["open_minute"] <= minutes < sc["close_minute"]

    if not in_zone:
        available = False
        reason = "不在摆渡车可达范围"
        note = (
            "摆渡车仅在黎安试验区/校园内运行（服务时间 %s）；本次起点或终点不在可达范围，不提供摆渡车。"
            % hours
        )
    elif not window_open:
        available = False
        reason = "非摆渡车服务时段"
        note = (
            "起点和终点均在园区摆渡车可达范围，但当前不在摆渡车服务时段（%s）；"
            "工作时间外请选步行 / 骑行 / 驾车。" % hours
        )
    else:
        available = True
        reason = "当前在摆渡车服务时段"
        note = (
            "起点和终点均在园区摆渡车可达范围，当前为服务时段（%s）。"
            "地图上红环为起点站、蓝环为终点站，可缩放查看。" % hours
        )

    routes: List[Dict[str, Any]] = []
    route_names: List[str] = []
    stations: List[str] = []
    if in_zone:
        routes = [
            {
                "name": r["name"],
                "loop": r["loop"],
                "stations": list(r["stations"]),
                "unique_stations": list(r["unique_stations"]),
            }
            for r in data["routes"]
        ]
        route_names = list(data["route_names"])
        stations = list(data["all_stations"])

    return {
        "in_zone": bool(in_zone),
        "available_now": bool(available),
        "hours": hours,
        "timezone": "Asia/Shanghai",
        "current_time": now_bj.strftime("%H:%M"),
        "reason": reason,
        "note": note,
        "placeholder": bool(sc["placeholder"]),
        "provider": sc["provider"],
        "provider_name": sc["provider_name"],
        "route_names": route_names,
        "routes": routes,
        "stations": stations,
    }


def _baidu_block(region_params: Dict[str, str]) -> Dict[str, Any]:
    data = _load_navigation_data()
    bc = data["baidu_config"]
    configured = bool(baidu_map_ak())
    notes: List[str] = []
    if configured:
        notes.append(
            "已检测到 %s（值不返回、不拼进 URL）：当前仍走免 AK 的百度地图 URI 方案；"
            "AK 预留给后续 JS API / Web 服务 API 升级（可拿结构化路线 / 距离 / 时长）。"
            % bc["ak_env"]
        )
    else:
        notes.append(
            "未配置 %s：使用免 AK 的百度地图 Web URI 方案（output=html）打开 / 内嵌路线页。"
            % bc["ak_env"]
        )
    notes.append(
        "2026-12-18 实测：mode=walking / driving 会 302 到路线页；mode=riding 会被 302 到 "
        "map.baidu.com 首页（百度地图 Web 端只列 transit / driving / walking）。"
        "dev22 起 links/embeds 的 ride 复用驾车路线页（电动车走车行道），modes[ride].note 已提示用 App 骑行。"
    )
    notes.append(
        "能否出路线取决于 name 是百度能解析的 POI 名（e.g. 海南陵水黎安国际教育创新试验区学生生活一区）："
        "短地名 / 仅 latlng 会退化成地图首页或同点。campus_nav.json 的 baidu_name 已按百度 suggestion 核对。"
    )
    notes.append(
        "百度地图 URI 没有 taxi 模式：links.taxi 复用驾车路线页（起终点已带入，可看打车参考价 / "
        "切换打车）；links.taxi_didi 为滴滴出行网页版 %s（打开后需手动输入起终点）。"
        % bc["didi_url"]
    )
    notes.append(
        "latlng 为 BD-09（先纬度后经度），name 仅用于展示；链接均带 coord_type=bd09 与 "
        "output=html，可直接作 iframe src（实测无 X-Frame-Options）；若百度策略变化，"
        "请降级为按钮新窗口打开。"
    )
    return {
        "provider": "baidu-map-uri",
        "ak_configured": configured,
        "ak_env": bc["ak_env"],
        "direction_url": bc["direction_url"],
        "src": bc["src"],
        "coord_type": bc["coord_type"],
        "coord_system": "bd09",
        "region_params": dict(region_params),
        "notes": notes,
    }


def build_navigation(spec: Dict[str, Any], now: Any = None) -> Dict[str, Any]:
    """按起终点生成导航数据（含百度地图链接 / iframe 嵌入地址 / 摆渡车与打车切换）。

    spec: ``{"origin": "海韵广场", "destination": "中传"}``；origin / destination 可以是
    str、resolve_place 的返回值、或 ``{"name":"...", "detail":"..."}``；
    也接受带 lat/lng 的 dict（前端定位的「我的位置」之类）。
    now: datetime（naive 视为北京时间；aware 自动换算北京时间）或 ISO 字符串；None = 现在。

    返回 ``ok=True`` 时含 origin / destination / shuttle / modes / links / embeds / baidu；
    失败返回 ``{"ok": False, "error": ..., "error_code": ...}``（不抛异常）。
    """
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            return {"ok": False, "error": "导航参数不是合法 JSON", "error_code": "invalid_spec"}
    if not isinstance(spec, dict):
        return {"ok": False, "error": "导航参数格式不对：需要 {origin, destination}",
                "error_code": "invalid_spec"}

    origin_val = spec.get("origin")
    if origin_val in (None, "", {}, []):
        origin_val = spec.get("from") or spec.get("start") or spec.get("src")
    destination_val = spec.get("destination")
    if destination_val in (None, "", {}, []):
        destination_val = spec.get("to") or spec.get("end") or spec.get("dest") or spec.get("dst")

    origin = _coerce_place(origin_val)
    destination = _coerce_place(destination_val)

    errors: List[str] = []
    if origin_val in (None, "", {}, []):
        errors.append("缺少起点")
    elif origin is None:
        errors.append("无法解析起点：%s" % _value_label(origin_val))
    if destination_val in (None, "", {}, []):
        errors.append("缺少终点")
    elif destination is None:
        errors.append("无法解析终点：%s" % _value_label(destination_val))
    if errors:
        return {
            "ok": False,
            "error": "；".join(errors),
            "error_code": "missing_places" if (origin is None and destination is None) else "unresolved_place",
            "origin": origin,
            "destination": destination,
        }

    assert origin is not None and destination is not None
    if _same_place(origin, destination):
        return {
            "ok": False,
            "error": "起点和终点相同（或距离过近）：%s" % origin["name"],
            "error_code": "same_place",
            "origin": origin,
            "destination": destination,
        }

    try:
        now_bj = _to_beijing(now)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "error_code": "invalid_now"}

    data = _load_navigation_data()
    bc = data["baidu_config"]
    mode_map = bc["mode_map"]

    in_zone = bool(origin.get("shuttle_zone") and destination.get("shuttle_zone"))
    shuttle = _shuttle_block(in_zone, now_bj)
    available_now = shuttle["available_now"]

    region_params = _region_params(origin, destination)
    # 2026-12-20 dev28：用户「嵌入地图全部用高德吧，百度这个太难看了」→ 步行/骑行/驾车全走高德
    links: Dict[str, str] = {}
    embeds: Dict[str, str] = {}
    for _mode in ("walk", "ride", "drive"):
        _embed, _link = _amap_urls(origin, destination, _mode)
        embeds[_mode] = _embed
        links[_mode] = _link

    # 园区内（起终点都在 shuttle_zone）默认「骑行」；其他默认「驾车」
    default_mode = "ride" if in_zone else "drive"

    taxi_allowed = bool(origin.get("taxi_zone") or destination.get("taxi_zone"))
    if taxi_allowed:
        # 高德没有独立 taxi 出行方式：主链接/嵌入复用驾车路线；另给滴滴出行网页版入口
        links["taxi"] = links["drive"]
        embeds["taxi"] = embeds["drive"]
        links["taxi_didi"] = bc["didi_url"]

    # dev28：给线路图高亮用的起终点站（place id → routemap 站点 id/短名）
    shuttle["origin_station"] = _station_for_place(origin) if in_zone else None
    shuttle["destination_station"] = _station_for_place(destination) if in_zone else None

    modes: List[Dict[str, Any]] = [
        {
            "id": "walk", "label": "步行", "available": True,
            "map_name": "高德地图", "provider": "amap",
            "note": "步行路线由高德地图提供；若地图未显示，可点「在高德地图中打开」。",
        },
        {
            "id": "ride",
            "label": "骑行",
            "available": True,
            "map_name": "高德地图",
            "provider": "amap",
            "note": "骑行路线由高德地图提供（真实骑行路线，含骑行道/电动车可走道路）；"
                    "若地图未显示，可点「在高德地图中打开」。",
        },
        {
            "id": "drive", "label": "驾车", "available": True,
            "map_name": "高德地图", "provider": "amap",
            "note": "驾车路线由高德地图提供；若地图未显示，可点「在高德地图中打开」。",
        },
        {
            "id": "shuttle",
            "label": "摆渡车",
            "available": available_now,
            "reason": shuttle["reason"],
            "placeholder": True,
        },
    ]
    if taxi_allowed:
        modes.append({
            "id": "taxi",
            "label": "打车",
            "available": True,
            "note": "高德地图驾车路线页可看打车参考价；直接叫车可用滴滴出行网页版（需手动输入起终点）。",
            "provider": "amap+didi",
            "map_name": "高德地图",
            "didi_url": bc["didi_url"],
        })

    return {
        "ok": True,
        "origin": origin,
        "destination": destination,
        "shuttle": shuttle,
        "modes": modes,
        "links": links,
        "embeds": embeds,
        "default_mode": default_mode,
        "baidu": _baidu_block(region_params),
        "coord_system": "bd09",
        "meta": {
            "now": now_bj.isoformat(),
            "timezone": "Asia/Shanghai",
            "nav_config_version": data.get("config_version"),
            "nav_updated_at": data.get("updated_at"),
        },
    }


# ---------------------------------------------------------------------------
# analyze_navigation_request —— 粗粒度自然语言兜底（主链路仍推荐 LLM 直接给 spec）
# ---------------------------------------------------------------------------
_NAV_TRIGGERS = (
    "导航", "怎么去", "怎么走", "怎么到", "怎样去", "怎样到", "怎样走",
    "如何去", "如何到", "如何走", "咋去", "咋走", "怎么过去", "怎么前往",
    "多远", "有多远", "远不远", "远吗", "要多久", "多久", "多长时间",
    "距离", "多少公里", "几公里", "多少钱", "打车", "滴滴", "出租车", "叫车",
    "路线", "怎么坐车", "坐什么车", "怎么坐", "开车去", "驾车去", "骑车去",
    "骑行", "步行去", "走过去", "在哪", "在哪里", "在哪儿",
)

_TAIL_STOP = (
    "怎么去", "怎么走", "怎么到", "怎样去", "怎样到", "怎样走", "如何去", "如何到",
    "如何走", "咋去", "咋走", "怎么过去", "怎么前往", "怎么坐车", "坐什么车", "坐哪路车",
    "怎么坐", "有多远", "多远", "远不远", "远吗", "要多久", "多久能到", "多久",
    "多长时间", "多少公里", "几公里", "多少钱", "多少", "打车", "滴滴", "出租车",
    "叫车", "导航", "路线", "在哪", "在哪里", "在哪儿", "出发", "怎么", "怎样", "如何", "咋",
)

_EDGE_PUNCT = " \t\r\n\u3000，,。.？?！!、：:;；\"'“”‘’「」『』"


def _clean_candidate(text: str) -> str:
    """把「去中传怎么走」这类片段掐成「中传」：截掉疑问/意图尾巴，再去掉开头客套与动词。"""
    t = unicodedata.normalize("NFKC", str(text)).strip().strip(_EDGE_PUNCT)
    cut = len(t)
    for word in _TAIL_STOP:
        idx = t.find(word)
        if 0 < idx < cut:
            cut = idx
    t = t[:cut].strip().strip(_EDGE_PUNCT)
    for _ in range(3):
        before = t
        t = re.sub(
            r"^(?:请问|请|麻烦|帮我|帮忙|我想|我要|想去|要去|带我去|带我到|怎么去|怎么到|"
            r"怎样去|如何去|咋去|导航到|导航去|导航|前往|去往|走到|去|到|往|从)",
            "", t,
        ).strip().strip(_EDGE_PUNCT)
        if t == before:
            break
    for _ in range(2):
        before = t
        t = re.sub(r"(?:附近|那边|那里|一块|一带|的|呀|呢|吗|啊|吧|哦)+$", "", t).strip()
        if t == before:
            break
    return t


def _is_exact_place(raw: Optional[str]) -> bool:
    """是否精确命中某个地名（不含「包含匹配」）——非疑问句兜底时用它挡误报。"""
    if not raw:
        return False
    skel = _skeleton(raw)
    if not skel:
        return False
    data = _load_navigation_data()
    return skel in data["alias_index"] or skel in data["detail_index"]


def analyze_navigation_request(query: str) -> Optional[Dict[str, Any]]:
    """粗判「用户是不是在问导航/怎么去/怎么走/多远/打车」，并尽力解析「去 X」「从 A 到 B」。

    这是**兜底 / 测试用**的启发式：主链路仍应让 LLM 在 JSON 里直接给
    ``{"origin": ..., "destination": ...}`` 再调 ``build_navigation``。

    返回 None（不像导航请求）或::

        {"intent": "navigation|distance|taxi",
         "origin": "海韵广场"|None, "destination": "中传"|None,
         "origin_place": {...}|None, "destination_place": {...}|None,
         "need_origin": bool, "ready": bool,
         "trigger": "怎么走"|None, "raw": 原句}

    - ``ready=True``：起终点都解析到了，可直接 ``build_navigation``；
    - ``destination`` 解析到时 ``origin`` 可能为 None → ``need_origin=True``，可让用户补起点，
      或前端用浏览器定位拼一个带 lat/lng 的起点 dict 传进来。
    """
    if not isinstance(query, str):
        return None
    raw = query.strip()
    if not raw:
        return None
    text = unicodedata.normalize("NFKC", raw).strip()
    trigger = next((word for word in _NAV_TRIGGERS if word in text), None)
    has_trigger = trigger is not None

    origin: Optional[str] = None
    destination: Optional[str] = None

    # (1) 「从 A 到/去 B」（可带 出发 / 打车 / 坐车…）
    m = re.search(
        r"从(.{1,24}?)(?:出发)?(?:打车|坐车|乘车|步行|骑车|开车|驾车)?(?:到|去|往|至)(.{1,30})",
        text,
    )
    if m:
        origin = _clean_candidate(m.group(1)) or None
        destination = _clean_candidate(m.group(2)) or None

    # (2) 「A 离 B 多远」
    if destination is None:
        m = re.match(r"^(.{1,20}?)离(.{1,20}?)(?:有多远|多远|远吗|远不远|距离|有多少公里|多长).*$", text)
        if m:
            cand_o = _clean_candidate(m.group(1))
            cand_d = _clean_candidate(m.group(2))
            if cand_o:
                origin = cand_o
            if cand_d:
                destination = cand_d

    # (3) 「A 到/去 B」（如「中传到海韵广场怎么走」「去中传」；「看到/听到…」不算）
    if destination is None and origin is None:
        m = re.match(
            r"^(.{1,20}?)(?:(?<!看|听|想|收|遇|找|得|感|报)到|去|往|至)(.+)$",
            text,
        )
        if m:
            cand_o = _clean_candidate(m.group(1))
            cand_d = _clean_candidate(m.group(2))
            if cand_o and resolve_place(cand_o) is not None:
                origin = cand_o
            if cand_d and resolve_place(cand_d) is not None:
                destination = cand_d

    # (4) 「去 / 到 / 前往 / 导航到 X」
    if destination is None:
        m = re.search(
            r"(?:导航到|导航去|导航|怎么去|怎么到|怎样去|如何去|咋去|前往|去往|带我去|带我到|"
            r"想去|要去|去|到|往)\s*(.+)$",
            text,
        )
        if m:
            cand = _clean_candidate(m.group(1))
            if cand and resolve_place(cand) is not None:
                destination = cand

    # (5) 「X 怎么走 / X 多远 / X 打车」→ 取疑问词前那段
    if destination is None:
        cut = len(text)
        for word in _NAV_TRIGGERS:
            idx = text.find(word)
            if 0 < idx < cut:
                cut = idx
        if cut < len(text):
            cand = _clean_candidate(text[:cut])
            if cand and resolve_place(cand) is not None:
                destination = cand

    # (6) 只说了「从 A …」的起点
    if origin is None and "从" in text:
        m = re.search(
            r"从(.{1,24}?)(?:出发|打车|坐车|乘车|步行|骑车|开车|驾车|怎么|到|去|往|至|$)", text
        )
        if m:
            cand = _clean_candidate(m.group(1))
            if cand and resolve_place(cand) is not None:
                origin = cand

    origin_place = resolve_place(origin) if origin else None
    destination_place = resolve_place(destination) if destination else None
    if origin_place is None:
        origin = None
    if destination_place is None:
        destination = None

    # 没有疑问/导航词时，只在「去 X / 从 A 到 B」且两端都是精确地名时才认（挡「我看到中传」之类误报）
    if not has_trigger:
        if destination is None or not _is_exact_place(destination):
            return None
        if origin is not None and not _is_exact_place(origin):
            return None
        probe = text
        for _ in range(3):
            before = probe
            probe = re.sub(r"^(?:请问|请|麻烦|帮我|帮忙|我想|我要|想去|要去|想|要)\s*", "", probe).strip()
            if probe == before:
                break
        if not (
            text.startswith(("带我去", "带我到"))
            or probe.startswith(("去", "到", "往", "前往", "去往", "从"))
        ):
            return None

    if any(w in text for w in ("打车", "滴滴", "出租车", "叫车")):
        intent = "taxi"
    elif any(w in text for w in (
        "多远", "有多远", "远不远", "远吗", "距离", "几公里", "多少公里",
        "要多久", "多久", "多长时间",
    )):
        intent = "distance"
    else:
        intent = "navigation"

    return {
        "intent": intent,
        "origin": origin,
        "destination": destination,
        "origin_place": origin_place,
        "destination_place": destination_place,
        "need_origin": origin_place is None and destination_place is not None,
        "ready": bool(origin_place is not None and destination_place is not None),
        "trigger": trigger,
        "raw": raw,
    }
