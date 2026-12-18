"""Tests for "scripts/rosdep_index.py".

Run with:
    python3 -m unittest discover -s tests
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from rosdep_index import (
    RosdepSourceListError,
    get_ros_distribution,
    parse_rosdep_source_list,
    read_rosdep_source_list,
)

SOURCE_LIST = (
    Path(__file__).resolve().parent.parent
    / "src/sfg-rosdep-index/etc/ros/rosdep/sources.list.d/10-sfg-rosdep-index.list"
)
URL = "https://sfg-autonomous-systems.github.io/sfg_apt_repo/rosdep"


class RosdepIndexTest(unittest.TestCase):
    def test_get_ros_distribution(self) -> None:
        self.assertEqual(get_ros_distribution("ros-humble-sfg-utils"), "humble")
        for name in ("sfg-apt-source", "ros-humble", "python3-ros-humble-x", "curl"):
            with self.subTest(name=name):
                self.assertIsNone(get_ros_distribution(name))

    def test_parses_source_list(self) -> None:
        content = f"# comment\n\nyaml {URL}/humble.yaml humble\n  yaml {URL}/kilted.yaml kilted  \n"
        self.assertEqual(parse_rosdep_source_list(content), {"humble", "kilted"})

    def test_rejects_invalid_lines(self) -> None:
        for line in (
            f"yaml {URL}/humble.yaml kilted",
            "yaml https://example.com/rosdep/humble.yaml humble",
            "humble",
        ):
            with (
                self.subTest(line=line),
                self.assertRaisesRegex(RosdepSourceListError, "Invalid line"),
            ):
                parse_rosdep_source_list(line)

    def test_source_list_of_this_repository_is_valid(self) -> None:
        self.assertIn("humble", read_rosdep_source_list(SOURCE_LIST))

    def test_missing_source_list(self) -> None:
        with self.assertRaisesRegex(RosdepSourceListError, "does not exist"):
            read_rosdep_source_list(SOURCE_LIST.parent / "missing.list")


if __name__ == "__main__":
    unittest.main()
