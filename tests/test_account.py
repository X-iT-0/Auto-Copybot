from wallet_tracker.bots import account


def test_reads_only_the_address(tmp_path, monkeypatch):
    monkeypatch.delenv(account.ADDRESS_KEY, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "POLYMARKET_PRIVATE_KEY=0x" + "1" * 64 + "\n"
        "POLYMARKET_ADDRESS=0xDDc29469A7Aa9792321426d8A186F197D6cED725  # main\n"
        "TELEGRAM_BOT_TOKEN=secret\n",
        encoding="utf8",
    )
    assert account.address(env) == "0xddc29469a7aa9792321426d8a186f197d6ced725"


def test_missing_or_bad(tmp_path, monkeypatch):
    monkeypatch.delenv(account.ADDRESS_KEY, raising=False)
    assert account.address(tmp_path / "none.env") is None
    bad = tmp_path / ".env"
    bad.write_text("POLYMARKET_ADDRESS=not-an-address\n", encoding="utf8")
    assert account.address(bad) is None
