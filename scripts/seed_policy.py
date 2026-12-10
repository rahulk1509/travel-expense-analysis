"""Load the travel policy limits into the database.

Source: "Travel Policy - Key Points", sections 6-7. Safe to run more than once:
rows are updated in place, so HR can correct a number here or in /admin.

    .\\venv\\Scripts\\python manage.py shell -c "exec(open('scripts/seed_policy.py').read())"
"""

from decimal import Decimal

from expense.models import CityTier, PolicyLimit

# Tier A and Tier B are named in the policy. Tier C is "other cities", which is
# the default in the check itself, so it needs no city rows.
TIER_A = [
    "Delhi", "Mumbai", "Bangalore", "Bengaluru", "Kolkata",
]

# Tier B: the cities the policy lists, plus every state capital that is not
# already in Tier A.
TIER_B = [
    "Chennai", "Hyderabad", "Pune", "Ahmedabad", "Jodhpur", "Indore",
    "Jabalpur", "Jaisalmer",
    # state capitals
    "Amaravati", "Itanagar", "Dispur", "Patna", "Raipur", "Panaji",
    "Gandhinagar", "Chandigarh", "Shimla", "Ranchi", "Thiruvananthapuram",
    "Bhopal", "Imphal", "Shillong", "Aizawl", "Kohima", "Bhubaneswar",
    "Jaipur", "Gangtok", "Agartala", "Lucknow", "Dehradun",
    "Srinagar", "Jammu",
]

# Accommodation: rupees per day, room charges excluding taxes (policy section 7)
ACCOMMODATION = {
    1: {"A": 10500, "B": 8000, "C": 6000},
    2: {"A": 9500, "B": 7500, "C": 6000},
    3: {"A": 8000, "B": 6500, "C": 5000},
    4: {"A": 8000, "B": 6500, "C": 5000},
    5: {"A": 5500, "B": 4500, "C": 4000},
    6: {"A": 5500, "B": 4500, "C": 4000},
    7: {"A": 5500, "B": 4500, "C": 4000},
}

# Boarding: rupees per day. Levels 1-4 say "reasonable actuals", so there is
# no number and None is the honest value.
BOARDING = {1: None, 2: None, 3: None, 4: None, 5: 750, 6: 650, 7: 650}


def main():
    for city in TIER_A:
        CityTier.objects.update_or_create(city=city, defaults={"tier": "A"})
    for city in TIER_B:
        CityTier.objects.update_or_create(city=city, defaults={"tier": "B"})

    for level, tiers in ACCOMMODATION.items():
        for tier, amount in tiers.items():
            PolicyLimit.objects.update_or_create(
                level=level, city_tier=tier,
                category=PolicyLimit.ACCOMMODATION,
                defaults={"limit_per_day": Decimal(amount)},
            )

    for level, amount in BOARDING.items():
        for tier in ("A", "B", "C"):
            PolicyLimit.objects.update_or_create(
                level=level, city_tier=tier,
                category=PolicyLimit.BOARDING,
                defaults={
                    "limit_per_day": None if amount is None else Decimal(amount)
                },
            )

    print(f"city tiers: {CityTier.objects.count()} "
          f"(A={CityTier.objects.filter(tier='A').count()}, "
          f"B={CityTier.objects.filter(tier='B').count()})")
    print(f"policy limits: {PolicyLimit.objects.count()}")


main()
