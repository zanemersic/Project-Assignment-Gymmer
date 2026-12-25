"""Reset the demo account in an isolated local database. See RAI/README.md."""

import asyncio
from datetime import date, datetime, time, timedelta, timezone

from pymongo.uri_parser import parse_uri

from app.core import database
from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.schemas.activity_schema import ActivityCreate
from app.schemas.food_entry_schema import CreateFoodEntrySchema
from app.schemas.food_schema import CreateFoodSchema, UpdateFoodSchema
from app.schemas.user_profile_schema import CreateUserProfileSchema
from app.schemas.user_schema import CreateUserSchema
from app.services.activity_service import ActivityService
from app.services.food_entry_service import FoodEntryService
from app.services.food_service import FoodService
from app.services.user_profile_service import UserProfileService
from app.services.user_service import UserService


DEMO_DB_PREFIX = "gymmer_demo"
# demo-mongo is the service in docker-compose.demo.yml.
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "demo-mongo"}

DEMO_EMAIL = "test@test.com"
DEMO_PASSWORD = "testtest"
DEMO_DAYS = 14

DEMO_PROFILE = CreateUserProfileSchema(
    height_cm=180,
    weight_kg=80,
    goal_weight_kg=76,
    age=30,
    sex="male",
    activity_level="moderate",
    goal_type="lose_weight",
)

