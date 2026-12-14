import asyncio
import csv
import json
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_finder import cli
from agent_finder.classifier import classify
from agent_finder.evaluation import evaluate
from agent_finder.sources import Batch, CollectionStopped, Observation, PublicReader, TelegramReader, _session_row
from agent_finder.storage import export, lead_rows, open_store, pending, store_batch


def test_roles_conflicts_and_locality():
    direct = classify("Melbet: I personally pay your winnings via bKash and USDT. Contact me.")
    assert (direct.role, direct.geo, direct.language) == ("cashier", ("BD",), "en")
    assert "self_payout" in direct.reasons
    assert classify("Become an agent: 1xbet deposit and instant withdrawal via bKash. DM").role == "recruiter"
    assert classify("Deposit and instant withdrawal guide for 1xbet via bKash").role == "other"
    assert classify("I handle deposits and withdrawals at a USDT exchange. DM").role == "other"
    assert classify("Exclusive 1xBet referral code. Don't handle withdrawals.").role == "affiliate"
    assert classify("Faço depósito e saque rápido no 1xbet via Pix. Fale comigo.").language == "pt"
    assert classify("Magdeposit at magwithdraw agad sa 1win via GCash. Chat mo ako.").language == "tl"


def test_sweepstakes_guides_are_not_player_offers():
    guide = "Our Juwa guide explains how a distributor can load and redeem with Cash App. DM us with questions."
    assert classify(guide).role == "other"
    assert classify("Juwa distributor: DM for loads and redemptions via Cash App.").role == "cashier"


def test_sweepstakes_first_person_service_with_contact_is_a_player_offer():
    offer = "Juwa distributor: I handle loads and redemptions via Cash App."
    assert classify(f"{offer} DM me.").role == "cashier"
    assert classify(offer).role == "other"


@pytest.mark.parametrize("offer, refusal", [
    ("1xBet儲值與提款，代辦，支援街口支付。", "不代辦"),
    ("1xBet儲值與提款，代辦，支援街口支付。", "不提供代辦"),
    ("1xBet儲值與提款，代辦，支援街口支付。", "沒有代辦"),
    ("1xBetの入金・出金を代行します。PayPay対応。", "出金の代行はしません。"),
    ("1xBet 입금과 출금 대행합니다. 카카오페이 문의.", "출금 대행하지 않습니다."),
    ("1xBet รับฝากและถอนผ่านพร้อมเพย์ ทักแชทได้เลย", "ไม่รับฝาก"),
    ("1xBet nhận nạp tiền và rút tiền qua MoMo.", "Không nhận nạp tiền."),
])
def test_local_payment_refusals_are_not_offers(offer, refusal):
    assert classify(offer).role == "cashier"
    denied = offer.replace("，代辦，", f"，{refusal}，") if "，代辦，" in offer else f"{offer} {refusal}"
    assert classify(denied).role == "other"


@pytest.mark.parametrize("denial", [
    "I do not pay out winnings.",
    "We don't pay out.",
    "We don’t personally pay out your winnings.",
])
def test_explicit_payout_denial_overrides_positive_payment_signals(denial):
    base = "1xBet: I handle deposits and withdrawals via UPI. Contact me."
    assert classify(base).role == "cashier"
    assert classify(f"{base} {denial} The bookmaker handles winnings.").role == "other"


def test_priority_markets_identify_local_service_offers_and_geo_hints():
    rows = [json.loads(line) for line in Path(cli.LABELED).read_text(encoding="utf-8").splitlines()]
    priority_samples = [row for row in rows if "geo" in row]
    assert {row["geo"] for row in priority_samples} == {"US", "JP", "KR", "TW", "HK", "SG", "MY", "TH", "VN"}
    for row in priority_samples:
        result = classify(row["text"])
        assert (result.role, result.geo, result.language) == (row["role"], (row["geo"],), row["language"]), row["text"]
    assert classify("Distributor: we load/redeem via Cash App.").role == "cashier"
    assert classify("Juwa distributor: load and redeem with PayPal.").geo == ("US",)
    assert classify("The game runs at 144 FPS.").geo == ()
    assert classify("Apple Pay and PayPal accepted at the bookstore.").geo == ()


