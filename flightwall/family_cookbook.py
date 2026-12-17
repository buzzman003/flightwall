"""A rotating, offline set of recipes for eight. These do not use AI preferences."""
from dataclasses import dataclass
from datetime import date

from .cookbook_extra import EXTRA
from .desserts import DESSERTS


@dataclass(frozen=True)
class Recipe:
    title: str
    sides: str
    minutes: int
    ingredients: tuple[str, ...]
    steps: tuple[str, ...]


_BOWLS = (
    Recipe("Ginger bulgogi beef bowls", "Sesame cucumbers and rice", 25, (
        "8 cups hot cooked rice", "2 lb fully cooked roast beef, sliced into strips",
        "2 English cucumbers, thinly sliced", "3 tbsp rice vinegar", "1 tbsp toasted sesame oil",
        "1/3 cup low-sodium soy sauce", "3 tbsp brown sugar", "1 tbsp grated ginger",
        "4 garlic cloves, minced", "4 scallions, sliced", "Optional: 2 tbsp gochujang",
    ), (
        "Toss cucumbers with the vinegar and sesame oil. Set aside while you make the beef.",
        "In a wide skillet, simmer soy sauce, sugar, ginger and garlic for 3 minutes over medium heat.",
        "Add the sliced beef in two batches. Toss each batch in the sauce until hot throughout.",
        "Divide rice, beef and cucumbers among eight bowls. Add scallions and pass gochujang separately.",
    )),
    Recipe("Chicken shawarma bowls", "Pita and lemon yogurt", 25, (
        "2 lb shredded rotisserie chicken", "2 tbsp olive oil", "2 tsp each ground cumin and paprika",
        "1 tsp garlic powder", "1/2 cup water", "2 cups plain Greek yogurt", "1/4 cup lemon juice",
        "2 diced cucumbers", "1 pint halved cherry tomatoes", "8 pitas", "Optional: 2 tbsp harissa",
    ), (
        "Mix the yogurt and lemon juice. Toss the cucumbers with the tomatoes.",
        "Heat oil in a wide skillet over medium heat. Stir in cumin, paprika and garlic powder for 30 seconds.",
        "Stir in chicken and water. Cover and heat until steaming, stirring occasionally.",
        "Warm the pitas and cut into wedges. Divide chicken and vegetables among bowls, add yogurt and pita, and offer harissa on the side.",
    )),
    Recipe("Pineapple shrimp rice bowls", "Crunchy lime slaw", 25, (
        "2 lb cooked peeled shrimp, thawed and drained", "8 cups hot cooked rice",
        "3 cups diced pineapple", "1 lb shredded cabbage", "1/4 cup lime juice", "1/2 cup mayonnaise",
        "1 tbsp vegetable oil", "1/2 cup teriyaki sauce", "Optional: 2 tbsp sriracha",
    ), (
        "Whisk mayonnaise with lime juice and toss with cabbage. Chill the slaw while you prepare the bowls.",
        "Heat oil in a large skillet over medium-high heat. Cook the pineapple in a single layer until lightly browned, about 5 minutes.",
        "Add the shrimp and teriyaki sauce and stir until hot. Spoon over rice, serve slaw alongside and offer sriracha separately.",
    )),
)

