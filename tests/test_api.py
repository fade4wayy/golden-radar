"""The service over HTTP with a real database: what the screen and the jury's check form rely on."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from golden_radar import jobs, kb
from golden_radar.api import app
from golden_radar.db import connect

NOW = datetime.now(timezone.utc)


def news(n, title, hours_ago, source="24.kg", text=""):
    return {"url": f"https://example.test/{n}", "source": source, "title": title, "text": text,
            "published_at": (NOW - timedelta(hours=hours_ago)).isoformat()}


@pytest.fixture(scope="module")
def client():
    conn = connect()
    conn.execute("DELETE FROM news")
    conn.commit()
    stats = jobs.ingest(conn, [
        news(1, "Перевал Отмок закрыт из-за снегопада", 5),
        news(2, "Перевал Отмок закрыли из-за снегопада", 4, source="kaktus"),  # the same event in another outlet
        news(3, "Цена золота обновила максимум", 30),
        news(4, "Сборная выиграла матч", 3),
        news(5, "Кабмин предложил повысить роялти для золотодобывающих компаний", 200),
    ], kb.load())
    conn.close()
    assert stats == {"new": 4, "duplicates": 1, "known": 0}
    with TestClient(app) as test_client:
        yield test_client


def test_health(client):
    body = client.get("/api/health").json()
    assert body["ok"] and body["drivers"] >= 20 and body["news"] == 5


def test_overview_explains_the_index(client):
    body = client.get("/api/overview").json()
    index = body["index"]
    assert -5 <= index["value"] <= 5 and index["status"]["label"]
    assert index["operational"] + index["strategic"] == pytest.approx(index["value"], abs=0.02)
    assert sum(t["contribution"] for t in body["top"]) == pytest.approx(index["value"], abs=0.02)
    assert sum(c["contribution"] for c in body["by_category"]) == pytest.approx(index["value"], abs=0.02)
    assert len(body["series"]) == 31 and len(body["departments"]) == 18 and len(body["chain"]) == 8
    assert body["series"][-1]["value"] == index["value"]


def test_overview_tells_the_picture_in_a_minute(client):
    brief = {line["key"]: line for line in client.get("/api/overview").json()["brief"]}
    assert "Индекс" in brief["state"]["text"] and brief["reason"]["text"] and brief["fresh"]["text"]
    reason = client.get(f"/api/events/{brief['reason']['id']}").json()  # the main reason is an event one can open
    assert reason["summary"] and reason["summary"] in brief["reason"]["text"]


def test_feed_is_sorted_by_strength_and_hides_noise_and_duplicates(client):
    items = client.get("/api/feed", params={"days": 30}).json()["items"]
    titles = [i["title"] for i in items]
    assert "Сборная выиграла матч" not in titles and len(items) == 3
    assert [abs(i["impact"]) for i in items] == sorted((abs(i["impact"]) for i in items), reverse=True)
    road = next(i for i in items if "Отмок" in i["title"])
    assert road["n_sources"] == 2 and road["confidence"] == pytest.approx(0.8)


def test_feed_highlights_the_serious_and_keeps_one_row_per_situation(client):
    body = client.get("/api/feed", params={"days": 30}).json()
    assert body["news_total"] >= body["total"] == len(body["items"])
    situations = [i["situation"] for i in body["items"] if i["situation"] is not None]
    assert len(situations) == len(set(situations))
    assert all(i["serious"] == (abs(i["impact"]) >= 3) for i in body["items"])
    assert any(i["serious"] or i.get("top") for i in body["items"])  # there is always something to read first


def test_feed_filters(client):
    by_department = client.get("/api/feed", params={"days": 30, "department": 7}).json()["items"]
    assert by_department and all(7 in [d["id"] for d in i["departments"]] for i in by_department)
    assert client.get("/api/feed", params={"days": 30, "category": "nat"}).json()["total"] == 1
    assert client.get("/api/feed", params={"category": "oops"}).status_code == 422


def test_event_detail_has_explanation_and_duplicates(client):
    feed = client.get("/api/feed", params={"days": 30}).json()["items"]
    road = next(i for i in feed if "Отмок" in i["title"])
    detail = client.get(f"/api/events/{road['id']}").json()
    assert detail["explanation"] and detail["trace"]["fired"] and detail["actions"]
    assert road["summary"] == detail["summary"] and len(detail["summary"]) < len(detail["explanation"])
    assert [d["source"] for d in detail["also_in"]] == ["kaktus"]
    assert client.get("/api/events/999999").status_code == 404


def test_check_scores_without_storing(client):
    before = client.get("/api/health").json()["news"]
    body = client.post("/api/check", json={"title": "На руднике Джеруй обрушение, погиб рабочий"}).json()
    assert body["score"]["impact"] == -5 and body["score"]["critical"] and body["id"] is None
    assert body["index"]["after"] < body["index"]["before"]
    assert client.get("/api/health").json()["news"] == before
    assert client.post("/api/check", json={"title": ""}).status_code == 422


def test_batch_scores_a_list_and_gives_its_own_index(client):
    before = client.get("/api/health").json()["news"]
    body = client.post("/api/batch", json={"items": [
        {"title": "На руднике Джеруй обрушение, погиб рабочий"},
        {"title": "Цена золота обновила исторический максимум"},
        {"title": "В Бишкеке открылась выставка молодых художников"}]}).json()
    impacts = [i["impact"] for i in body["items"]]
    assert impacts[0] == -5 and impacts[1] > 0 and impacts[2] == 0
    assert body["counts"] == {"total": 3, "relevant": 2, "negative": 1, "positive": 1, "critical": 1}
    assert body["index"] < 0 and body["status"]["key"]
    assert client.get("/api/health").json()["news"] == before
    assert client.post("/api/batch", json={"items": []}).status_code == 422


def test_a_public_demo_checks_news_but_does_not_take_them_into_the_feed(client, monkeypatch):
    monkeypatch.setenv("GOLDEN_RADAR_MANUAL", "0")
    checked = client.post("/api/check", json={"title": "На руднике Джеруй обрушение, погиб рабочий"})
    assert checked.status_code == 200 and checked.json()["score"]["impact"] < 0 and checked.json()["can_add"] is False
    assert client.post("/api/check", json={"title": "На руднике Джеруй обрушение", "add": True}).status_code == 403
    assert client.delete("/api/manual/1").status_code == 403


def test_manual_event_moves_the_index_and_can_be_removed(client):
    start = client.get("/api/overview").json()["index"]["value"]
    added = client.post("/api/check", json={"title": "На руднике Джеруй обрушение, погиб рабочий", "add": True}).json()
    assert client.get("/api/overview").json()["index"]["value"] == pytest.approx(added["index"]["after"], abs=0.02)
    assert client.delete(f"/api/manual/{added['id']}").status_code == 200
    assert client.get("/api/overview").json()["index"]["value"] == pytest.approx(start, abs=0.02)
    assert client.delete("/api/manual/1").status_code == 404  # news from feeds cannot be removed this way


def test_digest_text(client):
    text = client.get("/api/digest").json()["text"]
    assert text.startswith("Индекс влияния внешней среды") and "Отмок" in text


def test_opposite_news_about_the_same_place_are_not_glued(client):
    from golden_radar import jobs, kb
    from golden_radar.db import connect

    conn = connect()
    stats = jobs.ingest(conn, [
        {"url": "https://example.org/a", "source": "one", "published_at": "2026-12-01T06:00:00+00:00",
         "title": "На перевале Тоо-Ашуу ввели ограничения для грузовиков"},
        {"url": "https://example.org/b", "source": "one", "published_at": "2026-12-01T16:00:00+00:00",
         "title": "На перевале Тоо-Ашуу сняли ограничения для грузовиков"},
        {"url": "https://example.org/c", "source": "two", "published_at": "2026-12-01T07:00:00+00:00",
         "title": "Для грузовиков ввели ограничения на перевале Тоо-Ашуу из-за снегопада"},
    ], kb.load())
    conn.close()
    assert stats == {"new": 2, "duplicates": 1, "known": 0}


def test_event_card_says_who_is_hit_and_how(client):
    feed = client.get("/api/feed", params={"days": 30}).json()["items"]
    road = next(i for i in feed if "Отмок" in i["title"])
    detail = client.get(f"/api/events/{road['id']}").json()
    top = detail["effects"][0]
    assert top["id"] == 7 and top["score"] == detail["impact"] and top["text"] and top["check"]
    assert detail["mechanism"] and detail["reading"]["kind"]["key"] == "event"
    assert detail["reading"]["confirmed"] is True and road["confirmed"]   # two outlets reported it
    checked = client.post("/api/check", json={"title": "Как подготовить дом к отключениям света: советы энергетиков"}).json()
    assert checked["score"]["reading"]["kind"]["key"] == "guide" and checked["score"]["impact"] == 0


def test_news_about_one_thing_are_one_situation(client):
    from golden_radar import jobs, kb
    from golden_radar.db import connect

    conn = connect()
    hour = lambda h: (NOW - timedelta(hours=h)).isoformat()
    jobs.ingest(conn, [
        {"url": "https://example.org/p1", "source": "one", "published_at": hour(30), "title": "В Кыргызстане ввели веерные отключения электроэнергии"},
        {"url": "https://example.org/p2", "source": "one", "published_at": hour(20), "title": "Веерные отключения электроэнергии продлили до конца недели"},
        {"url": "https://example.org/p3", "source": "two", "published_at": hour(10), "title": "Минэнерго расширило веерные отключения электроэнергии"},
    ], kb.load())
    conn.close()
    body = client.get("/api/overview").json()
    power = [t for t in body["top"] if t["driver"] == "Электроснабжение и тарифы"]
    assert len(power) == 1 and power[0]["news"] == 3 and power[0]["state"]["label"]
    assert sum(t["contribution"] for t in body["top"]) == pytest.approx(body["index"]["value"], abs=0.02)
    detail = client.get(f"/api/events/{power[0]['id']}").json()
    assert detail["story"]["total"] == 3 and detail["story"]["counted"]
