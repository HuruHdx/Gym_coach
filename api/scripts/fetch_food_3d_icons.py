"""Fetch FluentUI 3D food/drink emoji, resize to 160x160 WebP.

Source: microsoft/fluentui-emoji (MIT)
Output: web/public/foods/3d/{icon_key}.webp

Usage (from api/):
  .\\.venv\\Scripts\\python.exe scripts/fetch_food_3d_icons.py
  .\\.venv\\Scripts\\python.exe scripts/fetch_food_3d_icons.py --force
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image

API_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = API_DIR.parent
OUT_DIR = REPO_ROOT / "web" / "public" / "foods" / "3d"
SIZE = 160
WEBP_QUALITY = 82

# (folder_name_in_repo, icon_key/slug). Curated Food & Drink + a few nature staples.
FOOD_ICONS: list[tuple[str, str]] = [
    # Staples / cooked
    ("Cooked rice", "cooked_rice"),
    ("Rice ball", "rice_ball"),
    ("Rice cracker", "rice_cracker"),
    ("Steaming bowl", "steaming_bowl"),
    ("Spaghetti", "spaghetti"),
    ("Curry rice", "curry_rice"),
    ("Bread", "bread"),
    ("Bagel", "bagel"),
    ("Croissant", "croissant"),
    ("Baguette bread", "baguette_bread"),
    ("Flatbread", "flatbread"),
    ("Pancakes", "pancakes"),
    ("Waffle", "waffle"),
    ("Pretzel", "pretzel"),
    ("French fries", "french_fries"),
    ("Roasted sweet potato", "roasted_sweet_potato"),
    ("Potato", "potato"),
    ("Ear of corn", "ear_of_corn"),
    ("Chestnut", "chestnut"),
    ("Peanuts", "peanuts"),
    # Protein
    ("Egg", "egg"),
    ("Cooking", "cooking"),
    ("Poultry leg", "poultry_leg"),
    ("Meat on bone", "meat_on_bone"),
    ("Cut of meat", "cut_of_meat"),
    ("Bacon", "bacon"),
    ("Fish", "fish"),
    ("Tropical fish", "tropical_fish"),
    ("Shrimp", "shrimp"),
    ("Fried shrimp", "fried_shrimp"),
    ("Crab", "crab"),
    ("Lobster", "lobster"),
    ("Squid", "squid"),
    ("Oyster", "oyster"),
    ("Sushi", "sushi"),
    ("Fish cake with swirl", "fish_cake_with_swirl"),
    ("Oden", "oden"),
    # Dairy / dessert
    ("Cheese wedge", "cheese_wedge"),
    ("Butter", "butter"),
    ("Glass of milk", "glass_of_milk"),
    ("Baby bottle", "baby_bottle"),
    ("Ice cream", "ice_cream"),
    ("Soft ice cream", "soft_ice_cream"),
    ("Shaved ice", "shaved_ice"),
    ("Custard", "custard"),
    ("Pie", "pie"),
    ("Shortcake", "shortcake"),
    ("Cupcake", "cupcake"),
    ("Birthday cake", "birthday_cake"),
    ("Cookie", "cookie"),
    ("Doughnut", "doughnut"),
    ("Chocolate bar", "chocolate_bar"),
    ("Candy", "candy"),
    ("Honey pot", "honey_pot"),
    ("Moon cake", "moon_cake"),
    ("Dumpling", "dumpling"),
    ("Fortune cookie", "fortune_cookie"),
    ("Takeout box", "takeout_box"),
    ("Bento box", "bento_box"),
    # Fast food
    ("Hamburger", "hamburger"),
    ("Pizza", "pizza"),
    ("Hot dog", "hot_dog"),
    ("Sandwich", "sandwich"),
    ("Taco", "taco"),
    ("Burrito", "burrito"),
    ("Stuffed flatbread", "stuffed_flatbread"),
    ("Falafel", "falafel"),
    ("Pot of food", "pot_of_food"),
    ("Shallow pan of food", "shallow_pan_of_food"),
    ("Green salad", "green_salad"),
    ("Bowl with spoon", "bowl_with_spoon"),
    ("Canned food", "canned_food"),
    ("Popcorn", "popcorn"),
    ("Salt", "salt"),
    # Fruit
    ("Red apple", "red_apple"),
    ("Green apple", "green_apple"),
    ("Pear", "pear"),
    ("Tangerine", "tangerine"),
    ("Lemon", "lemon"),
    ("Banana", "banana"),
    ("Watermelon", "watermelon"),
    ("Grapes", "grapes"),
    ("Strawberry", "strawberry"),
    ("Blueberries", "blueberries"),
    ("Cherries", "cherries"),
    ("Peach", "peach"),
    ("Mango", "mango"),
    ("Pineapple", "pineapple"),
    ("Coconut", "coconut"),
    ("Kiwi fruit", "kiwi_fruit"),
    ("Melon", "melon"),
    ("Avocado", "avocado"),
    ("Olive", "olive"),
    # Veg
    ("Tomato", "tomato"),
    ("Eggplant", "eggplant"),
    ("Carrot", "carrot"),
    ("Hot pepper", "hot_pepper"),
    ("Bell pepper", "bell_pepper"),
    ("Cucumber", "cucumber"),
    ("Leafy green", "leafy_green"),
    ("Broccoli", "broccoli"),
    ("Garlic", "garlic"),
    ("Onion", "onion"),
    ("Mushroom", "mushroom"),
    ("Herb", "herb"),
    ("Four leaf clover", "four_leaf_clover"),
    ("Sheaf of rice", "sheaf_of_rice"),
    # Drinks
    ("Hot beverage", "hot_beverage"),
    ("Teacup without handle", "teacup_without_handle"),
    ("Teapot", "teapot"),
    ("Bubble tea", "bubble_tea"),
    ("Cup with straw", "cup_with_straw"),
    ("Beverage box", "beverage_box"),
    ("Bottle with popping cork", "bottle_with_popping_cork"),
    ("Wine glass", "wine_glass"),
    ("Cocktail glass", "cocktail_glass"),
    ("Tropical drink", "tropical_drink"),
    ("Beer mug", "beer_mug"),
    ("Clinking beer mugs", "clinking_beer_mugs"),
    ("Tumbler glass", "tumbler_glass"),
    ("Sake", "sake"),
    ("Mate", "mate"),
    ("Ice", "ice"),
]

MIRRORS = [
    "https://cdn.jsdelivr.net/gh/microsoft/fluentui-emoji@main/assets/{folder}/3D/{slug}_3d.png",
    "https://raw.githubusercontent.com/microsoft/fluentui-emoji/main/assets/{folder}/3D/{slug}_3d.png",
]


def _download(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "gym-coach-food-icon-fetcher/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_one(folder: str, slug: str, force: bool = False) -> str:
    """Return status: ok | skip | fail."""
    out = OUT_DIR / f"{slug}.webp"
    if out.exists() and out.stat().st_size > 0 and not force:
        return "skip"

    last_err: Exception | None = None
    png_bytes: bytes | None = None
    for tmpl in MIRRORS:
        url = tmpl.format(folder=urllib.parse.quote(folder), slug=slug)
        # quote() encodes spaces as %20 which is correct for path segments
        try:
            png_bytes = _download(url)
            if png_bytes and len(png_bytes) > 100:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
            continue
    if not png_bytes:
        print(f"  FAIL {slug}: {last_err}")
        return "fail"

    img = Image.open(BytesIO(png_bytes)).convert("RGBA")
    img = img.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    img.save(out, format="WEBP", quality=WEBP_QUALITY, method=6)
    return "ok"


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch FluentUI 3D food icons → WebP")
    parser.add_argument("--force", action="store_true", help="Re-download even if exists")
    parser.add_argument("--sleep", type=float, default=0.15, help="Pause between downloads")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ok = skip = fail = 0
    print(f"Target: {OUT_DIR}  ({len(FOOD_ICONS)} icons, {SIZE}x{SIZE} WebP)")
    for folder, slug in FOOD_ICONS:
        status = fetch_one(folder, slug, force=args.force)
        if status == "ok":
            ok += 1
            print(f"  OK   {slug}")
        elif status == "skip":
            skip += 1
        else:
            fail += 1
        if status == "ok" and args.sleep > 0:
            time.sleep(args.sleep)

    # total size
    total_bytes = sum(p.stat().st_size for p in OUT_DIR.glob("*.webp"))
    print(
        f"\nDone. ok={ok} skip={skip} fail={fail} "
        f"files={len(list(OUT_DIR.glob('*.webp')))} "
        f"total={total_bytes/1024:.1f} KB ({total_bytes/1024/1024:.2f} MB)"
    )
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