_PASTAS = (
    Recipe("Garlic lemon shrimp linguine", "Spinach and Parmesan", 30, (
        "2 lb linguine", "2 lb cooked peeled shrimp, thawed and drained", "1/3 cup olive oil",
        "8 garlic cloves, sliced", "10 oz baby spinach", "1/3 cup lemon juice",
        "1 cup grated Parmesan", "Optional: 1 tsp red pepper flakes",
    ), (
        "Cook the linguine according to the package. Save 2 cups of pasta water and drain.",
        "Warm the oil and garlic in the pasta pot over medium-low heat until fragrant. Stir in the spinach in handfuls until wilted.",
        "Add shrimp and 1 cup pasta water and heat through. Off the heat, toss with linguine, lemon and Parmesan. Add more pasta water as needed.",
        "Serve with red pepper flakes at the table.",
    )),
    Recipe("Pesto chicken tortellini", "Burst cherry tomatoes", 25, (
        "3 lb refrigerated cheese tortellini", "2 tbsp olive oil", "2 pints cherry tomatoes",
        "4 cups shredded rotisserie chicken", "1 cup basil pesto", "1/2 cup grated Parmesan",
        "Optional: 1 tsp chili flakes",
    ), (
        "Heat oil in a wide skillet over medium heat. Cook tomatoes for 8 minutes, stirring until softened. Press lightly to release their juices.",
        "Cook the tortellini according to the package. Reserve 1 cup cooking water and drain.",
        "Add chicken and half the reserved water to the tomatoes. Heat through. Toss with tortellini and pesto off the heat, loosening with more water as needed.",
        "Top with Parmesan and offer chili flakes separately.",
    )),
    Recipe("Creamy tomato white bean rigatoni", "Basil and garlic toast", 30, (
        "1 1/2 lb rigatoni", "2 cans (15 oz each) cannellini beans, drained", "2 jars (24 oz each) marinara",
        "1 cup ricotta", "1/2 cup torn basil leaves", "8 slices sourdough", "3 tbsp olive oil",
        "2 garlic cloves, halved", "Optional: 1 tsp red pepper flakes",
    ), (
        "Cook the rigatoni according to the package and drain. Meanwhile simmer marinara and beans in a large pot for 10 minutes.",
        "Brush bread with oil. Toast under the broiler until golden, watching closely, then rub with the cut garlic.",
        "Toss pasta with sauce and swirl in ricotta. Top with basil, serve with toast and pass red pepper flakes separately.",
    )),
    Recipe("Sesame peanut noodles", "Edamame and carrots", 25, (
        "1 1/2 lb spaghetti", "1 lb frozen shelled edamame", "2 cups shredded carrots",
        "1 cup creamy peanut butter", "1/3 cup low-sodium soy sauce", "1/4 cup rice vinegar",
        "2 tbsp toasted sesame oil", "4 sliced scallions", "Optional: 2 tbsp chili crisp",
    ), (
        "Cook spaghetti and edamame separately according to their packages. Save 2 cups pasta water and drain both.",
        "Whisk peanut butter, soy sauce, vinegar and sesame oil with 1 cup hot pasta water until smooth.",
        "Toss noodles, edamame and carrots with sauce, adding more pasta water to loosen. Top with scallions and serve chili crisp separately.",
    )),
)