# Per 100 g: kcal, protein, carbs (including fiber), fat, fiber, sugar, salt.
FOODS = {
    "Fruit": {
        "Apple": (52, 0.3, 13.8, 0.2, 2.4, 10.4, 0),
        "Banana": (89, 1.1, 22.8, 0.3, 2.6, 12.2, 0),
        "Orange": (47, 0.9, 11.8, 0.1, 2.4, 9.4, 0),
        "Strawberries": (32, 0.7, 7.7, 0.3, 2.0, 4.9, 0),
        "Blueberries": (57, 0.7, 14.5, 0.3, 2.4, 10.0, 0),
        "Grapes": (69, 0.7, 18.1, 0.2, 0.9, 15.5, 0.01),
        "Pear": (57, 0.4, 15.2, 0.1, 3.1, 9.8, 0),
        "Kiwi": (61, 1.1, 14.7, 0.5, 3.0, 9.0, 0.01),
        "Avocado": (160, 2.0, 8.5, 14.7, 6.7, 0.7, 0.02),
    },
    "Vegetables": {
        "Broccoli, cooked": (35, 2.4, 7.2, 0.4, 3.3, 1.4, 0.1),
        "Carrot": (41, 0.9, 9.6, 0.2, 2.8, 4.7, 0.17),
        "Tomato": (18, 0.9, 3.9, 0.2, 1.2, 2.6, 0.01),
        "Cucumber": (15, 0.7, 3.6, 0.1, 0.5, 1.7, 0.01),
        "Spinach": (23, 2.9, 3.6, 0.4, 2.2, 0.4, 0.2),
        "Bell pepper, red": (31, 1.0, 6.0, 0.3, 2.1, 3.9, 0.01),
        "Lettuce": (15, 1.4, 2.9, 0.2, 1.3, 0.8, 0.07),
        "Zucchini": (17, 1.2, 3.1, 0.3, 1.0, 2.1, 0.02),
        "Green beans, cooked": (35, 1.9, 7.9, 0.3, 3.2, 3.6, 0),
    },
    "Grains and starches": {
        "White rice, cooked": (130, 2.7, 28.2, 0.3, 0.4, 0.1, 0),
        "Brown rice, cooked": (123, 2.7, 25.6, 1.0, 1.6, 0.2, 0.01),
        "Pasta, cooked": (158, 5.8, 30.9, 0.9, 1.8, 0.6, 0),
        "Potato, boiled": (87, 1.9, 20.1, 0.1, 1.8, 0.9, 0.01),
        "Sweet potato, baked": (90, 2.0, 20.7, 0.2, 3.3, 6.5, 0.09),
        "Quinoa, cooked": (120, 4.4, 21.3, 1.9, 2.8, 0.9, 0.02),
        "Rolled oats": (379, 13.2, 67.7, 6.5, 10.1, 1.0, 0.02),
        "Whole wheat bread": (252, 12.5, 42.7, 3.5, 6.0, 4.3, 1.14),
        "White bread": (266, 8.9, 49.4, 3.3, 2.7, 5.3, 1.2),
        "Flour tortilla": (306, 8.2, 50.4, 7.9, 3.5, 3.7, 1.8),
        "Muesli": (363, 9.7, 77.8, 4.9, 7.3, 31.1, 0.4),
    },
    "Meat": {
        "Chicken breast, grilled": (165, 31.0, 0, 3.6, 0, 0, 0.19),
        "Turkey breast, roasted": (147, 30.1, 0, 2.1, 0, 0, 0.25),
        "Lean beef, cooked": (217, 26.1, 0, 11.8, 0, 0, 0.18),
        "Pork tenderloin, roasted": (143, 26.2, 0, 3.5, 0, 0, 0.14),
        "Ham, cooked": (145, 21.0, 1.5, 5.5, 0, 0, 3.0),
    },
    "Fish": {
        "Salmon, baked": (206, 22.1, 0, 12.4, 0, 0, 0.15),
        "Tuna, canned in water": (116, 25.5, 0, 0.8, 0, 0, 0.85),
        "Cod, baked": (105, 22.8, 0, 0.9, 0, 0, 0.2),
        "Shrimp, cooked": (99, 24.0, 0.2, 0.3, 0, 0, 0.28),
    },
    "Dairy and eggs": {
        "Egg, boiled": (155, 12.6, 1.1, 10.6, 0, 1.1, 0.31),
        "Milk, 1.5% fat": (47, 3.4, 4.9, 1.5, 0, 4.9, 0.1),
        "Greek yogurt, nonfat": (59, 10.2, 3.6, 0.4, 0, 3.2, 0.09),
        "Plain yogurt": (61, 3.5, 4.7, 3.3, 0, 4.7, 0.12),
        "Cottage cheese": (98, 11.1, 3.4, 4.3, 0, 2.7, 0.91),
        "Gouda": (356, 24.9, 2.2, 27.4, 0, 2.2, 2.05),
        "Mozzarella": (280, 27.5, 3.1, 17.1, 0, 1.2, 1.5),
        "Butter": (717, 0.9, 0.1, 81.1, 0, 0.1, 0.03),
    },
    "Legumes": {
        "Lentils, cooked": (116, 9.0, 20.1, 0.4, 7.9, 1.8, 0.01),
        "Chickpeas, cooked": (164, 8.9, 27.4, 2.6, 7.6, 4.8, 0.02),
        "Kidney beans, cooked": (127, 8.7, 22.8, 0.5, 6.4, 0.3, 0),
        "Tofu, firm": (144, 17.3, 2.8, 8.7, 2.3, 0.5, 0.04),
        "Hummus": (166, 7.9, 14.3, 9.6, 6.0, 0.3, 0.95),
    },
    "Nuts and fats": {
        "Almonds": (579, 21.2, 21.6, 49.9, 12.5, 4.4, 0),
        "Walnuts": (654, 15.2, 13.7, 65.2, 6.7, 2.6, 0.01),
        "Peanut butter": (588, 25.1, 20.0, 50.4, 6.0, 9.2, 1.1),
        "Olive oil": (884, 0, 0, 100, 0, 0, 0),
    },
    "Snacks and sweets": {
        "Dark chocolate, 70%": (598, 7.8, 45.9, 42.6, 10.9, 24.0, 0.05),
        "Honey": (304, 0.3, 82.4, 0, 0.2, 82.1, 0.01),
        "Popcorn, air-popped": (387, 12.9, 77.8, 4.5, 14.5, 0.9, 0.02),
        "Rice cakes": (387, 8.2, 81.5, 2.8, 4.2, 0.9, 0.07),
        "Whey protein powder": (375, 78.0, 7.0, 5.0, 0, 5.0, 0.5),
    },
}

