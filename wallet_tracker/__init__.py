"""Wallet Tracker: find Polymarket wallets worth copy trading at your size, and paper-trade copying them.

How the pieces fit (each subpackage has its own docstring):

    polymarket/  the API client for Polymarket's public data (rate-limited)
    tracker/     the always-on feed: every wallet seen trading, its metrics, the SQLite store
    copycheck/   the copy replay at your ratio and the 33 copy checks, run daily per candidate
    model/       COPY-M0112: hard rules, copy ratio and the model behind the Copy / Observation / Excluded lists
    history/     plan v2 stages 0-1: every wallet that ever traded, whole histories, timelines
    bots/        the live engine (fills within seconds, order books) and the three paper bots
    server/      the web API for the React UI in web/, behind a local sign-in
    paths.py     where data/, .env and the built UI live
    __main__.py  the command line: python -m wallet_tracker <command>
"""
