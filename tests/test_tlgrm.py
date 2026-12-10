from pathlib import Path

from agents_parser.tlgrm import parse_tlgrm_category


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_tlgrm_category_mixed_cards_forms_counters_and_dedup():
    cards, counters = parse_tlgrm_category(load_fixture("tlgrm_crypto_mixed.html"))

    assert counters == {
        "skipped_invite": 1,
        "skipped_broken_no_username": 1,
        "dups_collapsed": 1,
    }
    assert [card["username"] for card in cards] == [
        "cryptoone",
        "promochan",
        "resolvechan",
        "emptyfields",
    ]

    by_username = {card["username"]: card for card in cards}
    assert by_username["cryptoone"] == {
        "username": "cryptoone",
        "title": "Crypto One",
        "subscribers": 2067899,
        "description": "Crypto news and trading",
    }
    assert by_username["promochan"]["title"] == "Promo Channel"
    assert by_username["promochan"]["subscribers"] == 15300
    assert by_username["resolvechan"]["description"] == "Telegram protocol link"
    assert by_username["emptyfields"] == {
        "username": "emptyfields",
        "title": None,
        "subscribers": None,
        "description": None,
    }


def test_parse_tlgrm_category_counter_keys_are_always_present_on_empty_html():
    cards, counters = parse_tlgrm_category("<html><body>no cards</body></html>")

    assert cards == []
    assert counters == {
        "skipped_invite": 0,
        "skipped_broken_no_username": 0,
        "dups_collapsed": 0,
    }


def test_parse_tlgrm_category_accepts_absolute_and_percent_encoded_internal_href():
    html = """
    <a class="channel-card" href="https://tlgrm.ru/channels/%40AbsoluteCard">
      <div class="channel-card__title">Absolute</div>
    </a>
    """

    cards, counters = parse_tlgrm_category(html)

    assert cards[0]["username"] == "absolutecard"
    assert counters["skipped_broken_no_username"] == 0
