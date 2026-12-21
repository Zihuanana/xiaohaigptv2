"""园区摆渡车线路图接口 —— 为后续接入 Central Go Openmap 预留（2026-12）。

前端通过 ``GET /api/campus-map`` 拿一份「地图描述」；现在 ``enabled=false``，
前端显示「线路图数据接入中」的占位面板。等拿到 Central Go Openmap 的图层/嵌入地址后，
只要往 ``config/campus_map.json`` 里填字段并置 ``enabled=true`` 即可，前端不用改代码。

约定字段（全部可选，缺失有默认值）::

    {
      "enabled": false,                  // 总开关
      "provider": "central-go-openmap",  // 数据提供方标识
      "provider_name": "Central Go Openmap",
      "title": "园区摆渡车线路图",
      "note": "线路图数据接入中，敬请期待。",
      "embed_url": "",                   // 若提供：前端用 iframe 直接嵌
      "geojson_url": "",                 // 若提供：GeoJSON FeatureCollection（线/点）
      "script_url": "",                  // 若提供：地图 SDK 脚本
      "style_url": "",                   // 若提供：SDK 样式
      "center": null,                    // [lng, lat]
      "zoom": 15,
      "routes": [],                      // [{id,name,color,stations:[{name,lng,lat}]}]
      "updated_at": null
    }

除配置外，接口还会附带 ``lines``（来自 config/campus_routes.json 的已核对线路名与站序），
供占位面板展示「已收录线路」清单，也方便将来把站名与地图点位对上。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from .config import PROJECT_ROOT, map_settings

_DEFAULTS: Dict[str, object] = {
    "enabled": False,
    "provider": "central-go-openmap",
    "provider_name": "Central Go Openmap",
    "title": "园区摆渡车线路图",
    "note": "线路图数据接入中，敬请期待。",
    "embed_url": "",
    "geojson_url": "",
    "script_url": "",
    "style_url": "",
    "center": None,
    "zoom": 15,
    "routes": [],
    "updated_at": None,
}


def _read_json(path: Path) -> Dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_map_config() -> Dict[str, object]:
    out = dict(_DEFAULTS)
    path = Path(map_settings().get("path") or (PROJECT_ROOT / "config" / "campus_map.json"))
    if path.is_file():
        data = _read_json(path)
        for key, value in data.items():
            if key.startswith("_"):
                continue
            out[key] = value
    return out


def _bus_lines() -> List[Dict[str, object]]:
    path = PROJECT_ROOT / "config" / "campus_routes.json"
    data = _read_json(path)
    lines: List[Dict[str, object]] = []
    for item in data.get("lines") or []:
        if not isinstance(item, dict):
            continue
        order = item.get("order") or []
        lines.append({
            "name": item.get("name"),
            "loop": bool(item.get("loop")),
            "stations": [str(s) for s in order],
            "station_count": len(order),
        })
    return lines


def campus_map_payload() -> Dict[str, object]:
    payload = load_map_config()
    payload["lines"] = _bus_lines()
    return payload