# Foods and grams. The list lengths differ, so no two days repeat within DEMO_DAYS.
MEALS = {
    "breakfast": [
        [("Rolled oats", 80), ("Milk, 1.5% fat", 250), ("Banana", 120), ("Almonds", 15)],
        [("Whole wheat bread", 100), ("Egg, boiled", 120), ("Avocado", 70), ("Tomato", 100)],
        [("Greek yogurt, nonfat", 250), ("Muesli", 80), ("Blueberries", 100), ("Honey", 15)],
        [("White bread", 90), ("Ham, cooked", 60), ("Gouda", 40), ("Cucumber", 80)],
        [("Rolled oats", 70), ("Whey protein powder", 30), ("Strawberries", 150), ("Peanut butter", 20)],
    ],
    "lunch": [
        [("Chicken breast, grilled", 180), ("White rice, cooked", 250), ("Broccoli, cooked", 150), ("Olive oil", 10)],
        [("Pasta, cooked", 280), ("Tuna, canned in water", 120), ("Tomato", 150), ("Olive oil", 12)],
        [("Lentils, cooked", 300), ("Whole wheat bread", 70), ("Carrot", 100), ("Plain yogurt", 150)],
        [("Flour tortilla", 120), ("Turkey breast, roasted", 130), ("Lettuce", 50), ("Hummus", 60)],
        [("Lean beef, cooked", 160), ("Potato, boiled", 350), ("Green beans, cooked", 150), ("Butter", 10)],
        [("Quinoa, cooked", 250), ("Chickpeas, cooked", 150), ("Bell pepper, red", 120), ("Olive oil", 12)],
        [("Pork tenderloin, roasted", 180), ("Brown rice, cooked", 250), ("Zucchini", 150), ("Olive oil", 10)],
    ],
    "dinner": [
        [("Salmon, baked", 170), ("Sweet potato, baked", 250), ("Spinach", 100), ("Olive oil", 8)],
        [("Egg, boiled", 150), ("Whole wheat bread", 90), ("Bell pepper, red", 100), ("Cottage cheese", 150)],
        [("Cod, baked", 200), ("Potato, boiled", 300), ("Broccoli, cooked", 150), ("Olive oil", 12)],
        [("Tofu, firm", 180), ("White rice, cooked", 220), ("Green beans, cooked", 120), ("Olive oil", 8)],
        [("Shrimp, cooked", 180), ("Pasta, cooked", 250), ("Zucchini", 150), ("Olive oil", 12)],
        [("Kidney beans, cooked", 200), ("Flour tortilla", 90), ("Mozzarella", 50), ("Lettuce", 60)],
    ],
    "snack": [
        [("Apple", 180), ("Walnuts", 30), ("Greek yogurt, nonfat", 200)],
        [("Whey protein powder", 30), ("Banana", 120), ("Rice cakes", 30)],
        [("Orange", 200), ("Dark chocolate, 70%", 30), ("Cottage cheese", 150)],
        [("Pear", 170), ("Popcorn, air-popped", 40), ("Kiwi", 100), ("Grapes", 120)],
    ],
}

MEAL_TIMES = {
    "breakfast": time(7, 30),
    "lunch": time(12, 30),
    "snack": time(16, 0),
    "dinner": time(19, 0),
}

# Steps and active minutes, newest day first.
ACTIVITIES = [
    (8240, 52), (10650, 74), (6120, 35), (12380, 91), (7490, 46), (4310, 22), (9870, 66),
    (11240, 80), (5680, 31), (8930, 58), (13750, 104), (7020, 41), (3890, 18), (9460, 63),
]
METERS_PER_STEP = 0.75


