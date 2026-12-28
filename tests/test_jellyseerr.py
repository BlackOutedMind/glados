"""Run with: python3 -m unittest discover tests"""

import json
import sys
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "todo"))
import jellyseerr  # noqa: E402


def movie(id, title, date, votes, popularity, status=None, original=None):
    return {"id": id, "mediaType": "movie", "title": title, "originalTitle": original or title, "releaseDate": date,
            "voteCount": votes, "popularity": popularity, **({"mediaInfo": {"status": status}} if status else {})}


def show(id, name, date, votes, popularity):
    return {"id": id, "mediaType": "tv", "name": name, "originalName": name, "firstAirDate": date, "voteCount": votes, "popularity": popularity}


# Numbers like the real ones.
RESULTS = {
    "Dune": [movie(1, "Dune", "2021-09-15", 16459, 118), movie(2, "Dune: Part Two", "2024-02-27", 9453, 131), movie(3, "Dune", "1984-12-14", 3696, 24),
             movie(4, "Dune", "2020-06-15", 37, 0.7), {"id": 5, "mediaType": "person", "name": "Dune"}],
    "Blade Runner 2049": [movie(6, "Blade Runner 2049", "2017-10-04", 16309, 40, status=5)],
    "Fargo": [show(7, "Fargo", "2014-04-15", 3596, 57), movie(8, "Fargo", "1996-03-08", 9749, 14, status=3), show(9, "Tales of Wells Fargo", "1957-03-18", 16, 17)],
    "lord of the rings": [movie(10, "The Lord of the Rings", "1978-11-15", 900, 5), movie(11, "The Lord of the Rings: The Two Towers", "2002-12-18", 25000, 40),
                          movie(12, "The Lord of the Rings: The Return of the King", "2003-12-17", 27000, 45)],
    "What's Up, Doc?": [movie(13, "What’s Up, Doc?", "1972-03-09", 503, 2)],
    "godfather part two": [movie(14, "The Godfather Part II", "1974-12-20", 14811, 27, status=2)],
    "O Poderoso Chefão": [movie(15, "The Godfather", "1972-03-14", 24260, 54), movie(14, "The Godfather Part II", "1974-12-20", 14811, 27)],
    "Duna": [movie(18, "Duna", "2021-05-25", 0, 0.8)],
    "Duna pt": [{**movie(1, "Duna", "2021-09-15", 16459, 118, original="Dune"), "originalLanguage": "en"}, movie(18, "Duna", "2021-05-25", 0, 0.8)],
    "Soon": [movie(16, "Soon", "2999-05-01", 0, 9)],
    "Simpsons": [show(17, "The Simpsons", "1989-12-17", 11281, 237)],
    "Nope": [movie(18, "Nope", "2022-07-20", 5000, 20, status=6)],
}


def seasons(count):
    return [{"seasonNumber": n, "episodeCount": 10, "airDate": f"{1960 + n}-01-01"} for n in range(count + 1)]


SHOWS = {
    7: {"seasons": [*seasons(5), {"seasonNumber": 6, "episodeCount": 0, "airDate": None}], "mediaInfo": {
        "seasons": [{"seasonNumber": 1, "status": 5}],
        "requests": [{"status": 2, "is4k": False, "seasons": [{"seasonNumber": 1}, {"seasonNumber": 2}]},
                     {"status": 3, "is4k": False, "seasons": [{"seasonNumber": 3}]},      # declined
                     {"status": 2, "is4k": True, "seasons": [{"seasonNumber": 4}]}]}},
    17: {"seasons": [*seasons(37), {"seasonNumber": 38, "episodeCount": 22, "airDate": "2999-09-01"}]},
}


