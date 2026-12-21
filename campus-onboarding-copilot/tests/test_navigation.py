"""navigation.py 单元测试（2026-12-18）。

覆盖：
- resolve_place：中传海南默认 / 中传本部·北京校区例外、麦当劳·沙县小吃默认落黎安/大墩村、
  海韵广场·县城 taxi_zone、校园点位、campus_places.json 变体别名、最长别名优先；
- build_navigation：百度地图 URI 参数（name|latlng、mode、region、output=html、coord_type）、
  摆渡车 07:00-19:00 窗口与左右边界、北京时间换算、in_zone、taxi_zone 切换、
  跨市 origin_region/destination_region、各种错误输入、已解析 name/detail dict 入参；
- analyze_navigation_request：从自然语言兜底解析「去 X」「从 A 到 B」；
- 坐标换算（WGS84→GCJ-02→BD-09）与 BAIDU_MAP_AK 预留入口。

运行：
    cd campus-onboarding-copilot
    PYTHONPATH=src python -m unittest discover -s tests -p 'test_navigation.py'
"""
import os
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qs, urlparse

from campus_copilot.navigation import (
    analyze_navigation_request,
    bd09_to_gcj02,
    build_navigation,
    gcj02_to_bd09,
    resolve_place,
    shuttle_status,
    wgs84_to_bd09,
    wgs84_to_gcj02,
)


def _query(url):
    """把百度地图链接的 query string 解成 {key: value}（单值）。"""
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


# 2026-12-18 10:00（naive 视为北京时间，在摆渡车服务时段内）
TEN = datetime(2026, 12, 18, 10, 0)


