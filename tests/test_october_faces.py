from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from qqface import sender
from qqface.catalog import FaceCatalog, normalize_napcat_payload
from qqface.chain import ChainStateTracker

LIVE_FACES = json.loads(
    Path(__file__).with_name("october_faces.json").read_text(encoding="utf-8")
)
LIVE_FACES += json.loads(
    Path(__file__).with_name("full_lookup_faces.json").read_text(encoding="utf-8")
)
LIVE_FACES += json.loads(
    Path(__file__).with_name("december_faces.json").read_text(encoding="utf-8")
)


class Event:
    def __init__(self):
        self.extra = {}

    def get_platform_name(self):
        return "aiocqhttp"

    def get_group_id(self):
        return ""

    def get_sender_id(self):
        return "2452585759"

    def get_session_id(self):
        return "test-private-session"

    def set_extra(self, key, value):
        self.extra[key] = value


@pytest.mark.parametrize("live", LIVE_FACES, ids=lambda face: face["emojiId"])
def test_new_faces_match_live_qq_metadata_and_send(tmp_path, monkeypatch, live):
    catalog = FaceCatalog(tmp_path)
    record = catalog.get(live["emojiId"])
    assert record is not None
    assert record.canonical_name == live["describe"].removeprefix("/")
    assert record.hidden is live["isHide"]
    assert record.sticker_type == live["emojiType"]
    expected_pack = (
        str(live["aniStickerPackId"])
        if live["aniStickerPackId"] or live["aniStickerId"]
        else ""
    )
    assert record.pack_id == expected_pack
    assert record.sticker_id == str(live["aniStickerId"] or "")
    assert catalog.search(record.id, limit=1)[0].id == record.id
    calls = []

    def native_request(endpoint, token, payload, timeout):
        calls.append(payload)
        return {"code": 0, "data": {"message_id": "test-accepted"}}

    monkeypatch.setattr(sender, "_native_request", native_request)
    event = Event()
    result = asyncio.run(
        sender.send_face(
            event,
            catalog,
            record.id,
            chain_count=3 if live["emojiType"] == 3 else None,
            config={"napcat_extended_api_url": "http://127.0.0.1/test"},
        )
    )
    assert "native=napcat" in result
    assert event.extra["qqface.tool_sent"] is True
    assert calls[0]["peer"] == {"type": "private", "id": "2452585759"}
    assert calls[0]["face"]["face_id"] == live["emojiId"]
    assert calls[0]["face"]["sticker_type"] == live["emojiType"]
    assert calls[0]["face"]["face_type"] == (
        5 if live["emojiType"] == 5 else 3 if live["emojiType"] in {1, 2, 3} else 2
    )
    assert calls[0]["face"]["pack_id"] == expected_pack
    assert calls[0]["face"]["sticker_id"] == str(live["aniStickerId"] or "")


def test_new_year_faces_keep_pack_zero_after_napcat_sync(tmp_path):
    row = {
        "QSid": "538",
        "QDes": "/转圈圈",
        "QHide": "1",
        "AniStickerType": 0,
        "AniStickerPackId": 0,
        "AniStickerId": 109,
    }
    cache = FaceCatalog(tmp_path).napcat_cache_path
    cache.write_text(
        json.dumps(normalize_napcat_payload({"sysface": [row]})), encoding="utf-8"
    )
    catalog = FaceCatalog(tmp_path)
    faces = catalog.search("跨年系列", kind="normal", hidden="hidden", limit=10)
    assert {f.id for f in faces} == {str(i) for i in range(538, 545)}
    for face in faces:
        assert face.pack_id == "0"
        assert face.send_payload["native_required"]
        assert catalog.search(face.canonical_name, limit=1)[0].id == face.id


def test_515_is_searchable_as_a_hidden_super_face(tmp_path):
    catalog = FaceCatalog(tmp_path)
    record = catalog.search("王者再战", kind="super", hidden="hidden")[0]
    assert record.id == "515"
    assert record.standalone_preferred
    assert record.sendable


@pytest.mark.parametrize("face_id", ["515", "433", "449", "484", "538"])
@pytest.mark.parametrize("configured", [False, True])
def test_new_faces_do_not_fall_back_when_native_is_unavailable(
    tmp_path, monkeypatch, face_id, configured
):
    catalog = FaceCatalog(tmp_path)
    monkeypatch.setattr(sender, "_native_request", lambda *args: None)
    event = Event()
    config = {"napcat_extended_api_url": "http://127.0.0.1/test"} if configured else {}
    result = asyncio.run(sender.send_face(event, catalog, face_id, config=config))
    assert "NapCat" in result
    assert "qqface.tool_sent" not in event.extra


def test_interactive_type_survives_normalization():
    record = normalize_napcat_payload(
        {"sysface": [{"QSid": "443", "QDes": "/戳一下", "AniStickerType": 5}]}
    )[0]
    assert record["sticker_type"] == 5
    assert record["face_kind"] == "interactive"
    assert record["face_type"] == 5
    assert record["send_payload"]["native_required"] is True
    assert record["standalone_preferred"] is True


@pytest.mark.parametrize(
    ("chain_group", "ids"),
    [
        ("honor_2026", ("512", "513", "514")),
        ("heroes_2026", ("532", "533", "534")),
    ],
)
def test_chain_progresses_in_same_session(tmp_path, monkeypatch, chain_group, ids):
    catalog = FaceCatalog(tmp_path)
    tracker = ChainStateTracker()
    calls = []

    def native_request(endpoint, token, payload, timeout):
        calls.append(payload)
        return {"code": 0, "data": {"message_id": "test-accepted"}}

    monkeypatch.setattr(sender, "_native_request", native_request)
    for face_id, role in zip(ids, ("start", "middle", "end")):
        record = catalog.get(face_id)
        assert record is not None
        assert (record.chain_group, record.chain_role) == (chain_group, role)
        result = asyncio.run(
            sender.send_face(
                Event(),
                catalog,
                face_id,
                chain_tracker=tracker,
                config={"napcat_extended_api_url": "http://127.0.0.1/test"},
            )
        )
        assert "native=napcat" in result
    assert [p["face"]["chain_count"] for p in calls] == [1, 2, 3]


def test_both_doria_variants_remain_distinct(tmp_path):
    catalog = FaceCatalog(tmp_path)
    records = catalog.search("朵莉亚", limit=5)
    assert {record.id for record in records} == {"511", "524"}
    assert {record.sticker_id for record in records} == {"113", "126"}


def test_interactive_catalog_is_filterable_and_counted(tmp_path):
    catalog = FaceCatalog(tmp_path)
    records = catalog.search("", kind="interactive", hidden="hidden", limit=20)
    assert {record.id for record in records} == {str(i) for i in range(443, 449)}
    assert catalog.stats()["interactive"] == 6