class Requests(unittest.TestCase):
    def setUp(self):
        self.sent, self.answer = [], (201, {"id": 1, "status": 2})
        test = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.headers["X-Api-Key"] != "key":
                    return self.reply(403, {"error": "You do not have permission to access this endpoint"})
                path, _, query = self.path.partition("?")
                if path == "/api/v1/search":
                    if any(c in query for c in "'!()*"):   # the real one refuses these
                        return self.reply(400, {"message": "must be url encoded"})
                    asked = urllib.parse.parse_qs(query)
                    return self.reply(200, {"results": RESULTS.get(asked["query"][0] + (" pt" if "language" in asked else ""), [])})
                return self.reply(200, SHOWS[int(path.rpartition("/")[2])])

            def do_POST(self):
                test.sent.append((json.loads(self.rfile.read(int(self.headers["Content-Length"]))), self.headers["X-API-User"]))
                self.reply(*test.answer)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/"
        self.request = jellyseerr.Jellyseerr(self.url, "key").request

    def asks(self, answer, question):
        self.assertTrue(answer.endswith("with nothing after it: " + question), answer)   # only then does Home Assistant listen on
        self.assertEqual(self.sent, [])

    def test_asks_when_several_fit(self):
        self.asks(self.request("Dune"), "Do you mean Dune (2021) or Dune (1984)?")
        self.asks(self.request("Fargo"), "Do you mean the show Fargo (2014) or the movie Fargo (1996)?")
        self.asks(self.request("Dune", year="1999"), "Do you mean Dune (2021) or Dune (1984)?")
        self.asks(self.request("O Poderoso Chefão"), "Do you mean The Godfather (1972) or The Godfather Part II (1974)?")
        # The old cartoon has exactly this name, but hardly anyone means it.
        self.asks(self.request("lord of the rings"),
                  "Do you mean The Lord of the Rings: The Two Towers (2002) or The Lord of the Rings: The Return of the King (2003)?")

    def test_requests_the_one_they_mean(self):
        self.assertEqual(self.request("dune".title(), year=1984), "Requested the movie Dune (1984). It comes to the library once it is downloaded.")
        self.request("Dune (2021)")       # she put the year in the title
        self.request("Dune", "film", "1985")   # a year off
        self.request("lord of the rings", year="1978")
        self.request("What's Up, Doc?")
        self.assertEqual([(b["mediaType"], b["mediaId"]) for b, _ in self.sent], [("movie", i) for i in (3, 1, 3, 10, 13)])
        self.assertIn("only released on 2999-05-01", self.request("Soon"))

    def test_portuguese_titles(self):
        self.assertIn("the movie Dune (2021)", self.request("Duna"))
        self.assertIn("The Godfather (1972)", self.request("O Poderoso Chefão", year="1972"))

    def test_years_as_she_says_them(self):
        for said, year in (("1984", "1984"), ("the 2021 one", "2021"), ("nineteen eighty-four", "1984"), ("two thousand twenty-one", "2021"),
                           ("two thousand and six", "2006"), ("twenty twenty one", "2021"), ("twenty fourteen", "2014"), ("two thousand", "2000"),
                           ("nineteen oh five", "1905"), ("nineteen ninety", "1990"), ("the new one", None), ("", None)):
            self.assertEqual(jellyseerr.spoken_year(said), year, said)

    def test_nothing_to_request(self):
        self.assertIn("already in the library", self.request("Blade Runner 2049"))
        self.assertIn("already requested", self.request("Fargo", "movie"))
        self.assertIn("waits for approval", self.request("godfather part two"))
        self.assertIn("blocked", self.request("Nope"))
        self.assertIn("was found", self.request("Severence"))
        self.assertEqual(self.sent, [])

    def test_seasons(self):
        self.assertEqual(self.request("Fargo", "show"), "Requested seasons 3 to 5 of the show Fargo (2014). It comes to the library once it is "
                         "downloaded. Season 1 is already in the library and season 2 was already requested.")
        self.assertEqual(self.sent.pop()[0], {"mediaType": "tv", "mediaId": 7, "seasons": [3, 4, 5]})
        for said, wanted in (("season 3", [3]), ("3-5", [3, 4, 5]), ("third to fourth", [3, 4]), ("4 and 5", [4, 5]), ("s05", [5]), (4, [4]),
                             ("latest", [5]), ("all", [3, 4, 5])):
            self.request("Fargo", "tv", seasons=said)
            self.assertEqual(self.sent.pop()[0]["seasons"], wanted, said)
        self.assertIn("Nothing new", self.request("Fargo", "show", seasons="1-2"))
        self.assertIn("only has seasons 1 to 5", self.request("Fargo", "show", seasons="9"))
        self.assertEqual(self.sent, [])

    def test_asks_before_a_very_long_show(self):
        self.asks(self.request("Simpsons"), "Do you want all of them, only the latest, or a certain season?")
        self.request("Simpsons", seasons="latest")   # season 38 isn't out
        self.request("Simpsons", seasons="all of them")
        self.assertEqual([b["seasons"] for b, _ in self.sent], [[37], list(range(1, 39))])

    def test_what_jellyseerr_answers(self):
        self.answer = (201, {"status": 1})
        self.assertIn("waits for approval", self.request("Soon"))
        self.answer = (409, {"message": "Request for this media already exists."})
        self.assertIn("already requested", self.request("Soon"))
        self.answer = (403, {"message": "Movie Quota exceeded."})
        self.assertIn("refused to request the movie Soon (2999): Movie Quota exceeded.", self.request("Soon"))
        self.answer = (202, {"message": "No seasons available to request"})
        self.assertIn("Nothing was requested", self.request("Fargo", "show"))
        self.answer = (500, {"message": "oops"})
        self.assertRaises(OSError, self.request, "Soon")
        self.assertRaises(OSError, jellyseerr.Jellyseerr(self.url, "wrong").request, "Soon")

    def test_as_another_user(self):
        jellyseerr.Jellyseerr(self.url, "key", "7").request("Soon")
        self.assertEqual(self.sent[0][1], "7")


if __name__ == "__main__":
    unittest.main()
