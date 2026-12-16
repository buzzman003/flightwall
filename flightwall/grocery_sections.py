"""Offline shopping departments. These are grouping preferences, not store maps."""

import json
from pathlib import Path
import re
import stat
import unicodedata

from .config import private_json
from .echo_timers import _private


STORES = {
    "walmart": "Walmart · Destin",
    "publix": "Publix · Destin",
    "sams": "Sam's Club · Fort Walton Beach",
}
STORE_IDS = {"walmart": "1362", "sams": "6361"}
_DEFAULT = "walmart"
_FILE = "grocery-store.json"


def get_store(data_dir):
    """Only the household's store preference is stored, outside the HA exchange."""
    try:
        path = Path(data_dir) / _FILE
        info = path.lstat()
        if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and _private(info)
                and info.st_size <= 256):
            store = json.loads(path.read_bytes())["store"]
            if store in STORES:
                return store
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return _DEFAULT


def set_store(data_dir, store):
    if not isinstance(store, str) or store not in STORES:
        raise ValueError("Choose a supported store")
    private_json(Path(data_dir) / _FILE, {"store": store})
    return store


# Keep the same food classification across stores. Department boundaries and
# labels can differ. The sequence is a suggested way to read the family list.
_LABELS = {
    "produce": "Produce", "bakery": "Bakery & bread", "deli": "Deli & prepared foods",
    "meat": "Meat & poultry", "fish": "Seafood", "cold": "Dairy, eggs & refrigerated",
    "pantry": "Pantry", "snacks": "Snacks & candy", "drinks": "Beverages",
    "frozen": "Frozen foods", "house": "Household & cleaning", "pets": "Pets",
    "health": "Health & personal care", "baby": "Baby", "other": "Other",
}
_ORDERS = {
    "walmart": "produce bakery deli meat fish cold pantry snacks drinks frozen house health baby pets other",
    "publix": "deli bakery produce meat fish pantry snacks drinks cold frozen baby pets house health other",
    "sams": "house pets baby health drinks snacks pantry produce bakery deli meat fish cold frozen other",
}
_STORE_LABELS = {
    "walmart": {"deli": "Deli", "meat": "Meat & seafood", "fish": "Meat & seafood"},
    "publix": {"deli": "Publix Deli", "bakery": "Publix Bakery & bread"},
    "sams": {"house": "Paper goods & household", "deli": "Prepared meals & deli",
             "meat": "Fresh meat & seafood", "fish": "Fresh meat & seafood"},
}

