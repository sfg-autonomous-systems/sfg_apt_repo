"""The ROS distributions of the rosdep index shipped by sfg-rosdep-index.

A Debian package named "ros-<distro>-<name>" is a ROS package of the ROS distribution <distro>. The
rosdep source list of sfg-rosdep-index has one line per ROS distribution with rosdep rules:

    yaml https://sfg-autonomous-systems.github.io/sfg_apt_repo/rosdep/<distro>.yaml <distro>

Publishing fails for a ROS package of a distribution that isn't listed, see
"scripts/rebuild_rosdep_rules.py", so submissions of such packages are rejected before uploading.
"""

import re
from pathlib import Path

ROS_PACKAGE_PATTERN = re.compile(r"^ros-([a-z]+)-(.*)$")
SOURCE_LIST_LINE_PATTERN = re.compile(
    r"^yaml https://sfg-autonomous-systems\.github\.io/sfg_apt_repo/rosdep/([a-z]+)\.yaml ([a-z]+)$"
)


class RosdepSourceListError(Exception):
    """The rosdep source list is invalid. The message is meant for the user."""


def get_ros_distribution(package_name: str) -> str | None:
    """Return the ROS distribution of a Debian package name, e.g. "humble", or None if it isn't a
    ROS package."""
    match = ROS_PACKAGE_PATTERN.match(package_name)
    return match.group(1) if match else None


def parse_rosdep_source_list(content: str) -> frozenset[str]:
    """Return the ROS distributions in the content of the rosdep source list.

    Empty lines and lines starting with "#" are ignored.
    """
    distributions = set()
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = SOURCE_LIST_LINE_PATTERN.match(line)
        if not match or match.group(1) != match.group(2):
            raise RosdepSourceListError(
                f"Invalid line in the rosdep source list: '{line}'."
            )
        distributions.add(match.group(1))
    return frozenset(distributions)


def read_rosdep_source_list(filepath: Path) -> frozenset[str]:
    """Return the ROS distributions listed in a rosdep source list file."""
    if not filepath.is_file():
        raise RosdepSourceListError(f"'{filepath}' does not exist.")
    return parse_rosdep_source_list(filepath.read_text())
