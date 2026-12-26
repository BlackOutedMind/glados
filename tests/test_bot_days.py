"""Run with: python3 -m unittest discover tests"""

import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
import days  # noqa: E402

FRIDAY = datetime.date(2026, 12, 25)


class Days(unittest.TestCase):
    def test_day(self):
        for text, expected in {
            "marca o jogo pra terça": "2026-12-29",
            "game night on Saturday at 9": "2026-12-26",
            "sexta": "2026-12-25",
            "sex": "2026-12-25",
            "amanhã às 21h": "2026-12-26",
            "depois de amanhã": "2026-12-27",
            "hoje à noite": "2026-12-25",
            "dia 05/01": "2027-01-05",
            "28/12/2026": "2026-12-28",
            "2027-02-03": "2027-02-03",
            "let's talk about sex and the sun": None,
            "31/02": None,
            "cria um evento": None,
        }.items():
            with self.subTest(text):
                found = days.find_day(text, FRIDAY)
                self.assertEqual(found and found.isoformat(), expected)

    def test_time(self):
        for text, expected in {
            "sexta 21h30": "21:30", "21h": "21:00", "às 9": "21:00", "at 9": "21:00", "9pm": "21:00", "9 am": "09:00",
            "9 da manhã às 9": "09:00", "9h da manhã": "09:00", "às 8 da noite": "20:00", "noon": "12:00",
            "meio-dia": "12:00", "meia-noite": "00:00", "19:45": "19:45", "09:15": "09:15", "8h e meia": "20:30",
            "9 horas": "21:00", "12am": "00:00", "24h": "00:00", "25h": None, "terça": None, "at 5 people": None,
        }.items():
            with self.subTest(text):
                found = days.find_time(text)
                self.assertEqual(found and found.strftime("%H:%M"), expected)
        self.assertEqual(days.find_time("às 9", bare_is_evening=False), datetime.time(9))
        self.assertEqual(days.parse_hour("21"), datetime.time(21))
        self.assertEqual(days.parse_hour(7), datetime.time(19))

    def test_old_vote_names(self):
        self.assertEqual([days.weekday(t) for t in ("Segunda-feira", "Terça-feira", "Sábado", "x")], [0, 1, 5, None])

    def test_language(self):
        for text in ("oi glados, tudo bem?", "que horas são?", "valeu", "quem vai sábado?", "toca Garota de Ipanema"):
            self.assertTrue(days.is_portuguese(text), text)
        for text in ("hey glados", "nice", "lol ok", "no", "play Águas de Março", "who is coming on sábado?", ""):
            self.assertFalse(days.is_portuguese(text), text)


if __name__ == "__main__":
    unittest.main()