_MEATLESS = (
    Recipe("Black bean and sweet corn tacos", "Avocado lime mash", 25, (
        "24 small corn tortillas", "4 cans (15 oz each) black beans, drained", "3 cups frozen corn",
        "2 tbsp olive oil", "2 tsp cumin", "1 cup mild salsa", "3 avocados", "3 tbsp lime juice",
        "1 cup crumbled queso fresco", "Optional: 1/4 cup pickled jalapeños",
    ), (
        "Cook corn in oil over medium-high heat until hot and lightly browned. Stir in cumin, beans and salsa and simmer for 8 minutes.",
        "Mash avocados with lime juice. Warm tortillas in a dry skillet in batches and wrap in a clean towel.",
        "Divide filling among tortillas and top with avocado and cheese. Offer pickled jalapeños on the side.",
    )),
    Recipe("Coconut chickpea curry", "Rice and lime", 30, (
        "4 cans (15 oz each) chickpeas, drained", "2 cans (13.5 oz each) coconut milk",
        "1 can (14 oz) diced tomatoes", "1 diced onion", "2 tbsp vegetable oil",
        "2 tbsp mild curry powder", "1 tsp salt", "8 cups hot cooked rice", "2 limes, cut into wedges",
        "Optional: 1 tsp cayenne",
    ), (
        "In a large pot over medium heat, cook onion in oil until soft, about 6 minutes. Stir in curry powder for 30 seconds.",
        "Add chickpeas, coconut milk, tomatoes and salt. Simmer uncovered for 15 minutes, stirring occasionally and mashing a few chickpeas to thicken.",
        "Serve over rice with lime wedges. Let each person add a pinch of cayenne if desired.",
    )),
    Recipe("Crispy mozzarella pita pizzas", "Greek cucumber salad", 25, (
        "8 large pitas", "2 cups pizza sauce", "4 cups shredded mozzarella", "1 sliced bell pepper",
        "2 diced cucumbers", "1 pint halved cherry tomatoes", "1 cup crumbled feta",
        "3 tbsp olive oil", "2 tbsp red wine vinegar", "Optional: 1 tsp crushed red pepper",
    ), (
        "Heat oven to 425°F. Arrange pitas on two sheet pans. Divide sauce, mozzarella and pepper strips evenly over the pitas.",
        "Bake for 8 to 12 minutes until cheese bubbles and edges crisp. Rotate pans halfway through.",
        "Toss cucumbers, tomatoes and feta with oil and vinegar. Cut pizzas into wedges and serve with salad and optional red pepper.",
    )),
)

_BAKES = (
    Recipe("Green chile chicken enchiladas", "Refried beans and guacamole", 45, (
        "16 small flour tortillas", "5 cups shredded rotisserie chicken", "3 cups mild green enchilada sauce",
        "3 cups shredded Monterey Jack", "2 cans (16 oz each) refried beans", "2 cups guacamole",
        "Optional: 1/4 cup sliced jalapeños",
    ), (
        "Heat oven to 400°F. Spread 1/2 cup sauce in each of two 9-by-13-inch baking dishes.",
        "Mix chicken, 1/2 cup sauce and 1 cup cheese. Divide among tortillas. Roll up and place seam-side down, eight per dish.",
        "Cover with remaining sauce and cheese. Bake for 25 to 30 minutes until bubbling and hot in the center.",
        "Heat beans according to the package. Serve two enchiladas each with beans, guacamole and optional jalapeños.",
    )),
    Recipe("Baked ravioli lasagna", "Lemon Caesar salad", 45, (
        "3 lb fresh refrigerated cheese ravioli", "2 jars (24 oz each) marinara",
        "3 cups shredded mozzarella", "1 cup grated Parmesan", "3 chopped romaine hearts",
        "1/2 cup Caesar dressing", "2 tbsp lemon juice", "2 cups croutons", "Optional: 1 tsp chili flakes",
    ), (
        "Heat oven to 400°F. Spread a thin layer of sauce in each of two 9-by-13-inch baking dishes.",
        "Layer ravioli, remaining sauce, mozzarella and half the Parmesan evenly between the dishes. Cover tightly with foil.",
        "Bake for 25 minutes, then uncover and bake for 8 to 10 minutes until pasta is tender and sauce bubbles.",
        "Toss romaine with dressing, lemon, remaining Parmesan and croutons. Pass chili flakes separately.",
    )),
    Recipe("Barbecue chicken loaded potatoes", "Apple cabbage slaw", 45, (
        "4 lb baby potatoes, cut into 1-inch pieces", "3 tbsp olive oil", "1 tsp salt",
        "2 lb shredded rotisserie chicken", "1 cup mild barbecue sauce", "2 cups shredded cheddar",
        "1 lb shredded cabbage", "2 apples, thinly sliced", "1/2 cup mayonnaise", "3 tbsp cider vinegar",
        "Optional: 2 tbsp hot sauce",
    ), (
        "Heat oven to 450°F. Toss potatoes with oil and salt. Spread on two sheet pans and roast for 25 minutes, turning halfway.",
        "Mix chicken with barbecue sauce. Divide over potatoes, sprinkle with cheddar and bake another 10 minutes until hot throughout.",
        "Meanwhile toss cabbage and apples with mayonnaise and vinegar. Serve alongside the potatoes with hot sauce at the table.",
    )),
)


