import json
import unittest

from licences import accepted, node_packages


class LicenceTests(unittest.TestCase):
    def test_expressions(self) -> None:
        for expression in (
            "MIT",
            "(MIT AND Zlib)",
            "GPL-3.0 OR PROPRIETARY",
            "Elastic-2.0 OR (MIT AND ISC)",
        ):
            assert accepted(expression), expression
        for expression in (
            "",
            "none",
            "Unknown",
            "SSPL-1.0",
            "GPL-2.0-only",
            "MIT AND BUSL-1.1",
            "MIT Elastic-2.0",
            "(MIT",
        ):
            assert not accepted(expression), expression

    def test_node_packages(self) -> None:
        listed = json.dumps({"MIT": [{"name": "a"}, {"name": "b"}], "Unknown": [{"name": "c"}]})
        assert node_packages(listed) == {"a": "MIT", "b": "MIT", "c": "Unknown"}


if __name__ == "__main__":
    unittest.main()