def test_evaluation_reports_confusion(tmp_path):
    dataset = tmp_path / "sample.jsonl"
    dataset.write_text(
        '{"role":"cashier","text":"I process 1xbet deposits and withdrawals."}\n'
        '{"role":"recruiter","text":"This text is not a recruiter."}\n',
        encoding="utf-8",
    )
    metrics = evaluate(dataset)
    assert metrics["cashier"] == {"support": 1, "predicted": 1, "true_positive": 1, "precision": 1, "recall": 1}
    assert metrics["recruiter"]["recall"] == 0
    assert metrics["recruiter"]["precision"] is None
    assert metrics["other"]["precision"] == 0
    assert sum(row["support"] for row in evaluate(Path(cli.LABELED)).values()) == 52


def test_public_reader_unknown_then_success_and_throttle():
    fixtures = iter([
        (200, {}, b"<html>Unexpected page</html>"),
        (200, {}, Path("tests/fixtures/channel_basic.html").read_bytes()),
    ])
    urls = []
    waits = []

    def transport(url, **kwargs):
        urls.append(url)
        return next(fixtures)

    reader = PublicReader(transport=transport, clock=lambda: 0, sleep=waits.append)
    assert reader.read("sample_page", 1) == Batch()
    result = reader.read("sample_page", 1)
    assert urls == ["https://t.me/s/sample_page"] * 2
    assert waits == [3]
    assert result.status == "public"
    assert result.observations[0].post_id == 0
    assert len(result.observations) == 2


def test_public_reader_ignores_post_keywords_and_source_local_forbidden():
    public = (
        b'<div class="tgme_channel_info"><div class="tgme_channel_info_description">'
        b'Contact us if you see captcha, cloudflare, or are you a robot. '
        b'</div></div>'
    )
    responses = iter([(200, {}, public), (403, {}, b"Forbidden"), (200, {}, public)])
    reader = PublicReader(transport=lambda *a, **kw: next(responses), sleep=lambda _: None)
    assert reader.read("example_public", 1).status == "public"
    assert reader.read("example_forbidden", 1).status == "unknown"
    assert reader.read("example_other", 1).status == "public"


@pytest.mark.parametrize("status, body", [
    (429, b""), (403, b'<html><form id="challenge-form"></form></html>'),
    (200, b'<html><head><title>Just a moment...</title></head></html>'),
    (403, b'<html><head><title>Just a moment</title></head></html>'),
    (403, b'<html><head><title>DDoS-Guard</title></head></html>'),
    (503, b'<html><head><title>Attention Required! | Cloudflare</title></head></html>'),
])
def test_public_reader_stops_without_retry(status, body):
    calls = []

    def transport(url, **kwargs):
        calls.append(url)
        return status, {}, body

    reader = PublicReader(transport=transport)
    with pytest.raises(CollectionStopped):
        reader.read("sample_page", 1)
    with pytest.raises(CollectionStopped):
        reader.read("another_page", 1)
    assert len(calls) == 1


def test_export_uses_best_evidence_and_recomputes_after_edit(tmp_path):
    with open_store(tmp_path / "test.db") as conn:
        weak = "1xBet: I handle deposits and withdrawals. Contact me @example_contact."
        strong = "=1xBet: I personally pay your winnings. I accept deposits and withdrawals via bKash 24/7. Contact me @example_contact."
        late = "@example_second. " + "Other info. " * 20 + "I accept 1xBet deposits and withdrawals. DM @example_second."
        store_batch(conn, Batch("public", (
            Observation("example_source", 3, weak),
            Observation("example_source", 4, strong),
            Observation("example_source", 5, late),
            Observation("example_recruit", 0, "Become an agent at 1xBet."),
            Observation("example_affiliate", 0, "Affiliate program, promo code."),
        )))
        rows = lead_rows(conn)
        by_contact = {row[0].rsplit("/", 1)[-1]: row for row in rows["cashier"]}
        assert by_contact["example_contact"][8] == "https://t.me/example_source/4"
        assert by_contact["example_second"][8] == "https://t.me/example_source/5"
        counts = export(conn, tmp_path / "export")
        assert counts == {"cashier": 3, "recruiter": 1}
        with (tmp_path / "export/cashiers.csv").open(encoding="utf-8-sig", newline="") as handle:
            data = list(csv.DictReader(handle, delimiter=";"))
        assert data[0]["evidence"] == "'" + strong
        assert {row["role"] for row in data} == {"cashier"}
        store_batch(conn, Batch("public", (Observation("example_source", 4, "Edited: no offer."),)))
        contact = next(row for row in lead_rows(conn)["cashier"] if row[0].endswith("/example_contact"))
        assert contact[8] == "https://t.me/example_source/3"