class ResolvePlaceTests(unittest.TestCase):
    def test_cuc_defaults_to_hainan(self):
        for raw in (
            "中传", "中传海南", "中传海南国际学院", "中国传媒大学", "中国传媒大学海南国际学院",
            "学校", "我们学校", "CUC",
        ):
            with self.subTest(raw=raw):
                place = resolve_place(raw)
                self.assertIsNotNone(place)
                self.assertEqual(place["name"], "中国传媒大学海南国际学院")
                self.assertTrue(place["shuttle_zone"])
                self.assertFalse(place["taxi_zone"])
                self.assertIn("黎安", place["detail"])
                self.assertTrue(place["aliases"])  # 至少含别名列表

    def test_cuc_beijing_exceptions(self):
        for raw in (
            "中传本部", "中传北京", "中传北京校区", "北京校区", "中传本部校区",
            "中国传媒大学（北京校区）", "中国传媒大学北京校区", "中国传媒大学本部",
        ):
            with self.subTest(raw=raw):
                place = resolve_place(raw)
                self.assertIsNotNone(place)
                self.assertEqual(place["name"], "中国传媒大学（北京校区）")
                self.assertFalse(place["shuttle_zone"])
                self.assertFalse(place["taxi_zone"])
                self.assertIn("北京", place["detail"])

    def test_plain_cuc_is_not_beijing(self):
        self.assertNotIn("北京", resolve_place("中传")["name"])
        self.assertNotIn("北京", resolve_place("中国传媒大学")["name"])
        self.assertNotEqual(resolve_place("中传")["id"], resolve_place("中传本部")["id"])

    def test_beijing_rule_does_not_hijack_other_places(self):
        # 「中传专享楼」「中传的麦当劳」里也有「中传」，不能被北京规则误伤
        self.assertEqual(resolve_place("中传专享楼")["name"], "中传专享楼")
        self.assertIn("麦当劳", resolve_place("中传的麦当劳")["name"])
        self.assertIsNone(resolve_place("北京"))
        self.assertIsNone(resolve_place("北京电影学院"))

    def test_mcdonalds_defaults_to_liaan(self):
        place = resolve_place("麦当劳")
        self.assertIsNotNone(place)
        self.assertIn("麦当劳", place["name"])
        self.assertTrue("黎安" in place["name"] or "黎安" in place["detail"])
        self.assertNotIn("海韵", place["name"])
        self.assertFalse(place["taxi_zone"])
        self.assertTrue(place["shuttle_zone"])
        self.assertEqual(resolve_place("黎安试验区麦当劳")["id"], place["id"])

    def test_shaxian_defaults_to_daduncun(self):
        place = resolve_place("沙县小吃")
        self.assertIsNotNone(place)
        self.assertEqual(place["name"], "大墩村沙县小吃")
        self.assertIn("大墩村", place["detail"])
        self.assertFalse(place["taxi_zone"])
        self.assertFalse(place["shuttle_zone"])
        self.assertEqual(resolve_place("大墩村沙县小吃")["id"], place["id"])

    def test_haoyun_square_is_taxi_zone(self):
        place = resolve_place("海韵广场")
        self.assertIsNotNone(place)
        self.assertEqual(place["name"], "陵水海韵广场")
        self.assertTrue(place["taxi_zone"])
        self.assertFalse(place["shuttle_zone"])
        self.assertIn("滨河", place["detail"])

    def test_county_town_aliases(self):
        ids = set()
        for raw in ("陵水县城", "县城", "县里", "陵水", "椰林镇", "陵水县政府"):
            with self.subTest(raw=raw):
                place = resolve_place(raw)
                self.assertIsNotNone(place)
                self.assertTrue(place["taxi_zone"])
                self.assertFalse(place["shuttle_zone"])
                ids.add(place["id"])
        self.assertEqual(len(ids), 1)  # 同一地点

    def test_required_campus_points(self):
        for raw in (
            "黎安试验区", "大墩村", "生活一区", "生活二区", "公共教学楼", "中传专享楼",
            "公共实验楼", "综合体育中心游泳馆", "大学生活动中心", "图书馆", "会堂", "体育场",
            "海洋信息中心", "双创中心", "黎安书院", "1号食堂", "8号食堂",
        ):
            with self.subTest(raw=raw):
                self.assertIsNotNone(resolve_place(raw))

        self.assertTrue(resolve_place("黎安试验区")["shuttle_zone"])
        self.assertFalse(resolve_place("大墩村")["shuttle_zone"])
        for raw in ("生活一区", "生活二区", "公共教学楼", "中传专享楼"):
            self.assertTrue(resolve_place(raw)["shuttle_zone"], raw)

    def test_every_shuttle_route_station_resolves(self):
        # campus_routes.json 里 1号线 / 2号线 / 教师专线 的站名都应能解析
        from campus_copilot.navigation import _load_navigation_data
        data = _load_navigation_data()
        stations = [s for r in data["routes"] for s in r["stations"]]
        self.assertGreater(len(stations), 20)
        unresolved = [s for s in stations if resolve_place(s) is None]
        self.assertEqual(unresolved, [])

    def test_variant_aliases_from_campus_places(self):
        self.assertEqual(resolve_place("传忠专楼")["name"], "中传专享楼")
        self.assertEqual(resolve_place("中传专楼")["name"], "中传专享楼")
        self.assertEqual(resolve_place("北部专享楼")["name"], "北邮专享楼")
        self.assertEqual(resolve_place("体育中心游泳馆")["name"], "综合体育中心游泳馆")
        self.assertEqual(resolve_place("学生活动中心")["name"], "大学生活动中心")
        self.assertEqual(resolve_place("黎安学院")["name"], "黎安书院")
        self.assertEqual(resolve_place("八号食堂")["name"], "8号食堂")
        self.assertEqual(resolve_place("生活一区一号门")["name"], "生活一区1号门")

    def test_longest_alias_wins(self):
        self.assertEqual(resolve_place("中传专享楼")["name"], "中传专享楼")       # 不是中传
        self.assertEqual(resolve_place("黎安镇")["name"], "黎安镇")               # 不是黎安试验区
        self.assertEqual(resolve_place("生活一区1号门")["name"], "生活一区1号门")  # 不是生活一区
        self.assertEqual(resolve_place("生活二区2号门")["name"], "生活二区2号门")
        self.assertEqual(resolve_place("生活一区食堂")["name"], "1号食堂")

    def test_unknown_and_non_string(self):
        for raw in (None, "", "   ", "火星", "不存在的地方", "今天天气怎么样", 123, []):
            with self.subTest(raw=raw):
                self.assertIsNone(resolve_place(raw))

    def test_punct_and_particles(self):
        self.assertEqual(resolve_place(" 去 海韵广场 ")["name"], "陵水海韵广场")
        self.assertEqual(resolve_place("海韵广场怎么走")["name"], "陵水海韵广场")
        self.assertEqual(resolve_place("中传本部附近")["name"], "中国传媒大学（北京校区）")
        self.assertEqual(resolve_place("海南省陵水黎安国际教育创新试验区")["name"],
                         "海南陵水黎安国际教育创新试验区")

    def test_result_shape(self):
        place = resolve_place("生活一区")
        for key in ("name", "detail", "lat", "lng", "shuttle_zone", "taxi_zone", "aliases",
                    "id", "approx", "source", "kind", "region", "coord_system", "matched", "match"):
            self.assertIn(key, place)
        self.assertEqual(place["coord_system"], "bd09")
        self.assertIsInstance(place["aliases"], list)
        self.assertTrue(place["approx"])
        self.assertAlmostEqual(place["lat"], 18.40, delta=0.02)
        self.assertAlmostEqual(place["lng"], 110.03, delta=0.03)
        # 非近似点不标 approx；坐标 B 的经纬度范围合理（陵水 18°N / 110°E）
        self.assertFalse(resolve_place("公共教学楼")["approx"])
        self.assertFalse(resolve_place("海韵广场")["approx"])
        self.assertAlmostEqual(resolve_place("海韵广场")["lat"], 18.518, delta=0.01)
        self.assertAlmostEqual(resolve_place("海韵广场")["lng"], 110.041, delta=0.01)
        # 返回值是拷贝：改返回的 aliases 不影响下一次解析
        place["aliases"].append("被改坏的别名")
        self.assertNotIn("被改坏的别名", resolve_place("生活一区")["aliases"])

    def test_beijing_place_is_not_shuttle_zone(self):
        place = resolve_place("中传本部")
        self.assertFalse(place["shuttle_zone"])
        self.assertFalse(place["taxi_zone"])
        self.assertAlmostEqual(place["lat"], 39.92, delta=0.05)
        self.assertAlmostEqual(place["lng"], 116.56, delta=0.05)


