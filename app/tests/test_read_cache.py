"""The app's GET reads are cached across reruns; a POST (a review) clears them."""

from loansight_app import ui


class CountingConnection:
    def __init__(self) -> None:
        self.gets: list[tuple[str, dict]] = []

    def get(self, path: str, **params):
        self.gets.append((path, params))
        return {"path": path, "params": params}


def test_repeat_reads_are_served_from_the_cache(monkeypatch):
    ui._read.clear()
    connection = CountingConnection()
    monkeypatch.setattr(ui, "_connection", lambda base_url, api_key: connection)
    c = ui.CachedClient("http://api.test", "key")

    first = c.watchlist_summary("2026-06", "state")
    again = c.watchlist_summary("2026-06", "state")  # a rerun asks the same question again

    assert first == again
    assert len(connection.gets) == 1
    # Argument order and empty filters do not make a different cache key.
    c.watchlist("2026-06", page=1, tier=None, state="")
    c.watchlist("2026-06", state=None, page=1)
    assert len(connection.gets) == 2
    ui._read.clear()


def test_clearing_the_cache_sends_the_next_read_to_the_api(monkeypatch):
    ui._read.clear()
    connection = CountingConnection()
    monkeypatch.setattr(ui, "_connection", lambda base_url, api_key: connection)
    c = ui.CachedClient("http://api.test", "key")

    c.review_queue("2026-06", tier=1)
    ui._read.clear()  # what a saved review does
    c.review_queue("2026-06", tier=1)

    assert len(connection.gets) == 2
    ui._read.clear()