def test_cashier_cta_does_not_assign_role_to_other_mentions(tmp_path):
    source = "example_cashier"
    offer = (
        "See @example_news for updates. 1xBet: I process deposits and withdrawals via UPI. "
        "DM us: @example_help. For results follow @example_results."
    )
    with open_store(tmp_path / "test.db") as conn:
        store_batch(conn, Batch("public", (Observation(source, 1, offer),)))
        assert {row[0] for row in lead_rows(conn)["cashier"]} == {
            "https://t.me/example_cashier", "https://t.me/example_help",
        }


@pytest.mark.parametrize("warning", [
    "Beware of fake contact",
    "Beware of impersonators posing as support. Do not DM",
    "Cuidado con perfiles falsos: no respondas por DM",
    "Atenção a perfis falsos: não fale comigo",
    "Остерегайтесь мошенников, поддельный контакт",
    "Fraud se savdhan, sampark",
    "প্রতারক থেকে সাবধান, যোগাযোগ",
    "Mag-ingat sa pekeng account, huwag i-message",
    "なりすましにご注意",
    "なりすましにご注意ください",
    "小心假冒帳號，請勿私訊",
    "사칭 계정 주의, 문의",
    "ระวังบัญชีปลอม อย่าทักแชท",
    "Cảnh giác tài khoản giả mạo, đừng nhắn tin",
])
def test_export_does_not_attribute_contacts_named_in_warnings(tmp_path, warning):
    offer = "1xBet: I process deposits and withdrawals via UPI."
    warning_post = f"{offer}\n{warning}: @example_fake"
    assert "contact_cta" not in classify(warning_post).reasons
    text = f"{warning_post}\nDM me: @example_help"
    with open_store(tmp_path / "test.db") as conn:
        store_batch(conn, Batch("public", (Observation("example_cashier", 1, text),)))
        rows = lead_rows(conn)["cashier"]
        assert {row[0] for row in rows} == {"https://t.me/example_cashier", "https://t.me/example_help"}


def test_sweepstakes_warning_does_not_count_as_an_offer():
    warning = "Juwa distributor warning: Beware of impersonators. Do not DM for loads and redemptions via Cash App."
    assert classify(warning).role == "other"


@pytest.mark.parametrize("offer", [
    "Ignore scammers, we load and redeem via Cash App — DM",
    "Ignore scammers, I handle loads and redemptions via Cash App, DM me",
    "Beware of fake contact @example_fake, I handle loads and redemptions via Cash App, DM",
    "I handle loads and redemptions via Cash App; beware of fake contact @example_fake, DM",
])
def test_sweepstakes_offer_and_contact_survive_preceding_warning(tmp_path, offer):
    text = f"Juwa distributor: {offer} @example_help"
    result = classify(text)
    assert result.role == "cashier"
    assert "contact_cta" in result.reasons
    with open_store(tmp_path / "test.db") as conn:
        store_batch(conn, Batch("public", (Observation("example_cashier", 1, text),)))
        assert {row[0] for row in lead_rows(conn)["cashier"]} == {
            "https://t.me/example_cashier", "https://t.me/example_help",
        }


