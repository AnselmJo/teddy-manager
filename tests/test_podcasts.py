"""Podcast-Feeds: lesen, sortieren, abwehren."""
import pytest

from app import podcasts, security

FEED = """<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title> Gute Nacht </title>
<itunes:author>Funk</itunes:author><itunes:image href="http://x/bild.jpg"/>
<item><title>Alt</title><guid>1</guid><pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate><enclosure url="http://x/1.mp3" type="audio/mpeg"/><itunes:duration>1:02:03</itunes:duration></item>
<item><title>Neu</title><pubDate>Tue, 02 Jan 2024 10:00:00 GMT</pubDate><enclosure url="http://x/2.mp3?a=b" type="audio/mpeg"/><itunes:duration>90</itunes:duration></item>
<item><title>Video</title><enclosure url="http://x/3.mp4" type="video/mp4"/></item><item><title>Ohne Datei</title></item>
<item><title>Kaputtes Datum</title><pubDate>gestern</pubDate><enclosure url="http://x/4.mp3"/></item></channel></rss>"""


def feed(monkeypatch, text):
    monkeypatch.setattr(security, "fetch", lambda *a, **k: text.encode())
    return podcasts.parse_feed("http://x/feed")


def test_feed(monkeypatch):
    f = feed(monkeypatch, FEED)
    assert (f["title"], f["author"], f["image"]) == ("Gute Nacht", "Funk", "http://x/bild.jpg")
    assert [(i["title"], i["duration"]) for i in f["items"]] == [("Neu", 90), ("Alt", 3723), ("Kaputtes Datum", 0)]
    assert [i["guid"] for i in f["items"]] == ["http://x/2.mp3?a=b", "1", "http://x/4.mp3"]


@pytest.mark.parametrize("text", ["<html><body/></html>", '<!DOCTYPE a [<!ENTITY x "y">]><rss><channel><title>&x;</title></channel></rss>'])
def test_not_a_feed(monkeypatch, text):
    with pytest.raises(ValueError, match="RSS"):
        feed(monkeypatch, text)
