"""Local, conservative text matching for budget versus actual spending."""
import re
import unicodedata

STOP_WORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to", "with", "buy", "bought", "purchase", "purchased", "new", "money", "payment", "paid", "pay", "spend", "spent"}
SPELLING_VARIANTS = {
    "colour": "color", "colours": "color", "clothes": "clothing",
    "groceries": "grocery", "restaurants": "restaurant", "books": "book",
    "movies": "movie", "travelling": "travel", "traveling": "travel",
    "shoes": "shoe", "transporation": "transportation",
    "transpotation": "transportation", "transportations": "transportation",
}

def normalize_token(token):
    token = SPELLING_VARIANTS.get(token, token)
    # Simple local singularization handles common plural endings (fees -> fee,
    # books -> book) without merging unrelated words such as "gas" and "gase".
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    return token

def normalize_text(value):
    # Preserve Myanmar and other Unicode scripts; ASCII transliteration drops
    # those category names entirely and prevents even exact matches.
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    words = []
    current = []
    for char in value:
        if char.isalnum() or unicodedata.category(char).startswith("M"):
            current.append(char)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return " ".join(words)

def meaningful_tokens(value):
    return [normalize_token(token) for token in normalize_text(value).split() if token not in STOP_WORDS and len(token) > 1]


def normalized_phrase(value):
    """Comparable category phrase with punctuation and plural forms normalized."""
    tokens = normalize_text(value).split()
    return " ".join(normalize_token(token) if not token.isdigit() else token for token in tokens if token not in STOP_WORDS and (token.isdigit() or len(token) > 1))


def day_range(value):
    """Extract a day-range purpose, ignoring Day/Days wording and punctuation."""
    normalized = normalize_text(value)
    match = re.search(r"\bdays?\s*(\d{1,2})\s*(?:to|through|\s+)\s*(\d{1,2})\b", normalized)
    if not match:
        match = re.search(r"\b(\d{1,2})\s*(?:to|through|\s+)\s*(\d{1,2})\b", normalized)
    return (int(match.group(1)), int(match.group(2))) if match else None

def compare_text(budget_text, actual_text):
    """Return a conservative match result with reason and matching evidence."""
    budget_days = day_range(budget_text)
    actual_days = day_range(actual_text)
    if budget_days and budget_days == actual_days:
        return {"confidence": 1.2, "reason": "Same day range", "evidence": f"Days {budget_days[0]}-{budget_days[1]}"}
    left_norm, right_norm = normalize_text(budget_text), normalize_text(actual_text)
    if left_norm and left_norm == right_norm:
        return {"confidence": 1.0, "reason": "Exact phrase", "evidence": left_norm}
    left, right = meaningful_tokens(budget_text), meaningful_tokens(actual_text)
    if not left or not right:
        return None
    # WiFi charges are often entered under a combined category (for example,
    # "Food + Grab Transportation Fee") while the note identifies the WiFi
    # portion. Honor this explicit purpose match before category exact-match
    # selection in the dashboard; the transaction is still assigned once.
    if "wifi" in left and "bill" in left and "charge" in left and "wifi" in right and "fee" in right:
        return {"confidence": 1.2, "reason": "Shared phrase", "evidence": "wifi fee"}
    left_phrases = {" ".join(left[i:i + size]) for size in range(2, len(left) + 1) for i in range(len(left) - size + 1)}
    right_phrases = {" ".join(right[i:i + size]) for size in range(2, len(right) + 1) for i in range(len(right) - size + 1)}
    shared_phrases = left_phrases & right_phrases
    if shared_phrases:
        phrase = max(shared_phrases, key=lambda item: (len(item.split()), len(item)))
        return {"confidence": 0.92, "reason": "Shared phrase", "evidence": phrase}
    shared = sorted(set(left) & set(right))
    if len(shared) >= 2:
        return {"confidence": 0.82, "reason": "Shared words", "evidence": ", ".join(shared)}
    if len(shared) == 1:
        return {"confidence": 0.82, "reason": "Shared word", "evidence": shared[0]}
    return None
