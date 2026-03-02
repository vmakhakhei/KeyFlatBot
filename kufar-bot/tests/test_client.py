# tests/test_client.py
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from kufar.client import (  # noqa: E402
    IMAGE_BASE_URL,
    KufarClient,
    build_image_url,
    normalize_rms_input,
    parse_map_ads,
)
from kufar.parser import (
    detect_rooms_in_text,
    filter_ads_by_rooms,
    parse_detail_from_html,
    parse_rooms_input,
)  # noqa: E402


def test_build_image_url():
    url = build_image_url("/abc/def.jpg")
    assert url == f"{IMAGE_BASE_URL}/abc/def.jpg"
    full = build_image_url("https://rms.kufar.by/v1/gallery/adim1/abc.jpg")
    assert full == "https://rms.kufar.by/v1/gallery/adim1/abc.jpg"


def test_normalize_rms_input():
    assert normalize_rms_input("1") == "v.or:1"
    assert normalize_rms_input("1,2") == "v.or:1,2"
    assert normalize_rms_input("1-3") == "v.range:1-3"
    assert normalize_rms_input("1..3") == "v.range:1-3"
    assert normalize_rms_input("v.or:1,2") == "v.or:1,2"


def test_parse_map_ads():
    raw = {"ads": [{"i": 123, "p": 100000, "c": [53.1, 27.6]}]}
    parsed = parse_map_ads(raw)
    assert parsed["123"]["coords"] == [53.1, 27.6]
    assert parsed["123"]["price"] == 100000


def test_parse_detail_from_html():
    html = """
    <html>
      <head></head>
      <body>
        <script>
          window.__INITIAL_STATE__ = {"initialState":{"adView":{"data":{"id":"1","title":"Nice","price":"10000","address":"Minsk","images":{"gallery":["https://rms.kufar.by/v1/gallery/adim1/a.jpg"]},"phones":["+375"],"coords":[53.9,27.56]}}}};
        </script>
      </body>
    </html>
    """
    data = parse_detail_from_html(html)
    assert data["id"] == "1"
    assert data["address"] == "Minsk"
    assert data["images_gallery"][0].startswith("https://")


def test_parse_rooms_input():
    assert parse_rooms_input("1") == {1}
    assert parse_rooms_input("1,2") == {1, 2}
    assert parse_rooms_input("1-3") == {1, 2, 3}
    assert parse_rooms_input("1..3") == {1, 2, 3}
    assert parse_rooms_input("1 2") == {1, 2}


def test_detect_rooms_in_text():
    assert detect_rooms_in_text("1-комн квартира") == {1}
    assert detect_rooms_in_text("Two bedroom apartment, 2 bed") >= {2}
    assert detect_rooms_in_text("однокомнатная студия") == {1}


def test_filter_ads_by_rooms_subject_only():
    ads = [
        {"ad_id": "1", "subject": "1-комн квартира", "ad_link": "http://example.com/1"},
        {"ad_id": "2", "subject": "3-комн квартира", "ad_link": "http://example.com/2"},
    ]
    filtered = filter_ads_by_rooms(ads, {1})
    assert len(filtered) == 1
    assert filtered[0]["ad_id"] == "1"


def test_filter_ads_by_rooms_detail_fetch():
    class FakeClient:
        async def fetch_detail(self, ad_url: str):
            return {"title": "2-комнатная квартира", "description": "", "rooms": 2}

    ads = [{"ad_id": "3", "subject": "", "ad_link": "http://example.com/3"}]
    filtered = filter_ads_by_rooms(ads, {2}, fetch_detail=True, client=FakeClient())
    assert len(filtered) == 1
    assert filtered[0]["ad_id"] == "3"


def test_next_page_token():
    from kufar.client import _next_page_token

    assert _next_page_token({}) is None
    assert _next_page_token({"pagination": {}}) is None
    assert _next_page_token({"pagination": {"pages": []}}) is None
    token = "eyJ0IjoiYWJzIiwiZiI6dHJ1ZSwicCI6MiwicGl0IjoiMjk1MDM3MTUifQ=="
    data = {
        "pagination": {
            "pages": [
                {"label": "self", "num": 1, "token": None},
                {"label": "next", "num": 2, "token": token},
            ]
        }
    }
    assert _next_page_token(data) == token


def test_search_page2_uses_cursor_effective_from_30():
    """Page 2 request must use cursor (no 'from' param); effective offset = 30."""
    token_page2 = "cursor_token_for_page_2"
    responses = [
        {
            "ads": [{"ad_id": f"p1_{i}"} for i in range(30)],
            "total": 100,
            "pagination": {
                "pages": [
                    {"label": "self", "num": 1, "token": None},
                    {"label": "next", "num": 2, "token": token_page2},
                ]
            },
        },
        {
            "ads": [{"ad_id": f"p2_{i}"} for i in range(30)],
            "total": 100,
            "pagination": {"pages": [{"label": "self", "num": 2, "token": None}]},
        },
    ]
    call_params = []

    async def fake_request_json(client, url, params):
        call_params.append(dict(params))
        return responses[len(call_params) - 1]

    async def run():
        client = KufarClient()
        with patch.object(client, "_request_json", side_effect=fake_request_json):
            return await client.search(
                location_id="332",
                page=2,
                size=30,
            )

    result = asyncio.run(run())
    assert len(call_params) == 2
    assert "from" not in call_params[0]
    assert "cursor" not in call_params[0]
    assert call_params[0].get("rgn") == "332"
    assert call_params[0].get("size") == 30
    assert "from" not in call_params[1]
    assert call_params[1].get("cursor") == token_page2
    assert call_params[1].get("size") == 30
    assert [a["ad_id"] for a in result["ads"]] == [f"p2_{i}" for i in range(30)]
