"""Events and what shoppers need for them. load_events.py writes this into the graph."""
import re

# id: (name, words in a question, needs). If two events match, the first one is used.
# Need: (title, text that describes the ideal product, women's category, men's category)
EVENTS = {
    "wedding": ("Wedding guest", r"weddings?", [
        ("Main outfit", "elegant formal wedding guest outfit", "Dresses", "Suits & Sport Coats"),
        ("Jacket or shirt", "elegant dressy formal", "Blazers & Jackets", "Tops & Tees"),
        ("Accessory", "elegant formal silk scarf tie clutch", "Accessories", "Accessories"),
        ("Socks or hosiery", "sheer dress socks tights", "Socks & Hosiery", "Socks")]),
    "interview": ("Job interview", r"interviews?|first day at work", [
        ("Suit or jacket", "business suit blazer", "Blazers & Jackets", "Suits & Sport Coats"),
        ("Shirt or blouse", "button down business dress shirt blouse", "Tops & Tees", "Tops & Tees"),
        ("Trousers", "dress pants business trousers", "Pants & Capris", "Pants"),
        ("Accessory", "leather belt", "Accessories", "Accessories")]),
    "ski": ("Ski trip", r"ski|skiing|snowboard(?:ing)?|snow", [
        ("Warm jacket", "waterproof insulated ski snow jacket", "Outerwear & Coats", "Outerwear & Coats"),
        ("Base layer", "thermal long underwear base layer", "Sleep & Lounge", "Underwear"),
        ("Fleece or sweater", "warm fleece wool sweater", "Sweaters", "Sweaters"),
        ("Gloves, hat or scarf", "warm winter gloves beanie scarf", "Accessories", "Accessories"),
        ("Warm socks", "ski wool thermal socks", "Socks & Hosiery", "Socks")]),
    "beach": ("Beach holiday", r"beach|seaside|tropical|pool", [
        ("Swimwear", "swimsuit board shorts", "Swim", "Swim"),
        ("Shorts", "light summer beach shorts", "Shorts", "Shorts"),
        ("Light top", "sleeveless summer tank top", "Tops & Tees", "Tops & Tees"),
        ("Hat or sunglasses", "sun hat sunglasses", "Accessories", "Accessories")]),
    "running": ("Running", r"running|jogging|marathon", [
        ("Running top", "running shirt moisture wicking", "Active", "Active"),
        ("Running shorts", "running shorts", "Shorts", "Shorts"),
        ("Running socks", "running athletic socks", "Socks & Hosiery", "Socks"),
        ("Sports underwear", "sports bra athletic compression brief", "Intimates", "Underwear")]),
    "gym": ("Gym workout", r"gym|workouts?|fitness", [
        ("Workout clothes", "gym training workout", "Active", "Active"),
        ("Hoodie", "zip hoodie sweatshirt", "Fashion Hoodies & Sweatshirts", "Fashion Hoodies & Sweatshirts"),
        ("Sports underwear", "sports bra athletic compression brief", "Intimates", "Underwear"),
        ("Sports socks", "athletic crew socks", "Socks & Hosiery", "Socks")]),
    "yoga": ("Yoga", r"yoga|pilates", [
        ("Yoga clothes", "yoga pants top", "Active", "Active"),
        ("Leggings or loose pants", "stretch yoga leggings", "Leggings", "Pants"),
        ("Light top", "soft cotton tank top", "Tops & Tees", "Tops & Tees")]),
    "hiking": ("Hiking and camping", r"hiking|hikes?|camping|trekking|outdoors?", [
        ("Rain or wind jacket", "waterproof rain shell windbreaker", "Outerwear & Coats", "Outerwear & Coats"),
        ("Outdoor trousers", "hiking cargo convertible pants", "Pants & Capris", "Pants"),
        ("Fleece or sweater", "fleece pullover", "Fashion Hoodies & Sweatshirts", "Fashion Hoodies & Sweatshirts"),
        ("Hiking socks", "hiking wool outdoor socks", "Socks & Hosiery", "Socks"),
        ("Hat or gloves", "outdoor hat gloves", "Accessories", "Accessories")]),
    "party": ("Party", r"party|parties|night out|clubbing|date night", [
        ("Main outfit", "cocktail party sequin going out", "Dresses", "Tops & Tees"),
        ("Jacket", "stylish leather jacket blazer", "Blazers & Jackets", "Suits & Sport Coats"),
        ("Jeans", "slim skinny dark jeans", "Jeans", "Jeans"),
        ("Accessory", "statement fashion accessory", "Accessories", "Accessories")]),
    "home": ("Cosy night at home", r"night in|at home|movie night|sleepover", [
        ("Pajamas or robe", "soft cozy pajama set robe", "Sleep & Lounge", "Sleep & Lounge"),
        ("Hoodie", "soft comfortable hoodie", "Fashion Hoodies & Sweatshirts", "Fashion Hoodies & Sweatshirts"),
        ("Warm socks", "cozy fuzzy slipper socks", "Socks & Hosiery", "Socks")]),
}


def find(text):
    """The first event named in the text, or None."""
    return next((e for e, (_, words, _) in EVENTS.items()
                 if re.search(rf"\b(?:{words})\b", text.lower())), None)