class BuildNavigationTests(unittest.TestCase):
    def _local(self, now=TEN):
        return build_navigation({"origin": "生活一区", "destination": "公共教学楼"}, now)

    def test_basic_local_route_during_shuttle_hours(self):
        r = self._local()
        self.assertTrue(r["ok"])
        self.assertEqual(r["origin"]["name"], "生活一区")
        self.assertEqual(r["destination"]["name"], "公共教学楼")
        shuttle = r["shuttle"]
        self.assertTrue(shuttle["in_zone"])
        self.assertTrue(shuttle["available_now"])
        self.assertEqual(shuttle["hours"], "07:00-19:00")
        self.assertEqual(shuttle["reason"], "当前在摆渡车服务时段")
        self.assertTrue(shuttle["placeholder"])
        self.assertEqual(shuttle["provider"], "central-go-openmap")
        self.assertTrue(shuttle["routes"])
        ids = [m["id"] for m in r["modes"]]
        self.assertEqual(ids, ["walk", "ride", "drive", "shuttle"])
        self.assertTrue(all(m["available"] for m in r["modes"]))
        self.assertEqual(r["modes"][0]["label"], "步行")
        self.assertEqual(r["modes"][1]["label"], "骑行")
        self.assertEqual(r["modes"][2]["label"], "驾车")
        self.assertEqual(r["modes"][3]["label"], "摆渡车")
        self.assertEqual(set(r["links"]), {"walk", "ride", "drive"})
        self.assertNotIn("taxi", r["links"])
        self.assertNotIn("shuttle", r["links"])
        self.assertEqual(set(r["embeds"]), {"walk", "ride", "drive"})

    def test_amap_url_params(self):
        # dev28：步行 / 骑行 / 驾车 嵌入地图全部改高德（用户：「嵌入地图全部用高德吧，百度太难看了」）
        r = self._local()
        self.assertEqual(r["default_mode"], "ride")  # 园区内默认骑行优先
        expected_page = {"walk": "walk", "ride": "bike", "drive": "car"}
        expected_embed = {"walk": "walk", "ride": "ride", "drive": "car"}
        for key in ("walk", "ride", "drive"):
            page = urlparse(r["links"][key])
            self.assertEqual(page.netloc, "www.amap.com")
            self.assertEqual(page.path, "/dir")
            q = parse_qs(page.query)
            self.assertEqual(q["type"], [expected_page[key]])
            self.assertEqual(q["from[name]"], ["生活一区"])
            self.assertEqual(q["to[name]"], ["公共教学楼"])
            flon, flat = map(float, q["from[lnglat]"][0].split(","))
            tlon, tlat = map(float, q["to[lnglat]"][0].split(","))
            # 生活一区 / 公共教学楼 的 BD-09 → GCJ-02
            self.assertAlmostEqual(flon, 110.030842, places=4)
            self.assertAlmostEqual(flat, 18.398366, places=4)
            self.assertAlmostEqual(tlon, 110.021350, places=4)
            self.assertAlmostEqual(tlat, 18.398304, places=4)
            emb = urlparse(r["embeds"][key])
            self.assertEqual(emb.netloc, "www.amap.com")
            self.assertEqual(emb.path, "/ssr/embed/dir")
            qe = parse_qs(emb.query)
            self.assertEqual(qe["type"], [expected_embed[key]])
            self.assertIn("生活一区", qe["from"][0])
            self.assertIn("公共教学楼", qe["to"][0])
            self.assertTrue(qe["from"][0].startswith("110.030842,18.398366,"))
            self.assertTrue(qe["to"][0].startswith("110.021350,18.398304,"))
            if key == "ride":
                self.assertEqual(qe["ride_type"], ["bike"])
            else:
                self.assertNotIn("ride_type", qe)
            self.assertNotEqual(r["links"][key], r["embeds"][key])
        for m in r["modes"][:3]:
            self.assertEqual(m.get("map_name"), "高德地图")
        # 任何 links 里都不应再出现百度
        for url in r["links"].values():
            self.assertNotIn("api.map.baidu.com", url)

    def test_shuttle_station_highlight_mapping(self):
        # dev28：起终点站高亮 —— 1号食堂 → R12；中国传媒大学海南国际学院 → 中传专享楼 R03
        r = build_navigation({"origin": "1号食堂", "destination": "中国传媒大学海南国际学院"}, TEN)
        sh = r["shuttle"]
        self.assertEqual(sh["origin_station"], {"id": "R12", "name": "1号食堂"})
        self.assertEqual(sh["destination_station"], {"id": "R03", "name": "中传专享楼"})
        r2 = build_navigation({"origin": "生活一区", "destination": "公共教学楼"}, TEN)
        self.assertEqual(r2["shuttle"]["origin_station"], {"id": "R16", "name": "生活一区2号门"})
        self.assertEqual(r2["shuttle"]["destination_station"], {"id": "R04", "name": "公共教学楼"})
        # 园区外 → 不高亮
        r3 = build_navigation({"origin": "中传", "destination": "海韵广场"}, TEN)
        self.assertIsNone(r3["shuttle"]["origin_station"])
        self.assertIsNone(r3["shuttle"]["destination_station"])

    def test_modes_are_always_three_plus_shuttle(self):
        # 哪怕去北京、在深夜，步行/骑行/驾车也永远有
        r = build_navigation({"origin": "中传", "destination": "中传本部"},
                             datetime(2026, 12, 18, 23, 30))
        ids = [m["id"] for m in r["modes"]]
        self.assertEqual(ids[:3], ["walk", "ride", "drive"])
        self.assertTrue(all(m["available"] for m in r["modes"][:3]))
        self.assertFalse(r["shuttle"]["available_now"])

    def test_shuttle_window_boundaries(self):
        cases = {"06:59": False, "07:00": True, "11:30": True, "18:59": True, "19:00": False, "23:59": False}
        for hhmm, expected in cases.items():
            with self.subTest(hhmm=hhmm):
                now = datetime.strptime("2026-12-18 " + hhmm, "%Y-%m-%d %H:%M")
                r = self._local(now)
                self.assertEqual(r["shuttle"]["in_zone"], True)
                self.assertEqual(r["shuttle"]["available_now"], expected)
                shuttle_mode = [m for m in r["modes"] if m["id"] == "shuttle"][0]
                self.assertEqual(shuttle_mode["available"], expected)
                if not expected:
                    self.assertEqual(r["shuttle"]["reason"], "非摆渡车服务时段")
                # 不管摆渡车可不可用，百度地图三件套都在
                self.assertEqual(set(r["links"]), {"walk", "ride", "drive"})

    def test_shuttle_window_uses_beijing_time(self):
        # UTC 02:00 == 北京 10:00 → 可乘；UTC 12:00 == 北京 20:00 → 不可乘
        utc_1000 = datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc)
        utc_2000 = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(self._local(utc_1000)["shuttle"]["available_now"])
        self.assertFalse(self._local(utc_2000)["shuttle"]["available_now"])
        # naive datetime 当作北京时间
        self.assertTrue(self._local(datetime(2026, 12, 18, 10, 0))["shuttle"]["available_now"])
        # ISO 字符串也认
        self.assertTrue(self._local("2026-12-18T02:00:00+00:00")["shuttle"]["available_now"])
        self.assertFalse(self._local("2026-12-18T20:00:00+08:00")["shuttle"]["available_now"])

    def test_shuttle_unavailable_out_of_zone(self):
        r = build_navigation({"origin": "海韵广场", "destination": "中传"}, TEN)
        shuttle = r["shuttle"]
        self.assertFalse(shuttle["in_zone"])
        self.assertFalse(shuttle["available_now"])
        self.assertEqual(shuttle["reason"], "不在摆渡车可达范围")
        self.assertEqual(shuttle["routes"], [])
        self.assertEqual(shuttle["route_names"], [])
        mode = [m for m in r["modes"] if m["id"] == "shuttle"][0]
        self.assertFalse(mode["available"])
        self.assertNotIn("shuttle", r["links"])

    def test_shuttle_unavailable_when_only_one_end_in_zone(self):
        # 大墩村不在摆渡车可达范围（1/2号线、教师专线不到）→ 不显示摆渡车
        r = build_navigation({"origin": "生活一区", "destination": "大墩村"}, TEN)
        self.assertFalse(r["shuttle"]["in_zone"])
        self.assertFalse(r["shuttle"]["available_now"])
        self.assertEqual(r["shuttle"]["reason"], "不在摆渡车可达范围")
        # 两个都不在 zone
        r = build_navigation({"origin": "海韵广场", "destination": "陵水县城"}, TEN)
        self.assertFalse(r["shuttle"]["in_zone"])

    def test_taxi_mode_only_when_taxi_zone(self):
        r = build_navigation({"origin": "中传", "destination": "海韵广场"}, TEN)
        ids = [m["id"] for m in r["modes"]]
        self.assertEqual(ids, ["walk", "ride", "drive", "shuttle", "taxi"])
        taxi = r["modes"][-1]
        self.assertEqual(taxi["label"], "打车")
        self.assertTrue(taxi["available"])
        self.assertIn("taxi", r["links"])
        self.assertIn("taxi", r["embeds"])
        self.assertEqual(r["links"]["taxi"], r["links"]["drive"])   # 复用高德驾车路线页
        self.assertEqual(r["links"]["taxi_didi"], "https://webapp.didi.cn/")
        self.assertEqual(r["embeds"]["taxi"], r["embeds"]["drive"])
        self.assertTrue(r["links"]["taxi"].startswith("https://www.amap.com/dir?"))
        self.assertTrue(r["embeds"]["taxi"].startswith("https://www.amap.com/ssr/embed/dir?"))
        self.assertFalse(r["shuttle"]["available_now"])

        # 县城 / 陵水站 也是 taxi_zone
        for spec in (
            {"origin": "生活一区", "destination": "陵水县城"},
            {"origin": "县城", "destination": "中传"},
            {"origin": "陵水站", "destination": "中传"},
        ):
            with self.subTest(spec=spec):
                rid = [m["id"] for m in build_navigation(spec, TEN)["modes"]]
                self.assertIn("taxi", rid)

        # 校园内两点 / 大墩村 → 无 taxi
        for spec in (
            {"origin": "生活一区", "destination": "公共教学楼"},
            {"origin": "中传", "destination": "大墩村"},
        ):
            with self.subTest(spec=spec):
                rr = build_navigation(spec, TEN)
                self.assertNotIn("taxi", [m["id"] for m in rr["modes"]])
                self.assertNotIn("taxi", rr["links"])

    def test_cross_city_region_params(self):
        r = build_navigation({"origin": "中传", "destination": "中传本部"}, TEN)
        self.assertTrue(r["ok"])
        self.assertEqual(r["destination"]["name"], "中国传媒大学（北京校区）")
        self.assertFalse(r["shuttle"]["in_zone"])
        # dev28：链接改高德；跨城仍把两端的规范名 + 换算后的 GCJ 坐标带齐
        q = parse_qs(urlparse(r["links"]["drive"]).query)
        self.assertEqual(q["type"], ["car"])
        self.assertEqual(q["to[name]"], ["中国传媒大学（北京校区）"])
        tlon, tlat = map(float, q["to[lnglat]"][0].split(","))
        gjlat, gjlng = bd09_to_gcj02(r["destination"]["lat"], r["destination"]["lng"])
        self.assertAlmostEqual(tlon, gjlng, places=5)
        self.assertAlmostEqual(tlat, gjlat, places=5)
        # 反向：北京 → 海南
        q2 = parse_qs(urlparse(build_navigation({"origin": "中传本部", "destination": "中传"}, TEN)["links"]["walk"]).query)
        self.assertEqual(q2["from[name]"], ["中国传媒大学（北京校区）"])
        self.assertEqual(q2["to[name]"], ["中国传媒大学海南国际学院"])
        self.assertEqual(q2["type"], ["walk"])

    def test_same_place_returns_error(self):
        for spec in (
            {"origin": "中传", "destination": "学校"},
            {"origin": "中传", "destination": "中国传媒大学海南国际学院"},
            {"origin": "8号食堂", "destination": "麦当劳"},   # 同坐标（2026-12-18 用户指正：麦当劳在 8号食堂负一楼）
        ):
            with self.subTest(spec=spec):
                r = build_navigation(spec, TEN)
                self.assertFalse(r["ok"])
                self.assertEqual(r["error_code"], "same_place")
                self.assertTrue(r["error"])
                self.assertNotIn("links", r)

    def test_unresolved_and_missing_places(self):
        r = build_navigation({"origin": "火星", "destination": "中传"}, TEN)
        self.assertFalse(r["ok"])
        self.assertIn("无法解析起点", r["error"])
        self.assertEqual(r["error_code"], "unresolved_place")
        self.assertIsNone(r["origin"])
        self.assertEqual(r["destination"]["name"], "中国传媒大学海南国际学院")

        r = build_navigation({"origin": "中传", "destination": "火星"}, TEN)
        self.assertFalse(r["ok"])
        self.assertIn("无法解析终点", r["error"])

        r = build_navigation({"origin": "中传"}, TEN)
        self.assertFalse(r["ok"])
        self.assertIn("缺少终点", r["error"])

        r = build_navigation({}, TEN)
        self.assertFalse(r["ok"])
        self.assertIn("缺少起点", r["error"])
        self.assertIn("缺少终点", r["error"])

        for bad in (None, [], "not json"):
            self.assertFalse(build_navigation(bad, TEN)["ok"])

    def test_accepts_resolved_dicts_and_name_detail_dicts(self):
        o = resolve_place("生活一区")
        d = resolve_place("公共教学楼")
        r = build_navigation({"origin": o, "destination": d}, TEN)
        self.assertTrue(r["ok"])
        self.assertEqual(r["origin"]["name"], "生活一区")
        self.assertEqual(r["destination"]["name"], "公共教学楼")
        self.assertTrue(r["shuttle"]["available_now"])

        r2 = build_navigation(
            {"origin": {"name": "生活一区", "detail": "学生生活一区"},
             "destination": {"name": "公共教学楼"}},
            TEN,
        )
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["origin"]["id"], "dorm1")
        self.assertEqual(r2["destination"]["id"], "public_teaching")

    def test_accepts_custom_latlng_origin(self):
        # 前端定位的「我的位置」：带 lat/lng 的 dict；默认不在摆渡车范围
        spec = {"origin": {"name": "我的位置", "lat": 18.4001, "lng": 110.0270},
                "destination": "中传"}
        r = build_navigation(spec, TEN)
        self.assertTrue(r["ok"])
        self.assertEqual(r["origin"]["name"], "我的位置")
        self.assertEqual(r["origin"]["match"], "input")
        self.assertEqual(r["origin"]["region"], "陵水黎族自治县")
        self.assertFalse(r["shuttle"]["in_zone"])
        self.assertFalse(r["shuttle"]["available_now"])
        qw = parse_qs(urlparse(r["links"]["walk"]).query)
        self.assertEqual(qw["from[name]"], ["我的位置"])
        glat, glng = bd09_to_gcj02(18.4001, 110.0270)
        self.assertEqual(qw["from[lnglat]"], ["%.6f,%.6f" % (glng, glat)])

        # 调用方显式标成 shuttle_zone 的自定义点（比如从地图选点）也能触发摆渡车
        spec2 = {"origin": {"name": "选点A", "lat": 18.4001, "lng": 110.0270, "shuttle_zone": True},
                 "destination": "公共教学楼"}
        self.assertTrue(build_navigation(spec2, TEN)["shuttle"]["available_now"])

    def test_invalid_custom_coordinates(self):
        r = build_navigation({"origin": {"name": "坏点", "lat": 999, "lng": 999}, "destination": "中传"}, TEN)
        self.assertFalse(r["ok"])
        self.assertIn("无法解析起点", r["error"])

    def test_shuttle_routes_payload(self):
        r = self._local()
        shuttle = r["shuttle"]
        self.assertEqual(shuttle["route_names"], ["1号线", "2号线", "教师专线"])
        names = [x["name"] for x in shuttle["routes"]]
        self.assertEqual(names, ["1号线", "2号线", "教师专线"])
        first = shuttle["routes"][0]
        self.assertTrue(first["loop"])
        self.assertEqual(first["stations"][0], "立德路站")
        self.assertIn("中传专享楼", first["stations"])
        self.assertIn("中传专享楼", shuttle["stations"])
        # 原始站序保留重复项，unique_stations 去重
        self.assertEqual(len(first["stations"]), 23)
        self.assertEqual(len(first["unique_stations"]), 18)
        self.assertEqual(len(set(first["unique_stations"])), len(first["unique_stations"]))

    def test_baidu_block_and_ak_entry(self):
        with mock.patch.dict(os.environ, {"BAIDU_MAP_AK": ""}, clear=False):
            r = self._local()
            self.assertFalse(r["baidu"]["ak_configured"])
            self.assertFalse(r["baidu"]["provider"] == "baidu-map-jsapi")
        with mock.patch.dict(os.environ, {"BAIDU_MAP_AK": "test-ak-should-not-leak"}, clear=False):
            r = self._local()
            self.assertTrue(r["baidu"]["ak_configured"])
            # AK 只做标记，绝不拼进链接 / 返回整个响应
            self.assertNotIn("test-ak-should-not-leak", str(r))
        self.assertEqual(r["baidu"]["ak_env"], "BAIDU_MAP_AK")
        self.assertEqual(r["baidu"]["region_params"], {"region": "陵水黎族自治县"})
        notes = "\n".join(r["baidu"]["notes"])
        self.assertIn("riding", notes)   # 骑行限制必须写进说明
        self.assertIn("taxi", notes)     # 打车链接的理由也要写清

    def test_meta_and_coord_system(self):
        r = self._local()
        self.assertEqual(r["coord_system"], "bd09")
        self.assertEqual(r["meta"]["timezone"], "Asia/Shanghai")
        self.assertEqual(r["meta"]["now"], "2026-12-18T10:00:00+08:00")
        self.assertEqual(r["origin"]["coord_system"], "bd09")

    def test_now_default_is_beijing_now(self):
        # 不传 now 也能正常生成（只检查结构，不断言具体是否在时段内）
        r = build_navigation({"origin": "生活一区", "destination": "公共教学楼"})
        self.assertTrue(r["ok"])
        self.assertIn("shuttle", r)
        self.assertIsInstance(r["shuttle"]["available_now"], bool)

    def test_invalid_now_returns_error(self):
        r = build_navigation({"origin": "生活一区", "destination": "公共教学楼"}, "not-a-date")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "invalid_now")


