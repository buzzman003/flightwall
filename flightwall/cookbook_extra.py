"""Eight-serving family recipes in the same order as cookbook pictures 14–80."""
from typing import NamedTuple


class Recipe(NamedTuple):
    title: str
    sides: str
    minutes: int
    ingredients: tuple[str, ...]
    steps: tuple[str, ...]


def _meal(title, sides, minutes, groceries, *steps):
    # Keep each ingredient separately selectable in the Companion.
    return Recipe(title, sides, minutes, tuple(groceries.split("|")), steps)


# 14–30
_BOWLS = (
    _meal("Maple Dijon salmon bowls", "Roasted broccoli and brown rice", 35,
          "8 salmon fillets (5 oz each)|2 lb broccoli florets|2 tbsp olive oil|1 tsp salt|"
          "1/4 cup maple syrup|3 tbsp Dijon mustard|2 tbsp lemon juice|8 cups hot cooked brown rice",
          "Heat oven to 425°F. Toss broccoli with oil and half the salt. Spread on a sheet pan and roast for 8 minutes.",
          "Whisk maple syrup, mustard and lemon juice. Reserve half for the bowls. Salt the fish and brush with the other half on a separate lined pan.",
          "Slide fish into the oven alongside the broccoli. Roast another 10 to 14 minutes until salmon reaches 145°F and broccoli edges are brown.",
          "Spoon rice into eight bowls. Add one fillet and a scoop of broccoli to each. Drizzle with the reserved glaze."),
    _meal("Sizzling steak fajita bowls", "Charred peppers and lime rice", 35,
          "2 1/2 lb flank steak|2 tsp cumin|2 tsp smoked paprika|1 1/2 tsp salt|3 tbsp avocado oil|"
          "4 sliced bell peppers|2 sliced red onions|8 cups hot cooked rice|3 limes|2 cups salsa|1 cup sour cream",
          "Rub steak with cumin, paprika and salt. Cut across the middle if needed to fit two skillets.",
          "Heat 1 tbsp oil in each skillet over medium-high heat. Sear steaks about 5 to 7 minutes per side to 145°F. Rest on a clean board for at least 3 minutes.",
          "Divide remaining oil, peppers and onions between the hot pans. Toss for 7 minutes until browned in spots. Stir juice of two limes into rice.",
          "Slice steak thinly across the grain. Serve over lime rice with peppers, onions, salsa, sour cream and wedges of the last lime."),
    _meal("Falafel and hummus bowls", "Lemony cucumber couscous", 25,
          "32 frozen falafel balls|3 cups dry instant couscous|3 cups vegetable broth|2 diced cucumbers|"
          "1 pint quartered cherry tomatoes|1 cup chopped parsley|1/4 cup lemon juice|3 tbsp olive oil|2 cups hummus|2 tbsp harissa (optional)",
          "Bake or air fry falafel following the package until crisp and hot in the center.",
          "Bring broth to a boil in a large saucepan. Stir in couscous, take off the heat and cover for 5 minutes.",
          "Fluff with a fork. Fold in cucumber, tomatoes, parsley, lemon and oil.",
          "Swipe a quarter cup of hummus around each bowl. Add couscous and four falafel each. Offer harissa on the side."),
    _meal("Peach BBQ pulled pork bowls", "Skillet corn and scallion rice", 25,
          "2 lb cooked shredded pork|3/4 cup mild barbecue sauce|4 ripe peaches, diced|4 cups thawed corn|"
          "2 tbsp butter|1 tbsp cider vinegar|6 sliced scallions|8 cups hot cooked rice|1 sliced jalapeño (optional)",
          "Combine pork, barbecue sauce and a splash of water in a covered skillet. Heat over medium-low, stirring often, to 165°F.",
          "Melt butter in a second wide pan. Spread the corn out and let it brown undisturbed for 3 minutes before stirring.",
          "Add peaches to the corn for 2 minutes, just until juicy. Take off the heat and splash with vinegar.",
          "Fold scallions into rice. Divide rice, pork and peach corn among eight bowls. Pass jalapeño separately."),
    _meal("Crispy sesame tofu bowls", "Snap peas and ginger rice", 35,
          "3 blocks (14 oz each) extra-firm tofu|1/3 cup cornstarch|3 tbsp vegetable oil|1 1/2 lb trimmed snap peas|"
          "1/3 cup reduced-sodium soy sauce|3 tbsp honey|2 tbsp rice vinegar|1 tbsp toasted sesame oil|"
          "1 tbsp grated ginger|8 cups hot cooked rice|2 tbsp sesame seeds|2 tbsp chili crisp (optional)",
          "Heat oven to 450°F. Pat tofu very dry and cut into 1-inch cubes. Toss gently with cornstarch and oil. Spread on two lined sheet pans.",
          "Roast for 15 minutes. Turn the cubes, scatter snap peas over both pans and roast 8 minutes more.",
          "Whisk soy sauce, honey, vinegar and sesame oil in a saucepan. Simmer for 3 minutes. Fold ginger into hot rice.",
          "Top rice with tofu and peas, spoon sauce over just before serving and finish with sesame seeds. Offer chili crisp separately."),
    _meal("Greek turkey meatball bowls", "Feta orzo with dill and cucumber", 35,
          "2 lb ground turkey|1 egg|3/4 cup panko|3 minced garlic cloves|2 tsp dried oregano|1 tsp salt|"
          "1 lb orzo|2 diced cucumbers|1 cup crumbled feta|1/2 cup chopped dill|1/4 cup lemon juice|1/4 cup olive oil",
          "Heat oven to 425°F. Mix turkey, egg, panko, garlic, oregano and salt gently. Roll into 32 balls on two lined sheet pans.",
          "Bake 16 to 20 minutes until centers reach 165°F. Meanwhile boil the orzo according to its package and drain.",
          "Whisk lemon juice and oil. Toss half through the warm orzo. Fold in cucumber, feta and dill.",
          "Spoon orzo into bowls, top each with four meatballs and drizzle with the remaining dressing."),
    _meal("Cajun shrimp and cheddar grits", "Garlic butter and scallions", 25,
          "2 cups quick grits|6 cups low-sodium chicken broth|2 cups milk|2 cups shredded sharp cheddar|"
          "2 1/2 lb peeled deveined shrimp|2 tbsp mild Cajun seasoning|4 tbsp butter|4 minced garlic cloves|"
          "4 sliced scallions|1 lemon cut into wedges|2 tbsp hot sauce (optional)",
          "Bring broth and milk to a gentle simmer. Whisk in grits slowly. Cover loosely and cook on low according to package, stirring frequently.",
          "Pat shrimp dry and toss with Cajun seasoning. Melt half the butter in a large skillet over medium-high heat.",
          "Sauté shrimp in two batches with garlic, adding remaining butter for the second batch. Cook about 2 minutes per side until pearly and opaque.",
          "Stir cheddar into the grits off the heat. Spoon shrimp and garlic butter over each serving. Add scallions, lemon and optional hot sauce."),
    _meal("California roll rice bowls", "Crab, avocado and toasted nori", 20,
          "8 cups freshly cooked short-grain rice|1/3 cup seasoned rice vinegar|2 lb cooked imitation crab, shredded|"
          "1/2 cup mayonnaise|2 diced English cucumbers|4 sliced avocados|4 sheets toasted nori|"
          "2 tbsp sesame seeds|1/4 cup reduced-sodium soy sauce|2 tbsp sriracha (optional)",
          "Fold seasoned vinegar through the warm rice with a spatula. Spread on a platter to let excess steam escape while you prepare toppings.",
          "Toss crab with mayonnaise. For spicy portions, mix sriracha into individual servings.",
          "Snip the nori into thin strips. Divide rice among eight bowls and arrange crab, cucumber and avocado in separate piles.",
          "Scatter nori and sesame seeds over the top just before serving. Pass soy sauce at the table."),
    _meal("Moroccan apricot chickpea bowls", "Spiced couscous and almonds", 30,
          "3 cans (15 oz each) chickpeas, drained|1 chopped onion|4 sliced carrots|2 tbsp olive oil|"
          "2 tsp ground cumin|1 tsp cinnamon|1 cup sliced dried apricots|4 cups vegetable broth|"
          "3 cups instant couscous|1/2 cup toasted sliced almonds|1 lemon|2 tbsp harissa (optional)",
          "In a wide covered pan, soften onion and carrots in oil over medium heat for 7 minutes. Stir in cumin and cinnamon for 30 seconds.",
          "Add chickpeas, apricots and 1 cup broth. Cover and simmer 12 minutes until the carrots are tender and the apricots plump.",
          "Bring remaining broth to a boil in another pot. Stir in couscous, cover off heat for 5 minutes and fluff with a fork.",
          "Squeeze lemon over the chickpeas. Ladle over couscous with the pan juices. Scatter almonds on top and offer harissa separately."),
    _meal("Buffalo chicken potato bowls", "Celery crunch and blue cheese", 35,
          "3 lb baby potatoes, quartered|3 tbsp olive oil|1 tsp garlic powder|2 lb shredded rotisserie chicken|"
          "1/2 cup mild Buffalo sauce|1/2 cup chicken broth|5 diced celery stalks|1 cup crumbled blue cheese|"
          "1/2 cup ranch dressing|2 tbsp hot sauce (optional)",
          "Heat oven to 450°F. Toss potatoes with oil and garlic powder on two pans. Roast cut side down for 22 to 25 minutes until browned and tender.",
          "Warm chicken with Buffalo sauce and broth in a covered skillet over medium heat. Stir until it reaches 165°F.",
          "Divide the crisp potatoes among eight bowls. Add saucy chicken, cool celery and blue cheese.",
          "Drizzle with ranch. Put extra hot sauce on the table for anyone who wants more heat."),
    _meal("Sticky orange chicken bowls", "Steamed broccoli and jasmine rice", 30,
          "2 1/2 lb boneless skinless chicken thighs, diced|3 tbsp cornstarch|3 tbsp vegetable oil|"
          "1 1/2 cups orange juice|1 tbsp grated orange zest|1/4 cup low-sodium soy sauce|2 tbsp honey|"
          "1 tbsp grated ginger|2 lb broccoli florets|8 cups hot cooked jasmine rice|1 tsp chili flakes (optional)",
          "Whisk juice, zest, soy sauce, honey, ginger and 1 tbsp cornstarch. Toss chicken separately with remaining cornstarch.",
          "Heat oil in two large skillets over medium-high heat. Divide chicken between pans. Brown for 7 to 9 minutes, turning to color all sides.",
          "Stir the orange mixture again and divide between pans. Simmer until glossy and chicken reaches 165°F. Steam broccoli 5 minutes until bright green.",
          "Spoon chicken and orange glaze over jasmine rice with broccoli alongside. Pass chili flakes separately."),
    _meal("Cuban black bean and plantain bowls", "Garlic rice and lime", 35,
          "4 ripe yellow plantains with black spots|1/4 cup vegetable oil|1 chopped onion|1 diced green pepper|"
          "5 minced garlic cloves|2 tsp cumin|3 cans (15 oz each) black beans, undrained|"
          "8 cups hot cooked rice|2 limes cut into wedges|1/2 cup chopped cilantro|2 tbsp hot sauce (optional)",
          "Soften onion and pepper in 1 tbsp oil for 6 minutes. Add half the garlic and cumin for 30 seconds. Add beans and simmer 15 minutes, crushing a few.",
          "Peel plantains and slice diagonally 1/2 inch thick. Fry in 2 tbsp oil over medium heat in batches until caramelized, about 3 minutes per side.",
          "Soften remaining garlic briefly in the last tablespoon of oil in the empty skillet. Toss with rice.",
          "Serve beans over garlic rice. Tuck plantains along the edges, add cilantro and lime wedges and offer hot sauce."),
    _meal("Tuna Niçoise salad bowls", "Green beans, potatoes and eggs", 35,
          "2 lb halved baby potatoes|1 lb trimmed green beans|8 peeled hard-boiled eggs|4 cans (5 oz each) tuna, drained|"
          "2 chopped romaine hearts|1 pint halved cherry tomatoes|1 cup pitted black olives|"
          "1/3 cup olive oil|1/4 cup red wine vinegar|2 tbsp Dijon mustard|1 minced garlic clove",
          "Cover potatoes with water in a large pot. Bring to a boil and simmer 10 to 14 minutes until tender, adding beans for the final 3 minutes.",
          "Whisk oil, vinegar, Dijon and garlic. Drain vegetables. Rinse beans under cold water and toss warm potatoes with half the dressing.",
          "Quarter eggs and flake tuna. Arrange romaine, beans, potatoes, tomatoes and olives in eight shallow bowls.",
          "Add tuna and an egg to each portion. Drizzle with the remaining vinaigrette."),
    _meal("Vietnamese pork noodle bowls", "Quick pickled carrot and fresh mint", 30,
          "1 1/2 lb rice vermicelli|2 lb ground pork|1 tbsp vegetable oil|4 minced garlic cloves|"
          "3 tbsp brown sugar|3 tbsp fish sauce|1/3 cup lime juice|1/4 cup rice vinegar|"
          "3 cups shredded carrots|2 sliced cucumbers|1 cup mint leaves|1 sliced red chile (optional)",
          "Toss carrots with vinegar and 1 tbsp sugar. Cook vermicelli as directed, rinse cool and drain thoroughly.",
          "Brown pork in oil over medium-high heat in two skillets. Break into small pieces and cook to 160°F.",
          "Divide garlic, 1 tbsp sugar and 1 tbsp fish sauce between skillets. Stir for 2 minutes until the pork edges caramelize.",
          "Whisk lime juice with remaining sugar, fish sauce and 1/3 cup water. Top noodles with pork, drained carrots, cucumber and mint. Spoon on dressing and offer sliced chile separately."),
    _meal("Harvest sweet potato quinoa bowls", "Kale, cranberries and toasted pecans", 35,
          "3 lb sweet potatoes, diced 1/2 inch|1/3 cup olive oil|1 tsp salt|8 cups cooked quinoa|"
          "10 oz chopped kale, thick stems removed|3 tbsp cider vinegar|2 tbsp maple syrup|"
          "1 tbsp Dijon mustard|1 cup dried cranberries|1 cup toasted pecans|1 cup crumbled goat cheese",
          "Heat oven to 450°F. Toss sweet potatoes with 2 tbsp oil and half the salt. Spread on two sheet pans and roast for 22 minutes, turning halfway.",
          "Shake remaining oil and salt with vinegar, maple syrup and mustard in a jar.",
          "Massage half the dressing into the kale with clean hands for a minute. Fold in quinoa and cranberries.",
          "Divide among bowls. Pile on caramelized potatoes, pecans and goat cheese. Drizzle with the rest of the dressing."),
    _meal("Chicken tikka masala bowls", "Basmati rice and cooling cucumber yogurt", 30,
          "2 lb shredded rotisserie chicken|2 tbsp butter|1 diced onion|2 tbsp grated ginger|"
          "3 minced garlic cloves|2 tbsp garam masala|2 tsp sweet paprika|1 can (28 oz) crushed tomatoes|"
          "1 cup heavy cream|1 tsp salt|8 cups hot cooked basmati rice|1 diced cucumber|"
          "1 1/2 cups plain yogurt|1 tsp cayenne (optional)",
          "Melt butter in a wide pot over medium heat. Soften onion 6 minutes. Stir in ginger, garlic, garam masala and paprika for 1 minute.",
          "Add tomatoes and salt. Simmer uncovered for 10 minutes. Meanwhile mix cucumber into yogurt and chill.",
          "Lower the heat. Stir chicken and cream into the tomato sauce and heat gently, stirring, until chicken reaches 165°F.",
          "Serve over basmati rice with cucumber yogurt. Let everyone add their own pinch of cayenne."),
    _meal("Sunrise breakfast bowls", "Scrambled eggs, sausage and crispy potatoes", 35,
          "2 bags (20 oz each) refrigerated diced breakfast potatoes|3 tbsp vegetable oil|"
          "1 1/2 lb fully cooked breakfast sausage links, sliced|16 eggs|1/2 cup milk|2 tbsp butter|"
          "1 1/2 cups shredded cheddar|2 cups mild salsa|4 sliced scallions|2 tbsp hot sauce (optional)",
          "Divide potatoes and oil between two large skillets. Cook over medium-high heat, turning occasionally, for 15 to 18 minutes until crisp.",
          "Add sausage slices to the potatoes for the last 5 minutes. Divide among eight bowls and scatter with cheddar.",
          "Whisk eggs and milk. Melt butter in one of the skillets over medium-low heat. Gently fold eggs from the edges toward the center until set throughout.",
          "Spoon eggs over the potatoes. Finish with salsa and scallions. Pass hot sauce at the table."),
)