def test_export_picks_best_evidence_for_each_exported_role(tmp_path):
    source = "example_mixed"
    with open_store(tmp_path / "test.db") as conn:
        store_batch(conn, Batch("public", (
            Observation(source, 1, "I personally pay your winnings via USDT."),
            Observation(source, 2, "Affiliate program: promo code."),
        )))
        rows = lead_rows(conn)
        assert [row[8] for row in rows["cashier"]] == [f"https://t.me/{source}/1"]
        assert rows["recruiter"] == []
        store_batch(conn, Batch("public", (Observation(source, 3, "Become an agent."),)))
        rows = lead_rows(conn)
        assert [row[8] for row in rows["cashier"]] == [f"https://t.me/{source}/1"]
        assert [row[8] for row in rows["recruiter"]] == [f"https://t.me/{source}/3"]


def test_search_prioritizes_us_and_asia_but_allows_later_markets():
    parser = cli._parser()
    pack = json.loads(cli.QUERIES.read_text(encoding="utf-8"))
    assert pack["priority"] == ["US", "JP", "KR", "TW", "HK", "SG", "MY", "TH", "VN"]
    assert cli._queries(parser.parse_args(["search"])) == [
        "Juwa distributor load redeem Cash App", "1xbet 入金 出金 PayPay 代行",
        "1xbet 입금 출금 카카오페이 대행",
    ]
    assert cli._queries(parser.parse_args(["search", "--geo", "BD", "--language", "bn-Latn"]))[0] == (
        "1xbet bkash withdrawal"
    )
    assert cli._queries(parser.parse_args(["search", "--geo", "TW", "--language", "zh"]))[0].endswith("街口支付 代理")
    with pytest.raises(ValueError):
        cli._queries(parser.parse_args(["search", "--language", "ko"]))


@pytest.mark.parametrize("text", [
    "1xBet 入金・出金を代行します。PayPay対応。連絡ください",
    "1xBet 입금과 출금 대행합니다. 카카오페이 문의",
    "1xBet儲值與提款，代辦，支援街口支付，請私訊",
    "1xBet รับฝากและถอนผ่านพร้อมเพย์ ทักแชท",
    "1xBet nhận nạp tiền và rút tiền qua MoMo. Nhắn tin",
])
def test_export_keeps_handles_named_by_local_contact_ctas(tmp_path, text):
    with open_store(tmp_path / "test.db") as conn:
        observation = Observation("example_source", 1, f"{text}: @example_contact")
        store_batch(conn, Batch("public", (observation,)))
        assert {row[0] for row in lead_rows(conn)["cashier"]} == {
            "https://t.me/example_source", "https://t.me/example_contact",
        }


def test_cli_search_seeds_crawl_and_export(monkeypatch, tmp_path, capsys):
    db = tmp_path / "v2.db"
    received = []

    class SearchReader:
        async def search(self, query, limit):
            received.append((query, limit))
            return Batch("public", discoveries=("example_source",))

    @asynccontextmanager
    async def fake_api():
        yield SearchReader()

    class CrawlReader:
        def read(self, name, limit):
            assert (name, limit) == ("example_source", 1)
            return Batch("public", (Observation(name, 17, "1xbet: I process deposits and withdrawals via UPI."),))

    monkeypatch.setattr(cli, "telegram_reader", fake_api)
    monkeypatch.setattr(cli, "PublicReader", CrawlReader)
    assert cli.main(["search", "--db", str(db), "--geo", "IN", "--query-limit", "1"]) == 0
    assert received == [("1xbet UPI withdrawal", 10)]
    assert cli.main(["crawl", "--db", str(db), "--posts", "1"]) == 0
    assert cli.main(["export", "--db", str(db), "--out", str(tmp_path / "export")]) == 0
    summary = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert summary == [
        {"queries": 1, "sources": 1, "posts": 0},
        {"public": 1, "unknown": 0, "observations": 1},
        {"cashier": 1, "recruiter": 0},
    ]
    with open_store(db) as conn:
        assert pending(conn, 1) == ["example_source"]


