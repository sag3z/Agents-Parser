"""Explainable role scoring. A cashier prediction is not a verified lead."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


ROLES = ("cashier", "recruiter", "affiliate", "other")
BRAND = r"1\s*x\s*bet|melbet|1\s*win|mob\s*cash|mostbet|betwinner|parimatch|22bet"
SWEEPSTAKES_PLATFORM = r"juwa|orion\s+stars|fire\s+kirin|game\s+vault|panda\s+master|ultra\s+panda|vb\s*link|milky\s+way"
SWEEPSTAKES_LOAD = r"(?:re)?load(?:s|ing)?"
SWEEPSTAKES_REDEEM = r"redeem(?:s|ing)?|redemptions?|cash\s*out"
SWEEPSTAKES_ACTOR = r"distributors?|cashiers?"
SWEEPSTAKES_OFFER = (
    r"(?:(?:i|we)\s+(?:(?:can|will)\s+)?"
    r"|(?:(?:dm|pm)(?:\s+(?:me|us))?|(?:message|contact)\s+(?:me|us))\s+(?:to|for)\s+)"
    r"(?:" + SWEEPSTAKES_LOAD + "|" + SWEEPSTAKES_REDEEM + r")"
)
SWEEPSTAKES_RECRUIT = (
    r"(?:become\s+an?\s+|looking\s+for\s+)(?:(?:" + SWEEPSTAKES_PLATFORM + r")\s+)?"
    r"distributors?|distributors?\s+(?:wanted|needed)"
)
DEPOSIT = r"deposits?|депозит\w*|пополни\w*|dep[oó]sit\w*|recargas?|recarg[ae]\w*|recarga\w*|recharge|magdeposit|magload|jama|जमा|জমা"
PAYOUT = r"withdraw\w*|pay\s*out|payouts?|cash\s*out|вывод\w*|вывед\w*|выпла\w*|retir\w*|saqu\w*|sacar|magwithdraw|nikal\w*|নিকাশ\w*|উত্তোলন\w*"
CONTACT = r"dm|pm|inbox|message\s+(?:me|us)|contact\s+(?:me|us)|escr[ií]beme|manda\s+mensaje|fale\s+comigo|cham[ae]\s+no|пиши\w*|напиши\w*|в\s+личку|i-message|chat\s+mo|sampark|যোগাযোগ"
FIRST_PERSON_SERVICE = r"(?:i|we)\s+(?:accept|take|process|pay|handle)"
DIRECT_SERVICE = FIRST_PERSON_SERVICE + r"|i\s+can\s+(?:deposit|withdraw)|send\s+(?:me|us)\s+your|сделаю|помогу|принимаю|работаю|fa[cç]o|facemos|pagamos|pago\s+(?:tus|seus)|te\s+pag[oa]\w*|karo|karen|korun|kori"
SWEEPSTAKES_HANDLING = FIRST_PERSON_SERVICE + r"\s+(?:" + SWEEPSTAKES_LOAD + "|" + SWEEPSTAKES_REDEEM + r")"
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
    "US": r"cash\s*app|zelle|venmo|chime",
    "JP": r"paypay|ペイペイ",
    "KR": r"toss\s*pay|toss|kakao\s*pay|토스|카카오페이",
    "TW": r"jko\s*pay|line\s*pay|街口支付|街口",
    "HK": r"payme|fps\s*(?:payment|transfer|id)|(?<=via )fps|(?<=by )fps|轉數快|转数快",
    "SG": r"paynow",
    "MY": r"duitnow|tng|touch\s*['’]?n\s*go",
    "TH": r"prompt\s*pay|true\s*money|พร้อมเพย์|ทรูมันนี่",
    "VN": r"momo|zalo\s*pay",
    "BD": r"bkash|b\s*kash|nagad|rocket|বিকাশ|নগদ",
    "IN": r"upi|paytm|phonepe|gpay|यूपीआई",
    "PH": r"gcash|g\s*cash|maya|paymaya",
    "BR": r"pix",
    "KE": r"m\s*[-–]?\s*pesa",
}
GENERAL_PAYMENTS = r"usdt|erc20|trc20|bank\s+transfer|банковск\w*\s+перевод|transferencia\s+bancaria|apple\s*pay|pay\s*pal"
LANGUAGES = {
    "en": r"your|winnings|we\s+process|withdrawals?|deposits?|become|looking\s+for|message\s+me|distributors?|cashiers?|redeem",
    "es": r"recarga|retiro\w*|escr[ií]beme|buscamos|ganancias|enlace|quieres|al\s+instante|afiliados",
    "pt": r"saque\w*|fa[cç]o|ganhos|fale|comigo|seja|b[oô]nus|procuramos|voc[eê]|cham[ae]\s+no",
    "hi-Latn": r"karo|turant|karen|chahiye|jama|sampark|bano|paise|nikal\w*",
    "bn-Latn": r"korun|kori|lagbe|niyog|banen|taka|jogajog",
    "tl": r"mabilis|agad|para\s+sa|magdeposit|magwithdraw|maging|chat\s+mo|nag(?:hahanap|re-recruit)",
    "vi": r"nạp\s+tiền|rút\s+tiền|đại\s+lý|nhắn\s+tin",
}

LOCAL_DEPOSIT = re.compile(r"入金|儲值|储值|充值|入款|입금|ฝากเงิน|รับฝาก|nạp\s+tiền")
LOCAL_PAYOUT = re.compile(r"出金|提款|提現|提现|출금|ถอน|rút\s+tiền")
LOCAL_OFFER = re.compile(r"代行します|代辦|代办|대행합니다|รับฝาก|nhận\s+nạp")
LOCAL_REFUSAL = re.compile(
    r"(?:不(?:再|會|会|能|可)?|沒有|没有|無法|无法)\s*"
    r"(?:(?:提供|接受|處理|处理|辦理|办理)\s*)?(?:代[辦办]|入款|提款|出金|充值|儲值|储值|入金)"
    r"|(?:入金|出金|代行)[^。！？.!?]{0,16}(?:しません|いたしません|できません|していません|受け付けません|は不可)"
    r"|(?:입금|출금|대행)[^。！？.!?]{0,16}(?:안\s*(?:합니다|됩니다|받습니다)|하지\s*않|못\s*(?:합|해)|불가)"
    r"|(?:ไม่(?:รับ|รองรับ|ให้บริการ)?|งด)\s*(?:รับฝาก|ฝาก(?:เงิน)?|ถอน(?:เงิน)?)"
    r"|(?:không|chưa|ngừng|từ\s+chối)\s+(?:(?:nhận|hỗ\s+trợ|xử\s+lý|cung\s+cấp)\s+)*(?:nạp|rút)\s+tiền"
)
LOCAL_CONTACT = r"ください|私訊|私信|문의|ทักแชท|nhắn\s+tin"
LOCAL_RECRUIT = re.compile(r"代理店?募集|招募代理|招代理|대리점\s*모집|รับสมัครตัวแทน|tuyển\s+đại\s+lý")


def _pattern(rule: str) -> re.Pattern:
    return re.compile(r"(?<!\w)(?:" + rule + r")(?!\w)")


_CONTACT_CTA = re.compile(r"(?:" + _pattern(CONTACT).pattern + "|" + LOCAL_CONTACT + r")")
_PATTERNS = {rule: _pattern(rule) for rule in (
    SWEEPSTAKES_LOAD, SWEEPSTAKES_REDEEM, SWEEPSTAKES_ACTOR, SWEEPSTAKES_OFFER, SWEEPSTAKES_RECRUIT,
    SWEEPSTAKES_HANDLING,
    DEPOSIT, PAYOUT, DIRECT_SERVICE, AVAILABILITY, CASHIER_CONTEXT, RECRUIT, AFFILIATE, SELF_PAYOUT,
    NEGATIVE_SERVICE, GENERAL_PAYMENTS, *LANGUAGES.values(),
)}
_SCRIPTS = {"ru": re.compile("[а-яё]"), "hi": re.compile("[\u0900-\u097f]"), "bn": re.compile("[\u0980-\u09ff]")}
_ADJACENT_CONTACT_CTA = re.compile(
    r"(?:" + _CONTACT_CTA.pattern + "|" + _pattern(r"(?:dm|pm)\s+(?:me|us)|contact|контакт").pattern + r")"
    r"(?:\s+on\s+telegram)?[\s:–—-]*$"
)
_CONTACT_CLAUSE_BREAK = re.compile(
    r"[.!?;。！？；\r\n]|\s+[–—-]\s+|[,，]\s*(?=(?:i|we)\s+)"
    r"|(?<![\w@])@[a-z0-9_]+\s*[,，]"
)
_CONTACT_WARNING = re.compile(
    _pattern(
        r"beware|impersonators?|scamm?ers?|fake\s+(?:accounts?|contacts?|profiles?)|"
        r"cuidado|estafa\w*|atenção|golpistas?|остерегай\w*|мошенник\w*|"
        r"savdhaan|savdhan|satark|shabdhan|sabdhan|mag[- ]ingat|huwag|cảnh\s+giác|giả\s+mạo"
    ).pattern
    + r"|(?:do\s+not|don['’]t)\s+$"
    r"|सावधान|धोखेबाज़|সাবধান|প্রতারক|なりすまし|ご注意|詐欺|假冒|冒充|請勿|请勿|사칭|주의|ระวัง|บัญชีปลอม"
)
_EAST_ASIAN_SCRIPTS = {
    "ja": re.compile("[\u3040-\u30ff]"),
    "ko": re.compile("[\uac00-\ud7af]"),
    "th": re.compile("[\u0e00-\u0e7f]"),
    "zh": re.compile("[\u3400-\u9fff]"),
}


def _ascii_token_pattern(rule: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9_])(?:" + rule + r")(?![a-z0-9_])")


_BOOKMAKER = _ascii_token_pattern(BRAND)
_SWEEPSTAKES_PLATFORM = _ascii_token_pattern(SWEEPSTAKES_PLATFORM)
_PAYMENT_PATTERNS = {country: _ascii_token_pattern(rule) for country, rule in PAYMENTS.items()}


@dataclass(frozen=True)
class Classification:
    role: str
    score: int
    reasons: tuple[str, ...]
    geo: tuple[str, ...]
    language: str


def _language(text: str) -> str:
    for name, pattern in _EAST_ASIAN_SCRIPTS.items():
        if pattern.search(text):
            return name
    counts = {language: len(pattern.findall(text)) for language, pattern in _SCRIPTS.items()}
    if any(counts.values()):
        return max(counts, key=counts.__getitem__)
    counts = {language: len(set(_PATTERNS[rule].findall(text))) for language, rule in LANGUAGES.items()}
    return max(counts, key=counts.__getitem__) if any(counts.values()) else "und"


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _has_contact_cta(text: str, pattern: re.Pattern) -> bool:
    breaks = _CONTACT_CLAUSE_BREAK.finditer(text)
    boundary = next(breaks, None)
    start = 0
    for match in pattern.finditer(text):
        while boundary is not None and boundary.end() <= match.start():
            start = boundary.end()
            boundary = next(breaks, None)
        if not _CONTACT_WARNING.search(text[start:match.start()]):
            return True
    return False


def has_adjacent_contact_cta(prefix: str) -> bool:
    return _has_contact_cta(_fold(prefix), _ADJACENT_CONTACT_CTA)


def classify(text: str) -> Classification:
    folded = _fold(text)
    normalized = " ".join(folded.split())

    def has(rule: str) -> bool:
        return bool(_PATTERNS[rule].search(normalized))

    geo = tuple(country for country, pattern in _PAYMENT_PATTERNS.items() if pattern.search(normalized))
    language = _language(normalized)
    bookmaker = bool(_BOOKMAKER.search(normalized))
    platform = bool(_SWEEPSTAKES_PLATFORM.search(normalized))
    load_redeem = has(SWEEPSTAKES_LOAD) and has(SWEEPSTAKES_REDEEM)
    payment = bool(geo) or has(GENERAL_PAYMENTS)
    if platform and load_redeem and "US" not in geo:
        geo = ("US", *geo)
    contact = _has_contact_cta(folded, _CONTACT_CTA)
    sweepstakes_offer = _has_contact_cta(folded, _PATTERNS[SWEEPSTAKES_OFFER]) or (
        has(SWEEPSTAKES_HANDLING) and contact
    )
    sweepstakes_service = load_redeem and has(SWEEPSTAKES_ACTOR) and "US" in geo and sweepstakes_offer
    deposit = has(DEPOSIT) or bool(LOCAL_DEPOSIT.search(normalized)) or sweepstakes_service
    payout = has(PAYOUT) or bool(LOCAL_PAYOUT.search(normalized)) or sweepstakes_service
    local_offer = bool(LOCAL_OFFER.search(normalized))
    direct = has(DIRECT_SERVICE) or local_offer or sweepstakes_service
    availability = has(AVAILABILITY)
    own_payout = has(SELF_PAYOUT)
    recruits = has(RECRUIT) or has(SWEEPSTAKES_RECRUIT) or bool(LOCAL_RECRUIT.search(normalized))
    affiliates = has(AFFILIATE)

    if recruits and not own_payout:
        return Classification("recruiter", 8, ("agent_recruitment",), geo, language)

    signals = (
        (deposit, 2, "deposit"), (payout, 3, "payout"), (own_payout, 5, "self_payout"),
        (bookmaker, 2, "bookmaker"), (platform, 2, "sweepstakes_platform"), (payment, 1, "payment_method"),
        (contact, 1, "contact_cta"), (direct, 2, "direct_offer"), (availability, 1, "availability"),
    )
    score = sum(weight for present, weight, _ in signals if present)
    reasons = tuple(reason for present, _, reason in signals if present)
    player_offer = own_payout or (payout and ((direct and (deposit or contact)) or (deposit and availability and contact)))
    relevant = bookmaker or sweepstakes_service or (payment and (own_payout or local_offer or has(CASHIER_CONTEXT)))
    refused = has(NEGATIVE_SERVICE) or LOCAL_REFUSAL.search(normalized)
    if not refused and relevant and player_offer and score >= 6:
        return Classification("cashier", score, reasons, geo, language)
    if affiliates:
        return Classification("affiliate", 7, ("affiliate_offer",), geo, language)
    if recruits:
        return Classification("recruiter", 8, ("agent_recruitment",), geo, language)
    return Classification("other", 0, ("insufficient_player_service_evidence",), geo, language)