class ShuttleStatusTests(unittest.TestCase):
    def test_status(self):
        s = shuttle_status(datetime(2026, 12, 18, 10, 0))
        self.assertTrue(s["open_now"])
        self.assertEqual(s["hours"], "07:00-19:00")
        self.assertEqual(s["current_time"], "10:00")
        self.assertEqual(s["timezone"], "Asia/Shanghai")
        self.assertFalse(shuttle_status(datetime(2026, 12, 18, 19, 0))["open_now"])
        self.assertFalse(shuttle_status(datetime(2026, 12, 18, 6, 59))["open_now"])
        self.assertTrue(shuttle_status("2026-12-18T07:00:00+08:00")["open_now"])


class AnalyzeNavigationRequestTests(unittest.TestCase):
    def test_destination_only(self):
        r = analyze_navigation_request("怎么去中传")
        self.assertIsNotNone(r)
        self.assertEqual(r["destination"], "中传")
        self.assertEqual(r["destination_place"]["name"], "中国传媒大学海南国际学院")
        self.assertIsNone(r["origin"])
        self.assertTrue(r["need_origin"])
        self.assertFalse(r["ready"])
        self.assertEqual(r["intent"], "navigation")
        self.assertEqual(r["trigger"], "怎么去")

    def test_from_a_to_b(self):
        r = analyze_navigation_request("从海韵广场到中传怎么走")
        self.assertTrue(r["ready"])
        self.assertFalse(r["need_origin"])
        self.assertEqual(r["origin"], "海韵广场")
        self.assertEqual(r["destination"], "中传")
        self.assertEqual(r["origin_place"]["name"], "陵水海韵广场")
        self.assertEqual(r["destination_place"]["name"], "中国传媒大学海南国际学院")
        self.assertEqual(r["intent"], "navigation")

    def test_distance_intent(self):
        r = analyze_navigation_request("从生活一区到公共教学楼多远")
        self.assertEqual(r["intent"], "distance")
        self.assertEqual(r["origin"], "生活一区")
        self.assertEqual(r["destination"], "公共教学楼")
        self.assertTrue(r["ready"])

    def test_taxi_intent(self):
        r = analyze_navigation_request("从海韵广场打车到中传多少钱")
        self.assertEqual(r["intent"], "taxi")
        self.assertEqual(r["origin"], "海韵广场")
        self.assertEqual(r["destination"], "中传")
        self.assertTrue(r["ready"])

    def test_destination_variants(self):
        cases = {
            "去麦当劳怎么走": "麦当劳",
            "中传本部怎么去": "中传本部",
            "帮我导航到中传专享楼": "中传专享楼",
            "去图书馆": "图书馆",
            "中传怎么走": "中传",
            "我怎么去中传": "中传",
            "我想去中传": "中传",
            "带我去中传": "中传",
            "海韵广场怎么走": "海韵广场",
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                r = analyze_navigation_request(query)
                self.assertIsNotNone(r)
                self.assertEqual(r["destination"], expected)
                self.assertIsNotNone(r["destination_place"])
                self.assertIsNone(r["origin"])

    def test_from_to_variants(self):
        r = analyze_navigation_request("从学校打车到海韵广场")
        self.assertEqual(r["intent"], "taxi")
        self.assertEqual(r["origin"], "学校")
        self.assertEqual(r["destination"], "海韵广场")
        self.assertEqual(r["origin_place"]["name"], "中国传媒大学海南国际学院")

        r = analyze_navigation_request("海韵广场离中传多远")
        self.assertEqual(r["intent"], "distance")
        self.assertEqual(r["origin"], "海韵广场")
        self.assertEqual(r["destination"], "中传")

        r = analyze_navigation_request("中传到海韵广场怎么走")
        self.assertEqual(r["origin"], "中传")
        self.assertEqual(r["destination"], "海韵广场")

        r = analyze_navigation_request("请问从生活一区怎么去公共教学楼")
        self.assertTrue(r["ready"])
        self.assertEqual(r["origin"], "生活一区")
        self.assertEqual(r["destination"], "公共教学楼")

        r = analyze_navigation_request("从生活一区出发，去公共教学楼怎么走")
        self.assertTrue(r["ready"])
        self.assertEqual(r["origin"], "生活一区")
        self.assertEqual(r["destination"], "公共教学楼")

    def test_without_trigger_requires_exact_route_phrasing(self):
        # 没有疑问词也可以：明确的「从 A 到 B」「去 X」（且两端都是精确地名）
        r = analyze_navigation_request("从海韵广场到中传")
        self.assertTrue(r["ready"])
        r = analyze_navigation_request("去图书馆")
        self.assertIsNotNone(r)
        self.assertEqual(r["destination"], "图书馆")
        # 普通陈述 / 误报要挡住
        for query in ("我看到中传", "我去中传报到", "我昨天到中传报到", "今天天气怎么样", "食堂几点开门"):
            with self.subTest(query=query):
                self.assertIsNone(analyze_navigation_request(query))

    def test_none_and_empty(self):
        for query in (None, "", "   ", 123, []):
            self.assertIsNone(analyze_navigation_request(query))

    def test_ready_result_feeds_build_navigation(self):
        r = analyze_navigation_request("从海韵广场到中传怎么走")
        built = build_navigation({"origin": r["origin"], "destination": r["destination"]}, TEN)
        self.assertTrue(built["ok"])
        self.assertTrue(built["shuttle"]["in_zone"] is False)
        self.assertIn("taxi", built["links"])

    def test_unknown_destination_is_none(self):
        r = analyze_navigation_request("怎么去火星")
        self.assertIsNotNone(r)          # 像导航提问
        self.assertIsNone(r["destination"])
        self.assertFalse(r["ready"])


class CoordinateConversionTests(unittest.TestCase):
    def test_wgs84_to_bd09_matches_known_poi86_point(self):
        # poi86 的「大墩村(公交站)」：WGS84 18.405153,110.023106 → BD-09 18.409784,110.033822
        lat, lng = wgs84_to_bd09(18.405153, 110.023106)
        self.assertAlmostEqual(lat, 18.409784, delta=5e-5)
        self.assertAlmostEqual(lng, 110.033822, delta=5e-5)

    def test_round_trip(self):
        lat, lng = wgs84_to_bd09(18.399518, 110.013974)
        glat, glng = bd09_to_gcj02(lat, lng)
        wlat, wlng = wgs84_to_gcj02(18.399518, 110.013974)
        self.assertAlmostEqual(glat, wlat, places=6)
        self.assertAlmostEqual(glng, wlng, places=6)
        # gcj → bd 与 wgs → bd 路径一致
        blat, blng = gcj02_to_bd09(wlat, wlng)
        self.assertAlmostEqual(blat, lat, places=6)
        self.assertAlmostEqual(blng, lng, places=6)

    def test_config_coordinates_are_bd09(self):
        self.assertEqual(resolve_place("中国传媒大学海南国际学院")["lat"], 18.403988)
        self.assertEqual(resolve_place("中国传媒大学海南国际学院")["lng"], 110.024674)
        self.assertEqual(resolve_place("陵水海韵广场")["lat"], 18.517956)
        self.assertEqual(resolve_place("陵水海韵广场")["lng"], 110.040871)
        self.assertEqual(resolve_place("中国传媒大学（北京校区）")["lat"], 39.91885)


if __name__ == "__main__":
    unittest.main()
