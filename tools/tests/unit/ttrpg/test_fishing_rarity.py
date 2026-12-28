"""The rarity ladder under catch bonuses."""

def test_better_fishing_gear_widens_every_rare_tier_and_keeps_their_order():
    """Real catches with top gear ran mythic 4.2%, legendary 0.5%: the bonus all landed on mythic."""
    from collections import Counter
    from utils.ttrpg.fishing_engine import rarity_for
    base = Counter(rarity_for(r, 0) for r in range(1, 1001))
    best = Counter(rarity_for(r, 50) for r in range(1, 1001))
    order = ["mythic", "legendary", "epic", "rare", "uncommon"]
    assert all(best[a] <= best[b] for a, b in zip(order, order[1:]))
    assert all(best[c] >= base[c] for c in order) and best["common"] < base["common"]
    assert best["mythic"] <= 3


def test_an_unknown_bait_has_the_earthworm_ceiling(monkeypatch):
    """A bait key that is not in the registry fished with an earthworm's bonuses
    and no ceiling at all, so it could land a mythic."""
    from utils.ttrpg import fishing, fishing_engine
    assert set(fishing.get_available_fish("summer", "midday", "no_such_bait")) == set(fishing.BAIT_RARITY_CEILING["earthworm"])
    monkeypatch.setattr(fishing_engine.secrets, "randbelow", lambda n: n - 1)      # no miss, the top rarity roll
    monkeypatch.setattr(fishing_engine, "rarity_for", lambda raw, bonus: "mythic")
    try:
        _key, fish, _weight = fishing_engine.roll_catch("no_such_bait", "birchwood_rod", "spring", "dawn", [])
    except ValueError:
        fish = None
    assert fish is not None and fish["category"] == "rare"


def test_an_unknown_bait_draws_what_an_earthworm_does(monkeypatch):
    """It had the earthworm's bonuses and not the fish that like earthworms."""
    import random
    from utils.ttrpg import fishing_engine

    def caught(bait):
        dice = random.Random(5)
        monkeypatch.setattr(fishing_engine.secrets, "randbelow", dice.randrange)
        out = []
        for _ in range(300):
            try:
                out.append(fishing_engine.roll_catch(bait, "birchwood_rod", "spring", "dawn", [])[0])
            except ValueError:
                out.append(None)
        return out
    assert caught("no_such_bait") == caught("earthworm")


def test_no_fish_bites_out_of_its_season_and_hour(monkeypatch):
    """Where a rarity had none for the hour, any fish of that rarity bit: one of spring dawns, on a winter noon."""
    import random
    from utils.ttrpg import fishing, fishing_engine
    order = list(fishing_engine.RARITY_THRESHOLDS)
    dice = random.Random(3)
    monkeypatch.setattr(fishing_engine.secrets, "randbelow", lambda n: n - 1 if n == 100 else dice.randrange(n))
    for season in ("spring", "summer", "autumn", "winter"):
        for hour in ("dawn", "morning", "midday", "afternoon", "evening", "night"):
            about = fishing.get_available_fish(season, hour, "crystal_bait")
            assert about["common"] and about["uncommon"]                    # something always bites
            for rolled in order:
                monkeypatch.setattr(fishing_engine, "rarity_for", lambda raw, bonus: rolled)
                _key, fish, _lbs = fishing_engine.roll_catch("crystal_bait", "birchwood_rod", season, hour, [])
                assert season in fish["seasons"] and hour in fish["time_of_day"]
                assert fish["category"] == next(c for c in order[order.index(rolled):] if about[c])
