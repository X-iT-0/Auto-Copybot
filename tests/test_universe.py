from wallet_tracker.history.universe import Universe, walk


class FakeBoard:
    """Three pages of a leaderboard, cursor-paged like the Data API."""

    def __init__(self):
        self.pages = {None: (["0xA", "0xB"], "c1"), "c1": (["0xC", "0xB"], "c2"), "c2": (["0xD"], None)}
        self.calls = []

    def get(self, path, **params):
        cur = params.get("cursor")
        self.calls.append(cur)
        users, nxt = self.pages[cur]
        rows = [{"user_id": u, "rank": i, "pnl": 1.5, "volume": 10.0, "user_name": "someone"} for i, u in enumerate(users)]
        return {"data": rows, "pagination": {"next_cursor": nxt}}


def test_walk_stores_every_wallet_once_and_resumes(tmp_path):
    uni = Universe(tmp_path / "u.db")
    fake = FakeBoard()
    r = walk(uni, fake, "all", "VOLUME", max_pages=1)
    assert r["status"] == "paused" and fake.calls == [None]
    r = walk(uni, fake, "all", "VOLUME")  # resumes from the saved cursor
    assert r["status"] == "complete" and fake.calls == [None, "c1", "c2"]
    assert uni.counts()["wallets"] == 4  # 0xb seen twice, stored once, lower-cased
    assert walk(uni, fake, "all", "VOLUME")["status"] == "already complete"
    cols = [c[1] for c in uni.db.execute("PRAGMA table_info(board)")]
    assert "user_name" not in cols  # display names are not stored


from wallet_tracker.history.universe import History, decode_rows, load_histories, queue  # noqa: E402


class FakeActivity:
    def __init__(self, fail=()):
        self.fail = set(fail)

    def pages(self, path, **params):
        w = params["user"]
        if w in self.fail:
            raise RuntimeError("boom")
        yield [{"timestamp": 200, "type": "TRADE", "side": "BUY", "price": 0.5, "size": 10, "usdc_size": 5, "condition_id": "0xc1", "outcome_index": 0, "title": "Rain in NYC?", "event_slug": "weather-nyc"},
               {"timestamp": 100, "type": "YIELD", "side": "", "price": 0, "size": 0.1, "usdc_size": 0.1, "condition_id": "", "outcome_index": 999}]


def test_histories_round_trip_resume_and_errors(tmp_path):
    h = History(tmp_path / "h.db")
    st = load_histories(h, FakeActivity(fail={"0xbad"}), ["0xa", "0xbad", "0xb"], threads=2)
    assert st["done"] == 2 and st["errors"] == 1
    assert h.done() == {"0xa", "0xb"}  # the failed wallet is retried on the next run
    blob = h.db.execute("SELECT data FROM hist WHERE wallet='0xa'").fetchone()[0]
    rows = decode_rows(blob)
    assert [r["type"] for r in rows] == ["YIELD", "TRADE"]  # oldest first
    assert rows[1]["condition_id"] == "0xc1" and rows[1]["side"] == "BUY" and rows[1]["usdc"] == 5
    assert h.db.execute("SELECT title, event_slug FROM market_meta").fetchone() == ("Rain in NYC?", "weather-nyc")
    assert h.db.execute("SELECT first_ts, last_ts, rows FROM hist WHERE wallet='0xa'").fetchone() == (100, 200, 2)


def test_queue_biggest_volume_first_then_tracker_extras(tmp_path):
    uni = Universe(tmp_path / "u.db")
    uni.save_page("all:VOLUME", [{"user_id": "0xS", "volume": 5}, {"user_id": "0xL", "volume": 500}, {"user_id": "0xD", "volume": 50}], None, 1)
    assert queue(uni, ["0xnew", "0xl"], done={"0xd"}) == ["0xl", "0xs", "0xnew"]
    assert queue(uni, [], done=set(), min_volume=40) == ["0xl", "0xd"]


class FakeBigRebater:
    """A market maker: many pages of activity, most of its PnL from rebates."""

    def __init__(self):
        self.pages_served = 0

    def pages(self, path, **params):
        for i in range(50):
            self.pages_served += 1
            yield [{"timestamp": i, "type": "TRADE", "side": "BUY", "price": 0.5, "size": 1, "usdc_size": 0.5, "condition_id": "0xc", "outcome_index": 0}]

    def user_stats(self, user):
        return {"all_time_pnl": {"realized_pnl": 100, "maker_rebate": 400, "taker_rebate": 0}}


def test_rebate_earners_are_skipped_after_the_check(tmp_path):
    h = History(tmp_path / "h.db")
    fake = FakeBigRebater()
    st = load_histories(h, fake, ["0xmm"], threads=1)
    assert st["skipped"] == 1 and st["done"] == 0
    assert fake.pages_served == 5  # stopped at the check, the rest is never downloaded
    assert h.db.execute("SELECT skipped, rows FROM hist").fetchone() == ("rebate earner (80% of PnL)", 0)
    assert h.done() == {"0xmm"}  # not retried