# Packaged, original serving suggestions. An exact title match avoids assigning
# a random cookbook photo to an unrelated generated meal.
_PICTURES = (_BOWLS[2], _PASTAS[0], _MEATLESS[2], _BAKES[2],
             _BOWLS[0], _BOWLS[1], _PASTAS[1], _PASTAS[2], _PASTAS[3],
             _MEATLESS[0], _MEATLESS[1], _BAKES[0], _BAKES[1],
             *(meal for group in EXTRA for meal in group))
PHOTOS = {recipe.title: f"cookbook/{index:02d}.png" for index, recipe in enumerate(_PICTURES, 1)}
PHOTOS.update({recipe.title: f"cookbook/d{index:02d}.png" for index, recipe in enumerate(DESSERTS, 1)})

# Interleave four groups of 20, using coprime strides within each group.
# Draw three consecutive mains per day. No group appears twice in a day
# and all 80 different dishes appear before the sequence wraps around.
_ANCHOR = date(2026, 12, 14)
_ROTATIONS = tuple((original + extra, start, stride) for original, extra, start, stride in
                   zip((_BOWLS, _PASTAS, _MEATLESS, _BAKES), EXTRA, (2, 0, 2, 2), (1, 3, 7, 9)))
_MAINS = tuple(group[(start + index * stride) % len(group)]
               for index in range(20) for group, start, stride in _ROTATIONS)


# Point at complete, illustrated recipes and make the leftover substitution
# explicit in the ingredient checklist as well as the emailed instructions.
_REUSE = (
    ("turkey", "Turkey apple and brie panini", "roast turkey", 1, "1 1/2 lb sliced cooked turkey"),
    ("chicken", "Pesto chicken tortellini", "roast chicken", 3, "4 cups shredded cooked chicken"),
    ("pork", "Peach BBQ pulled pork bowls", "pulled pork", 0, "2 lb shredded cooked pork"),
    ("vegetables", "Spinach and feta quesadillas", "cooked vegetables", 1,
     "3 cups chopped cooked spinach or other vegetables, drained"),
    ("shrimp", "Pineapple shrimp rice bowls", "cooked shrimp", 0, "2 lb cooked peeled shrimp"),
    ("beef", "Ginger bulgogi beef bowls", "roast beef", 1, "2 lb sliced cooked roast beef"),
    ("chicken", "Barbecue chicken loaded potatoes", "shredded chicken", 3, "2 lb shredded cooked chicken"),
    ("salmon", "Golden salmon cakes", "baked salmon", 0, "3 lb cooked salmon, flaked and deboned"),
    ("guacamole", "Black bean and sweet corn tacos", "guacamole", 6, "2 cups guacamole"),
    ("steak", "Beef gyro pitas", "sliced steak", 0, "2 lb thinly sliced cooked steak"),
)
_BY_TITLE = {meal.title: meal for meal in _MAINS}