# 31–46
_PASTAS = (
    _meal("Beef and mushroom stroganoff", "Buttered egg noodles and parsley", 35,
          "1 1/2 lb wide egg noodles|2 lb lean ground beef|1 lb sliced mushrooms|1 diced onion|"
          "3 tbsp flour|3 cups beef broth|2 tbsp Worcestershire sauce|1 cup sour cream|2 tbsp butter|1/2 cup chopped parsley",
          "Brown beef with onion in a wide Dutch oven over medium-high heat, breaking it up until it reaches 160°F. Spoon off excess fat.",
          "Add mushrooms and cook until their juices evaporate, about 7 minutes. Stir in flour for a minute. Gradually add broth and Worcestershire.",
          "Simmer for 8 minutes to thicken. Meanwhile cook noodles according to package, drain and toss with butter.",
          "Take the sauce off heat. Stir a ladle of warm sauce into sour cream, then fold back into the pot. Spoon over noodles and finish with parsley."),
    _meal("Creamy Cajun chicken penne", "Sweet peppers and scallions", 30,
          "1 1/2 lb penne|2 tbsp olive oil|3 sliced bell peppers|4 sliced scallions|2 tbsp mild Cajun seasoning|"
          "5 cups shredded rotisserie chicken|1 cup chicken broth|1 1/2 cups heavy cream|1 cup grated Parmesan|2 tbsp hot sauce (optional)",
          "Cook penne until just tender. Reserve a mug of cooking water and drain.",
          "Meanwhile sauté peppers and scallion whites in oil over medium-high heat for 6 minutes. Stir in Cajun seasoning.",
          "Add broth, cream and chicken. Simmer until the sauce coats a spoon and the chicken reaches 165°F.",
          "Toss with penne and Parmesan off heat. Loosen with pasta water if needed. Scatter scallion greens over the top and offer hot sauce."),
    _meal("Brown butter pumpkin ravioli", "Crisp sage and toasted walnuts", 25,
          "3 lb refrigerated pumpkin ravioli|10 tbsp unsalted butter|24 fresh sage leaves|"
          "1 cup chopped toasted walnuts|1 lemon|3/4 cup grated Parmesan|1/2 tsp black pepper",
          "Cook ravioli in a large pot at a gentle boil as directed. Scoop out 1 cup cooking water before draining.",
          "Melt butter in a light-colored skillet over medium heat. Fry sage until crisp, about 45 seconds. Lift leaves onto a plate.",
          "Swirl butter until the flecks turn golden and smell nutty. Take off heat. Carefully stir in lemon juice and 1/4 cup pasta water.",
          "Fold ravioli gently into the sauce in the pasta pot. Top with walnuts, Parmesan, pepper and crisp sage."),
    _meal("Spaghetti and Sunday meatballs", "Basil marinara and Parmesan", 40,
          "2 lb ground beef|1 cup breadcrumbs|1/2 cup milk|2 eggs|1 cup grated Parmesan|"
          "4 minced garlic cloves|2 tsp Italian seasoning|1 tsp salt|2 jars (24 oz each) marinara|"
          "1 1/2 lb spaghetti|1/2 cup fresh basil|1 tsp chili flakes (optional)",
          "Heat oven to 425°F. Soak crumbs in milk for 3 minutes. Mix in eggs, half the Parmesan, garlic, seasoning, salt and beef.",
          "Roll 32 meatballs onto two lined pans. Bake 16 to 20 minutes until centers reach 160°F.",
          "Meanwhile cook spaghetti as directed and drain. Warm marinara in a large pot. Slide in baked meatballs and simmer for 5 minutes.",
          "Serve four meatballs each over spaghetti with sauce, torn basil, remaining Parmesan and optional chili flakes."),
    _meal("Roasted pepper goat cheese fusilli", "Fresh basil and crunchy breadcrumbs", 25,
          "1 1/2 lb fusilli|2 jars (12 oz each) roasted red peppers, drained|8 oz soft goat cheese|"
          "2 garlic cloves|3 tbsp olive oil|1 cup panko|1/2 tsp salt|1/2 cup basil leaves|1 tsp chili flakes (optional)",
          "Boil fusilli following the package. Save 1 cup cooking water and drain.",
          "While it cooks, blend peppers with goat cheese, garlic, salt and 1 tbsp oil until smooth.",
          "Toast panko in remaining oil in a skillet over medium heat, stirring until golden. Transfer to a plate.",
          "Warm pepper sauce in the pasta pot for 3 minutes. Fold in fusilli with enough pasta water to coat. Top with crumbs, basil and optional chili flakes."),
    _meal("Broccoli cheddar macaroni", "Golden mustard cheese sauce", 30,
          "1 1/2 lb elbow macaroni|1 1/2 lb small broccoli florets|4 tbsp butter|1/4 cup flour|"
          "4 cups milk|1 tbsp Dijon mustard|4 cups freshly shredded sharp cheddar|1/2 tsp salt|1/2 tsp smoked paprika",
          "Cook macaroni as directed, adding broccoli to the pot for the final 3 minutes. Drain well.",
          "Melt butter over medium heat in the pasta pot. Whisk in flour and cook for a minute. Slowly whisk in milk.",
          "Simmer, stirring, until thick enough to coat a spoon. Stir in mustard and salt. Turn off heat and add cheese one handful at a time.",
          "Fold macaroni and broccoli into the sauce. Dust each bowl with a little smoked paprika."),
    _meal("Sausage and broccoli rabe orecchiette", "Garlic, lemon and pecorino", 35,
          "1 1/2 lb orecchiette|1 1/2 lb trimmed chopped broccoli rabe|1 1/2 lb mild Italian pork sausage, casings removed|"
          "2 tbsp olive oil|6 sliced garlic cloves|1 lemon|1 cup grated pecorino|1 tsp red pepper flakes (optional)",
          "Blanch broccoli rabe in a large pot of boiling water for 2 minutes. Lift it out with tongs. Cook pasta in the same water according to package.",
          "Brown crumbled sausage in oil in a wide skillet over medium heat until it reaches 160°F. Add garlic and drained greens for 3 minutes.",
          "Reserve 2 cups pasta water and drain. Combine pasta and sausage mixture in the pot. Toss with a cup of cooking water over low heat.",
          "Turn off heat. Add lemon zest, juice and pecorino. Loosen with more pasta water as needed. Offer pepper flakes separately."),
    _meal("Smoked salmon and dill bow ties", "Sweet peas and lemon cream", 25,
          "1 1/2 lb farfalle|3 cups frozen peas|16 oz fully cooked hot-smoked salmon, flaked|"
          "8 oz cream cheese, cubed|1 cup milk|1 lemon|1/2 cup chopped dill|3 tbsp drained capers|1/2 tsp black pepper",
          "Cook farfalle until tender, adding peas for the final 3 minutes. Reserve 1 cup water and drain.",
          "Warm milk and cream cheese over low heat in the pot. Whisk until smooth, then add the zest of the lemon.",
          "Toss pasta and peas with the sauce. Gently fold in salmon and warm through, adding cooking water if needed.",
          "Finish with lemon juice, dill, capers and black pepper. Leave a few large salmon flakes on top."),
    _meal("Crispy mushroom gnocchi", "Wilted spinach and thyme", 30,
          "3 lb skillet-ready potato gnocchi|1 1/2 lb sliced cremini mushrooms|1/4 cup olive oil|"
          "4 tbsp butter|4 minced garlic cloves|2 tsp fresh thyme leaves|10 oz baby spinach|"
          "1 cup grated Parmesan|2 tbsp lemon juice|1 tsp salt",
          "Divide oil and gnocchi between two large skillets. Pan-fry as directed until tender with golden crusts. Transfer to a platter.",
          "Melt butter in the same pans. Spread mushrooms evenly between them and sauté over medium-high heat for 8 minutes until browned.",
          "Add garlic, thyme and salt. Fold in spinach by the handful until wilted.",
          "Return gnocchi to the pans and toss for a minute. Finish off heat with lemon juice and Parmesan."),
    _meal("Tuna and olive spaghetti", "Garlicky tomato caper sauce", 30,
          "1 1/2 lb spaghetti|4 cans (5 oz each) tuna in olive oil, drained|3 tbsp olive oil|"
          "6 minced garlic cloves|2 cans (28 oz each) crushed tomatoes|1 cup sliced Kalamata olives|"
          "3 tbsp rinsed capers|1/2 cup chopped parsley|1 tsp chili flakes (optional)",
          "Warm oil and garlic in a large pot over medium-low heat until fragrant. Add tomatoes, olives and capers.",
          "Simmer uncovered for 15 minutes, stirring occasionally. Meanwhile cook spaghetti as directed and drain.",
          "Flake tuna into the sauce and warm gently for 3 minutes. Toss spaghetti through the sauce without breaking up all the tuna.",
          "Sprinkle with parsley and offer chili flakes at the table."),
    _meal("Chicken pad Thai", "Lime, scallions and crushed peanuts", 35,
          "1 1/2 lb flat rice noodles|3 tbsp vegetable oil|4 beaten eggs|5 cups shredded rotisserie chicken|"
          "1 1/2 cups prepared pad Thai sauce|3 cups shredded cabbage|6 sliced scallions|1 cup crushed roasted peanuts|"
          "2 limes cut into wedges|2 tbsp chili garlic sauce (optional)",
          "Soak or cook noodles according to package until pliable with a slight bite. Drain. Divide ingredients in half for two batches.",
          "For each batch, heat oil in a wok over high heat. Scramble eggs until set, then slide onto a clean plate.",
          "Stir-fry cabbage and chicken with a splash of water until chicken reaches 165°F. Add noodles and sauce. Toss 2 to 3 minutes until tender.",
          "Fold in eggs and scallions. Repeat with the second batch. Finish bowls with peanuts and lime. Offer chili garlic sauce separately."),
    _meal("Chicken bacon ranch pasta salad", "Tomatoes, cucumber and cheddar", 25,
          "1 1/2 lb rotini|5 cups chilled cooked diced chicken|12 crisp cooked bacon strips, crumbled|"
          "1 pint halved cherry tomatoes|1 diced cucumber|2 cups cubed cheddar|1 1/4 cups ranch dressing|"
          "2 tbsp lemon juice|4 sliced scallions",
          "Cook rotini following package directions. Rinse under cold water until cool and shake the colander to drain well.",
          "Whisk ranch and lemon juice in a large serving bowl. Toss the cooled pasta in the dressing.",
          "Fold in chicken, tomatoes, cucumber, cheddar and scallions. Keep chilled until ready to eat.",
          "Fold in half the bacon just before serving and sprinkle the rest on top for crunch."),
    _meal("Beef lo mein", "Ginger vegetables and sesame", 30,
          "1 1/2 lb dried lo mein noodles|2 lb fully cooked roast beef, thinly sliced|2 lb frozen stir-fry vegetables|"
          "3 tbsp vegetable oil|2 tbsp minced ginger|4 minced garlic cloves|1/3 cup reduced-sodium soy sauce|"
          "1/3 cup oyster sauce|1 tbsp sesame oil|2 tbsp chili crisp (optional)",
          "Boil noodles as directed and drain. Stir soy sauce, oyster sauce and sesame oil together with 1/3 cup water.",
          "Divide oil between two wide pans over high heat. Stir-fry vegetables as directed until hot and excess water evaporates.",
          "Divide ginger, garlic, beef and sauce between pans. Toss over high heat until the beef is hot throughout.",
          "Add half the noodles to each pan. Lift and turn with tongs until glossy. Offer chili crisp on the side."),
    _meal("Lemon ricotta shells", "Golden zucchini and fresh basil", 30,
          "1 1/2 lb medium pasta shells|4 medium zucchini, sliced into half moons|3 tbsp olive oil|"
          "4 minced garlic cloves|2 cups whole milk ricotta|2 lemons|1 cup grated Parmesan|1 tsp salt|"
          "1/2 cup torn basil|1 tsp chili flakes (optional)",
          "Boil shells until al dente. Reserve 2 cups of cooking water and drain.",
          "Meanwhile brown zucchini in oil in two skillets over medium-high heat for 7 minutes. Add garlic and salt for the last minute.",
          "Whisk ricotta with the zest of both lemons, juice of one, Parmesan and 1 cup cooking water in the warm pasta pot off heat.",
          "Fold in shells, zucchini and basil. Loosen with more cooking water. Cut the last lemon into wedges and serve with optional chili flakes."),
    _meal("Sweet corn and bacon fettuccine", "Chives and black pepper", 30,
          "1 1/2 lb fettuccine|12 bacon strips, diced|6 cups thawed sweet corn|1 cup half-and-half|"
          "1 minced shallot|1 cup grated Parmesan|1/3 cup chopped chives|1 tsp cracked black pepper",
          "Boil pasta according to package. Save 1 cup cooking water and drain. Blend half the corn with half-and-half until creamy.",
          "Meanwhile crisp bacon in a large skillet. Remove bacon with a slotted spoon. Leave 2 tbsp drippings and soften shallot for 2 minutes.",
          "Add remaining kernels and brown for 4 minutes. Pour in blended corn and simmer gently for 3 minutes.",
          "Toss sauce with pasta and Parmesan in the pot, adding cooking water to loosen. Top with bacon, chives and cracked pepper."),
    _meal("Garden tortellini soup", "White beans, spinach and crusty bread", 35,
          "2 lb refrigerated cheese tortellini|2 tbsp olive oil|1 diced onion|3 thinly sliced carrots|"
          "3 diced celery stalks|3 minced garlic cloves|2 tsp Italian seasoning|10 cups vegetable broth|"
          "1 can (28 oz) diced tomatoes|2 cans (15 oz each) white beans, drained|6 oz spinach|1 baguette",
          "In an 8-quart pot over medium heat, soften onion, carrots and celery in oil for 7 minutes. Stir in garlic and seasoning for 30 seconds.",
          "Pour in broth, tomatoes and beans. Bring to a boil and simmer for 8 minutes until carrots soften.",
          "Add tortellini and cook at a gentle boil for the time on the package. Stir in spinach just until wilted.",
          "Ladle into eight bowls while the pasta is tender. Tear the baguette into pieces for dipping."),
)


