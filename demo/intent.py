"""Reads filters from a plain question with simple rules: price, department, product type, stock, event.

Example: "warm red coat for women under 50 dolar" gives the words "warm red coat",
the department Women, the coat and jacket categories, and a maximum price of 50.
"""
import re
from difflib import SequenceMatcher

import events

NUM = r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:\$|usd\b|dollars\b)?"
MONEY = r"(?:\$\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(?:\$|usd\b|dollars\b))"
WOMEN = r"\b(?:women|woman|womens|ladies|lady|female|girls?|wife|mom|mother|girlfriend|her)\b"
MEN = r"\b(?:men|man|mens|male|guys?|boys?|husband|dad|father|boyfriend|him)\b"
# Product words -> categories, without the department. "Coat" and "jacket" share their categories.
TYPES = {
    r"coats?|jackets?|parkas?|outerwear|blazers?": ["Outerwear & Coats", "Blazers & Jackets"],
    r"jeans?": ["Jeans"],
    r"dress|dresses|gowns?": ["Dresses"],
    r"skirts?": ["Skirts"],
    r"leggings?": ["Leggings"],
    r"socks?|stockings?|tights": ["Socks", "Socks & Hosiery"],
    r"hoodies?|sweatshirts?": ["Fashion Hoodies & Sweatshirts"],
    r"sweaters?|cardigans?|pullovers?": ["Sweaters"],
    r"swimsuits?|bikinis?|swimwear|swim": ["Swim"],
    r"pajamas?|pyjamas?|nightgowns?|robes?": ["Sleep & Lounge"],
    r"gloves?|scarf|scarves|belts?|hats?|sunglasses|wallets?": ["Accessories"],
    r"shorts": ["Shorts"],
    r"pants|trousers|chinos?": ["Pants", "Pants & Capris"],
}


def categories(text):
    """The categories for the product in the text. Empty if it names no type, or more than one."""
    found = [names for words, names in TYPES.items() if re.search(rf"\b(?:{words})\b", text)]
    return found[0] if len(found) == 1 else []


def _number(text):
    return float(text.replace(",", ""))


def _fix_currency(text):
    """Changes misspelled currency words (dolar, dollers) to 'dollars'."""
    def fix(m):
        word = m.group(0)
        close = SequenceMatcher(None, word, "dollars").ratio() >= 0.8 or word in ("dolar", "bucks")
        return "dollars" if close else word
    return re.sub(r"\b[a-z]{4,8}\b", fix, text)


def read(question):
    text = _fix_currency(question.lower().replace("’", "'").replace("'s", ""))
    found = {"min_price": None, "max_price": None}

    def take(pattern, use):
        nonlocal text
        m = re.search(pattern, text)
        if m:
            use([_number(g) for g in m.groups() if g])
            text = text[:m.start()] + " " + text[m.end():]
        return bool(m)

    def between(n):
        found["min_price"], found["max_price"] = min(n), max(n)

    def around(n):
        found["min_price"], found["max_price"] = round(n[0] * 0.8, 2), round(n[0] * 1.2, 2)

    def at_most(n):
        found["max_price"] = n[0]

    def at_least(n):
        found["min_price"] = n[0]

    if not (take(rf"\b(?:between|from)\s+{NUM}\s*(?:and|to|-)\s*{NUM}", between)
            or take(rf"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:-|to)\s*{MONEY}", between)
            or take(rf"\b(?:around|about|approximately)\s+{MONEY}", around)):
        take(rf"(?:\b(?:under|below|less than|cheaper than|lower than|up to|at most|no more than|"
             rf"not more than|maximum|max|within)\b(?:\s+(?:of|price))?|<=?)\s*{NUM}", at_most)
        # "women over 50" is an age, so after a person a currency is needed.
        take(rf"(?<!women )(?<!woman )(?<!men )(?<!man )(?<!ladies )"
             rf"(?:\b(?:over|above|more than|at least|minimum|min|starting at)\b|>=?)\s*{NUM}", at_least)
        if found["min_price"] is None:
            take(rf"\b(?:over|above|more than)\s+{MONEY}", at_least)
        if found["min_price"] is None and found["max_price"] is None:
            take(rf"(?:\bfor\s+)?{MONEY}", at_most)

    in_stock = bool(re.search(r"\b(?:in stock|available)\b", text))
    text = re.sub(r"\b(?:in stock|available)\b", " ", text)
    women, men = bool(re.search(WOMEN, text)), bool(re.search(MEN, text))
    department = "Any" if women == men else "Women" if women else "Men"
    meaning = re.sub(r"\s+", " ", text).strip(" ,.;:?!-")
    words = meaning if department == "Any" else re.sub(WOMEN if women else MEN, " ", meaning)
    return {"meaning": meaning, "keywords": re.findall(r"\w+", words), "department": department,
            "in_stock": in_stock, "categories": categories(meaning),
            "event": events.find(meaning), **found}