def ensure_demo_database(mongo_uri: str, db_name: str) -> None:
    if not db_name.startswith(DEMO_DB_PREFIX):
        raise RuntimeError(
            f"Refusing to seed database {db_name!r}: "
            f"DB_NAME must start with {DEMO_DB_PREFIX!r}"
        )

    # Check the scheme first: parsing an SRV URI already makes DNS requests.
    if not mongo_uri.startswith("mongodb://") or any(
        host not in LOCAL_HOSTS for host, _ in parse_uri(mongo_uri)["nodelist"]
    ):
        raise RuntimeError(
            "Refusing to seed a remote MongoDB server: MONGO_URI must point to this computer "
            "or to the demo-mongo container"
        )


async def _seed_user() -> str:
    service = UserService()
    user = await service.get_user_by_email(DEMO_EMAIL)

    if user is None:
        user = await service.create_user(
            CreateUserSchema(username="demo", email=DEMO_EMAIL, password=DEMO_PASSWORD)
        )
    elif not verify_password(DEMO_PASSWORD, user.hashed_password):
        await service.update_password(user.id, hash_password(DEMO_PASSWORD))

    return user.id


async def _seed_foods() -> dict[str, str]:
    service = FoodService()
    food_ids = {}

    for category, foods in FOODS.items():
        for name, (kcal, protein, carbs, fat, fiber, sugar, salt) in foods.items():
            data = CreateFoodSchema(
                name=name,
                category=category,
                calories_per_100g=kcal,
                protein_g_per_100g=protein,
                carbs_g_per_100g=carbs,
                fat_g_per_100g=fat,
                fiber_g_per_100g=fiber,
                sugar_g_per_100g=sugar,
                salt_g_per_100g=salt,
                source="internal",
                source_id=f"demo:{name}",
            )
            existing = await service.collection.find_one({"source_id": data.source_id})

            if existing is None:
                food_ids[name] = (await service.create_food(data)).id
            else:
                await service.update_food(existing["id"], UpdateFoodSchema(**data.model_dump()))
                food_ids[name] = existing["id"]

    return food_ids


async def seed_demo() -> None:
    ensure_demo_database(settings.MONGO_URI, settings.DB_NAME)
    await database.connect_to_mongo()

    try:
        user_id = await _seed_user()
        food_ids = await _seed_foods()

        entry_service = FoodEntryService()
        activity_service = ActivityService()
        profile_service = UserProfileService()

        # Start from a known state, also after a demo or an interrupted run.
        for collection in (
            entry_service.collection,
            activity_service.collection,
            profile_service.nutrition_target_service.collection,
        ):
            await collection.delete_many({"user_id": user_id})

        await profile_service.create_or_replace_profile(user_id, DEMO_PROFILE)

        today = date.today()

        for offset in range(DEMO_DAYS):
            day = today - timedelta(days=offset)

            for meal_type, options in MEALS.items():
                for name, quantity_g in options[offset % len(options)]:
                    await entry_service.create_entry(
                        user_id,
                        CreateFoodEntrySchema(
                            food_id=food_ids[name],
                            quantity_g=quantity_g,
                            meal_type=meal_type,
                            # Daily summaries use UTC day boundaries.
                            consumed_at=datetime.combine(
                                day, MEAL_TIMES[meal_type], tzinfo=timezone.utc
                            ),
                        ),
                    )

            steps, active_minutes = ACTIVITIES[offset]
            await activity_service.sync_daily_activity(
                user_id,
                ActivityCreate(
                    date=day.isoformat(),
                    steps=steps,
                    distance_meters=steps * METERS_PER_STEP,
                    active_minutes=active_minutes,
                ),
            )
    finally:
        await database.close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(seed_demo())
    print(f"Demo account {DEMO_EMAIL} is ready in {settings.DB_NAME}.")
