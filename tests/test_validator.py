from __future__ import annotations

import unittest

from scripts.validate_site import SECRET_PATTERNS


class SecretPatternTests(unittest.TestCase):
    def matched(self, text: str) -> bool:
        return any(pattern.search(text) for pattern in SECRET_PATTERNS)

    def test_detects_api_keys_in_values_and_bearer_headers(self) -> None:
        self.assertTrue(self.matched("sk-" + "a1" * 16))
        self.assertTrue(self.matched('Authorization: Bearer sk-' + "a1" * 16))
        self.assertTrue(self.matched("nvapi-" + "a1" * 12))

    def test_does_not_flag_an_ordinary_url_slug_containing_sk(self) -> None:
        url = (
            "https://www.sciencealert.com/scientists-gave-dogs-and-cats-"
            "an-impossible-task-and-their-reactions-say-it-all"
        )
        self.assertFalse(self.matched(url))

    def test_does_not_flag_an_ordinary_hyphenated_word(self) -> None:
        self.assertFalse(self.matched("task-and-their-reactions-say-it-all"))


if __name__ == "__main__":
    unittest.main()
