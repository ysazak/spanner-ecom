"""Optional Claude features: understand the shopper's question, and explain an execution plan."""
import os
from pathlib import Path
from typing import Literal

import anthropic
from pydantic import BaseModel, Field, ValidationError

from events import EVENTS

MODELS = {"claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-6": "Sonnet 5.6",
          "claude-haiku-5-5": "Haiku 5.5"}

CATEGORIES = Literal[
    "Accessories", "Active", "Blazers & Jackets", "Clothing Sets", "Dresses",
    "Fashion Hoodies & Sweatshirts", "Intimates", "Jeans", "Jumpsuits & Rompers", "Leggings",
    "Maternity", "Outerwear & Coats", "Pants", "Pants & Capris", "Plus", "Shorts", "Skirts",
    "Sleep & Lounge", "Socks", "Socks & Hosiery", "Suits", "Suits & Sport Coats", "Sweaters",
    "Swim", "Tops & Tees", "Underwear"]


class ClaudeError(Exception):
    pass


class SearchIntent(BaseModel):
    meaning: str = Field(description="One short phrase that describes the wanted product, in the "
                                     "style of a product name. Used for vector search.")
    keywords: list[str] = Field(description="2 to 8 single words likely to be in the product name, "
                                            "with useful synonyms. Used for text search.")
    department: Literal["Women", "Men", "Any"]
    categories: list[CATEGORIES] = Field(description="All categories that can hold the wanted "
                                                     "product. Empty if you are not sure, or if the shopper "
                                                     "needs several things for an event.")
    event: Literal[tuple(EVENTS)] | None = Field(description="The event, sport or occasion the shopper "
                                                             "names, if it is in the list.")
    min_price: float | None = Field(description="In USD, only if the shopper gave one.")
    max_price: float | None = Field(description="In USD, only if the shopper gave one.")
    in_stock: bool = Field(description="True only if the shopper asks for products in stock.")


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or (Path.home() / ".config" / "anthropic").is_dir())


def _call(model, method, **kwargs):
    if model not in MODELS:
        raise ClaudeError("Unknown Claude model.")
    if model != "claude-haiku-5-5":  # If a safety check declines, another model answers.
        kwargs.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    try:
        # Needed only for API keys that do not belong to one workspace.
        workspace = os.environ.get("ANTHROPIC_WORKSPACE_ID", "").strip()
        client = anthropic.Anthropic(
            timeout=60, default_headers={"anthropic-workspace-id": workspace} if workspace else None)
        response = getattr(client.beta.messages, method)(
            model=model, max_tokens=8000, output_config={"effort": "low"}, **kwargs)
    except anthropic.AuthenticationError:
        raise ClaudeError("Claude did not accept the API key. Check ANTHROPIC_API_KEY.")
    except anthropic.PermissionDeniedError:
        raise ClaudeError("This API key may not use this Claude model.")
    except anthropic.RateLimitError:
        raise ClaudeError("Claude's rate limit is reached. Wait a moment and try again.")
    except anthropic.APIStatusError as e:
        if "anthropic-workspace-id" in str(e.message):
            raise ClaudeError("This Claude API key needs a workspace. Set ANTHROPIC_WORKSPACE_ID "
                              "(it starts with wrkspc_), or use a key made in a workspace.")
        raise ClaudeError(f"Claude returned an error ({e.status_code}): {e.message}")
    except anthropic.APIConnectionError:
        raise ClaudeError("Could not connect to Claude.")
    except anthropic.AnthropicError as e:
        raise ClaudeError(f"Claude is not set up: {e}")
    except (ValidationError, ValueError):
        raise ClaudeError("Claude's answer was not in the expected format. Try again.")
    if response.stop_reason != "end_turn":
        raise ClaudeError(f"Claude gave no usable answer ({response.stop_reason}).")
    return response


def understand(question, model):
    response = _call(
        model, "parse", output_format=SearchIntent,
        system="You prepare searches for an online clothing shop. Product names are in English. "
               "Turn the shopper's message into search input. If it is not in English, translate. "
               "Do not add wishes the shopper did not express. Fix spelling mistakes. Put prices and "
               "the department only in their own fields, not in the keywords.",
        messages=[{"role": "user", "content": question}])
    return response.parsed_output


def explain(sql, plan_text, model):
    response = _call(
        model, "create",
        system="You explain Google Cloud Spanner execution plans to a developer who is new to "
               "them. Use simple English and short sentences, at most 180 words, plain text "
               "without Markdown. Say what happens in order, which steps take the most time, and "
               "what text, vector and graph parts do. Times include the steps below. If there is "
               "a clear way to make it faster, say it; if not, say so.",
        messages=[{"role": "user", "content": f"<sql>\n{sql}\n</sql>\n<plan>\n{plan_text}\n</plan>"}])
    return "".join(b.text for b in response.content if b.type == "text")