# Specific phrases come before individual ingredients ("chicken stock" vs
# "chicken salad" vs "chicken"). Match whole words, permitting regular plurals.
_RULES = (
    ("pets", "dog food|cat food|pet food|dog treat|cat treat|cat litter|kitty litter|dog bone|"
             "puppy food|pet treat|kibble|purina|friskies|iams|temptations"),
    ("baby", "diaper|baby food|baby wipe|baby formula|infant formula|pampers|huggies|pull up"),
    ("house", "paper towel|toilet paper|bath tissue|napkin|tissue|trash bag|garbage bag|zip bag|"
              "storage bag|freezer bag|plastic wrap|cling wrap|foil|parchment|paper plate|sponge|"
              "dish soap|detergent|dishwasher|dryer sheet|bleach|cleaner|trash liner|light bulb|"
              "battery|batteries|laundry|disinfectant|bounty|charmin|dawn|tide|lysol|clorox|"
              "swiffer|ziploc|glad bag|cascade|kleenex|windex|fabuloso"),
    ("health", "shampoo|conditioner|soap|body wash|toothpaste|toothbrush|floss|mouthwash|lotion|"
               "deodorant|sunscreen|razor|bandage|tampon|vitamin|ibuprofen|tylenol|advil|"
               "cough drop|cold medicine|pain reliever|toiletries|contact solution"),
    ("frozen", "frozen|ice cream|popsicle|ice pop|gelato|sorbet|bag of ice|ice cube|hash brown|"
               "tater tot|pizza roll|fish stick|chicken nugget|french fries|puff pastry|phyllo|"
               "eggo|birds eye|stouffers|digiorno|hot pocket|lean cuisine|cool whip"),
    ("deli", "rotisserie|deli|prepared meal|ready to eat|pub sub|pubsub|cold cut|lunch meat|"
             "lunchmeat|boars head|chicken salad|potato salad|pasta salad|egg salad|tuna salad|"
             "fried chicken|turkey slice|turkey sandwich|sliced turkey|sliced ham|sushi|"
             "hummus|guacamole|tzatziki|charcuterie|fully cooked roast beef"),
    ("cold", "refrigerated|sour cream|cream cheese|almond milk|oat milk|soy milk|coffee creamer|"
             "chocolate milk|strawberry milk|egg nog|eggnog|milk alternative|dairy milk|"
             "half and half|half half|yogurt|yoghurt|buttermilk|whipped cream|heavy cream|"
             "cottage cheese|cheddar|mozzarella|parmesan|feta|brie|ricotta|pecorino|monterey jack|"
             "queso fresco|pepper jack|gouda|provolone|chobani|yoplait|oikos|fairlife|tofu"),
    ("bakery", "flour tortilla"),
    ("pantry", "canned|cans? (?:of )?(?:diced |crushed |whole |fresh |green )?"
               "(?:tomato|bean|tuna|chicken|salmon|corn|pea|pineapple|peach)|"
               "condensed milk|evaporated milk|coconut milk|coconut cream|"
               "almond butter|peanut butter|apple butter|nut butter|sunflower butter|nutella|"
               "jam|jelly|applesauce|pineapple tidbit|tomato paste|pie filling|green chile|"
               "roasted red pepper|olive|caper|pickle|relish|maraschino|tuna in|tuna pouch|"
               "broth|stock|soup|bouillon|gravy|cream of|noodle|mac and cheese|mac n cheese|"
               "sauce|salsa|ketchup|mayo|mayonnaise|mustard|sriracha|harissa|gochujang|pesto|"
               "marinara|dressing|syrup|vinegar|oil|glaze|lemon juice|lime juice|seasoning|"
               "extract|powder|spice|flour|baking soda|bread crumb|breadcrumb|crouton|"
               "cracker crumb|chocolate chip|pudding mix|muffin mix|cake mix|pancake mix|"
               "food coloring|shredded coconut|dried herb|dried thyme|dried oregano|"
               "crushed red pepper|pepper flake|black pepper|lemon pepper|caraway seed|sesame seed|"
               "chili flake|chili crisp|sambal|panko|tostada|taco shell|gnocchi|peanut oil"),
    ("drinks", "juice|water|tea|coffee|soda|seltzer|cola|coke|pepsi|sprite|root beer|dr pepper|"
               "lemonade|energy drink|sports drink|gatorade|powerade|la croix|lacroix|red bull|"
               "k cup|keurig|folgers|beer|wine|vodka|whiskey|bourbon|tequila|rum"),
    ("snacks", "chip|cracker|pretzel|popcorn|candy|wafer|trail mix|protein bar|granola bar|"
               "fruit snack|beef jerky|pork rind|oreo|cheez it|doritos|cheetos|tostitos|lays|"
               "pringles|goldfish|ritz|truffle|chocolate bar|dried apricot|dried cranberries"),
    ("bakery", "bread|baguette|brioche|sourdough|bun|roll|tortilla|pita|naan|wrap|bagel|"
               "croissant|muffin|donut|doughnut|brownie|cookie|cake|pie|pastry|pastries|loaf"),
    ("meat", "beef|steak|burger|chuck|brisket|sirloin|ribeye|ribs|chicken|pork|turkey|lamb|"
             "sausage|kielbasa|meatball|bacon|ham|hot dog|pepperoni|salami|prosciutto|tyson"),
    ("fish", "seafood|fish|shrimp|prawn|salmon|cod|tuna|tilapia|snapper|mahi|lobster|oyster|"
             "crab|scallop|clam|mussel|trout"),
    ("produce", "lettuce|green bean|snap pea|snow pea|bean sprout|bell pepper|green pepper|"
                "red pepper|yellow pepper|orange pepper|jalapeno|poblano|chili pepper|red chile|"
                "potato|onion|scallion|shallot|leek|garlic|ginger|tomato|avocado|carrot|"
                "broccoli|cabbage|cauliflower|corn|squash|zucchini|pea|spinach|asparagus|"
                "cucumber|celery|mushroom|radish|beet|eggplant|romaine|kale|arugula|greens|"
                "coleslaw|slaw|salad|veggie|vegetable|herb|cilantro|basil|parsley|chive|dill|"
                "mint|rosemary|thyme|sage|fruit|banana|apple|pear|peach|plum|grape|orange|"
                "mandarin|lemon|lime|grapefruit|melon|watermelon|cantaloupe|pineapple|mango|"
                "plantain|kiwi|cherry|cherries|berries|strawberries|blueberries|raspberries|"
                "blackberries|strawberry|blueberry|raspberry|blackberry"),
    ("pantry", "rice|pasta|linguine|macaroni|penne|spaghetti|orzo|farfalle|fettuccine|fusilli|"
               "rigatoni|rotini|orecchiette|vermicelli|ramen|quinoa|couscous|grits|"
               "bean|lentil|chickpea|nori|stuffing|cereal|cheerios|"
               "oatmeal|oat|granola|honey|sugar|cornstarch|cinnamon|paprika|turmeric|cumin|"
               "salt|pepper|garam masala|oregano|cayenne|yeast|vanilla|chocolate|marshmallow|"
               "pecan|walnut|almond|peanut|cashew|pistachio|nut|cocoa|baking"),
    ("cold", "milk|egg|cheese|cream|butter|margarine|creamer"),
)
_MATCHERS = tuple((key, re.compile(r"\b(?:" + pattern + r")(?:s|es)?\b")) for key, pattern in _RULES)


def _category(name):
    text = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode("ascii")
    # Leave packaging words intact ("canned" vs fresh), ignore quantities and
    # accents, and normalize brand punctuation such as Boar's Head or Dr. Pepper.
    text = re.sub("[^a-z]+", " ", text.replace("'", ""))
    return next((key for key, rule in _MATCHERS if rule.search(text)), "other")


def group_items(items, store):
    """Stable partition without deduplicating or rewriting item IDs or names."""
    if not isinstance(store, str) or store not in STORES:
        store = _DEFAULT
    labels = _LABELS | _STORE_LABELS[store]
    groups = {labels[key]: [] for key in _ORDERS[store].split()}
    for row in items:
        groups[labels[_category(row["name"])]].append(row)
    return [{"name": name, "items": rows} for name, rows in groups.items() if rows]
