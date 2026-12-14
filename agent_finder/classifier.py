"""Explainable role scoring. A cashier prediction is not a verified lead."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


ROLES = ("cashier", "recruiter", "affiliate", "other")
BRAND = r"1\s*x\s*bet|melbet|1\s*win|mob\s*cash|mostbet|betwinner|parimatch|22bet"
DEPOSIT = r"deposits?|депозит\w*|пополни\w*|dep[oó]sit\w*|recargas?|recarg[ae]\w*|recarga\w*|recharge|magdeposit|magload|jama|जमा|জমা"
PAYOUT = r"withdraw\w*|pay\s*out|payouts?|cash\s*out|вывод\w*|вывед\w*|выпла\w*|retir\w*|saqu\w*|sacar|magwithdraw|nikal\w*|নিকাশ\w*|উত্তোলন\w*"
CONTACT = r"dm|pm|inbox|message\s+(?:me|us)|contact\s+(?:me|us)|escr[ií]beme|manda\s+mensaje|fale\s+comigo|cham[ae]\s+no|пиши\w*|напиши\w*|в\s+личку|i-message|chat\s+mo|sampark|যোগাযোগ"
DIRECT_SERVICE = r"(?:i|we)\s+(?:accept|take|process|pay|handle)|i\s+can\s+(?:deposit|withdraw)|send\s+(?:me|us)\s+your|сделаю|помогу|принимаю|работаю|fa[cç]o|facemos|pagamos|pago\s+(?:tus|seus)|te\s+pag[oa]\w*|karo|karen|korun|kori"
AVAILABILITY = r"instant|24\s*/\s*7|мгновенн\w*|rápid\w*|al\s+instante|agad|mabilis|turant|দ্রুত"
CASHIER_CONTEXT = r"cashiers?|cash\s+agents?|bookmakers?|mob\s*cash|кассир\w*|cajeros?|agente\s+de\s+(?:pago|pagamento)"
RECRUIT = r"become\s+(?:an?\s+|our\s+)?(?:payment\s+|cash\s+)?agent|looking\s+for\s+(?:\w+\s+){0,2}agents?|(?:agents?|cashiers?)\s+(?:wanted|needed)|recruit\w*\s+(?:cashiers?|agents?)|agent\s+(?:program|recruitment|registration)|apply\s+to\s+be\s+an?\s+agent|нуж(?:ен|ны)\s+(?:\w+\s+)?(?:агент\w*|кассир\w*)|ищ\w*\s+(?:\w+\s+)?(?:агент\w*|кассир\w*)|стань\s+агентом|набор\s+агентов|buscamos\s+(?:agentes|cajeros)|(?:s[eé]|convi[eé]rtete\s+en)\s+(?:un\s+)?agente|(?:seja|torne-se)\s+(?:um\s+)?agente|procuramos\s+agentes|agent\s+(?:bano|banen|chahiye|lagbe|niyog)|nag(?:hahanap|re-recruit)\s+ng\s+(?:mga\s+)?agent|maging\s+agent"
AFFILIATE = r"affiliate\s+(?:program|marketing|link)|referral\s+(?:link|code)|promo\s*code|rev\s*share|cpa|партн[её]р\w*\s+программ\w*|промокод\w*|реферал\w*|enlace\s+de\s+(?:referido|afiliado)|c[oó]digo\s+promocional|link\s+de\s+(?:indica[cç][aã]o|afiliado)|c[oó]digo\s+de\s+b[oô]nus|bonus\s+code"
SELF_PAYOUT = r"(?:i|we)\s+(?:personally\s+)?pay\s+(?:out\s+)?(?:your\s+|the\s+)?winnings|(?:я\s+)?сам\w*\s+выплачива\w*|выплачиваю\s+выигрыш\w*|pago\s+(?:tus\s+)?ganancias|pago\s+(?:seus\s+)?ganhos"
NEGATIVE_SERVICE = (
    r"(?:(?:do|does)\s+not|(?:don|doesn)['’]t|never)\s+(?:(?:personally|directly)\s+)?"
    r"(?:pay\s+out(?=[.!?;,:]|$)|(?:handle|process|accept|offer|pay(?:\s+out)?)\s+"
    r"(?:(?:your|the)\s+)?(?:deposits?|withdrawals?|payouts?|winnings))"
    r"|не\s+(?:принима\w*|выплачива\w*|обрабатыва\w*)\s+(?:депозит\w*|выигрыш\w*|выплат\w*)"
)

PAYMENTS = {
    "BD": r"bkash|b\s*kash|nagad|rocket|বিকাশ|নগদ",
    "IN": r"upi|paytm|phonepe|gpay|यूपीआई",
    "PH": r"gcash|g\s*cash|maya|paymaya",
    "BR": r"pix",
    "KE": r"m\s*[-–]?\s*pesa",
}
GENERAL_PAYMENTS = r"usdt|erc20|trc20|bank\s+transfer|банковск\w*\s+перевод|transferencia\s+bancaria"
LANGUAGES = {
    "en": r"your|winnings|we\s+process|withdrawals?|deposits?|become|looking\s+for|message\s+me",
    "es": r"recarga|retiro\w*|escr[ií]beme|buscamos|ganancias|enlace|quieres|al\s+instante|afiliados",
    "pt": r"saque\w*|fa[cç]o|ganhos|fale|comigo|seja|b[oô]nus|procuramos|voc[eê]|cham[ae]\s+no",
    "hi-Latn": r"karo|turant|karen|chahiye|jama|sampark|bano|paise|nikal\w*",
    "bn-Latn": r"korun|kori|lagbe|niyog|banen|taka|jogajog",
    "tl": r"mabilis|agad|para\s+sa|magdeposit|magwithdraw|maging|chat\s+mo|nag(?:hahanap|re-recruit)",
}


def _pattern(rule: str) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + rule + r")(?!\w)")


_PATTERNS = {rule: _pattern(rule) for rule in (
    BRAND, DEPOSIT, PAYOUT, CONTACT, DIRECT_SERVICE, AVAILABILITY, CASHIER_CONTEXT, RECRUIT, AFFILIATE, SELF_PAYOUT,
    NEGATIVE_SERVICE, GENERAL_PAYMENTS, *PAYMENTS.values(), *LANGUAGES.values(),
)}
_SCRIPTS = {"ru": re.compile("[а-яё]"), "hi": re.compile("[\u0900-\u097f]"), "bn": re.compile("[\u0980-\u09ff]")}
_ADJACENT_CONTACT_CTA = re.compile(
    r"(?<!\w)(?:" + CONTACT + r"|(?:dm|pm)\s+(?:me|us)|contact|контакт)(?!\w)"
    r"(?:\s+on\s+telegram)?[\s:–—-]*$"
)


@dataclass(frozen=True)
class Classification:
    role: str
    score: int
    reasons: tuple[str, ...]
    geo: tuple[str, ...]
    language: str


def _language(text: str) -> str:
    counts = {language: len(pattern.findall(text)) for language, pattern in _SCRIPTS.items()}
    if any(counts.values()):
        return max(counts, key=counts.__getitem__)
    counts = {language: len(set(_PATTERNS[rule].findall(text))) for language, rule in LANGUAGES.items()}
    return max(counts, key=counts.__getitem__) if any(counts.values()) else "und"


def has_adjacent_contact_cta(prefix: str) -> bool:
    return bool(_ADJACENT_CONTACT_CTA.search(unicodedata.normalize("NFKC", prefix).casefold()))


def classify(text: str) -> Classification:
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())

    def has(rule: str) -> bool:
        return bool(_PATTERNS[rule].search(normalized))

    geo = tuple(country for country, methods in PAYMENTS.items() if has(methods))
    language = _language(normalized)
    deposit, payout = has(DEPOSIT), has(PAYOUT)
    contact, direct, availability = has(CONTACT), has(DIRECT_SERVICE), has(AVAILABILITY)
    brand, payment = has(BRAND), bool(geo) or has(GENERAL_PAYMENTS)
    own_payout = has(SELF_PAYOUT)
    recruits, affiliates = has(RECRUIT), has(AFFILIATE)

    if recruits and not own_payout:
        return Classification("recruiter", 8, ("agent_recruitment",), geo, language)

    signals = (
        (deposit, 2, "deposit"), (payout, 3, "payout"), (own_payout, 5, "self_payout"),
        (brand, 2, "bookmaker"), (payment, 1, "payment_method"),
        (contact, 1, "contact_cta"), (direct, 2, "direct_offer"), (availability, 1, "availability"),
    )
    score = sum(weight for present, weight, _ in signals if present)
    reasons = tuple(reason for present, _, reason in signals if present)
    player_offer = own_payout or (payout and ((direct and (deposit or contact)) or (deposit and availability and contact)))
    relevant = brand or (payment and (own_payout or has(CASHIER_CONTEXT)))
    if not has(NEGATIVE_SERVICE) and relevant and player_offer and score >= 6:
        return Classification("cashier", score, reasons, geo, language)
    if affiliates:
        return Classification("affiliate", 7, ("affiliate_offer",), geo, language)
    if recruits:
        return Classification("recruiter", 8, ("agent_recruitment",), geo, language)
    return Classification("other", 0, ("insufficient_player_service_evidence",), geo, language)