def leftover_recipe(day, kind, shown, on_hand=()):
    """Prefer declared leftovers, then pantry matches, with rotating ties."""
    if kind == "enchiladas":
        # Keep a prepared dish together instead of inferring spare raw ingredients.
        title = "Enchilada rice bowls"
        if title.casefold() not in shown:
            return dict(number=6, title=title, servings=8, minutes=25, image_data=None,
                        sides="If you have enchiladas • Lime rice and a toppings bar",
                        ingredients=["8 leftover enchiladas", "2 cups dry rice", "2 limes",
                                     "Optional: salsa", "Optional: shredded cheese",
                                     "Optional: sour cream", "Optional: sliced avocado"],
                        steps=["Check how many portions are left and scale the rice to match.",
                               "Cook rice following the package directions and fold in lime juice.",
                               "Keep mild and spicy enchiladas separate. Reheat leftovers to 165°F throughout.",
                               "Spoon rice into bowls. Top each with an enchilada and pass any toppings separately."])
    if kind in ("meal", "enchiladas"):
        # A custom meal may have no ingredient list. Offer a complete companion
        # dish without inventing what was in the main or which sides remain.
        pairings = ("Garden tortellini soup", "Tomato basil grilled cheese", "Red lentil and tomato soup",
                    "Margherita naan flatbreads", "Loaded potato leek soup", "Spinach and feta quesadillas",
                    "Crispy mozzarella pita pizzas")
        start = day.toordinal() % len(pairings)
        meal = next(_BY_TITLE[name] for name in pairings[start:] + pairings[:start] if name.casefold() not in shown)
        return dict(number=6, title=meal.title, servings=8, minutes=meal.minutes, image_data=None,
                    sides="Pair with leftover portions • " + meal.sides,
                    ingredients=list(meal.ingredients),
                    steps=["Serve smaller portions alongside any extra dinner servings. "
                           "When reheating leftovers, check for 165°F throughout before serving.", *meal.steps])
    start = day.toordinal() % len(_REUSE)
    choices = _REUSE[start:] + _REUSE[:start]
    choices = [row for row in choices if row[1].casefold() not in shown]
    choices = [row for row in choices if row[0] == kind] or choices
    if on_hand and len(choices) > 1:
        from .family_pantry import foods

        def score(row):
            # A purchase of the main ingredient says nothing about leftovers.
            # One common staple alone should not override the daily rotation.
            ingredients = _BY_TITLE[row[1]].ingredients
            support = foods(line for i, line in enumerate(ingredients) if i != row[3])
            hits = len(support.intersection(on_hand))
            return (hits / len(support), hits) if hits >= 2 else (0, 0)

        chosen = max(choices, key=score)
    else:
        chosen = choices[0]
    _, title, food, slot, amount = chosen
    meal = _BY_TITLE[title]
    ingredients, steps = list(meal.ingredients), list(meal.steps)
    ingredients[slot] = amount
    if title == "Spinach and feta quesadillas":
        steps[0] = "Heat oven to 425°F. Pat the vegetables dry and mix with feta, mozzarella and scallions."
    elif title == "Black bean and sweet corn tacos":
        steps[1] = "Stir lime juice into the guacamole. Warm tortillas in a dry skillet and wrap in a clean towel."
        steps[2] = steps[2].replace("avocado", "guacamole")
    elif title == "Beef gyro pitas":
        steps[2] = "Warm sliced steak in batches with a splash of water in a covered skillet. Warm pitas separately."
    elif title == "Golden salmon cakes":
        steps[2] = steps[2].replace("160°F", "165°F")
    steps.insert(0, "Check that you have enough safely stored " + food
                 + " or prepare it fresh. When reheating leftovers, check for 165°F throughout before serving.")
    return {"number": 6, "title": title, "sides": "If you have " + food + " • " + meal.sides,
            "servings": 8, "minutes": meal.minutes, "ingredients": ingredients, "steps": steps,
            "image_data": None}


def family_recipes(day: date) -> list[dict]:
    """Keep a preview stable overnight, with different choices on consecutive days."""
    offset = (day - _ANCHOR).days
    result = []
    mains = [_MAINS[(3 * offset + i) % len(_MAINS)] for i in range(3)]
    mains.sort(key=lambda meal: meal.minutes >= 45)
    for number, recipe in enumerate([*mains, DESSERTS[offset % len(DESSERTS)]], 1):
        result.append({"number": number, "title": recipe.title, "sides": recipe.sides,
                       "servings": 8, "minutes": recipe.minutes,
                       "ingredients": list(recipe.ingredients), "steps": list(recipe.steps)})
    result[-1]["dessert"] = True
    return result
