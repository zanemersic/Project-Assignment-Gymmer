import os
from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError

from app.core.config import settings
from app.core.security import hash_password
from scripts.seed_demo import (
    DEMO_DAYS,
    DEMO_EMAIL,
    DEMO_PASSWORD,
    DEMO_PROFILE,
    FOODS,
    MEALS,
    ensure_demo_database,
    seed_demo,
)

# Not MONGO_URI: that one can be the shared Atlas cluster, for example in CI.
LOCAL_MONGO_URI = os.environ.get("DEMO_TEST_MONGO_URI", "mongodb://127.0.0.1:27017")
TODAY = date.today()


@pytest.mark.parametrize(
    ("mongo_uri", "db_name"),
    [
        ("mongodb+srv://user:pass@rai.example.mongodb.net/", "gymmer_demo"),
        ("mongodb://db.example.com:27017", "gymmer_demo"),
        ("mongodb://127.0.0.1:27017,db.example.com:27017", "gymmer_demo"),
        ("mongodb://127.0.0.1@db.example.com:27017", "gymmer_demo"),
        ("mongodb://demo-mongo.example.com:27017", "gymmer_demo"),
        ("mongodb://demo-mongo:27017,db.example.com:27017", "gymmer_demo"),
        ("mongodb+srv://demo-mongo/", "gymmer_demo"),
        ("mongodb://demo-mongo:27017", "gymmer"),
        ("mongodb://127.0.0.1:27017", "gymmer"),
        ("mongodb://127.0.0.1:27017", "gymmer_test"),
        ("mongodb://127.0.0.1:27017", ""),
    ],
)
@pytest.mark.asyncio
async def test_refuses_unsafe_target_before_connecting(monkeypatch, mongo_uri, db_name):
    async def fail():
        pytest.fail("connected to an unsafe target")

    monkeypatch.setattr(settings, "MONGO_URI", mongo_uri)
    monkeypatch.setattr(settings, "DB_NAME", db_name)
    monkeypatch.setattr("app.core.database.connect_to_mongo", fail)

    with pytest.raises(RuntimeError, match="Refusing to seed"):
        await seed_demo()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]", "demo-mongo"])
def test_accepts_local_demo_database(host):
    ensure_demo_database(f"mongodb://{host}:27017", "gymmer_demo")


def test_food_values_are_plausible():
    foods = {name: values for group in FOODS.values() for name, values in group.items()}

    assert len(foods) == sum(len(group) for group in FOODS.values()) == 60

    for name, (kcal, protein, carbs, fat, fiber, sugar, salt) in foods.items():
        assert protein + carbs + fat + salt <= 100, name
        assert fiber + sugar <= carbs, name
        # Fiber gives about 2 kcal/g, other carbs 4.
        energy = 4 * protein + 4 * carbs - 2 * fiber + 9 * fat
        assert kcal == pytest.approx(energy, rel=0.12, abs=10), name

    for options in MEALS.values():
        for meal in options:
            assert {name for name, _ in meal} <= foods.keys()


@pytest.fixture
def demo_db(monkeypatch):
    client = MongoClient(LOCAL_MONGO_URI, serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except ServerSelectionTimeoutError:
        client.close()
        if "DEMO_TEST_MONGO_URI" in os.environ:
            raise  # CI sets it, so these tests cannot be skipped there unnoticed.
        pytest.skip("needs a local MongoDB")

    db_name = f"gymmer_demo_test_{uuid4().hex[:8]}"
    monkeypatch.setattr(settings, "MONGO_URI", LOCAL_MONGO_URI)
    monkeypatch.setattr(settings, "DB_NAME", db_name)

    yield client[db_name]

    client.drop_database(db_name)
    client.close()


@pytest_asyncio.fixture
async def seeded_db(demo_db):
    await seed_demo()
    return demo_db


def counts(db) -> dict[str, int]:
    return {name: db[name].count_documents({}) for name in db.list_collection_names()}


@pytest.mark.asyncio
async def test_seeded_account_works_through_api(seeded_db, client):
    login = await client.post(
        "/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    calories = []
    for offset in range(DEMO_DAYS):
        response = await client.get(
            "/users/me/dashboard",
            params={"date": (TODAY - timedelta(days=offset)).isoformat()},
            headers=headers,
        )
        assert response.status_code == 200
        dashboard = response.json()
        assert dashboard["profile_completed"] is True
        calories.append(dashboard["summary"]["total_calories"])

    assert all(1700 <= value <= 2800 for value in calories), calories
    assert len(set(calories)) == DEMO_DAYS

    history = await client.get(
        "/users/me/activity/history", params={"range": "30d"}, headers=headers
    )
    steps = [point["steps"] for point in history.json()["points"]]
    assert all(steps[-DEMO_DAYS:]) and not any(steps[:-DEMO_DAYS])
    assert len(set(steps[-DEMO_DAYS:])) == DEMO_DAYS


@pytest.mark.asyncio
async def test_reseed_restores_demo_data_and_keeps_other_accounts(seeded_db):
    demo_db = seeded_db
    first = counts(demo_db)
    user = demo_db.users.find_one({"email": DEMO_EMAIL})
    assert first["users"] == first["user_profiles"] == first["nutrition_targets"] == 1
    assert first["foods"] == 60
    assert first["activities"] == DEMO_DAYS

    # Changes made during a demo.
    demo_db.users.update_one(
        {"id": user["id"]}, {"$set": {"hashed_password": hash_password("changed-password")}}
    )
    demo_db.user_profiles.update_one({"user_id": user["id"]}, {"$set": {"weight_kg": 120}})
    demo_db.nutrition_targets.update_one({"user_id": user["id"]}, {"$set": {"source": "manual"}})
    demo_db.foods.update_one({"name": "Apple"}, {"$set": {"calories_per_100g": 999}})
    demo_db.activities.delete_one({"date": TODAY.isoformat()})
    demo_db.food_entries.insert_one({"id": "extra", "user_id": user["id"]})

    # Data of another account in the same database.
    others = {
        "users": {"id": "other", "email": "other@example.com"},
        "user_profiles": {"id": "p", "user_id": "other", "weight_kg": 60},
        "nutrition_targets": {"id": "t", "user_id": "other"},
        "activities": {"id": "a", "user_id": "other", "date": TODAY.isoformat(), "steps": 1},
        "food_entries": {"id": "e", "user_id": "other"},
        "foods": {"id": "f", "name": "Apple", "calories_per_100g": 1},
    }
    for name, document in others.items():
        demo_db[name].insert_one(document)

    await seed_demo()

    for name, document in others.items():
        assert demo_db[name].find_one({"_id": document["_id"]}) == document
        demo_db[name].delete_one({"_id": document["_id"]})

    assert counts(demo_db) == first
    assert demo_db.users.find_one({"email": DEMO_EMAIL})["id"] == user["id"]
    assert demo_db.user_profiles.find_one()["weight_kg"] == DEMO_PROFILE.weight_kg
    assert demo_db.nutrition_targets.find_one()["source"] == "profile_estimate"
    assert demo_db.foods.find_one({"name": "Apple"})["calories_per_100g"] == 52