# 47–63
_QUICK = (
    _meal("Baja fish tacos", "Purple cabbage slaw and lime crema", 30,
          "2 1/2 lb cod fillets|2 tbsp olive oil|2 tsp smoked paprika|1 tsp ground cumin|1 tsp salt|"
          "24 small corn tortillas|6 cups shredded purple cabbage|1 cup sour cream|1/4 cup lime juice|"
          "1/2 cup chopped cilantro|1 sliced jalapeño (optional)",
          "Heat oven to 425°F. Rub cod with oil, paprika, cumin and salt on a lined pan. Bake 12 to 16 minutes to 145°F.",
          "Whisk sour cream and lime juice. Toss half the crema with cabbage and cilantro. Reserve the rest for drizzling.",
          "Warm tortillas on a dry griddle and wrap in a clean towel. Break fish into large flakes.",
          "Fill each tortilla with slaw and fish. Spoon on remaining crema and offer jalapeño slices separately."),
    _meal("Turkey apple and brie panini", "Honey mustard and peppery arugula", 25,
          "16 slices country bread|1 1/2 lb sliced roast turkey|1 lb sliced brie|3 thinly sliced apples|"
          "3 cups arugula|3 tbsp honey|3 tbsp Dijon mustard|4 tbsp softened butter",
          "Heat oven to 425°F. Mix honey and mustard. Butter one side of each bread slice and spread honey mustard on the other.",
          "Layer turkey, apple, brie and arugula between slices, butter facing out. Arrange on a sheet pan.",
          "Cover with parchment and press a second sheet pan on top. Bake 10 minutes. Remove the top pan and parchment carefully.",
          "Bake 3 to 5 minutes longer until bread is crisp and brie melts. Slice diagonally."),
    _meal("Crispy Buffalo cauliflower wraps", "Cool ranch and carrot crunch", 35,
          "2 1/2 lb frozen breaded cauliflower bites|1/2 cup mild Buffalo sauce|8 burrito-size tortillas|"
          "1 cup ranch dressing|1 shredded romaine heart|2 cups shredded carrots|1 cup shredded cheddar|"
          "2 tbsp extra hot sauce (optional)",
          "Spread cauliflower on two pans. Bake as directed until crisp, rotating the pans halfway through.",
          "Toss hot cauliflower lightly with Buffalo sauce. Warm tortillas in a dry skillet to make them pliable.",
          "Spread each tortilla with ranch. Layer romaine, carrots, cheese and cauliflower along the bottom third.",
          "Fold in both sides and roll tightly. Slice in half and serve immediately with extra hot sauce on the side."),
    _meal("Chicken Caesar wraps", "Lemony romaine and Parmesan crunch", 20,
          "6 cups diced cooked chicken|3 chopped romaine hearts|1 cup Caesar dressing|1 lemon|"
          "1 cup shaved Parmesan|2 cups garlic croutons|8 burrito-size tortillas|1/2 tsp black pepper",
          "Pat washed lettuce dry. Crush croutons lightly in a sealed bag so they fit neatly into wraps.",
          "Whisk Caesar dressing with lemon juice and pepper. Toss chicken with half the dressing and romaine with the rest.",
          "Layer lettuce, chicken, Parmesan and crushed croutons on warm tortillas. Leave a 2-inch border around the filling.",
          "Fold the edges in and roll snugly. Place seam side down for a minute before slicing each wrap in half."),
    _meal("Tomato basil grilled cheese", "Silky tomato soup", 30,
          "16 slices sourdough|1 lb sliced cheddar|2 thinly sliced tomatoes|1 cup basil leaves|"
          "4 tbsp softened butter|2 tbsp olive oil|1 diced onion|2 cans (28 oz each) crushed tomatoes|"
          "2 cups vegetable broth|1/2 cup cream|1 tsp salt",
          "Heat oven to 425°F. Soften onion in oil in a soup pot for 6 minutes. Add crushed tomatoes, broth and salt. Simmer 15 minutes.",
          "Pat tomato slices dry. Layer cheese, tomato and half the basil between bread slices. Butter the outsides and arrange on a sheet pan.",
          "Bake 6 minutes, flip and bake 5 minutes more until browned and melty.",
          "Take soup off heat. Add cream and remaining basil, then purée with an immersion blender. Serve with sandwich halves for dipping."),
    _meal("Gulf shrimp po'boys", "Pickles and lemon remoulade", 30,
          "2 1/2 lb frozen breaded shrimp|8 split French rolls|1 cup mayonnaise|2 tbsp Creole mustard|"
          "2 tbsp lemon juice|1 tsp smoked paprika|4 cups shredded lettuce|3 sliced tomatoes|"
          "1 cup dill pickle chips|2 tbsp hot sauce (optional)",
          "Bake shrimp as directed on two sheet pans until crisp and fully cooked. Toast split rolls in the oven for the final 3 minutes.",
          "Stir mayonnaise, mustard, lemon juice and paprika together. Add hot sauce to individual portions if desired.",
          "Spread remoulade on both sides of each roll. Layer shredded lettuce, tomato, pickle chips and hot shrimp. Close and serve immediately."),
    _meal("BBQ mushroom sliders", "Tangy vinegar slaw", 30,
          "2 1/2 lb portobello mushrooms|3 tbsp olive oil|1 sliced onion|1 cup mild barbecue sauce|"
          "1 lb shredded coleslaw mix|3 tbsp cider vinegar|1 tbsp honey|1/2 tsp salt|16 slider rolls|"
          "1/4 cup pickled jalapeños (optional)",
          "Whisk vinegar, honey, salt and 1 tbsp oil. Toss with slaw and let stand while the mushrooms cook.",
          "Shred mushroom caps with a fork or slice thinly. Divide mushrooms, onion and remaining oil between two hot skillets.",
          "Cook over medium-high heat until moisture evaporates and edges brown, about 12 minutes. Add barbecue sauce and simmer until sticky.",
          "Toast split rolls cut side down. Pile mushrooms and drained slaw inside. Serve two sliders each with optional jalapeños."),
    _meal("Spinach and feta quesadillas", "Dill yogurt dip", 25,
          "16 medium flour tortillas|2 packages (10 oz each) frozen spinach, thawed|1 1/2 cups crumbled feta|"
          "3 cups shredded mozzarella|4 sliced scallions|2 tbsp olive oil|1 1/2 cups Greek yogurt|"
          "1/4 cup chopped dill|2 tbsp lemon juice|1 tsp chili flakes (optional)",
          "Heat oven to 425°F. Squeeze spinach dry in a clean towel. Mix with feta, mozzarella and scallions.",
          "Arrange eight tortillas on two lightly oiled pans. Divide filling evenly, cover with remaining tortillas and brush tops with the rest of the oil.",
          "Bake 10 to 12 minutes, turning once, until golden. Meanwhile mix yogurt, dill and lemon juice.",
          "Cut quesadillas into wedges. Serve with the yogurt dip and optional chili flakes."),
    _meal("Chicken salad croissants", "Red grapes, celery and almonds", 20,
          "6 cups diced chilled cooked chicken|2 cups quartered red grapes|4 finely diced celery stalks|"
          "3/4 cup sliced toasted almonds|3/4 cup mayonnaise|1/2 cup plain Greek yogurt|2 tbsp Dijon mustard|"
          "2 tbsp lemon juice|8 large croissants|8 lettuce leaves",
          "Whisk mayonnaise, yogurt, mustard and lemon juice in a wide bowl.",
          "Fold in chicken, grapes and celery. Chill while you split the croissants and pat the lettuce dry.",
          "Fold almonds into the salad just before serving. Line each croissant with lettuce and spoon on a generous scoop of chicken salad."),
    _meal("Thai basil chicken lettuce cups", "Jasmine rice and lime", 30,
          "2 lb ground chicken|2 tbsp vegetable oil|5 minced garlic cloves|2 diced red bell peppers|"
          "3 tbsp soy sauce|3 tbsp oyster sauce|1 tbsp brown sugar|2 cups Thai basil leaves|"
          "24 butter lettuce leaves|6 cups hot cooked jasmine rice|2 limes in wedges|2 tbsp sambal (optional)",
          "Whisk soy sauce, oyster sauce and sugar with 1/4 cup water. Wash and thoroughly dry the lettuce cups.",
          "Divide oil, chicken and peppers between two skillets over medium-high heat. Crumble meat as it browns and cook to 165°F.",
          "Add garlic for 30 seconds. Divide sauce between pans and cook until it clings to the chicken. Fold in basil off heat.",
          "Spoon rice and chicken into lettuce leaves. Serve three cups each with lime and optional sambal."),
    _meal("Pressed Cuban sandwiches", "Garlic pork, Swiss and dill pickles", 25,
          "8 split Cuban bread rolls|1 lb sliced cooked ham|1 lb sliced garlic roast pork|"
          "16 slices Swiss cheese|24 lengthwise dill pickle slices|1/3 cup yellow mustard|4 tbsp softened butter",
          "Heat oven to 425°F. Blot pickle slices dry. Spread mustard on the cut sides of each roll.",
          "Layer Swiss, pork, ham, pickles and another slice of Swiss inside each roll. Butter the outsides.",
          "Arrange rolls on a baking sheet. Cover with parchment, press a second sheet pan firmly on top and bake for 12 to 15 minutes.",
          "Remove top pan carefully. Check the cheese has melted and the crust is crisp. Slice sandwiches on the diagonal."),
    _meal("Beef gyro pitas", "Garlic tzatziki and tomato salad", 25,
          "2 lb fully cooked beef gyro strips|8 large Greek pitas|2 cucumbers|2 cups plain Greek yogurt|"
          "2 minced garlic cloves|3 tbsp lemon juice|2 tbsp chopped dill|4 diced tomatoes|"
          "1 thinly sliced red onion|2 tbsp olive oil|2 tbsp harissa (optional)",
          "Grate one cucumber and squeeze it dry. Stir into yogurt with garlic, dill and 2 tbsp lemon juice.",
          "Dice remaining cucumber and toss with tomatoes, onion, oil and the last tablespoon of lemon juice.",
          "Brown gyro strips in a large skillet in batches as directed. Warm pitas briefly in the empty pan.",
          "Spread tzatziki on pitas, add beef and salad, then fold around the filling. Offer harissa separately."),
    _meal("Golden salmon cakes", "Lemon dill sauce and greens", 35,
          "4 cans (14.75 oz each) salmon, drained and flaked|2 cups panko|3 beaten eggs|4 sliced scallions|"
          "2 tbsp Dijon mustard|1/3 cup mayonnaise|1/4 cup vegetable oil|1 1/2 cups plain Greek yogurt|"
          "1/3 cup chopped dill|2 lemons|8 cups mixed greens",
          "Combine salmon, 1 cup panko, eggs, scallions, mustard, mayonnaise and zest of one lemon. Shape into 16 patties about 1/2 inch thick.",
          "Press both sides into remaining crumbs. Heat oil over medium heat in two large skillets.",
          "Cook patties in batches for 4 to 5 minutes per side until golden and centers reach 160°F.",
          "Mix yogurt with dill and juice of one lemon. Serve two cakes each over greens with the sauce and wedges of the second lemon."),
    _meal("Mushroom Swiss burgers", "Caramelized onions and Dijon mayo", 35,
          "2 1/2 lb ground beef|1 tsp salt|1 tsp black pepper|1 lb sliced mushrooms|2 thinly sliced onions|"
          "3 tbsp butter|8 slices Swiss cheese|8 hamburger buns|1/2 cup mayonnaise|2 tbsp Dijon mustard",
          "Melt butter in a broad skillet over medium heat. Soften onions for 10 minutes. Add mushrooms and cook 10 minutes more until browned.",
          "Meanwhile shape beef into eight patties, indent centers slightly and season both sides with salt and pepper.",
          "Cook on a hot griddle for about 5 minutes per side to 160°F. Lay Swiss on each patty and cover briefly to melt.",
          "Toast buns. Mix mustard and mayo, spread on buns and stack with cheeseburgers and mushroom onions."),
    _meal("Sweet potato and black bean tostadas", "Avocado and lime crema", 35,
          "2 lb sweet potatoes, diced 1/2 inch|2 tbsp olive oil|2 tsp cumin|1 tsp salt|"
          "3 cans (15 oz each) black beans, drained|16 corn tostada shells|3 sliced avocados|"
          "1 cup sour cream|3 tbsp lime juice|1/2 cup chopped cilantro|1/4 cup pickled jalapeños (optional)",
          "Heat oven to 450°F. Toss potatoes with oil, cumin and salt. Roast in a single layer for 22 to 25 minutes, turning once.",
          "Warm beans in a saucepan with 1/2 cup water for 6 minutes. Mash coarsely until spreadable. Stir lime juice into sour cream.",
          "Spread beans over the tostadas. Pile on roasted sweet potatoes and avocado, drizzle with crema and add cilantro.",
          "Serve two tostadas each right away for maximum crunch. Offer jalapeños separately."),
    _meal("Margherita naan flatbreads", "Fresh mozzarella and basil", 25,
          "8 individual naan breads|1 cup crushed tomatoes|2 minced garlic cloves|1/2 tsp salt|"
          "1 lb thinly sliced fresh mozzarella|1 pint halved cherry tomatoes|2 tbsp olive oil|"
          "1 cup basil leaves|2 tbsp balsamic glaze|1 tsp chili flakes (optional)",
          "Heat oven to 450°F. Arrange naan on two baking sheets. Pat mozzarella dry. Stir garlic and salt into crushed tomatoes.",
          "Spread 2 tbsp sauce on each naan. Add cheese and cherry tomatoes cut side up. Drizzle with oil.",
          "Bake 9 to 12 minutes, swapping pans halfway, until the edges crisp and cheese bubbles.",
          "Tear basil over the hot flatbreads. Finish with balsamic glaze and optional chili flakes."),
    _meal("Pesto caprese baguettes", "Tomatoes, mozzarella and balsamic greens", 20,
          "2 large baguettes|3/4 cup basil pesto|1 1/2 lb sliced fresh mozzarella|5 large ripe tomatoes|"
          "5 oz baby arugula|2 tbsp balsamic vinegar|2 tbsp olive oil|1/2 tsp salt|1/2 tsp black pepper",
          "Cut each baguette into four sections. Split lengthwise and toast cut side up in a 400°F oven for 5 minutes.",
          "Slice tomatoes, season with salt and pepper and let drain on a plate. Pat mozzarella dry.",
          "Whisk balsamic vinegar with oil. Toss lightly through arugula.",
          "Spread pesto on toasted bread. Layer with tomato, mozzarella and dressed arugula. Serve any extra greens alongside."),
)