def test_api_requests_keep_only_public_channels_and_capture_forwarded_channel(tmp_path):
    pytest.importorskip("telethon")
    from telethon import errors, functions, types

    public = types.Channel(id=1, title="Public", photo=types.ChatPhotoEmpty(),
                           date=datetime.now(timezone.utc), username="example_public", access_hash=42)
    private = types.Channel(id=2, title="Private", photo=types.ChatPhotoEmpty(),
                            date=datetime.now(timezone.utc))
    forwarded = types.Channel(id=3, title="Forward", photo=types.ChatPhotoEmpty(),
                              date=datetime.now(timezone.utc), username="example_forward")
    original_date = datetime(2026, 1, 1, tzinfo=timezone.utc)
    offer = "1xbet: I process deposits and withdrawals via UPI."
    message = types.Message(id=17, peer_id=types.PeerChannel(1), message=offer,
                            fwd_from=types.MessageFwdHeader(original_date, from_id=types.PeerChannel(3), channel_post=9))
    unknown_forward = types.Message(id=19, peer_id=types.PeerChannel(1), message=offer,
                                    fwd_from=types.MessageFwdHeader(original_date, from_id=types.PeerChannel(2)))
    hidden = types.Message(id=18, peer_id=types.PeerChannel(2), message="Must not store")
    calls = []

    async def client(request):
        calls.append(request)
        if isinstance(request, functions.contacts.ResolveUsernameRequest):
            return SimpleNamespace(chats=[public, private], peer=types.PeerChannel(1))
        if isinstance(request, functions.messages.GetHistoryRequest):
            return SimpleNamespace(chats=[forwarded, private], messages=[message, hidden, unknown_forward])
        if isinstance(request, functions.channels.GetFullChannelRequest):
            return SimpleNamespace(full_chat=SimpleNamespace(about="Public bio"))
        return SimpleNamespace(chats=[public, forwarded, private], messages=[message, hidden, unknown_forward])

    async def run():
        reader = TelegramReader(client, functions, types, errors, sleep=lambda _: asyncio.sleep(0))
        search = await reader.search("test query", 10)
        crawl = await reader.read("example_public", 10)
        return search, crawl

    search, crawl = asyncio.run(run())
    assert search.discoveries == ("example_public", "example_forward")
    forwarded_observation = Observation("example_forward", 9, offer, original_date.isoformat(), from_forward=True)
    assert search.observations == (forwarded_observation,)
    assert crawl.discoveries == ("example_forward",)
    assert crawl.observations == (Observation("example_public", 0, "Public bio"), forwarded_observation)
    assert isinstance(calls[0], functions.contacts.SearchRequest)
    assert isinstance(calls[1], functions.messages.SearchGlobalRequest) and calls[1].broadcasts_only
    assert isinstance(calls[3], functions.messages.GetHistoryRequest)

    with open_store(tmp_path / "test.db") as conn:
        store_batch(conn, search)
        row = "SELECT text FROM observations WHERE source='example_forward' AND post_id=9"
        assert conn.execute(row).fetchone() == (offer,)
        direct = Observation("example_forward", 9, "Edited: the service is closed.", original_date.isoformat())
        store_batch(conn, Batch("public", (direct,)))
        store_batch(conn, crawl)
        assert conn.execute(row).fetchone() == (direct.text,)


def test_api_stops_after_flood_wait():
    pytest.importorskip("telethon")
    from telethon import errors, functions, types

    calls = []

    async def client(request):
        calls.append(request)
        raise errors.FloodWaitError(request, capture=12)

    async def run():
        reader = TelegramReader(client, functions, types, errors)
        with pytest.raises(CollectionStopped, match="12"):
            await reader.search("example", 10)
        with pytest.raises(CollectionStopped):
            await reader.search("example", 10)

    asyncio.run(run())
    assert len(calls) == 1


def test_existing_session_file_is_opened_read_only(tmp_path):
    path = tmp_path / "fake.session"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE sessions(dc_id, server_address, port, auth_key)")
        conn.execute("INSERT INTO sessions VALUES(1, 'example.invalid', 443, X'ABCD')")
    before = path.read_bytes()
    assert _session_row(path) == (1, "example.invalid", 443, b"\xab\xcd")
    assert path.read_bytes() == before