# 64–80
_BAKES = (
    _meal("Chicken biscuit pot pie", "Peas, carrots and thyme gravy", 50,
          "5 cups shredded rotisserie chicken|1 diced onion|5 tbsp butter|1/3 cup flour|"
          "3 cups low-sodium chicken broth|1 cup milk|1 tsp dried thyme|1/2 tsp salt|"
          "4 cups thawed mixed peas and carrots|8 large refrigerated biscuits",
          "Heat oven to 400°F. Melt butter in a large pot and soften onion over medium heat for 6 minutes. Stir in flour and thyme for 1 minute.",
          "Gradually whisk in broth and milk. Simmer until thick. Add chicken, vegetables and salt. Warm to a gentle bubble.",
          "Pour hot filling into a deep 9-by-13-inch dish. Split each biscuit horizontally and lay the thin halves over the top with a little space between.",
          "Bake 22 to 28 minutes until biscuit bottoms are cooked through and filling reaches 165°F. Rest 5 minutes before scooping."),
    _meal("Beef cottage pie", "Golden mashed potato peaks", 60,
          "3 lb peeled potatoes, cubed|4 tbsp butter|3/4 cup warm milk|1 1/2 tsp salt|2 lb ground beef|"
          "1 diced onion|3 cups thawed peas and carrots|3 tbsp tomato paste|2 tbsp flour|"
          "1 1/2 cups beef broth|2 tbsp Worcestershire sauce|1 tsp dried thyme",
          "Heat oven to 425°F. Cover potatoes with water and boil until fork tender, about 15 minutes. Drain and mash with butter, milk and 1 tsp salt.",
          "Meanwhile brown beef and onion in a Dutch oven, breaking up meat until it reaches 160°F. Drain excess fat. Cook tomato paste and flour in the beef for 1 minute.",
          "Add broth, Worcestershire, thyme, vegetables and remaining salt. Simmer 6 minutes. Spread in a deep 9-by-13-inch dish.",
          "Spoon potatoes over the beef and rake with a fork. Bake 20 to 25 minutes to 165°F in the center and golden ridges on top. Rest 5 minutes."),
    _meal("Turkey and rice stuffed peppers", "Melted Monterey Jack and salsa", 50,
          "8 large red bell peppers|2 tbsp olive oil|2 lb ground turkey|1 diced onion|"
          "2 tsp cumin|2 tsp smoked paprika|4 cups cooked rice|2 cups mild salsa|"
          "2 cups shredded Monterey Jack|1/2 cup chopped cilantro|1/4 cup sliced jalapeños (optional)",
          "Heat oven to 400°F. Halve peppers lengthwise, remove seeds and rub with half the oil. Roast cut side down on two pans for 15 minutes.",
          "Brown turkey and onion in remaining oil in a wide pot until turkey reaches 165°F. Add cumin and paprika for 30 seconds.",
          "Fold in cooked rice and salsa. Warm throughout. Turn peppers upright and heap filling into the halves. Sprinkle with cheese.",
          "Bake 15 to 20 minutes until tender and filling reaches 165°F. Serve two halves each with cilantro and optional jalapeños."),
    _meal("Sausage and shrimp jambalaya", "Creole rice and scallions", 55,
          "1 lb fully cooked smoked sausage, sliced|1 1/2 lb peeled deveined shrimp|2 tbsp vegetable oil|"
          "1 diced onion|2 diced bell peppers|3 diced celery stalks|4 minced garlic cloves|"
          "2 tbsp mild salt-free Creole seasoning|1 tsp salt|3 cups long-grain white rice|"
          "1 can (14 oz) diced tomatoes|5 cups low-sodium chicken broth|4 sliced scallions|2 tbsp hot sauce (optional)",
          "Brown sausage in oil in a heavy 8-quart pot over medium-high heat for 5 minutes. Add onion, peppers and celery. Soften for 7 minutes.",
          "Stir in garlic, seasoning, salt and rice for a minute. Add tomatoes with juice and broth. Bring to a boil, cover tightly and reduce heat to low.",
          "Cook 18 minutes. Scatter shrimp over rice and cover again. Cook another 6 to 8 minutes until shrimp are opaque and rice is tender.",
          "Rest covered off heat for 5 minutes. Fluff gently, add scallions and offer hot sauce separately."),
    _meal("Loaded potato leek soup", "Crispy bacon, cheddar and chives", 50,
          "12 diced bacon strips|4 large leeks|3 lb peeled russet potatoes, diced|8 cups chicken broth|"
          "1 cup half-and-half|1/2 tsp black pepper|2 cups shredded cheddar|1/2 cup chopped chives|"
          "1 cup sour cream|1 baguette",
          "Slice white and light green parts of leeks. Swish in a large bowl of water and lift out to leave grit behind.",
          "Crisp bacon in a soup pot over medium heat. Lift onto a paper towel. Leave 3 tbsp drippings and soften leeks for 8 minutes.",
          "Add potatoes and broth. Bring to a boil, then simmer 20 minutes until soft. Mash some potatoes against the pot to thicken the soup.",
          "Stir in half-and-half and pepper and warm gently. Top each bowl with cheddar, chives, sour cream and bacon. Serve with torn baguette."),
    _meal("Lemon rosemary roast chicken", "Crisp garlic potatoes and pan juices", 55,
          "8 bone-in skin-on chicken thighs|3 lb baby potatoes, halved|1/4 cup olive oil|"
          "2 tbsp chopped rosemary|6 minced garlic cloves|2 lemons|2 tsp salt|1 tsp black pepper",
          "Heat oven to 425°F. Whisk oil with rosemary, garlic, zest of both lemons, salt and pepper. Toss potatoes with half the mixture and split between two roasting pans.",
          "Pat chicken dry. Rub with remaining rosemary oil, including under the skin. Nestle thighs skin side up among potatoes. Cut one lemon into wedges and add to pans.",
          "Roast 35 to 45 minutes, swapping pans halfway, until potatoes are tender and chicken reaches 165°F away from the bone.",
          "Let rest 5 minutes. Squeeze the remaining lemon into the hot pan juices and spoon around the chicken to keep the skin crisp."),
    _meal("Oven-crisp eggplant Parmesan", "Basil marinara and mozzarella", 60,
          "3 lb eggplant|3 eggs|2 1/2 cups panko|1 cup grated Parmesan|1 tsp salt|"
          "2 tsp Italian seasoning|1/4 cup olive oil|1 jar (24 oz) marinara|3 cups shredded mozzarella|1/2 cup basil leaves|1 loaf Italian bread",
          "Heat oven to 425°F. Slice eggplant into 1/2-inch rounds. Beat eggs in a shallow bowl. Combine panko, Parmesan, salt and seasoning in another.",
          "Dip eggplant in egg, then crumbs. Arrange on two oiled sheet pans. Drizzle remaining oil over rounds and bake 25 minutes, flipping halfway.",
          "Warm marinara in a saucepan. Spoon onto each tender slice, keeping a crispy edge. Sprinkle with mozzarella.",
          "Bake 8 to 10 minutes until cheese bubbles and centers reach 165°F. Stack on plates with torn basil. Serve with bread and extra warm sauce."),
    _meal("Beef chili cornbread bake", "Cheddar crust and sour cream", 55,
          "2 lb lean ground beef|1 diced onion|1 diced green pepper|2 tbsp mild chili powder|"
          "2 tsp cumin|1 can (28 oz) crushed tomatoes|2 cans (15 oz each) kidney beans, drained|"
          "2 boxes (8.5 oz each) corn muffin mix|2 eggs|2/3 cup milk|1 cup shredded cheddar|"
          "1 cup sour cream|1/4 cup sliced pickled jalapeños (optional)",
          "Heat oven to 400°F. Brown beef, onion and pepper in a large pot, crumbling until beef reaches 160°F. Drain excess fat.",
          "Stir in chili powder, cumin, tomatoes and beans. Simmer uncovered 10 minutes. Divide hot chili between two 9-by-13-inch baking dishes.",
          "Stir corn muffin mix, eggs, milk and cheddar just until combined. Drop small spoonfuls evenly over both dishes.",
          "Bake 20 to 25 minutes until a toothpick comes out of the bread clean and filling reaches 165°F. Serve with sour cream and optional jalapeños."),
    _meal("Chicken and wild rice bake", "Creamy mushrooms and toasted crumbs", 55,
          "5 cups cooked wild rice blend|5 cups shredded rotisserie chicken|1 lb sliced mushrooms|"
          "1 diced onion|6 tbsp butter|1/4 cup flour|2 cups chicken broth|1 cup milk|"
          "1 tsp dried thyme|1 tsp salt|1 1/2 cups panko|1/2 cup grated Parmesan",
          "Heat oven to 400°F. Melt 4 tbsp butter in a large pot. Brown mushrooms and onion for 9 minutes. Stir in flour and thyme for 1 minute.",
          "Gradually add broth and milk, stirring until thickened. Stir in rice, chicken and salt. Transfer to a deep 9-by-13-inch baking dish.",
          "Melt remaining butter and toss with panko and Parmesan. Scatter over the rice.",
          "Bake uncovered 25 to 30 minutes until golden and the center reaches 165°F. Let the sauce settle for 5 minutes before serving."),
    _meal("Roasted kielbasa and apples", "Caraway cabbage and mustard potatoes", 50,
          "2 lb fully cooked kielbasa|2 lb small potatoes, quartered|1 small green cabbage|"
          "3 firm apples|1/4 cup olive oil|3 tbsp whole-grain mustard|2 tbsp cider vinegar|1 tsp caraway seeds|1 tsp salt",
          "Heat oven to 425°F. Whisk oil, mustard, vinegar, caraway and salt. Toss potatoes with half the dressing and roast on two sheet pans for 15 minutes.",
          "Cut cabbage into thin wedges, core apples and cut into eighths. Slice kielbasa diagonally into thick coins.",
          "Turn potatoes. Toss cabbage and apples with remaining dressing. Spread among potatoes and scatter sausage over the pans.",
          "Roast 20 to 25 minutes more, swapping pans once, until cabbage edges brown, potatoes soften and sausage is hot throughout."),
    _meal("Beef tortilla stack bake", "Red enchilada sauce and avocado", 50,
          "2 lb lean ground beef|1 chopped onion|2 tsp cumin|1 tbsp mild chili powder|"
          "1 can (15 oz) black beans, drained|2 cups thawed corn|3 cups mild red enchilada sauce|"
          "18 small corn tortillas|3 cups shredded cheddar|2 sliced avocados|1 lime cut into wedges|2 tbsp hot sauce (optional)",
          "Heat oven to 400°F. Brown beef and onion in a large skillet until beef reaches 160°F. Drain excess fat. Add cumin, chili powder, beans, corn and 1 cup sauce.",
          "Spread 1/2 cup sauce in a deep 9-by-13-inch dish. Lay down six tortillas, trimming to fit. Add half the filling and 1 cup cheese. Repeat.",
          "Top with the last six tortillas, remaining sauce and cheese. Bake 25 minutes until bubbling and the center reaches 165°F.",
          "Rest 5 minutes. Cut into eight squares and finish with avocado and lime. Set out hot sauce separately."),
    _meal("Maple mustard pork tenderloin", "Roasted carrots and green beans", 50,
          "2 pork tenderloins (1 1/4 lb each)|2 lb carrots, cut into thin batons|1 1/2 lb trimmed green beans|"
          "3 tbsp olive oil|1 1/2 tsp salt|1/2 tsp black pepper|1/4 cup maple syrup|3 tbsp Dijon mustard|"
          "2 tbsp cider vinegar|3 minced garlic cloves",
          "Heat oven to 425°F. Toss carrots with 1 tbsp oil and 1/2 tsp salt. Start roasting on a wide sheet pan for 10 minutes.",
          "Whisk syrup, mustard, vinegar and garlic. Reserve half for serving. Rub pork with 1 tbsp oil, pepper and 1/2 tsp salt. Brush with remaining glaze on a separate pan.",
          "Roast pork 20 to 25 minutes to 145°F. During the final 15 minutes, toss beans with remaining oil and salt and roast alongside carrots.",
          "Rest pork for 5 minutes before slicing across the grain. Drizzle with reserved glaze and serve with the caramelized vegetables."),
    _meal("White chicken chili", "Avocado, tortilla chips and lime", 45,
          "2 lb shredded rotisserie chicken|3 cans (15 oz each) white beans, drained|2 tbsp olive oil|"
          "1 diced onion|4 minced garlic cloves|2 tsp cumin|1 tsp dried oregano|2 cans (4 oz each) mild diced green chiles|"
          "6 cups chicken broth|2 cups frozen corn|2 limes|2 diced avocados|8 oz tortilla chips|1 sliced jalapeño (optional)",
          "Mash one can of beans with a cup of broth. In a large pot over medium heat, soften onion in oil for 7 minutes. Add garlic, cumin and oregano for 30 seconds.",
          "Stir in green chiles, mashed and whole beans, remaining broth and corn. Simmer uncovered for 20 minutes, stirring occasionally.",
          "Add chicken and simmer until it reaches 165°F. Squeeze in lime juice off heat.",
          "Ladle into bowls. Top with avocado, crushed tortilla chips and jalapeño slices for those who want them."),
    _meal("Spinach and feta phyllo pie", "Dill, scallions and lemon", 60,
          "3 packages (10 oz each) chopped frozen spinach, thawed|1 lb crumbled feta|1 cup ricotta|4 eggs|"
          "6 sliced scallions|1/2 cup chopped dill|1 lemon|16 thawed phyllo sheets (9 by 14 inches)|1/2 cup olive oil",
          "Heat oven to 400°F. Squeeze spinach very dry. Mix with feta, ricotta, beaten eggs, scallions, dill and grated lemon zest.",
          "Brush a 9-by-13-inch dish with oil. Keep unused phyllo covered with a barely damp towel. Layer eight sheets in the dish, brushing each lightly with oil.",
          "Spread filling evenly over pastry. Top with remaining eight sheets, oiling each. Tuck in edges and score just the top pastry into eight portions.",
          "Bake 35 to 40 minutes until crisp and the center reaches 165°F. Rest 5 minutes and serve with lemon wedges."),
    _meal("Mediterranean baked cod", "Tomatoes, olives and sliced potatoes", 50,
          "8 cod fillets (5 oz each)|2 1/2 lb yellow potatoes, sliced 1/4 inch thick|1/3 cup olive oil|"
          "1 tsp salt|2 pints cherry tomatoes|1 cup pitted Kalamata olives|5 sliced garlic cloves|"
          "2 tsp dried oregano|2 lemons|1/2 cup chopped parsley|1 tsp chili flakes (optional)",
          "Heat oven to 425°F. Toss potatoes with half the oil and salt. Spread in a single layer on two sheet pans. Roast for 22 minutes.",
          "Halve tomatoes and toss with olives, garlic, oregano, remaining oil and juice of one lemon. Pat cod dry.",
          "Turn potatoes, lay cod over them and spoon tomato mixture around and over the fillets. Roast 12 to 16 minutes until fish reaches 145°F.",
          "Scatter parsley on top. Cut remaining lemon into wedges and serve with optional chili flakes."),
    _meal("Red lentil and tomato soup", "Cilantro yogurt and warm pita", 45,
          "3 cups dried red lentils|3 tbsp olive oil|2 diced onions|4 minced garlic cloves|2 tbsp grated ginger|"
          "2 tsp cumin|1 tsp turmeric|1 can (28 oz) crushed tomatoes|10 cups vegetable broth|"
          "1 lemon|1 1/2 cups plain yogurt|1/2 cup chopped cilantro|8 pitas|2 tbsp chili oil (optional)",
          "Rinse lentils well. In an 8-quart pot, cook onions in oil over medium heat for 7 minutes. Stir in garlic, ginger, cumin and turmeric for 1 minute.",
          "Add lentils, tomatoes and broth. Bring to a boil, reduce heat and simmer 25 minutes, stirring often, until lentils break down.",
          "Whisk half the lemon juice into yogurt with the cilantro. Warm pita in a dry skillet and cut into wedges.",
          "Stir remaining lemon juice into the soup. Swirl a spoonful of yogurt into each bowl and serve with pita and optional chili oil."),
    _meal("Ham and cheddar hash brown bake", "Broccoli and a crispy potato crust", 55,
          "2 lb thawed shredded hash browns|3 tbsp melted butter|1 tsp garlic powder|"
          "4 cups small broccoli florets|1 lb diced cooked ham|2 cups shredded cheddar|10 eggs|"
          "1 cup milk|1 tbsp Dijon mustard|1/2 tsp black pepper|4 sliced scallions",
          "Heat oven to 425°F. Squeeze potatoes dry, toss with butter and garlic powder and press into a 9-by-13-inch baking dish. Bake for 15 minutes.",
          "Meanwhile steam broccoli 3 minutes and drain well. Whisk eggs, milk, mustard and pepper together.",
          "Scatter broccoli, ham and cheddar over the potato crust. Pour egg mixture evenly over the filling.",
          "Bake 25 to 30 minutes until the center is set and reaches 165°F. Rest 5 minutes, top with scallions and cut into eight squares."),
)


EXTRA = (_BOWLS, _PASTAS, _QUICK, _BAKES)
